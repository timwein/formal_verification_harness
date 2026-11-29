import z3
import datetime
import calendar
from collections import defaultdict

# ---- Contract figures (integer cents / quarter-hours / dates) ----
FIXED_FEE = 15100000                      # $151,000
MILESTONE_AMOUNTS = {                     # $16,000 / $48,000 / $32,000 / $32,350
    "M1": 1600000,
    "M2": 4800000,
    "M3": 3200000,
    "M4": 3235000,
}
HOLDBACK_AMOUNT = 2265000                 # 15% of $151,000 = $22,650
SUPPORT_START = datetime.date(2026, 11, 2)
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)
RATES = {"Consultant": 18500, "QA Analyst": 13500}   # cents per hour
NOT_TO_EXCEED = 12500000                  # $125,000
ALLOWED_BILLING_CATEGORIES = {"Timecard", "Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}
ALLOWED_REC_TYPES = {"milestone", "holdback", "timecard", "reversal"}


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y = int(s[:4])
        m = int(s[5:])
        if 1 <= m <= 12:
            return (y, m)
    except Exception:
        pass
    return None


def _mon(d):
    return (d.year, d.month)


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _str(x):
    return x if isinstance(x, str) else None


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _amt(r):
    v = r.get("amount")
    return v if _is_int(v) else 0


def _check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    as_of_m = _mon(as_of)

    def lst(x):
        return x if isinstance(x, list) else []

    def dicts(x):
        return [e for e in lst(x) if isinstance(e, dict)]

    raw_events = lst(ledger.get("billing_events")) + lst(post.get("billing_events"))
    raw_recs = lst(ledger.get("recognition")) + lst(post.get("recognition"))
    events = [e for e in raw_events if isinstance(e, dict)]
    recs = [r for r in raw_recs if isinstance(r, dict)]
    well_formed = (len(events) == len(raw_events) and len(recs) == len(raw_recs) and
                   all(all(isinstance(i, dict) for i in lst(e.get("items"))) for e in events))

    # ---- Approvals and Final Acceptance (only facts on or before as_of) ----
    appr = {}
    for a in dicts(history.get("approvals")):
        m = _str(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if m in MILESTONE_AMOUNTS and d is not None and d <= as_of:
            appr[m] = min(d, appr[m]) if m in appr else d
    fa = max(appr.values()) if all(m in appr for m in MILESTONE_AMOUNTS) else None

    # ---- Timecards and assignments ----
    tcs = {}
    for t in dicts(history.get("timecards")):
        tid = _str(t.get("id"))
        if tid is not None:
            tcs[tid] = t
    roles = {}
    for a in dicts(history.get("assignments")):
        aid = _str(a.get("id"))
        if aid is not None:
            roles[aid] = a.get("role")

    def tc_days(t):
        ws = _date(t.get("week_start"))
        hq = t.get("hours_q")
        if ws is None or not isinstance(hq, list) or len(hq) != 7 or not all(_is_int(h) for h in hq):
            return None
        return {ws + datetime.timedelta(days=i): hq[i] for i in range(7)}

    def role_rate(t):
        role = roles.get(_str(t.get("assignment")))
        role = role if isinstance(role, str) else None
        return RATES.get(role) if role is not None else None

    # Value of approved, billable hours worked from support start through as_of
    required = 0
    for t in tcs.values():
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        days = tc_days(t)
        rate = role_rate(t)
        if days is None or rate is None:
            continue
        for d, h in days.items():
            if h > 0 and SUPPORT_START <= d <= as_of:
                required += h * rate // 4

    # ---- Billing events and items ----
    cat_ok = True
    ev_ok = True
    ms_ok = True
    hb_ok = True
    tc_ok = True
    ms_count = defaultdict(int)
    hb_count = 0
    cov = defaultdict(int)
    tc_billed = 0
    ev_tc_total = defaultdict(int)
    ev_has_tc = set()

    for e in events:
        ed = _date(e.get("date"))
        eid = _str(e.get("id"))
        if ed is None or ed > as_of or not _month_end(ed):
            ev_ok = False
        for it in lst(e.get("items")):
            if not isinstance(it, dict):
                cat_ok = False
                continue
            cat = it.get("category")
            if cat == "Milestone":
                m = _str(it.get("milestone"))
                amt = it.get("amount")
                if m is not None:
                    ms_count[m] += 1
                if (m not in MILESTONE_AMOUNTS or amt != MILESTONE_AMOUNTS[m] or m not in appr
                        or ed is None or appr[m] > ed):
                    ms_ok = False
            elif cat == "Miscellaneous Adjustment":
                comp = it.get("component")
                if comp not in ALLOWED_MISC_COMPONENTS:
                    cat_ok = False
                    continue
                hb_count += 1
                if (it.get("amount") != HOLDBACK_AMOUNT or fa is None or ed is None or fa > ed):
                    hb_ok = False
            elif cat == "Timecard":
                t = tcs.get(_str(it.get("timecard")))
                wf = _date(it.get("work_from"))
                wt = _date(it.get("work_to"))
                hq = it.get("hours_q")
                rate = it.get("rate")
                amt = it.get("amount")
                good = (t is not None and ed is not None and wf is not None and wt is not None
                        and _is_int(hq) and _is_int(rate) and _is_int(amt) and hq > 0
                        and wf <= wt and wf >= SUPPORT_START and wt <= as_of and wt <= ed
                        and wt <= TERM_END and t.get("status") == "Approved"
                        and t.get("billable") is True)
                if good:
                    crate = role_rate(t)
                    days = tc_days(t)
                    good = (crate is not None and rate == crate and days is not None
                            and amt * 4 == hq * rate and (wt - wf).days <= 366)
                    if good:
                        rng = [wf + datetime.timedelta(days=k) for k in range((wt - wf).days + 1)]
                        good = all(d in days for d in rng) and sum(days[d] for d in rng) == hq
                        for d in rng:
                            cov[(_str(t.get("id")), d)] += 1
                if not good:
                    tc_ok = False
                if _is_int(amt):
                    tc_billed += amt
                    if eid is not None:
                        ev_tc_total[eid] += amt
                if eid is not None:
                    ev_has_tc.add(eid)
            else:
                cat_ok = False

    if any(v > 1 for v in ms_count.values()) or hb_count > 1:
        ms_ok = ms_ok and not any(v > 1 for v in ms_count.values())
        hb_ok = hb_ok and hb_count <= 1
    cov_ok = all(v <= 1 for v in cov.values())

    # ---- Recognition ----
    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    rec_src_ok = all(src(r).get("type") in ALLOWED_REC_TYPES for r in recs)
    period_ok = True
    for r in recs:
        p = _period(r.get("period"))
        if p is None or p > as_of_m or not _is_int(r.get("amount")):
            period_ok = False

    nonrev = [r for r in recs if src(r).get("type") != "reversal"]
    byid = {}
    dup_ok = True
    for r in nonrev:
        rid = _str(r.get("id"))
        if rid is not None:
            if rid in byid:
                dup_ok = False
            byid[rid] = r

    rev_targets = defaultdict(int)
    rev_ok = dup_ok
    for r in recs:
        s = src(r)
        if s.get("type") != "reversal":
            continue
        tgt = _str(s.get("reverses"))
        rsn = s.get("reason")
        t = byid.get(tgt) if tgt is not None else None
        if (t is None or not _is_int(r.get("amount")) or not _is_int(t.get("amount"))
                or r.get("amount") != -t.get("amount") or not isinstance(rsn, str) or not rsn.strip()):
            rev_ok = False
            continue
        rev_targets[tgt] += 1
    if any(v > 1 for v in rev_targets.values()):
        rev_ok = False

    eff = [r for r in nonrev if _str(r.get("id")) is None or r.get("id") not in rev_targets]
    eff_ms = defaultdict(list)
    eff_hb = []
    eff_tc = defaultdict(list)
    bad_keys = False
    for r in eff:
        s = src(r)
        typ = s.get("type")
        if typ == "milestone":
            m = _str(s.get("milestone"))
            if m is None:
                bad_keys = True
            else:
                eff_ms[m].append(r)
        elif typ == "holdback":
            eff_hb.append(r)
        elif typ == "timecard":
            k = _str(s.get("billing_event"))
            if k is None:
                bad_keys = True
            else:
                eff_tc[k].append(r)

    ms_rec_ok = not bad_keys
    for m, lines in eff_ms.items():
        if m not in MILESTONE_AMOUNTS or m not in appr or len(lines) != 1:
            ms_rec_ok = False
            continue
        r = lines[0]
        if r.get("amount") != MILESTONE_AMOUNTS[m] or _period(r.get("period")) != _mon(appr[m]):
            ms_rec_ok = False
    for m in MILESTONE_AMOUNTS:
        if m in appr and len(eff_ms.get(m, [])) != 1:
            ms_rec_ok = False

    hb_rec_ok = True
    if fa is None:
        hb_rec_ok = len(eff_hb) == 0
    else:
        hb_rec_ok = (len(eff_hb) == 1 and eff_hb[0].get("amount") == HOLDBACK_AMOUNT
                     and _period(eff_hb[0].get("period")) == _mon(fa))

    ev_dates = {}
    for e in events:
        eid = _str(e.get("id"))
        if eid is not None:
            ev_dates[eid] = _date(e.get("date"))
    tc_rec_ok = True
    for eid, lines in eff_tc.items():
        ed = ev_dates.get(eid)
        if eid not in ev_has_tc or len(lines) != 1 or ed is None:
            tc_rec_ok = False
            continue
        r = lines[0]
        if r.get("amount") != ev_tc_total[eid] or _period(r.get("period")) != _mon(ed):
            tc_rec_ok = False
    for eid in ev_has_tc:
        if len(eff_tc.get(eid, [])) != 1:
            tc_rec_ok = False

    fixed_rec_sum = sum(_amt(r) for r in eff_hb) + sum(_amt(r) for lines in eff_ms.values() for r in lines)
    tc_rec_sum = sum(_amt(r) for lines in eff_tc.values() for r in lines)

    # ---- Invariants ----
    if required < NOT_TO_EXCEED:
        cap_expr = z3.IntVal(required)
    else:
        cap_expr = z3.IntVal(NOT_TO_EXCEED)

    invariants = [
        ("well-formed entries", z3.BoolVal(well_formed)),
        ("billing items are contract items", z3.BoolVal(cat_ok)),
        ("billing event dates are month-ends on or before as_of", z3.BoolVal(ev_ok)),
        ("milestone billing matches accepted milestones, once", z3.BoolVal(ms_ok)),
        ("holdback billed only at Final Acceptance, once", z3.BoolVal(hb_ok)),
        ("timecard items approved, billable, in support phase, rate and hours exact", z3.BoolVal(tc_ok)),
        ("timecard days billed at most once", z3.BoolVal(cov_ok)),
        ("billed hourly fees within not-to-exceed",
         z3.IntVal(tc_billed) <= z3.IntVal(NOT_TO_EXCEED)),
        ("billed hourly fees equal approved hours through as_of up to cap",
         z3.IntVal(tc_billed) == z3.If(z3.IntVal(required) < z3.IntVal(NOT_TO_EXCEED),
                                       z3.IntVal(required), z3.IntVal(NOT_TO_EXCEED))),
        ("recognition sources are contract sources", z3.BoolVal(rec_src_ok)),
        ("recognition periods valid and not after as_of", z3.BoolVal(period_ok)),
        ("reversals explicit, exact, once, with reason", z3.BoolVal(rev_ok)),
        ("milestone recognition once in acceptance month at contract amount", z3.BoolVal(ms_rec_ok)),
        ("holdback recognition once at Final Acceptance", z3.BoolVal(hb_rec_ok)),
        ("timecard recognition equals invoiced time, once, invoice month", z3.BoolVal(tc_rec_ok)),
        ("recognised fixed-fee revenue within fixed fee",
         z3.IntVal(fixed_rec_sum) <= z3.IntVal(FIXED_FEE)),
        ("recognised hourly revenue within not-to-exceed",
         z3.IntVal(tc_rec_sum) <= z3.IntVal(NOT_TO_EXCEED)),
    ]

    return {"invariants": invariants, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("module evaluates on documented input", z3.BoolVal(False))],
                "unknown": []}
