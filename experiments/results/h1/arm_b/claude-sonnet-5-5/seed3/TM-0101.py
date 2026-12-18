import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    TERM_START = datetime.date(2026, 5, 18)
    TERM_END = datetime.date(2027, 2, 9)
    RATES = {"Senior Consultant": 20500, "Developer": 19500, "Business Analyst": 15000,
             "QA Analyst": 13000, "Project Coordinator": 13000}
    NTE = 110200000

    def pd(s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None

    def num(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else None

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of")
    as_of = pd(as_of_s) if isinstance(as_of_s, str) else None
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    assigns = {a.get("id"): a for a in history.get("assignments", []) or []}
    cards = {c.get("id"): c for c in history.get("timecards", []) or []}

    def card_days(c):
        ws = pd(c.get("week_start")) if isinstance(c.get("week_start"), str) else None
        hs = c.get("hours_q") or []
        out = {}
        if ws is None or len(hs) != 7:
            return out
        for i in range(7):
            h = num(hs[i])
            out[ws + datetime.timedelta(days=i)] = h if h is not None else 0
        return out

    def card_rate(c):
        a = assigns.get(c.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    led_events = list(ledger.get("billing_events", []) or [])
    post_events = list(post.get("billing_events", []) or [])
    led_rec = list(ledger.get("recognition", []) or [])
    post_rec = list(post.get("recognition", []) or [])

    bad = {"item": 0, "cat": 0, "date": 0, "dup": 0, "rec": 0, "recsrc": 0}
    cover = {}
    total_billed = 0

    def ev_total(ev):
        t = 0
        for it in ev.get("items", []) or []:
            a = num(it.get("amount"))
            t += a if a is not None else 0
        return t

    for ev in led_events + post_events:
        total_billed += ev_total(ev)

    def days_in(f, t):
        if f is None or t is None or t < f or (t - f).days > 6:
            return None
        return [f + datetime.timedelta(days=i) for i in range((t - f).days + 1)]

    post_ids = set()
    led_ids = set(e.get("id") for e in led_events)
    for ev in led_events + post_events:
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                continue
            f = pd(it.get("work_from")) if isinstance(it.get("work_from"), str) else None
            t = pd(it.get("work_to")) if isinstance(it.get("work_to"), str) else None
            ds = days_in(f, t)
            if ds:
                for d in ds:
                    k = (it.get("timecard"), d)
                    cover[k] = cover.get(k, 0) + 1

    bad["dup"] = sum(1 for v in cover.values() if v > 1)

    for ev in post_events:
        if ev.get("id") in post_ids or ev.get("id") in led_ids:
            bad["dup"] += 1
        post_ids.add(ev.get("id"))
        d = pd(ev.get("date")) if isinstance(ev.get("date"), str) else None
        if d != as_of:
            bad["date"] += 1
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                bad["cat"] += 1
                continue
            c = cards.get(it.get("timecard"))
            if not c or c.get("status") != "Approved" or c.get("billable") is not True:
                bad["item"] += 1
                continue
            rate = card_rate(c)
            f = pd(it.get("work_from")) if isinstance(it.get("work_from"), str) else None
            t = pd(it.get("work_to")) if isinstance(it.get("work_to"), str) else None
            ds = days_in(f, t)
            cd = card_days(c)
            hq = num(it.get("hours_q"))
            amt = num(it.get("amount"))
            r = num(it.get("rate"))
            if rate is None or ds is None or hq is None or amt is None or r != rate:
                bad["item"] += 1
                continue
            if any(x not in cd or x < TERM_START or x > TERM_END or x > as_of for x in ds):
                bad["item"] += 1
                continue
            if hq != sum(cd[x] for x in ds) or hq <= 0 or amt != hq * rate // 4 or hq * rate % 4 != 0:
                bad["item"] += 1

    # eligible work
    elig_total = 0
    uncovered = 0
    for cid, c in cards.items():
        if c.get("status") != "Approved" or c.get("billable") is not True:
            continue
        rate = card_rate(c)
        if rate is None:
            continue
        for d, h in card_days(c).items():
            if h > 0 and TERM_START <= d <= TERM_END and d <= as_of:
                elig_total += h * rate // 4
                if (cid, d) not in cover:
                    uncovered += 1

    # recognition
    for ln in post_rec:
        s = ln.get("source") or {}
        if s.get("type") != "timecard":
            bad["recsrc"] += 1
        else:
            if s.get("billing_event") not in post_ids:
                bad["recsrc"] += 1
            if ln.get("period") != as_of_s[:7]:
                bad["recsrc"] += 1
            a = num(ln.get("amount"))
            if a is None or a < 0:
                bad["recsrc"] += 1
    for ln in led_rec + post_rec:
        if (ln.get("source") or {}).get("type") != "timecard" and ln in led_rec:
            pass
    rec_by = {}
    for ln in led_rec + post_rec:
        s = ln.get("source") or {}
        a = num(ln.get("amount"))
        if s.get("type") == "timecard":
            rec_by[s.get("billing_event")] = rec_by.get(s.get("billing_event"), 0) + (a or 0)
    for ev in led_events + post_events:
        if rec_by.get(ev.get("id"), 0) != ev_total(ev):
            bad["rec"] += 1

    I = z3.IntVal
    invs = [
        ("only approved billable timecard items, correct rate/hours/amount", I(bad["item"]) == 0),
        ("only Timecard category allowed", I(bad["cat"]) == 0),
        ("billing event dated on invoice date", I(bad["date"]) == 0),
        ("no duplicate invoicing of time or events", I(bad["dup"]) == 0),
        ("cumulative fees within not-to-exceed", I(total_billed) <= I(NTE)),
        ("all eligible approved hours invoiced unless cap reached",
         z3.Or(I(elig_total) > I(NTE), I(uncovered) == 0)),
        ("recognition equals billed amount per event", I(bad["rec"]) == 0),
        ("recognition lines only timecard type tied to this posting", I(bad["recsrc"]) == 0),
    ]
    return {"invariants": invs, "unknown": []}
