import z3
import datetime
import calendar

# ---- Contract constants -------------------------------------------------
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)
NTE_CENTS = 832000 * 100

# Hourly rates in whole dollars, from the Statement of Work.
ROLE_RATES = {
    "Solution Architect": 295,
    "Engagement Manager": 280,
    "Developer": 205,
    "Consultant": 155,
    "Project Coordinator": 120,
}

# Change Order No. 1: Senior Consultant at $220 for work on or after 2027-01-16.
CO1_ROLE = "Senior Consultant"
CO1_RATE = 220
CO1_EFFECTIVE = datetime.date(2027, 1, 16)

# amount_cents = hours_q * rate_dollars * 100 / 4 = hours_q * rate_dollars * 25
CENTS_PER_QH_PER_DOLLAR = 25

ALLOWED_CATEGORIES = {"Timecard"}
ALLOWED_SOURCE_TYPES = {"timecard", "reversal"}


# ---- Helpers ------------------------------------------------------------
def _isint(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _lst(x):
    return x if isinstance(x, list) else []


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _hours7(x):
    if isinstance(x, list) and len(x) == 7 and all(_isint(v) and v >= 0 for v in x):
        return list(x)
    return None


def _rate_on(role, d):
    if not isinstance(role, str) or d is None:
        return None
    if role in ROLE_RATES:
        return ROLE_RATES[role]
    if role == CO1_ROLE and d >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _B(x):
    return z3.BoolVal(bool(x))


# ---- Main ---------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    unknown = []

    as_of = _pd(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    l_ev = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    p_ev = [e for e in _lst(post.get("billing_events")) if isinstance(e, dict)]
    l_rc = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    p_rc = [r for r in _lst(post.get("recognition")) if isinstance(r, dict)]
    events = l_ev + p_ev
    lines = l_rc + p_rc

    # Timecards and assignments from history
    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs[t["id"]] = t
    asg = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            asg[a["id"]] = a

    tc_info = {}
    for tid, t in tcs.items():
        ws = _pd(t.get("week_start"))
        aid = t.get("assignment")
        role = None
        if isinstance(aid, str) and isinstance(asg.get(aid), dict):
            role = asg[aid].get("role")
        hq = _hours7(t.get("hours_q"))
        tc_info[tid] = (ws, role, hq)
        if (ws is None or hq is None) and t.get("status") == "Approved" and t.get("billable") is True:
            unknown.append("timecard %s has malformed week or hours; cannot confirm billing" % tid)

    # Eligible hours: approved, billable, work dated on/before as_of, inside the Term, with a rate.
    elig = {}
    elig_value = 0
    for tid, (ws, role, hq) in tc_info.items():
        t = tcs[tid]
        if ws is None or hq is None or as_of is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            r = _rate_on(role, d)
            ok = (t.get("status") == "Approved" and t.get("billable") is True
                  and d <= as_of and TERM_START <= d <= TERM_END and r is not None)
            if ok and hq[i] > 0:
                elig[(tid, i)] = hq[i]
                elig_value += hq[i] * r * CENTS_PER_QH_PER_DOLLAR

    # Billed hours and validity of every billing item (ledger and proposed).
    billed = {}
    billed_value = 0
    cat_ok = True
    item_ok = True
    for ev in events:
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                cat_ok = False
                continue
            cat = it.get("category")
            if cat not in ALLOWED_CATEGORIES:
                cat_ok = False
                continue
            tid = it.get("timecard")
            if not isinstance(tid, str) or tid not in tc_info:
                item_ok = False
                continue
            ws, role, _ = tc_info[tid]
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            hq = _hours7(it.get("hours_q"))
            if ws is None or wf is None or wt is None or hq is None or wf > wt:
                item_ok = False
                continue
            if wf < ws or wt > ws + datetime.timedelta(days=6):
                item_ok = False
                continue
            expected = 0
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                inr = wf <= d <= wt
                h = hq[i]
                if not inr:
                    if h > 0:
                        item_ok = False
                    continue
                if h == 0:
                    continue
                billed[(tid, i)] = billed.get((tid, i), 0) + h
                r = _rate_on(role, d)
                if r is None:
                    item_ok = False
                    continue
                if it.get("rate") != r:
                    item_ok = False
                expected += h * r * CENTS_PER_QH_PER_DOLLAR
            amt = it.get("amount")
            if not _isint(amt) or amt != expected:
                item_ok = False
            if _isint(amt):
                billed_value += amt

    # Per-day: no hours billed beyond what is eligible (covers duplicates and out-of-term hours).
    per_day_ok = True
    for tid in tc_info:
        for i in range(7):
            if billed.get((tid, i), 0) > elig.get((tid, i), 0):
                per_day_ok = False

    # Billing events: dates, ids, month-end.
    month_end = as_of is not None and as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    new_dates_ok = True
    for e in p_ev:
        if _pd(e.get("date")) != as_of or as_of is None:
            new_dates_ok = False
    ev_ids = [e.get("id") for e in events]
    ev_ids_ok = all(isinstance(x, str) for x in ev_ids) and len(set(ev_ids)) == len(ev_ids)
    line_ids = [r.get("id") for r in lines]
    line_ids_ok = all(isinstance(x, str) for x in line_ids) and len(set(line_ids)) == len(line_ids)

    # Per-event timecard totals and dates.
    ev_by_id = {}
    tc_sum = {}
    has_tc = {}
    ev_month = {}
    for e in events:
        eid = e.get("id")
        if not isinstance(eid, str):
            continue
        ev_by_id[eid] = e
        s = 0
        n = 0
        for it in _lst(e.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                n += 1
                if _isint(it.get("amount")):
                    s += it["amount"]
        tc_sum[eid] = s
        has_tc[eid] = n > 0
        d = _pd(e.get("date"))
        ev_month[eid] = _ym(d) if d is not None else None

    # Recognition checks.
    rec_type_ok = True
    rec_tc_ok = True
    rec_rev_ok = True
    new_period_ok = True
    line_by_id = {}
    for r in lines:
        if isinstance(r.get("id"), str):
            line_by_id.setdefault(r["id"], r)
    tc_count = {}
    rev_count = {}
    for r in lines:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        amt = r.get("amount")
        if typ == "timecard":
            evid = src.get("billing_event")
            if not isinstance(evid, str) or evid not in ev_by_id or not has_tc.get(evid, False):
                rec_tc_ok = False
            else:
                tc_count[evid] = tc_count.get(evid, 0) + 1
                if not _isint(amt) or amt != tc_sum[evid]:
                    rec_tc_ok = False
                if r.get("period") != ev_month.get(evid):
                    rec_tc_ok = False
        elif typ == "reversal":
            target = src.get("reverses")
            tl = line_by_id.get(target) if isinstance(target, str) else None
            if tl is None or tl is r:
                rec_rev_ok = False
            else:
                tsrc = tl.get("source") if isinstance(tl.get("source"), dict) else {}
                if tsrc.get("type") == "reversal":
                    rec_rev_ok = False
                if not _isint(amt) or not _isint(tl.get("amount")) or amt != -tl["amount"]:
                    rec_rev_ok = False
                rev_count[target] = rev_count.get(target, 0) + 1
            reason = src.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                rec_rev_ok = False
        else:
            rec_type_ok = False
    for r in p_rc:
        if r.get("period") != (_ym(as_of) if as_of is not None else None):
            new_period_ok = False
    tc_once_ok = all(tc_count.get(evid, 0) == 1 for evid, h in has_tc.items() if h)
    rev_once_ok = all(v <= 1 for v in rev_count.values())

    # Numeric invariants.
    billed_value_z = billed_value
    cap_bool_expr = z3.IntVal(billed_value_z) <= z3.IntVal(NTE_CENTS)
    eq_expr = z3.IntVal(billed_value_z) == z3.IntVal(min(NTE_CENTS, elig_value))

    invariants = [
        ("as_of is a month-end date", _B(month_end)),
        ("new billing events dated on as_of", _B(new_dates_ok)),
        ("billing event and recognition ids unique", _B(ev_ids_ok and line_ids_ok)),
        ("only hourly timecard billing on this contract", _B(cat_ok)),
        ("timecard billing items valid (rate, hours, range, amount)", _B(item_ok)),
        ("no hours billed beyond eligible approved in-term hours", _B(per_day_ok)),
        ("fees within not-to-exceed amount", cap_bool_expr),
        ("all eligible fees billed up to not-to-exceed amount", eq_expr),
        ("recognition only for timecard fees and reversals", _B(rec_type_ok)),
        ("timecard revenue equals invoice, in invoice month", _B(rec_tc_ok)),
        ("each timecard invoice recognised exactly once", _B(tc_once_ok)),
        ("reversals explicit, supported and not repeated", _B(rec_rev_ok and rev_once_ok)),
        ("new recognition lines in as_of month", _B(new_period_ok)),
    ]
    return {"invariants": invariants, "unknown": unknown}
