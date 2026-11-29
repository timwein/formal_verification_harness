import z3
import datetime

TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)
NTE = 56700000
CO1_EFF = datetime.date(2025, 11, 25)
RATES_OLD = {"Solution Architect": 29000, "Senior Consultant": 24500, "Project Coordinator": 12000}
RATES_NEW = {"Solution Architect": 30500, "Senior Consultant": 27000, "Project Coordinator": 13000}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, d):
    t = RATES_NEW if d >= CO1_EFF else RATES_OLD
    return t.get(role)


def _B(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _d(action.get("as_of", ""))
    post = action.get("post") or {}
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    tcs = {}
    for t in history.get("timecards", []) or []:
        tcs[t.get("id")] = t
    asg = {}
    for a in history.get("assignments", []) or []:
        asg[a.get("id")] = a

    def role_of(tc):
        a = asg.get(tc.get("assignment"))
        return a.get("role") if a else None

    def days(tc):
        ws = _d(tc.get("week_start", ""))
        hs = tc.get("hours_q") or []
        out = []
        if ws is None:
            return out
        for i in range(min(7, len(hs))):
            out.append((ws + datetime.timedelta(days=i), hs[i]))
        return out

    l_events = ledger.get("billing_events", []) or []
    p_events = post.get("billing_events", []) or []
    l_rec = ledger.get("recognition", []) or []
    p_rec = post.get("recognition", []) or []

    def items(evs):
        for e in evs:
            for it in e.get("items", []) or []:
                yield e, it

    # coverage of (timecard, day)
    cover = {}
    bad_items = 0
    non_tc = 0
    item_problems = 0
    for src, evs in (("l", l_events), ("p", p_events)):
        for e, it in items(evs):
            if it.get("category") != "Timecard":
                if src == "p":
                    non_tc += 1
                continue
            tc = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if tc is None or wf is None or wt is None or wt < wf:
                if src == "p":
                    item_problems += 1
                continue
            hrs = 0
            rates = set()
            ok = True
            for d, h in days(tc):
                if wf <= d <= wt:
                    cover[(tc.get("id"), d)] = cover.get((tc.get("id"), d), 0) + 1
                    hrs += h
                    if h > 0:
                        r = _rate(role_of(tc), d)
                        if r is None:
                            ok = False
                        rates.add(r)
                        if not (TERM_START <= d <= TERM_END) or d > as_of:
                            ok = False
            ws = _d(tc.get("week_start", ""))
            if ws is None or wf < ws or wt > ws + datetime.timedelta(days=6):
                ok = False
            if tc.get("status") != "Approved" or not tc.get("billable"):
                ok = False
            if len(rates) > 1:
                ok = False
            if rates:
                r = list(rates)[0]
                if r is None or it.get("rate") != r:
                    ok = False
            if it.get("hours_q") != hrs:
                ok = False
            rr = it.get("rate")
            if not isinstance(rr, int) or not isinstance(it.get("amount"), int) or it.get("amount") != hrs * rr // 4:
                ok = False
            if src == "p" and not ok:
                item_problems += 1

    dup = sum(1 for v in cover.values() if v > 1)

    # due unbilled
    due = 0
    ledger_cover = {}
    for e, it in items(l_events):
        if it.get("category") != "Timecard":
            continue
        tc = tcs.get(it.get("timecard"))
        wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
        if tc is None or wf is None or wt is None:
            continue
        for d, h in days(tc):
            if wf <= d <= wt:
                ledger_cover[(tc.get("id"), d)] = True
    for tid, tc in tcs.items():
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        role = role_of(tc)
        for d, h in days(tc):
            if h > 0 and TERM_START <= d <= TERM_END and d <= as_of and not ledger_cover.get((tid, d)):
                r = _rate(role, d)
                if r is not None:
                    due += h * r // 4

    def amt(it):
        a = it.get("amount")
        return a if isinstance(a, int) else 0

    l_total = sum(amt(it) for e, it in items(l_events))
    p_total = sum(amt(it) for e, it in items(p_events))

    inv = []
    inv.append(("only timecard items", z3.IntVal(non_tc) == 0))
    inv.append(("timecard items valid", z3.IntVal(item_problems) == 0))
    inv.append(("no duplicate billing of hours", z3.IntVal(dup) == 0))
    inv.append(("invoice dated as_of month end",
                z3.And([_B(_d(e.get("date", "")) == as_of) for e in p_events] + [z3.BoolVal(True)])))
    inv.append(("not-to-exceed", z3.IntVal(l_total) + z3.IntVal(p_total) <= z3.IntVal(NTE)))
    if l_total + due <= NTE:
        inv.append(("all due hours invoiced", z3.IntVal(p_total) == z3.IntVal(due)))
    else:
        inv.append(("billing within remaining cap", z3.IntVal(p_total) <= z3.IntVal(max(0, NTE - l_total))))

    # recognition
    kinds_bad = sum(1 for r in p_rec if (r.get("source") or {}).get("type") != "timecard")
    inv.append(("only timecard recognition", z3.IntVal(kinds_bad) == 0))
    per_bad = sum(1 for r in p_rec if r.get("period") != action.get("as_of", "")[:7])
    inv.append(("recognised in invoice month", z3.IntVal(per_bad) == 0))
    ev_bad = 0
    for e in list(l_events) + list(p_events):
        billed = sum(amt(it) for it in (e.get("items") or []))
        rec = 0
        for r in list(l_rec) + list(p_rec):
            s = r.get("source") or {}
            if s.get("type") == "timecard" and s.get("billing_event") == e.get("id"):
                a = r.get("amount")
                rec += a if isinstance(a, int) else 0
        if rec != billed:
            ev_bad += 1
    inv.append(("revenue equals invoiced per event", z3.IntVal(ev_bad) == 0))
    tot_rec = sum((r.get("amount") if isinstance(r.get("amount"), int) else 0) for r in list(l_rec) + list(p_rec))
    inv.append(("cumulative revenue equals billed",
                z3.IntVal(tot_rec) == z3.IntVal(l_total) + z3.IntVal(p_total)))
    inv.append(("cumulative revenue within NTE", z3.IntVal(tot_rec) <= z3.IntVal(NTE)))
    return {"invariants": inv, "unknown": []}
