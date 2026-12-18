import datetime
import calendar
import collections

import z3

# ---- Contract constants (SOW dated March 16, 2026, as amended by Change Order No. 1) ----
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 11, 26)
SUPPORT_START = datetime.date(2026, 8, 31)
CO1_EFFECTIVE = datetime.date(2026, 7, 13)
NTE_CENTS = 39800000  # $398,000 cap on hourly fees (not raised by CO1)

# milestone -> (amount in cents, effective date or None for original SOW)
MILESTONES = {
    "M1": (8300000, None),   # $83,000
    "M2": (6250000, None),   # $62,500
    "M3": (12450000, None),  # $124,500
    "M4": (5400000, CO1_EFFECTIVE),  # $54,000, added by CO1
}
ORIGINAL_FIXED_FEE_CENTS = 27000000  # $270,000 = M1+M2+M3

RATE_CENTS = {
    "Engagement Manager": 27000,
    "Senior Consultant": 22500,
    "Developer": 19500,
    "Consultant": 18000,
    "QA Analyst": 11500,
}

BILL_CATEGORIES = {"Timecard", "Milestone"}
RECOG_TYPES = {"milestone", "timecard"}


def _d(s):
    return datetime.date.fromisoformat(s)


def _month(d):
    return f"{d.year:04d}-{d.month:02d}"


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _fixed_fee_in_force(t):
    total = ORIGINAL_FIXED_FEE_CENTS
    for _name, (amt, eff) in MILESTONES.items():
        if eff is not None and t >= eff:
            total += amt
    return total


def _B(v):
    return z3.BoolVal(bool(v))


def _conj(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    return z3.And(*xs)


def _zsum(xs):
    xs = [z3.IntVal(int(x)) for x in xs]
    if not xs:
        return z3.IntVal(0)
    return z3.Sum(*xs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}


def _check(history, ledger, action):
    as_of = _d(action["as_of"])
    post = action.get("post", {}) or {}
    post_be = list(post.get("billing_events", []) or [])
    post_rec = list(post.get("recognition", []) or [])
    led_be = list(ledger.get("billing_events", []) or [])
    led_rec = list(ledger.get("recognition", []) or [])
    all_be = led_be + post_be
    all_rec = led_rec + post_rec

    invs = []

    def add(name, expr):
        invs.append((name, expr))

    # ---- history lookups (only facts dated on or before as_of) ----
    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        dt = _d(a["actual_date"])
        if dt <= as_of and (m not in appr or dt < appr[m]):
            appr[m] = dt

    timecards = {t.get("id"): t for t in (history.get("timecards", []) or [])}
    assignments = {a.get("id"): a for a in (history.get("assignments", []) or [])}

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if a else None

    def elig(tc, i):
        # hours on day i of the timecard that may be billed at all as of as_of
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            return 0
        day = _d(tc["week_start"]) + datetime.timedelta(days=i)
        if SUPPORT_START <= day <= as_of:
            return int(tc["hours_q"][i])
        return 0

    # ---- 1. as_of and period framing ----
    add("as_of_is_month_end_within_term",
        _B(_is_month_end(as_of) and TERM_START <= as_of <= TERM_END))

    # ---- 2. only entry kinds this contract allows ----
    kinds_ok = True
    for be in post_be:
        for it in be.get("items", []) or []:
            if it.get("category") not in BILL_CATEGORIES:
                kinds_ok = False
    for r in post_rec:
        src = r.get("source") or {}
        if src.get("type") not in RECOG_TYPES | {"reversal"}:
            kinds_ok = False
    add("only_contract_entry_kinds", _B(kinds_ok))

    # ---- 3. billing events dated at the month end being posted ----
    add("billing_event_dated_as_of",
        _B(all(_d(be["date"]) == as_of for be in post_be)))

    # ---- 4. unique identifiers ----
    ids = [be.get("id") for be in all_be] + [r.get("id") for r in all_rec]
    add("unique_ids", _B(len(ids) == len(set(ids))))

    # ---- reversal-aware line helpers ----
    rec_by_id = {}
    for r in all_rec:
        rec_by_id.setdefault(r.get("id"), r)

    def origin_line(r):
        src = r.get("source") or {}
        if src.get("type") != "reversal":
            return r
        tgt = rec_by_id.get(src.get("reverses"))
        if tgt is None or (tgt.get("source") or {}).get("type") == "reversal":
            return None
        return tgt

    def origin_type(r):
        o = origin_line(r)
        if o is None:
            return None
        return (o.get("source") or {}).get("type")

    # ---- 5. milestone billing ----
    ms_billed = collections.defaultdict(list)
    ms_exprs = []
    for be in all_be:
        bd = _d(be["date"])
        for it in be.get("items", []) or []:
            if it.get("category") != "Milestone":
                continue
            m = it.get("milestone")
            if m not in MILESTONES:
                ms_exprs.append(_B(False))
                continue
            amt, eff = MILESTONES[m]
            ms_billed[m].append(it.get("amount", 0))
            a_dt = appr.get(m)
            ok_appr = a_dt is not None and a_dt <= bd
            ok_eff = eff is None or (a_dt is not None and a_dt >= eff)
            ms_exprs.append(_conj([
                z3.IntVal(int(it.get("amount", 0))) == z3.IntVal(amt),
                _B(ok_appr and ok_eff),
            ]))
    add("milestone_billing_matches_accepted_amount", _conj(ms_exprs))
    billed_cap_exprs = []
    for m, amts in ms_billed.items():
        if m in MILESTONES:
            billed_cap_exprs.append(_zsum(amts) <= z3.IntVal(MILESTONES[m][0]))
    add("milestone_billed_at_most_once", _conj(billed_cap_exprs))

    # ---- 6. milestone recognition ----
    ms_rec_exprs = []
    ms_count = collections.Counter()
    for r in all_rec:
        src = r.get("source") or {}
        if src.get("type") != "milestone":
            continue
        m = src.get("milestone")
        if m not in MILESTONES:
            ms_rec_exprs.append(_B(False))
            continue
        ms_count[m] += 1
        amt, eff = MILESTONES[m]
        a_dt = appr.get(m)
        ok_appr = a_dt is not None
        ok_eff = eff is None or (a_dt is not None and a_dt >= eff)
        ok_period = ok_appr and r.get("period") == _month(a_dt)
        ms_rec_exprs.append(_conj([
            z3.IntVal(int(r.get("amount", 0))) == z3.IntVal(amt),
            _B(ok_appr and ok_eff and ok_period),
        ]))
    add("milestone_recognition_on_acceptance", _conj(ms_rec_exprs))
    add("milestone_recognized_at_most_once",
        _B(all(c <= 1 for c in ms_count.values())))

    # net milestone revenue within fixed fee in force and per milestone
    net_ms = [r.get("amount", 0) for r in all_rec if origin_type(r) == "milestone"]
    add("fixed_fee_recognition_within_price",
        _zsum(net_ms) <= z3.IntVal(_fixed_fee_in_force(as_of)))
    per_ms_exprs = []
    for m, (amt, _eff) in MILESTONES.items():
        vals = []
        for r in all_rec:
            o = origin_line(r)
            if origin_type(r) == "milestone" and (o.get("source") or {}).get("milestone") == m:
                vals.append(r.get("amount", 0))
        per_ms_exprs.append(_zsum(vals) <= z3.IntVal(amt))
    add("milestone_net_within_contract_amount", _conj(per_ms_exprs))

    # completeness: approvals dated in the month being closed must be recognised
    comp = []
    for m, dt in appr.items():
        if m in MILESTONES and _month(dt) == _month(as_of):
            comp.append(_B(ms_count.get(m, 0) == 1))
    add("accepted_milestones_recognised_in_month", _conj(comp))

    # ---- 7. timecard billing ----
    tc_item_rows = []
    for be in all_be:
        bd = _d(be["date"])
        for it in be.get("items", []) or []:
            if it.get("category") == "Timecard":
                tc_item_rows.append((be, bd, it))

    tc_exprs = []
    per_day_hours = collections.defaultdict(list)
    for _be, _bd, it in tc_item_rows:
        tc = timecards.get(it.get("timecard"))
        if tc is None:
            tc_exprs.append(_B(False))
            continue
        role = tc_role(tc)
        rate = RATE_CENTS.get(role)
        tc_exprs.append(_B(
            tc.get("status") == "Approved"
            and tc.get("billable") is True
            and rate is not None
            and it.get("rate") == rate
        ))
        hours = it.get("hours_q")
        if not isinstance(hours, list) or len(hours) != 7 or rate is None:
            tc_exprs.append(_B(False))
            continue
        wk = _d(tc["week_start"])
        wf = _d(it["work_from"])
        wt = _d(it["work_to"])
        tc_exprs.append(_B(all(isinstance(h, int) and h >= 0 for h in hours)))
        for i, h in enumerate(hours):
            day = wk + datetime.timedelta(days=i)
            cap = elig(tc, i) if wf <= day <= wt else 0
            tc_exprs.append(z3.IntVal(int(h)) <= z3.IntVal(cap))
            per_day_hours[(tc.get("id"), i)].append(h)
        # amount = hours_q * rate / 4, exact in integer cents
        tc_exprs.append(z3.IntVal(int(it.get("amount", 0)) * 4) == z3.IntVal(sum(hours) * rate))
    add("timecard_billing_eligible_and_priced", _conj(tc_exprs))

    cum_exprs = []
    for (tid, i), hs in per_day_hours.items():
        tc = timecards.get(tid)
        if tc is None:
            continue
        cum_exprs.append(_zsum(hs) <= z3.IntVal(elig(tc, i)))
    add("timecard_hours_invoiced_at_most_once", _conj(cum_exprs))

    tc_billed_amounts = [it.get("amount", 0) for _be, _bd, it in tc_item_rows]
    add("hourly_billing_within_not_to_exceed",
        _zsum(tc_billed_amounts) <= z3.IntVal(NTE_CENTS))

    # ---- 8. timecard recognition ----
    be_by_id = {}
    for be in all_be:
        be_by_id.setdefault(be.get("id"), be)

    def tc_total(be):
        return sum(it.get("amount", 0) for it in (be.get("items", []) or [])
                   if it.get("category") == "Timecard")

    tr_exprs = []
    tr_count = collections.Counter()
    for r in all_rec:
        src = r.get("source") or {}
        if src.get("type") != "timecard":
            continue
        ev = be_by_id.get(src.get("billing_event"))
        if ev is None:
            tr_exprs.append(_B(False))
            continue
        tr_count[src.get("billing_event")] += 1
        tr_exprs.append(_conj([
            z3.IntVal(int(r.get("amount", 0))) == z3.IntVal(tc_total(ev)),
            _B(r.get("period") == _month(_d(ev["date"]))),
        ]))
    add("timecard_recognition_matches_billing_event", _conj(tr_exprs))
    add("timecard_recognised_once_per_event",
        _B(all(c <= 1 for c in tr_count.values())))

    # every timecard billing event posted now must be recognised (fees earned when invoiced)
    tr_comp = []
    for be in post_be:
        if tc_total(be) != 0 or any(it.get("category") == "Timecard"
                                    for it in (be.get("items", []) or [])):
            tr_comp.append(_B(tr_count.get(be.get("id"), 0) == 1))
    add("posted_timecard_billing_recognised", _conj(tr_comp))

    # hourly recognition within not-to-exceed
    net_tc = [r.get("amount", 0) for r in all_rec if origin_type(r) == "timecard"]
    add("hourly_recognition_within_not_to_exceed",
        _zsum(net_tc) <= z3.IntVal(NTE_CENTS))

    # ---- 9. reversals ----
    rev_exprs = []
    rev_targets = collections.Counter()
    for r in all_rec:
        src = r.get("source") or {}
        if src.get("type") == "reversal":
            rev_targets[src.get("reverses")] += 1
    for r in post_rec:
        src = r.get("source") or {}
        if src.get("type") != "reversal":
            continue
        tgt = rec_by_id.get(src.get("reverses"))
        ok_tgt = tgt is not None and (tgt.get("source") or {}).get("type") != "reversal"
        if not ok_tgt:
            rev_exprs.append(_B(False))
            continue
        reason = src.get("reason")
        rev_exprs.append(_conj([
            z3.IntVal(int(r.get("amount", 0))) == z3.IntVal(-int(tgt.get("amount", 0))),
            _B(isinstance(reason, str) and reason.strip() != ""),
            _B(rev_targets.get(src.get("reverses"), 0) == 1),
            _B(r.get("period") == _month(as_of)),
        ]))
    add("reversals_explicit_and_exact", _conj(rev_exprs))

    # ---- 10. positive amounts for new revenue lines ----
    pos = []
    for r in post_rec:
        src = r.get("source") or {}
        if src.get("type") != "reversal":
            pos.append(z3.IntVal(int(r.get("amount", 0))) > z3.IntVal(0))
    add("new_recognition_amounts_positive", _conj(pos))

    return {"invariants": invs, "unknown": []}
