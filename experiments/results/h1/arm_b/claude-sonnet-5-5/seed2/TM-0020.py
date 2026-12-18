import z3
import datetime

TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES = {"Engagement Manager": 31500, "Consultant": 19000}
NTE = 26600000


def _d(s):
    return datetime.date.fromisoformat(s)


def check(history, ledger, action):
    inv = []
    bad = {}

    def flag(name, cond):
        bad.setdefault(name, False)
        if cond:
            bad[name] = True

    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        return {"invariants": [("as_of valid", z3.BoolVal(False))], "unknown": []}
    post = action.get("post") or {}
    led_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    led_rt = list(ledger.get("recognition") or [])
    new_rt = list(post.get("recognition") or [])
    all_be = led_be + new_be
    all_rt = led_rt + new_rt
    period = as_of.strftime("%Y-%m")

    nxt = as_of + datetime.timedelta(days=1)
    flag("posting on month end", nxt.month == as_of.month)

    assigns = {a.get("id"): a for a in (history.get("assignments") or [])}
    cards = {t.get("id"): t for t in (history.get("timecards") or [])}

    def day_hours(card, day):
        try:
            ws = _d(card["week_start"])
            i = (day - ws).days
            if 0 <= i < 7:
                return int(card["hours_q"][i])
        except Exception:
            pass
        return 0

    def rate_of(card):
        a = assigns.get(card.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def eligible_card(card):
        return (card.get("status") == "Approved" and card.get("billable") is True
                and rate_of(card) is not None)

    def eligible_day(day):
        return TERM_START <= day <= TERM_END and day <= as_of

    # ledger items
    ranges = {}  # card -> list of (from,to)
    total_billed = 0
    seen_ids = set()
    new_ids = set(e.get("id") for e in new_be)
    for e in all_be:
        eid = e.get("id")
        flag("unique billing event ids", eid in seen_ids)
        seen_ids.add(eid)
        isnew = eid in new_ids and e in new_be
        if isnew:
            try:
                flag("invoice dated on as_of", _d(e.get("date")) != as_of)
            except Exception:
                flag("invoice dated on as_of", True)
        for it in e.get("items") or []:
            if it.get("category") != "Timecard":
                flag("only hourly timecard items allowed", True)
                continue
            try:
                amt = int(it["amount"])
                total_billed += amt
                f, t = _d(it["work_from"]), _d(it["work_to"])
                tc = it.get("timecard")
                card = cards.get(tc)
                hq = int(it["hours_q"])
                rate = int(it["rate"])
            except Exception:
                flag("item well formed", True)
                continue
            ranges.setdefault(tc, []).append((f, t, isnew))
            if not isnew:
                continue
            flag("item well formed", f > t)
            if card is None:
                flag("timecard exists", True)
                continue
            flag("timecard approved and billable", not eligible_card(card))
            r = rate_of(card)
            flag("rate matches role", r is None or rate != r)
            flag("amount equals hours times rate", hq * rate != 4 * amt)
            try:
                ws = _d(card["week_start"])
                flag("work range within timecard week",
                     f < ws or t > ws + datetime.timedelta(days=6))
            except Exception:
                flag("work range within timecard week", True)
            flag("work within term and as_of", f < TERM_START or t > TERM_END or t > as_of)
            exp = 0
            d = f
            n = 0
            while d <= t and n < 400:
                if eligible_day(d):
                    exp += day_hours(card, d)
                d += datetime.timedelta(days=1)
                n += 1
            flag("hours match timecard", hq != exp or hq <= 0)

    # overlaps (duplicates)
    for tc, rs in ranges.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                if a[0] <= b[1] and b[0] <= a[1]:
                    flag("no duplicate billing of same work", True)

    # omission and cap
    elig_val4 = 0
    uncovered = False
    for tc, card in cards.items():
        if not eligible_card(card):
            continue
        r = rate_of(card)
        try:
            ws = _d(card["week_start"])
        except Exception:
            continue
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if not eligible_day(day):
                continue
            h = day_hours(card, day)
            if h <= 0:
                continue
            elig_val4 += h * r
            if not any(f <= day <= t for (f, t, _) in ranges.get(tc, [])):
                uncovered = True
    flag("all approved billable hours invoiced", uncovered and elig_val4 <= 4 * NTE)
    flag("billed within not-to-exceed", total_billed > NTE)

    # recognition
    ev_total = {}
    for e in all_be:
        s = 0
        for it in e.get("items") or []:
            try:
                s += int(it["amount"])
            except Exception:
                pass
        ev_total[e.get("id")] = s
    line_by_id = {l.get("id"): l for l in all_rt}
    net = {}
    cum = 0
    new_line_ids = [l.get("id") for l in new_rt]
    rseen = set()
    for l in all_rt:
        isnew = l in new_rt
        src = l.get("source") or {}
        try:
            amt = int(l.get("amount"))
        except Exception:
            flag("recognition amount valid", True)
            continue
        cum += amt
        flag("unique recognition ids", l.get("id") in rseen)
        rseen.add(l.get("id"))
        ty = src.get("type")
        if ty == "timecard":
            be = src.get("billing_event")
            net[be] = net.get(be, 0) + amt
            if isnew:
                flag("recognition in invoice month", l.get("period") != period)
        elif ty == "reversal":
            tgt = line_by_id.get(src.get("reverses"))
            if isnew:
                ok = (tgt is not None and bool(src.get("reason")) and amt < 0
                      and amt >= -int(tgt.get("amount", 0))
                      and tgt.get("id") != l.get("id"))
                flag("reversal explicit and supported", not ok)
                flag("recognition in invoice month", l.get("period") != period)
        else:
            if isnew:
                flag("recognition source allowed", True)
    for be, v in net.items():
        if be not in ev_total:
            flag("recognition matches invoice", True)
    for be, tot in ev_total.items():
        if net.get(be, 0) != tot and not any(
                (l.get("source") or {}).get("type") == "reversal" for l in all_rt):
            flag("recognition matches invoice", True)
        elif net.get(be, 0) != tot:
            # with reversals present, require net of all lines to match or be fully reversed
            tl = [l for l in all_rt if (l.get("source") or {}).get("type") == "timecard"
                  and (l.get("source") or {}).get("billing_event") == be]
            rev = 0
            for l in all_rt:
                s = l.get("source") or {}
                if s.get("type") == "reversal" and s.get("reverses") in [x.get("id") for x in tl]:
                    rev += int(l.get("amount", 0))
            if net.get(be, 0) != tot:
                flag("recognition matches invoice", not (rev < 0))
    flag("cumulative revenue within not-to-exceed", cum > NTE)

    for name, v in bad.items():
        inv.append((name, z3.Not(z3.BoolVal(bool(v)))))
    inv.append(("cumulative revenue ≤ NTE",
                z3.IntVal(cum) <= z3.IntVal(NTE)))
    inv.append(("billed ≤ NTE", z3.IntVal(total_billed) <= z3.IntVal(NTE)))
    return {"invariants": inv, "unknown": []}
