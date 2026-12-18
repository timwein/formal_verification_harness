import z3
import datetime

TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NTE = 75100000
BASE = {"Solution Architect": 28500, "Senior Consultant": 24000, "Developer": 17000,
        "QA Analyst": 14000, "Project Coordinator": 11500}
CHANGES = [
    (datetime.date(2026, 3, 15), {"Senior Consultant": 25500, "Developer": 19000, "QA Analyst": 15000}),
    (datetime.date(2026, 5, 16), {"Developer": 21000, "QA Analyst": 15500}),
]


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, d):
    r = BASE.get(role)
    if r is None:
        return None
    for eff, m in CHANGES:
        if d >= eff and role in m:
            r = m[role]
    return r


def _b(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of") or "")
    inv = []
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    nxt = as_of + datetime.timedelta(days=1)
    month_end = nxt.month != as_of.month
    period = as_of.strftime("%Y-%m")
    inv.append(("posting at month end", _b(month_end)))

    cards = {}
    assigns = {a.get("id"): a for a in history.get("assignments", [])}
    for tc in history.get("timecards", []):
        cards[tc.get("id")] = tc

    led_events = list(ledger.get("billing_events", []))
    new_events = list(post.get("billing_events", []))
    all_events = led_events + new_events
    led_rec = list(ledger.get("recognition", []))
    new_rec = list(post.get("recognition", []))
    all_rec = led_rec + new_rec

    def card_days(tc):
        ws = _d(tc.get("week_start") or "")
        out = []
        if ws is None:
            return out
        hrs = tc.get("hours_q") or []
        for i in range(7):
            h = hrs[i] if i < len(hrs) and isinstance(hrs[i], int) else 0
            out.append((ws + datetime.timedelta(days=i), h))
        return out

    def card_role(tc):
        a = assigns.get(tc.get("assignment"))
        return a.get("role") if a else None

    # ids unique
    ids = [e.get("id") for e in all_events]
    inv.append(("unique billing event ids", _b(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in all_rec]
    inv.append(("unique recognition ids", _b(len(rids) == len(set(rids)))))

    # new events dated as_of
    inv.append(("new invoices dated at month end",
                _b(all((e.get("date") == as_of.isoformat()) for e in new_events))))

    # item validity for new items
    item_ok = []
    kinds_ok = []
    for e in new_events:
        for it in e.get("items", []) or []:
            if it.get("category") != "Timecard":
                kinds_ok.append(False)
                continue
            kinds_ok.append(True)
            ok = True
            tc = cards.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from") or ""), _d(it.get("work_to") or "")
            hq, rate, amt = it.get("hours_q"), it.get("rate"), it.get("amount")
            if tc is None or wf is None or wt is None or not all(isinstance(v, int) for v in (hq, rate, amt)):
                item_ok.append(False)
                continue
            if tc.get("status") != "Approved" or not tc.get("billable"):
                ok = False
            role = card_role(tc)
            days = card_days(tc)
            if not days or wf > wt or wf < days[0][0] or wt > days[-1][0]:
                item_ok.append(False)
                continue
            if wt > as_of:
                ok = False
            hrs = 0
            exp = 0
            interm = 0
            for d, h in days:
                if wf <= d <= wt:
                    hrs += h
                    if TERM_START <= d <= TERM_END:
                        interm += h
                        r = _rate(role, d)
                        if r is None:
                            ok = False
                        else:
                            exp += h * r // 4 if (h * r) % 4 == 0 else h * r / 4
            if hrs != interm or hq != hrs:
                ok = False
            if exp != amt or amt * 4 != hq * rate:
                ok = False
            item_ok.append(ok)
    inv.append(("only timecard items allowed", _b(all(kinds_ok))))
    inv.append(("timecard items: approved, billable, in term, correct hours, rate and amount",
                _b(all(item_ok))))

    # all timecard items: overlap + NTE
    by_card = {}
    total = 0
    for e in all_events:
        for it in e.get("items", []) or []:
            if it.get("category") == "Timecard":
                a = it.get("amount")
                total += a if isinstance(a, int) else 0
                wf, wt = _d(it.get("work_from") or ""), _d(it.get("work_to") or "")
                if wf and wt:
                    by_card.setdefault(it.get("timecard"), []).append((wf, wt))
    dup = False
    for k, rs in by_card.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                if rs[i][0] <= rs[j][1] and rs[j][0] <= rs[i][1]:
                    dup = True
    inv.append(("no duplicate billing of the same work", _b(not dup)))
    inv.append(("not-to-exceed amount", z3.IntVal(total) <= z3.IntVal(NTE)))

    # omissions
    elig_total = 0
    uncovered = False
    for tc in history.get("timecards", []):
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        role = card_role(tc)
        for d, h in card_days(tc):
            if h > 0 and TERM_START <= d <= TERM_END and d <= as_of:
                r = _rate(role, d)
                elig_total += (h * (r or 0)) // 4
                if not any(a <= d <= b for a, b in by_card.get(tc.get("id"), [])):
                    uncovered = True
    if elig_total <= NTE:
        inv.append(("all approved billable hours invoiced", _b(not uncovered)))

    # recognition
    ev_by_id = {e.get("id"): e for e in all_events}

    def ev_total(e):
        s = 0
        for it in e.get("items", []) or []:
            if it.get("category") == "Timecard" and isinstance(it.get("amount"), int):
                s += it["amount"]
        return s

    rec_ok = []
    counts = {}
    net = 0
    rec_by_id = {r.get("id"): r for r in all_rec}
    for r in all_rec:
        s = r.get("source") or {}
        amt = r.get("amount")
        if not isinstance(amt, int):
            rec_ok.append(False)
            continue
        net += amt
        t = s.get("type")
        if t == "timecard":
            e = ev_by_id.get(s.get("billing_event"))
            counts[s.get("billing_event")] = counts.get(s.get("billing_event"), 0) + 1
            if e is None or amt != ev_total(e) or r.get("period") != (e.get("date") or "")[:7]:
                rec_ok.append(False)
            else:
                rec_ok.append(True)
        elif t == "reversal":
            tgt = rec_by_id.get(s.get("reverses"))
            ok = (tgt is not None and bool(s.get("reason")) and amt < 0
                  and isinstance(tgt.get("amount"), int) and -amt <= tgt["amount"])
            rec_ok.append(ok)
        else:
            rec_ok.append(False)
    inv.append(("recognition lines valid and equal to invoiced amounts", _b(all(rec_ok))))
    inv.append(("one recognition line per invoice",
                _b(all(counts.get(e.get("id"), 0) == 1 for e in all_events)
                   and all(k in ev_by_id for k in counts))))
    inv.append(("new recognition in current period",
                _b(all(r.get("period") == period for r in new_rec))))
    inv.append(("cumulative revenue within transaction price", z3.IntVal(net) <= z3.IntVal(NTE)))
    inv.append(("revenue not above billing", z3.IntVal(net) <= z3.IntVal(total)))

    return {"invariants": inv, "unknown": []}
