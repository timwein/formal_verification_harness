import z3
import datetime

TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE = 89900000
RATES = {"Senior Consultant": 24000, "Developer": 14500,
         "QA Analyst": 13500, "Project Coordinator": 10500}
MAXRATE = 24000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of", "")
    as_of = _d(as_of_s)
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    asg = {a.get("id"): a for a in history.get("assignments", [])}
    tcs = {t.get("id"): t for t in history.get("timecards", [])}

    def tc_day_hours(tc):
        ws = _d(tc.get("week_start", ""))
        out = {}
        if ws is None:
            return out
        for i, h in enumerate(tc.get("hours_q", [])):
            out[ws + datetime.timedelta(days=i)] = h
        return out

    def role_rate(tc):
        a = asg.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def eligible_day(tc, d):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and TERM_START <= d <= TERM_END and d <= as_of
                and role_rate(tc) is not None)

    old_events = list(ledger.get("billing_events", []))
    new_events = list(post.get("billing_events", []))
    all_events = old_events + new_events
    old_rec = list(ledger.get("recognition", []))
    new_rec = list(post.get("recognition", []))
    all_rec = old_rec + new_rec

    bad_kind = []
    bad_item = []
    covered = {}
    dup = False
    billed_total = 0
    event_totals = {}

    def check_items(ev, is_new):
        nonlocal dup, billed_total
        tot = 0
        for it in ev.get("items", []):
            if it.get("category") != "Timecard":
                bad_kind.append(1)
                continue
            amt = it.get("amount", 0)
            tot += amt
            billed_total += amt
            tc = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if tc is None or wf is None or wt is None or wf > wt:
                bad_item.append("unknown")
                continue
            rr = role_rate(tc)
            dh = tc_day_hours(tc)
            if rr is None or it.get("rate") != rr:
                bad_item.append("rate")
            n = (wt - wf).days + 1
            hrs = 0
            for k in range(n):
                d = wf + datetime.timedelta(days=k)
                if d not in dh:
                    bad_item.append("outside week")
                    continue
                hrs += dh[d]
                if not eligible_day(tc, d):
                    if dh[d] != 0:
                        bad_item.append("ineligible")
                key = (it.get("timecard"), d)
                covered[key] = covered.get(key, 0) + 1
                if covered[key] > 1:
                    dup = True
            if it.get("hours_q") != hrs:
                bad_item.append("hours")
            if rr is not None and isinstance(it.get("hours_q"), int) and \
                    amt != it.get("hours_q") * rr // 4:
                bad_item.append("amount")
            if it.get("hours_q") is not None and rr is not None and \
                    (it.get("hours_q") * rr) % 4 != 0:
                bad_item.append("amount")
        return tot

    for ev in old_events:
        event_totals[ev.get("id")] = check_items(ev, False)
    for ev in new_events:
        event_totals[ev.get("id")] = check_items(ev, True)

    # eligible total
    eligible = 0
    for tc in tcs.values():
        rr = role_rate(tc)
        if rr is None:
            continue
        for d, h in tc_day_hours(tc).items():
            if eligible_day(tc, d):
                eligible += h * rr // 4

    # recognition
    rec_bad = False
    rec_by_event = {}
    net_rec = 0
    ids = {r.get("id") for r in old_rec}
    for r in all_rec:
        src = r.get("source") or {}
        net_rec += r.get("amount", 0)
        t = src.get("type")
        if t == "timecard":
            rec_by_event[src.get("billing_event")] = \
                rec_by_event.get(src.get("billing_event"), 0) + r.get("amount", 0)
        elif t == "reversal":
            if src.get("reverses") not in ids or not src.get("reason") or r.get("amount", 0) >= 0:
                rec_bad = True
        else:
            rec_bad = True
    period_bad = any(r.get("period") != as_of_s[:7] for r in new_rec)
    date_bad = any(e.get("date") != as_of_s for e in new_events)
    event_rec_ok = all(rec_by_event.get(i, 0) == event_totals[i] for i in event_totals) and \
        all(k in event_totals for k in rec_by_event)

    B = z3.IntVal(billed_total)
    E = z3.IntVal(eligible)
    N = z3.IntVal(NTE)
    complete = z3.If(E <= N, B == E,
                     z3.And(B <= N, B > N - z3.IntVal(MAXRATE // 4)))

    inv = [
        ("only timecard billing items", z3.BoolVal(not bad_kind)),
        ("items match timecards, rates, hours, amounts", z3.BoolVal(not bad_item)),
        ("no duplicate billing of work days", z3.BoolVal(not dup)),
        ("billing dated at as_of", z3.BoolVal(not date_bad)),
        ("not to exceed", B <= N),
        ("all eligible hours billed up to cap", complete),
        ("recognition sources valid", z3.BoolVal(not rec_bad)),
        ("recognition period", z3.BoolVal(not period_bad)),
        ("recognition equals invoiced per event", z3.BoolVal(event_rec_ok)),
        ("net revenue equals billed and within cap",
         z3.And(z3.IntVal(net_rec) == B, z3.IntVal(net_rec) <= N)),
    ]
    return {"invariants": inv, "unknown": []}
