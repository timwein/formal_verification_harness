import z3
import datetime


TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)
NTE = 83200000
RATES = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}
SENIOR_RATE = 22000
CO1_EFFECTIVE = datetime.date(2027, 1, 16)


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    if role in RATES:
        return RATES[role]
    if role == "Senior Consultant" and day >= CO1_EFFECTIVE:
        return SENIOR_RATE
    return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    B = z3.BoolVal
    as_of = _d(action.get("as_of", "")) or datetime.date(1970, 1, 1)
    post = action.get("post", {}) or {}
    l_events = list((ledger or {}).get("billing_events", []) or [])
    p_events = list(post.get("billing_events", []) or [])
    l_rec = list((ledger or {}).get("recognition", []) or [])
    p_rec = list(post.get("recognition", []) or [])

    roles = {}
    for a in history.get("assignments", []) or []:
        roles[a.get("id")] = a.get("role")
    cards = {}
    for tc in history.get("timecards", []) or []:
        ws = _d(tc.get("week_start", ""))
        if ws is None:
            continue
        cards[tc.get("id")] = (tc, ws)

    def card_day_hours(cid, day):
        tc, ws = cards[cid]
        idx = (day - ws).days
        hq = tc.get("hours_q", []) or []
        if 0 <= idx < 7 and idx < len(hq):
            return _i(hq[idx])
        return 0

    def card_role(cid):
        return roles.get(cards[cid][0].get("assignment"))

    # billed days from ledger
    billed = set()
    billed_before = 0
    for ev in l_events:
        for it in ev.get("items", []) or []:
            if it.get("category") == "Timecard":
                billed_before += _i(it.get("amount"))
                cid = it.get("timecard")
                f, t = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
                if cid in cards and f and t:
                    d = f
                    while d <= t:
                        billed.add((cid, d))
                        d += datetime.timedelta(days=1)

    flags = {k: True for k in ["category", "ref", "status", "range", "term",
                               "hours", "rate", "amount", "overlap", "date"]}
    post_total = 0
    seen = set()
    for ev in p_events:
        if _d(ev.get("date", "")) != as_of:
            flags["date"] = False
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                flags["category"] = False
                continue
            amt = _i(it.get("amount"))
            post_total += amt
            cid = it.get("timecard")
            f, t = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if cid not in cards or f is None or t is None or f > t:
                flags["ref"] = False
                continue
            tc, ws = cards[cid]
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                flags["status"] = False
            if f < ws or t > ws + datetime.timedelta(days=6) or t > as_of:
                flags["range"] = False
            if f < TERM_START or t > TERM_END:
                flags["term"] = False
            role = card_role(cid)
            tot = 0
            val = 0
            d = f
            while d <= t:
                h = card_day_hours(cid, d)
                r = _rate(role, d)
                if h > 0:
                    if r is None:
                        flags["rate"] = False
                    else:
                        tot += h
                        val += h * r // 4
                        if _i(it.get("rate")) != r:
                            flags["rate"] = False
                    if d < TERM_START or d > TERM_END:
                        flags["term"] = False
                if (cid, d) in billed or (cid, d) in seen:
                    if h > 0:
                        flags["overlap"] = False
                seen.add((cid, d))
                d += datetime.timedelta(days=1)
            if _i(it.get("hours_q")) != tot:
                flags["hours"] = False
            if amt != val:
                flags["amount"] = False

    # eligible unbilled amount
    elig = 0
    for cid, (tc, ws) in cards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = card_role(cid)
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            if (cid, d) in billed:
                continue
            h = card_day_hours(cid, d)
            r = _rate(role, d)
            if h > 0 and r is not None:
                elig += h * r // 4
    room = max(0, NTE - billed_before)
    expected_new = min(elig, room)

    inv = []
    names = {
        "category": "only timecard items allowed",
        "ref": "item references valid timecard and dates",
        "status": "timecard approved and billable",
        "range": "work range within week and not after invoice date",
        "term": "work within term",
        "hours": "item hours match timecard",
        "rate": "role rate on day worked (CO1 senior consultant)",
        "amount": "amount = hours x rate / 4",
        "overlap": "no duplicate billing of hours",
        "date": "invoice dated at as_of month end",
    }
    for k, n in names.items():
        inv.append((n, B(flags[k])))

    inv.append(("not-to-exceed cap",
                z3.IntVal(billed_before + post_total) <= z3.IntVal(NTE)))
    inv.append(("all eligible approved hours invoiced (up to cap)",
                z3.IntVal(post_total) == z3.IntVal(expected_new)))

    # recognition
    rec_ok = True
    ev_all = {}
    for ev in l_events + p_events:
        tot = 0
        for it in ev.get("items", []) or []:
            if it.get("category") == "Timecard":
                tot += _i(it.get("amount"))
        ev_all[ev.get("id")] = (tot, _d(ev.get("date", "")))
    rec_sum = {k: 0 for k in ev_all}
    for ln in l_rec + p_rec:
        src = ln.get("source", {}) or {}
        if src.get("type") != "timecard":
            if ln in p_rec:
                rec_ok = False
            continue
        be = src.get("billing_event")
        if be not in ev_all:
            rec_ok = False
            continue
        rec_sum[be] += _i(ln.get("amount"))
        dt = ev_all[be][1]
        if dt is None or ln.get("period") != "%04d-%02d" % (dt.year, dt.month):
            rec_ok = False
    inv.append(("recognition only timecard-type with valid event and period", B(rec_ok)))
    diffs = [z3.IntVal(rec_sum[k]) == z3.IntVal(ev_all[k][0]) for k in ev_all]
    inv.append(("recognised revenue equals billed amount per invoice",
                z3.And(diffs) if diffs else B(True)))
    total_rec = sum(_i(l.get("amount")) for l in l_rec + p_rec)
    inv.append(("cumulative revenue within NTE",
                z3.IntVal(total_rec) <= z3.IntVal(NTE)))

    return {"invariants": inv, "unknown": []}
