import z3
from datetime import date, timedelta
import calendar

TERM_START = date(2025, 9, 22)
TERM_END = date(2026, 3, 30)
NTE = 56700000  # cents
CO1_EFF = date(2025, 11, 25)
RATES_OLD = {"Solution Architect": 29000, "Senior Consultant": 24500, "Project Coordinator": 12000}
RATES_NEW = {"Solution Architect": 30500, "Senior Consultant": 27000, "Project Coordinator": 13000}


def _pd(s):
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, d):
    t = RATES_NEW if d >= CO1_EFF else RATES_OLD
    return t.get(role)


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of"))
    inv = []
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting at month end", z3.BoolVal(month_end)))

    assigns = {a.get("id"): a for a in history.get("assignments", [])}
    tcs = {}
    for t in history.get("timecards", []):
        tcs[t.get("id")] = t

    def role_of(t):
        a = assigns.get(t.get("assignment"))
        return a.get("role") if a else None

    def tc_days(t):
        ws = _pd(t.get("week_start"))
        hrs = t.get("hours_q") or []
        out = {}
        if ws is None:
            return out
        for i in range(min(7, len(hrs))):
            out[ws + timedelta(days=i)] = _int(hrs[i])
        return out

    def eligible_tc(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    led_events = list(ledger.get("billing_events", []))
    post_events = list(post.get("billing_events", []))
    all_events = led_events + post_events
    led_rec = list(ledger.get("recognition", []))
    post_rec = list(post.get("recognition", []))
    all_rec = led_rec + post_rec

    # ids unique
    ev_ids = [e.get("id") for e in all_events]
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("unique billing event ids", z3.BoolVal(len(set(ev_ids)) == len(ev_ids))))
    inv.append(("unique recognition ids", z3.BoolVal(len(set(rec_ids)) == len(rec_ids))))

    # new events dated as_of
    inv.append(("billing events dated on invoice date",
                z3.And([z3.BoolVal(e.get("date") == action.get("as_of")) for e in post_events] + [z3.BoolVal(True)])))

    # item validity (new items)
    item_checks = []
    for e in post_events:
        for it in e.get("items", []):
            ok = z3.BoolVal(False)
            if it.get("category") == "Timecard":
                t = tcs.get(it.get("timecard"))
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                if t is not None and wf and wt and eligible_tc(t):
                    ws = _pd(t.get("week_start"))
                    role = role_of(t)
                    r1 = _rate(role, wf) if role else None
                    r2 = _rate(role, wt) if role else None
                    if (ws and r1 is not None and r1 == r2 and wf <= wt and ws <= wf
                            and wt <= ws + timedelta(days=6) and wf >= TERM_START
                            and wt <= TERM_END and wt <= as_of):
                        days = tc_days(t)
                        exp_h = sum(h for d, h in days.items() if wf <= d <= wt)
                        h = _int(it.get("hours_q"))
                        ok = z3.And(z3.IntVal(h) == z3.IntVal(exp_h),
                                    z3.IntVal(h) > 0,
                                    z3.IntVal(_int(it.get("rate"))) == z3.IntVal(r1),
                                    z3.IntVal(_int(it.get("amount"))) * 4 == z3.IntVal(h) * z3.IntVal(r1))
            item_checks.append(ok)
    inv.append(("billed items are valid approved billable timecard time at correct rate",
                z3.And(item_checks) if item_checks else z3.BoolVal(True)))

    # coverage / duplicates
    cover = {}
    billed_total = 0
    for e in all_events:
        for it in e.get("items", []):
            billed_total += _int(it.get("amount"))
            if it.get("category") != "Timecard":
                continue
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            if not wf or not wt:
                continue
            d = wf
            n = 0
            while d <= wt and n < 800:
                cover[(it.get("timecard"), d)] = cover.get((it.get("timecard"), d), 0) + 1
                d += timedelta(days=1)
                n += 1
    inv.append(("no work day billed twice",
                z3.BoolVal(all(v <= 1 for v in cover.values()))))
    inv.append(("cumulative billing within not-to-exceed",
                z3.IntVal(billed_total) <= z3.IntVal(NTE)))

    # completeness
    elig_total = 0
    missing = 0
    for tid, t in tcs.items():
        if not eligible_tc(t):
            continue
        role = role_of(t)
        for d, h in tc_days(t).items():
            if h > 0 and TERM_START <= d <= TERM_END and d <= as_of:
                r = _rate(role, d) if role else None
                if r is None:
                    continue
                elig_total += h * r // 4
                if cover.get((tid, d), 0) == 0:
                    missing += 1
    inv.append(("all approved billable hours invoiced unless cap reached",
                z3.Or(z3.IntVal(elig_total) > z3.IntVal(NTE), z3.IntVal(missing) == 0)))

    # recognition
    ev_by_id = {e.get("id"): e for e in all_events}
    ev_total = {}
    for e in all_events:
        ev_total[e.get("id")] = sum(_int(i.get("amount")) for i in e.get("items", []))
    rec_sum = {}
    rec_ok = True
    for r in all_rec:
        src = r.get("source") or {}
        if src.get("type") != "timecard" or src.get("billing_event") not in ev_by_id:
            rec_ok = False
            continue
        ev = ev_by_id[src.get("billing_event")]
        if r.get("period") != str(ev.get("date"))[:7]:
            rec_ok = False
        k = src.get("billing_event")
        rec_sum[k] = rec_sum.get(k, 0) + _int(r.get("amount"))
    inv.append(("recognition only as earned-on-invoice timecard revenue in invoice month",
                z3.BoolVal(rec_ok)))
    inv.append(("recognition equals billed amount for every invoice",
                z3.And([z3.IntVal(rec_sum.get(k, 0)) == z3.IntVal(v) for k, v in ev_total.items()]
                       + [z3.BoolVal(True)])))
    return {"invariants": inv, "unknown": []}
