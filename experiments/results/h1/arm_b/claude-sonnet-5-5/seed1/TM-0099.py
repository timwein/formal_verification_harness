import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
RATES = {"Engagement Manager": 29000, "Consultant": 19000, "Senior Consultant": 19000}
NTE_BASE = 47700000
NTE_CO1 = 64900000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(1900, 1, 1)
    cap = NTE_CO1 if as_of >= CO1_EFFECTIVE else NTE_BASE

    roles = {}
    for a in history.get("assignments", []) or []:
        roles[a.get("id")] = a.get("role")
    cards = {}
    for t in history.get("timecards", []) or []:
        cards[t.get("id")] = t

    def card_rate(t):
        return RATES.get(roles.get(t.get("assignment")))

    def eligible_card(t):
        return t.get("status") == "Approved" and t.get("billable") is True and card_rate(t) is not None

    # eligible total
    eligible = 0
    for t in cards.values():
        if not eligible_card(t):
            continue
        ws = _d(t.get("week_start"))
        if ws is None:
            continue
        hq = t.get("hours_q") or []
        for i in range(min(7, len(hq))):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= min(as_of, TERM_END):
                eligible += hq[i] * card_rate(t) // 4

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    new_recs = list(post.get("recognition", []) or [])

    items_ok = True
    kinds_ok = True
    dup_ok = True
    seen = set()
    total_billed = 0
    event_totals = {}
    event_dates = {}
    for e in events:
        ed = _d(e.get("date"))
        event_dates[e.get("id")] = e.get("date")
        et = 0
        for it in e.get("items", []) or []:
            if it.get("category") != "Timecard":
                kinds_ok = False
                continue
            amt = it.get("amount")
            if not isinstance(amt, int):
                items_ok = False
                continue
            et += amt
            t = cards.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if t is None or wf is None or wt is None or ed is None or not eligible_card(t):
                items_ok = False
                continue
            ws = _d(t.get("week_start"))
            hq = t.get("hours_q") or []
            if ws is None or len(hq) < 7:
                items_ok = False
                continue
            we = ws + datetime.timedelta(days=6)
            if not (wf <= wt and wf >= ws and wt <= we and wf >= TERM_START
                    and wt <= TERM_END and wt <= ed):
                items_ok = False
                continue
            hrs = 0
            d = wf
            while d <= wt:
                k = (it.get("timecard"), d)
                if k in seen:
                    dup_ok = False
                seen.add(k)
                hrs += hq[(d - ws).days]
                d += datetime.timedelta(days=1)
            rate = card_rate(t)
            if it.get("rate") != rate or it.get("hours_q") != hrs or amt != hrs * rate // 4:
                items_ok = False
        event_totals[e.get("id")] = et
        total_billed += et

    date_ok = all(_d(e.get("date")) == as_of for e in new_events)

    # recognition
    rec_kind_ok = True
    rec_sum = {}
    rec_total = 0
    rec_period_ok = True
    for r in recs:
        src = r.get("source") or {}
        amt = r.get("amount")
        if src.get("type") != "timecard" or not isinstance(amt, int):
            rec_kind_ok = False
            continue
        be = src.get("billing_event")
        rec_sum[be] = rec_sum.get(be, 0) + amt
        rec_total += amt
        ed = event_dates.get(be)
        if ed is None or str(r.get("period")) != str(ed)[:7]:
            rec_period_ok = False
    for r in new_recs:
        if str(r.get("period")) != as_of.isoformat()[:7]:
            rec_period_ok = False
    match_ok = True
    for eid, tot in event_totals.items():
        if rec_sum.get(eid, 0) != tot:
            match_ok = False
    for be in rec_sum:
        if be not in event_totals:
            match_ok = False

    I = z3.IntVal
    if eligible <= cap:
        complete = I(total_billed) == I(eligible)
    else:
        complete = I(total_billed) <= I(cap)

    invariants = [
        ("only timecard invoice items", z3.BoolVal(kinds_ok)),
        ("invoice items match approved billable timecards, rate, hours, amount, term", z3.BoolVal(items_ok)),
        ("no day billed twice", z3.BoolVal(dup_ok)),
        ("invoice dated at month end as_of", z3.BoolVal(date_ok)),
        ("billed within not-to-exceed", I(total_billed) <= I(cap)),
        ("all eligible hours billed (omission)", complete),
        ("recognition only timecard-type lines", z3.BoolVal(rec_kind_ok)),
        ("recognition in invoice month", z3.BoolVal(rec_period_ok)),
        ("recognition equals billed per invoice", z3.BoolVal(match_ok)),
        ("cumulative revenue within not-to-exceed", I(rec_total) <= I(cap)),
        ("recognition total equals billed total", I(rec_total) == I(total_billed)),
    ]
    return {"invariants": invariants, "unknown": []}
