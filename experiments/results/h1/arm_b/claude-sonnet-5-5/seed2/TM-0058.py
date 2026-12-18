import z3
import datetime

TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE = 89900000
RATES = {"Senior Consultant": 24000, "Developer": 14500,
         "QA Analyst": 13500, "Project Coordinator": 10500}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    period = as_of.strftime("%Y-%m")
    last = min(as_of, TERM_END)

    assigns = {a.get("id"): a for a in history.get("assignments", []) or []}
    cards = {}
    for tc in history.get("timecards", []) or []:
        cards[tc.get("id")] = tc

    def card_days(tc):
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q") or []
        out = {}
        if ws is None:
            return out
        for k, h in enumerate(hrs[:7]):
            if _i(h) is not None:
                out[ws + datetime.timedelta(days=k)] = h
        return out

    def rate_of(tc):
        a = assigns.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and rate_of(tc) is not None)

    def elig_hours(tc):
        return sum(h for d, h in card_days(tc).items()
                   if TERM_START <= d <= last)

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    new_recs = list(post.get("recognition", []) or [])

    inv = {}

    def add(name, cond):
        inv.setdefault(name, []).append(cond)

    F = z3.BoolVal(False)
    T = z3.BoolVal(True)
    ev_total = {}
    billed_hours = {}
    ranges = {}
    total_billed = 0
    all_amt = []
    for ev in events:
        eid = ev.get("id")
        tot = 0
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                add("only timecard items allowed", F)
                continue
            amt = _i(it.get("amount"))
            hq = _i(it.get("hours_q"))
            rate = _i(it.get("rate"))
            tcid = it.get("timecard")
            tc = cards.get(tcid)
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if None in (amt, hq, rate) or tc is None or wf is None or wt is None:
                add("item well-formed and refers to a timecard", F)
                continue
            tot += amt
            all_amt.append(amt)
            add("timecard approved and billable",
                z3.BoolVal(eligible(tc)))
            cr = rate_of(tc)
            add("rate matches role",
                z3.IntVal(rate) == z3.IntVal(cr if cr is not None else -1))
            add("amount = hours*rate/4",
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            days = card_days(tc)
            ok_range = (wf <= wt and TERM_START <= wf and wt <= last
                        and wt - wf <= datetime.timedelta(days=6)
                        and wf in days and wt in days)
            add("work dates within term, week, and as_of", z3.BoolVal(ok_range))
            s = sum(h for d, h in days.items() if wf <= d <= wt)
            add("hours match timecard", z3.IntVal(hq) == z3.IntVal(s))
            if ev in new_events:
                add("invoice dated at as_of",
                    z3.BoolVal(_d(ev.get("date")) == as_of))
            billed_hours[tcid] = billed_hours.get(tcid, 0) + hq
            for (a, b) in ranges.get(tcid, []):
                add("no overlapping/duplicate billing",
                    z3.BoolVal(wt < a or wf > b))
            ranges.setdefault(tcid, []).append((wf, wt))
        ev_total[eid] = ev_total.get(eid, 0) + tot

    ids = [e.get("id") for e in events]
    add("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids))))

    # cap
    add("not-to-exceed", z3.Sum([z3.IntVal(a) for a in all_amt] + [z3.IntVal(0)]) <= z3.IntVal(NTE))

    # completeness / no over-billing per card
    elig_total = 0
    for tcid, tc in cards.items():
        if eligible(tc) and _d(tc.get("week_start")) is not None and _d(tc.get("week_start")) <= as_of:
            elig_total += elig_hours(tc) * rate_of(tc) // 4
    for tcid, bh in billed_hours.items():
        tc = cards[tcid]
        add("billed hours within eligible hours",
            z3.IntVal(bh) <= z3.IntVal(elig_hours(tc)))
    if elig_total <= NTE:
        for tcid, tc in cards.items():
            if eligible(tc) and _d(tc.get("week_start")) is not None and _d(tc.get("week_start")) <= as_of:
                add("all approved billable hours invoiced",
                    z3.IntVal(billed_hours.get(tcid, 0)) == z3.IntVal(elig_hours(tc)))

    # recognition
    rec_by_ev = {}
    for r in recs:
        src = r.get("source") or {}
        amt = _i(r.get("amount"))
        if src.get("type") != "timecard" or amt is None:
            add("recognition must be timecard fees earned when invoiced", F)
            continue
        be = src.get("billing_event")
        rec_by_ev[be] = rec_by_ev.get(be, 0) + amt
        if be not in ev_total:
            add("recognition refers to a billing event", F)
    for r in new_recs:
        add("recognition in as_of period", z3.BoolVal(r.get("period") == period))
    new_ids = set(e.get("id") for e in new_events)
    for eid, t in ev_total.items():
        add("revenue equals invoiced amount",
            z3.IntVal(rec_by_ev.get(eid, 0)) == z3.IntVal(t))
    for r in new_recs:
        be = (r.get("source") or {}).get("billing_event")
        add("recognition only for events posted now or earlier", z3.BoolVal(be in ev_total))
    for eid in new_ids:
        has = any((r.get("source") or {}).get("billing_event") == eid for r in new_recs)
        if ev_total.get(eid, 0) != 0:
            add("new invoice recognized now", z3.BoolVal(has))

    invariants = []
    for n, lst in inv.items():
        invariants.append((n, z3.And(lst) if lst else T))
    if not invariants:
        invariants.append(("no violations", T))
    return {"invariants": invariants, "unknown": []}
