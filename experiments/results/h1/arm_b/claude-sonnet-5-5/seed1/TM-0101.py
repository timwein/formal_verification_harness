import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
RATES = {"Senior Consultant": 20500, "Developer": 19500, "Business Analyst": 15000,
         "QA Analyst": 13000, "Project Coordinator": 13000}
CAP = 110200000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _n(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def _all(lst):
    return z3.And(*lst) if lst else z3.BoolVal(True)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    inv = []
    as_of = _d(action.get("as_of"))
    post = action.get("post") or {}
    p_ev = list(post.get("billing_events") or [])
    p_rc = list(post.get("recognition") or [])
    l_ev = list(ledger.get("billing_events") or [])
    l_rc = list(ledger.get("recognition") or [])
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    as_of_s = as_of.isoformat()
    month_end = datetime.date(as_of.year, as_of.month, calendar.monthrange(as_of.year, as_of.month)[1])
    period = "%04d-%02d" % (as_of.year, as_of.month)

    asg = {a.get("id"): a for a in (history.get("assignments") or [])}
    cards = {}
    for c in (history.get("timecards") or []):
        cards[c.get("id")] = c

    def card_info(c):
        a = asg.get(c.get("assignment"))
        role = a.get("role") if a else None
        return RATES.get(role)

    def card_days(c):
        ws = _d(c.get("week_start"))
        hs = c.get("hours_q") or []
        out = []
        if ws is None:
            return out
        for i in range(min(7, len(hs))):
            out.append((ws + datetime.timedelta(days=i), _n(hs[i])))
        return out

    # eligible per card
    elig_h, elig_amt = {}, {}
    for cid, c in cards.items():
        rate = card_info(c)
        if c.get("status") != "Approved" or c.get("billable") is not True or rate is None:
            continue
        h = sum(x for d, x in card_days(c) if TERM_START <= d <= TERM_END and d <= as_of)
        elig_h[cid] = h
        elig_amt[cid] = h * rate // 4
    total_elig = sum(elig_amt.values())

    all_ev = l_ev + p_ev
    # event-level checks on posted events
    ids = [e.get("id") for e in all_ev]
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids)))))
    inv.append(("invoice on last day of month",
                _all([z3.BoolVal(e.get("date") == as_of_s and as_of == month_end) for e in p_ev])))

    billed_h, billed_amt = {}, {}
    ranges = {}
    total_billed = 0
    for src, evs in (("l", l_ev), ("p", p_ev)):
        for e in evs:
            for it in (e.get("items") or []):
                if it.get("category") == "Timecard":
                    cid = it.get("timecard")
                    billed_h[cid] = billed_h.get(cid, 0) + _n(it.get("hours_q"))
                    billed_amt[cid] = billed_amt.get(cid, 0) + _n(it.get("amount"))
                    ranges.setdefault(cid, []).append((it.get("work_from"), it.get("work_to")))
                total_billed += _n(it.get("amount"))

    # item validity for posted items
    item_checks = []
    cat_checks = []
    for e in p_ev:
        for it in (e.get("items") or []):
            ok_cat = it.get("category") == "Timecard"
            cat_checks.append(z3.BoolVal(ok_cat))
            if not ok_cat:
                continue
            c = cards.get(it.get("timecard"))
            if c is None:
                item_checks.append(z3.BoolVal(False))
                continue
            rate = card_info(c)
            f, t = _d(it.get("work_from")), _d(it.get("work_to"))
            ws = _d(c.get("week_start"))
            if rate is None or f is None or t is None or ws is None:
                item_checks.append(z3.BoolVal(False))
                continue
            item_checks.append(z3.BoolVal(c.get("status") == "Approved" and c.get("billable") is True))
            item_checks.append(z3.BoolVal(f <= t <= as_of and TERM_START <= f and t <= TERM_END
                                          and ws <= f and t <= ws + datetime.timedelta(days=6)))
            hrs = sum(x for d, x in card_days(c) if f <= d <= t)
            item_checks.append(z3.IntVal(_n(it.get("hours_q"))) == z3.IntVal(hrs))
            item_checks.append(z3.IntVal(_n(it.get("rate"))) == z3.IntVal(rate))
            item_checks.append(z3.IntVal(_n(it.get("amount"))) * 4 ==
                               z3.IntVal(_n(it.get("hours_q"))) * z3.IntVal(rate))
    inv.append(("only timecard items allowed", _all(cat_checks)))
    inv.append(("timecard item valid (approved, billable, dates, hours, rate, amount)", _all(item_checks)))

    # overlap / duplicates
    ov = []
    for cid, rs in ranges.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a1, a2 = _d(rs[i][0]), _d(rs[i][1])
                b1, b2 = _d(rs[j][0]), _d(rs[j][1])
                if None in (a1, a2, b1, b2):
                    ov.append(z3.BoolVal(False))
                else:
                    ov.append(z3.BoolVal(a2 < b1 or b2 < a1))
    inv.append(("no duplicate or overlapping billing of time", _all(ov)))

    inv.append(("not-to-exceed cap", z3.IntVal(total_billed) <= z3.IntVal(CAP)))

    # completeness
    comp = []
    for cid in set(list(elig_h.keys()) + list(billed_h.keys())):
        comp.append(z3.IntVal(billed_h.get(cid, 0)) == z3.IntVal(elig_h.get(cid, 0)))
        comp.append(z3.IntVal(billed_amt.get(cid, 0)) == z3.IntVal(elig_amt.get(cid, 0)))
    inv.append(("all approved billable hours invoiced unless cap binds",
                z3.Or(z3.IntVal(total_elig) > z3.IntVal(CAP), _all(comp))))

    # recognition
    all_rc = l_rc + p_rc
    rc_ok = []
    for r in p_rc:
        s = r.get("source") or {}
        rc_ok.append(z3.BoolVal(s.get("type") == "timecard" and r.get("period") == period))
    inv.append(("recognition lines are timecard fees in the posting month", _all(rc_ok)))
    rec_by = {}
    for r in all_rc:
        s = r.get("source") or {}
        if s.get("type") == "timecard":
            rec_by.setdefault(s.get("billing_event"), []).append(_n(r.get("amount")))
    ev_ids = set(ids)
    rec = []
    for e in all_ev:
        amt = sum(_n(it.get("amount")) for it in (e.get("items") or []))
        lst = rec_by.get(e.get("id"), [])
        if (e.get("items") or []):
            rec.append(z3.BoolVal(len(lst) == 1))
            rec.append(z3.IntVal(sum(lst)) == z3.IntVal(amt))
        else:
            rec.append(z3.BoolVal(len(lst) == 0))
    for k in rec_by:
        rec.append(z3.BoolVal(k in ev_ids))
    inv.append(("revenue equals amount invoiced, once per invoice", _all(rec)))
    rids = [r.get("id") for r in all_rc]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(rids)))))

    return {"invariants": inv, "unknown": []}
