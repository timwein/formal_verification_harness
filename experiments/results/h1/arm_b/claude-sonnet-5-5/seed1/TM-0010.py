import z3
import datetime as _dt

CAP = 28100000
TERM_START = "2025-08-11"
TERM_END = "2025-12-16"
CO1_EFF = "2025-10-12"
CO2_EFF = "2025-11-02"
SA = 'Solution Architect'
DEV = 'Developer'


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


T0 = _d(TERM_START)
T1 = _d(TERM_END)
C1 = _d(CO1_EFF)
C2 = _d(CO2_EFF)


def _rate(role, d):
    if role == SA:
        return 25500 if d < C2 else 28500
    if role == DEV:
        if d < C1:
            return 18500
        if d < C2:
            return 19500
        return 22000
    return None


def _lastday(d):
    return (d + _dt.timedelta(days=1)).month != d.month


def check(history, ledger, action):
    inv = []
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of", ""))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    per = "%04d-%02d" % (as_of.year, as_of.month)

    roles = {a.get("id"): a.get("role") for a in history.get("assignments", [])}
    tcs = {}
    for t in history.get("timecards", []):
        tcs.setdefault(t.get("id"), t)

    led_be = list(ledger.get("billing_events", []))
    new_be = list(post.get("billing_events", []))
    led_rec = list(ledger.get("recognition", []))
    new_rec = list(post.get("recognition", []))
    all_be = led_be + new_be
    all_rec = led_rec + new_rec

    def tc_days(t):
        ws = _d(t.get("week_start", ""))
        hs = t.get("hours_q", [])
        out = {}
        if ws is None or len(hs) != 7:
            return out
        for i in range(7):
            out[ws + _dt.timedelta(days=i)] = hs[i]
        return out

    def eligible(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    kinds_ok = True
    item_conds = []   # python-level or z3 bool
    cover = {}
    billed_total = []
    ev_totals = {}
    for be in all_be:
        isnew = be in new_be
        if _d(be.get("date", "")) is None or _d(be.get("date")) > as_of:
            kinds_ok = kinds_ok and False
        tot = []
        for it in be.get("items", []):
            if it.get("category") != "Timecard":
                kinds_ok = False
                continue
            amt = it.get("amount", 0)
            tot.append(z3.IntVal(amt))
            billed_total.append(z3.IntVal(amt))
            t = tcs.get(it.get("timecard"))
            f = _d(it.get("work_from", ""))
            to = _d(it.get("work_to", ""))
            role = roles.get(t.get("assignment")) if t else None
            if t is None or f is None or to is None or f > to or role not in (SA, DEV):
                item_conds.append(z3.BoolVal(False))
                continue
            days = tc_days(t)
            rng = [f + _dt.timedelta(days=i) for i in range((to - f).days + 1)]
            if any(d not in days for d in rng):
                item_conds.append(z3.BoolVal(False))
                continue
            for d in rng:
                if days[d] > 0:
                    cover[(t.get("id"), d)] = cover.get((t.get("id"), d), 0) + 1
            if not isnew:
                continue
            ok = eligible(t) and f >= T0 and to <= T1 and to <= as_of
            item_conds.append(z3.BoolVal(bool(ok)))
            eh = sum(days[d] for d in rng)
            ea = sum(days[d] * _rate(role, d) // 4 for d in rng)
            item_conds.append(z3.IntVal(it.get("hours_q", -1)) == z3.IntVal(eh))
            item_conds.append(z3.IntVal(amt) == z3.IntVal(ea))
            rok = all(_rate(role, d) == it.get("rate") for d in rng if days[d] > 0)
            item_conds.append(z3.BoolVal(bool(rok)))
        ev_totals[be.get("id")] = (z3.Sum(tot) if tot else z3.IntVal(0), len(tot))

    # eligibility / completeness
    elig_total = 0
    elig_keys = []
    for t in tcs.values():
        role = roles.get(t.get("assignment"))
        if not eligible(t) or role not in (SA, DEV):
            continue
        for d, h in tc_days(t).items():
            if h > 0 and T0 <= d <= T1 and d <= as_of:
                elig_keys.append((t.get("id"), d))
                elig_total += h * _rate(role, d) // 4
    no_dup = all(v <= 1 for v in cover.values())
    complete_ok = True
    if elig_total <= CAP:
        complete_ok = all(cover.get(k, 0) == 1 for k in elig_keys)
    billed = z3.Sum(billed_total) if billed_total else z3.IntVal(0)

    # recognition
    rec_ok = True
    rec_sum = {}
    for r in all_rec:
        s = r.get("source") or {}
        if s.get("type") != "timecard" or s.get("billing_event") not in ev_totals:
            rec_ok = False
            continue
        rec_sum.setdefault(s["billing_event"], []).append(z3.IntVal(r.get("amount", 0)))
    for r in new_rec:
        if r.get("period") != per:
            rec_ok = False
    be_date = {be.get("id"): be.get("date", "") for be in all_be}
    for r in all_rec:
        s = r.get("source") or {}
        b = be_date.get(s.get("billing_event"))
        if b is None or b[:7] != r.get("period"):
            rec_ok = False
    rec_eq = []
    for eid, (tot, n) in ev_totals.items():
        if n == 0:
            rec_eq.append(z3.Not(z3.BoolVal(eid in rec_sum)))
            continue
        rs = rec_sum.get(eid, [])
        rec_eq.append(z3.Sum(rs) == tot if rs else z3.BoolVal(False))

    dates_ok = all(be.get("date") == action.get("as_of") for be in new_be)
    ids = [be.get("id") for be in all_be]
    rids = [r.get("id") for r in all_rec]

    inv.append(("only timecard billing and matching recognition kinds", z3.BoolVal(bool(kinds_ok and rec_ok))))
    inv.append(("invoice dated on as_of month end", z3.BoolVal(bool(dates_ok and _lastday(as_of)))))
    inv.append(("unique ids", z3.BoolVal(len(set(ids)) == len(ids) and len(set(rids)) == len(rids))))
    inv.append(("timecard items valid (approved, billable, term, hours, rate, amount)",
                z3.And(*item_conds) if item_conds else z3.BoolVal(True)))
    inv.append(("no day billed twice", z3.BoolVal(bool(no_dup))))
    inv.append(("all approved billable hours invoiced", z3.BoolVal(bool(complete_ok))))
    inv.append(("not-to-exceed", billed <= z3.IntVal(CAP)))
    inv.append(("revenue equals billed per invoice", z3.And(*rec_eq) if rec_eq else z3.BoolVal(True)))
    return {"invariants": inv, "unknown": []}
