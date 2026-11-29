import z3
import datetime
import calendar

TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES = {"Engagement Manager": 31500, "Consultant": 19000}
NTE = 26600000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    asof_s = action.get("as_of") or ""
    new_be = list(post.get("billing_events") or [])
    new_rec = list(post.get("recognition") or [])
    all_be = list(ledger.get("billing_events") or []) + new_be
    all_rec = list(ledger.get("recognition") or []) + new_rec

    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    cards = {c.get("id"): c for c in history.get("timecards") or []}

    bad = {"category": 0, "card": 0, "range": 0, "hours": 0, "rate": 0,
           "amount": 0, "dup": 0, "date": 0, "ids": 0, "recsrc": 0,
           "recper": 0}
    cover = {}
    seen_ids = set()
    ev_total = {}

    def card_day_hours(c, day):
        ws = _d(c.get("week_start"))
        if ws is None:
            return None
        i = (day - ws).days
        h = c.get("hours_q") or []
        if i < 0 or i > 6 or i >= len(h):
            return None
        return h[i]

    billed_total = 0
    for be in all_be:
        bid = be.get("id")
        if bid in seen_ids:
            bad["ids"] += 1
        seen_ids.add(bid)
        tot = 0
        for it in be.get("items") or []:
            if it.get("category") != "Timecard":
                bad["category"] += 1
                continue
            amt = it.get("amount")
            if not isinstance(amt, int):
                bad["amount"] += 1
                continue
            tot += amt
            c = cards.get(it.get("timecard"))
            if c is None or c.get("status") != "Approved" or not c.get("billable"):
                bad["card"] += 1
                continue
            a = assigns.get(c.get("assignment"))
            role = a.get("role") if a else None
            if role not in RATES:
                bad["card"] += 1
                continue
            f, t = _d(it.get("work_from")), _d(it.get("work_to"))
            if f is None or t is None or f > t or f < TERM_START or t > TERM_END:
                bad["range"] += 1
                continue
            hsum = 0
            ok = True
            day = f
            while day <= t:
                h = card_day_hours(c, day)
                if h is None:
                    ok = False
                    break
                hsum += h
                cover[(c.get("id"), day)] = cover.get((c.get("id"), day), 0) + 1
                day += datetime.timedelta(days=1)
            if not ok:
                bad["range"] += 1
                continue
            if as_of is not None and t > as_of:
                bad["range"] += 1
            if it.get("hours_q") != hsum:
                bad["hours"] += 1
            if it.get("rate") != RATES[role]:
                bad["rate"] += 1
            if amt * 4 != hsum * RATES[role]:
                bad["amount"] += 1
        ev_total[bid] = tot
        billed_total += tot
    for be in new_be:
        if be.get("date") != asof_s:
            bad["date"] += 1
    if as_of is not None:
        if as_of.day != calendar.monthrange(as_of.year, as_of.month)[1]:
            if new_be or new_rec:
                bad["date"] += 1
    else:
        bad["date"] += 1
    dup = sum(1 for v in cover.values() if v > 1)

    # completeness
    eligible_total = 0
    missing = 0
    if as_of is not None:
        for c in cards.values():
            if c.get("status") != "Approved" or not c.get("billable"):
                continue
            a = assigns.get(c.get("assignment"))
            role = a.get("role") if a else None
            if role not in RATES:
                continue
            ws = _d(c.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate(c.get("hours_q") or []):
                day = ws + datetime.timedelta(days=i)
                if h > 0 and TERM_START <= day <= TERM_END and day <= as_of:
                    eligible_total += h * RATES[role] // 4
                    if (c.get("id"), day) not in cover:
                        missing += 1
    missing_eff = missing if eligible_total <= NTE else 0

    # recognition
    rec_net = {}
    rec_ids = {}
    for r in all_rec:
        rec_ids[r.get("id")] = r
    for r in all_rec:
        s = r.get("source") or {}
        amt = r.get("amount")
        if not isinstance(amt, int):
            bad["recsrc"] += 1
            continue
        if s.get("type") == "timecard":
            be = s.get("billing_event")
            if be not in ev_total or amt < 0:
                bad["recsrc"] += 1
            rec_net[be] = rec_net.get(be, 0) + amt
        elif s.get("type") == "reversal":
            tgt = rec_ids.get(s.get("reverses"))
            if tgt is None or not s.get("reason") or amt >= 0:
                bad["recsrc"] += 1
            else:
                ts = tgt.get("source") or {}
                if ts.get("type") != "timecard":
                    bad["recsrc"] += 1
                else:
                    be = ts.get("billing_event")
                    rec_net[be] = rec_net.get(be, 0) + amt
        else:
            bad["recsrc"] += 1
    for r in new_rec:
        if r.get("period") != asof_s[:7]:
            bad["recper"] += 1
    mism = sum(1 for b, t in ev_total.items() if rec_net.get(b, 0) != t)
    rec_total = sum(v for v in rec_net.values())

    I = z3.IntVal
    inv = [
        ("only timecard items", I(bad["category"]) == 0),
        ("valid approved billable timecard", I(bad["card"]) == 0),
        ("work dates within term and card", I(bad["range"]) == 0),
        ("hours match timecard", I(bad["hours"]) == 0),
        ("rate matches role", I(bad["rate"]) == 0),
        ("amount equals hours times rate", I(bad["amount"]) == 0),
        ("no double billing", I(dup) == 0),
        ("invoice dated at month end as_of", I(bad["date"]) == 0),
        ("unique invoice ids", I(bad["ids"]) == 0),
        ("not to exceed", I(billed_total) <= I(NTE)),
        ("all approved hours invoiced", I(missing_eff) == 0),
        ("recognition source valid", I(bad["recsrc"]) == 0),
        ("recognition period", I(bad["recper"]) == 0),
        ("revenue equals invoiced", I(mism) == 0),
        ("cumulative revenue within NTE", I(rec_total) <= I(NTE)),
    ]
    return {"invariants": inv, "unknown": []}
