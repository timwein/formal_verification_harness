import z3
import datetime


NTE = 45400000
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)
EM_EFFECTIVE = datetime.date(2026, 5, 13)
RATES = {"Solution Architect": 25000, "Developer": 17000, "Consultant": 17000,
         "Business Analyst": 16500, "QA Analyst": 11500}
EM_RATE = 31500


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    if role == "Engagement Manager":
        return EM_RATE if day >= EM_EFFECTIVE else None
    return RATES.get(role)


def _hours_amount(card, role, a, b, as_of):
    """Billable hours and amount for a card over days a..b (inclusive), within term, rate known."""
    ws = _d(card.get("week_start"))
    hrs = card.get("hours_q") or []
    if ws is None or a is None or b is None:
        return 0, 0
    h = 0
    amt = 0
    d = a
    while d <= b:
        i = (d - ws).days
        if 0 <= i < len(hrs) and i < 7 and TERM_START <= d <= TERM_END and d <= as_of:
            r = _rate(role, d)
            if r is not None and isinstance(hrs[i], int):
                h += hrs[i]
                amt += hrs[i] * r // 4
        d += datetime.timedelta(days=1)
    return h, amt


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(2100, 1, 1)
    as_of_s = action.get("as_of")

    assignments = {a.get("id"): a for a in history.get("assignments", [])}
    cards = {c.get("id"): c for c in history.get("timecards", [])}

    def role_of(card):
        a = assignments.get(card.get("assignment"))
        return a.get("role") if a else None

    old_events = list(ledger.get("billing_events", []))
    new_events = list(post.get("billing_events", []))
    all_events = old_events + new_events
    old_rec = list(ledger.get("recognition", []))
    new_rec = list(post.get("recognition", []))
    all_rec = old_rec + new_rec

    unknown = []
    inv = {k: [] for k in ["only time items", "event date", "timecard valid",
                           "work window", "hours match", "amount match", "rate match",
                           "no double billing", "not-to-exceed", "all eligible billed",
                           "recognition matches billing", "recognition period",
                           "recognition source"]}

    covered = {}  # timecard -> list of (from,to)
    total_billed = 0
    for ev in all_events:
        is_new = ev in new_events
        if is_new:
            inv["event date"].append(z3.BoolVal(ev.get("date") == as_of_s))
        for it in ev.get("items", []):
            amt = it.get("amount")
            amt = amt if isinstance(amt, int) else 0
            if it.get("category") != "Timecard":
                inv["only time items"].append(z3.BoolVal(False))
                continue
            total_billed += amt
            card = cards.get(it.get("timecard"))
            a, b = _d(it.get("work_from")), _d(it.get("work_to"))
            if card is None or a is None or b is None or a > b:
                inv["timecard valid"].append(z3.BoolVal(False))
                continue
            covered.setdefault(it.get("timecard"), []).append((a, b))
            if not is_new:
                continue
            role = role_of(card)
            ok = card.get("status") == "Approved" and card.get("billable") is True and role is not None
            inv["timecard valid"].append(z3.BoolVal(bool(ok)))
            ws = _d(card.get("week_start"))
            win = ws is not None and a >= ws and b <= ws + datetime.timedelta(days=6) \
                and a >= TERM_START and b <= TERM_END and b <= as_of
            inv["work window"].append(z3.BoolVal(bool(win)))
            eh, ea = _hours_amount(card, role, a, b, as_of)
            ih = it.get("hours_q")
            inv["hours match"].append(z3.IntVal(ih if isinstance(ih, int) else -1) == z3.IntVal(eh))
            inv["amount match"].append(z3.IntVal(amt) == z3.IntVal(ea))
            # rate
            rates = set()
            d = a
            while d <= b and (d - a).days < 8:
                rates.add(_rate(role, d))
                d += datetime.timedelta(days=1)
            if len(rates) == 1 and None not in rates:
                r = it.get("rate")
                inv["rate match"].append(z3.IntVal(r if isinstance(r, int) else -1)
                                         == z3.IntVal(list(rates)[0]))
            elif len(rates) > 1:
                if None in rates:
                    inv["rate match"].append(z3.BoolVal(False))
            else:
                inv["rate match"].append(z3.BoolVal(False))

    # double billing: overlapping ranges on same timecard
    dup = True
    for tc, rs in covered.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                if not (rs[i][1] < rs[j][0] or rs[j][1] < rs[i][0]):
                    dup = False
    inv["no double billing"].append(z3.BoolVal(dup))

    inv["not-to-exceed"].append(z3.IntVal(total_billed) <= z3.IntVal(NTE))

    # completeness: total billed == min(NTE, eligible through as_of)
    elig = 0
    for c in history.get("timecards", []):
        if c.get("status") == "Approved" and c.get("billable") is True:
            role = role_of(c)
            ws = _d(c.get("week_start"))
            if role is None or ws is None:
                continue
            elig += _hours_amount(c, role, ws, ws + datetime.timedelta(days=6), as_of)[1]
    inv["all eligible billed"].append(z3.IntVal(total_billed) == z3.IntVal(min(NTE, elig)))

    # recognition
    ev_by_id = {}
    for ev in all_events:
        tot = sum(it.get("amount") for it in ev.get("items", [])
                  if it.get("category") == "Timecard" and isinstance(it.get("amount"), int))
        ev_by_id[ev.get("id")] = (tot, ev.get("date"))
    rec_sum = {k: 0 for k in ev_by_id}
    for r in all_rec:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        amt = amt if isinstance(amt, int) else 0
        if t == "timecard":
            be = src.get("billing_event")
            if be in rec_sum:
                rec_sum[be] += amt
                dt = ev_by_id[be][1] or ""
                inv["recognition period"].append(z3.BoolVal(r.get("period") == dt[:7]))
            else:
                inv["recognition source"].append(z3.BoolVal(False))
        elif t == "reversal":
            unknown.append("reversal of recognised revenue requires person review")
        else:
            inv["recognition source"].append(z3.BoolVal(False))
    if not any((r.get("source") or {}).get("type") == "reversal" for r in all_rec):
        for k, (tot, _) in ev_by_id.items():
            inv["recognition matches billing"].append(z3.IntVal(rec_sum[k]) == z3.IntVal(tot))
    for r in new_rec:
        inv["recognition period"].append(z3.BoolVal(r.get("period") == (as_of_s or "")[:7]))

    out = []
    for k, v in inv.items():
        out.append((k, z3.And(v) if v else z3.BoolVal(True)))
    return {"invariants": out, "unknown": list(dict.fromkeys(unknown))}
