import datetime
import calendar
import z3

# ---- Contract constants (Statement of Work, Time and Materials) ----
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)
NTE_DOLLARS = 832000
NTE_CENTS = NTE_DOLLARS * 100

BASE_RATE_DOLLARS = {
    "Solution Architect": 295,
    "Engagement Manager": 280,
    "Developer": 205,
    "Consultant": 155,
    "Project Coordinator": 120,
}

# Change Order No. 1: Senior Consultant rate, for work on or after the Effective Date.
CO1_EFFECTIVE = datetime.date(2027, 1, 16)
CO1_RATE_DOLLARS = {"Senior Consultant": 220}

ALLOWED_CATEGORIES = ("Timecard",)
ALLOWED_SOURCES = ("timecard", "reversal")
APPROVED_STATUS = "Approved"


# ---- helpers ----
def _B(x):
    return z3.BoolVal(bool(x))


def _and(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    return z3.And(*xs)


def _isum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + v
    return total


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _dict(v):
    return v if isinstance(v, dict) else {}


def _lst(v):
    return v if isinstance(v, list) else []


def _date(v):
    if isinstance(v, datetime.date) and not isinstance(v, datetime.datetime):
        return v
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except Exception:
        return None


def _month_key(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _hours7(v):
    if isinstance(v, list) and len(v) == 7 and all(_is_int(x) and x >= 0 for x in v):
        return list(v)
    return None


def _rate_cents(role, day):
    """Contract rate in cents per hour for a role on a given day, or None if none applies."""
    if not isinstance(role, str) or day is None:
        return None
    if role in BASE_RATE_DOLLARS:
        return BASE_RATE_DOLLARS[role] * 100
    if role in CO1_RATE_DOLLARS and day >= CO1_EFFECTIVE:
        return CO1_RATE_DOLLARS[role] * 100
    return None


def _wf_event(e):
    if not isinstance(e, dict):
        return False
    if not isinstance(e.get("id"), str) or _date(e.get("date")) is None:
        return False
    items = e.get("items")
    if not isinstance(items, list):
        return False
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("category"), str) or not _is_int(it.get("amount")):
            return False
    return True


def _wf_rec(r):
    if not isinstance(r, dict):
        return False
    src = r.get("source")
    return (isinstance(r.get("id"), str) and _is_int(r.get("amount"))
            and isinstance(r.get("period"), str) and isinstance(src, dict)
            and isinstance(src.get("type"), str))


def _tc_eval(it, tcs, asgs, as_of):
    """Evaluate one new Timecard item against history. Returns dict of booleans."""
    out = {"ref": False, "hours": False, "dates": False, "rate": False, "amount": False}
    tid = it.get("timecard")
    tc = tcs.get(tid) if isinstance(tid, str) else None
    if tc is None:
        return out
    aid = tc.get("assignment")
    asg = asgs.get(aid) if isinstance(aid, str) else None
    role = asg.get("role") if isinstance(asg, dict) else None
    out["ref"] = (tc.get("status") == APPROVED_STATUS and tc.get("billable") is True
                  and isinstance(asg, dict))
    week = _date(tc.get("week_start"))
    tch = _hours7(tc.get("hours_q"))
    hrs = _hours7(it.get("hours_q"))
    wf = _date(it.get("work_from"))
    wt = _date(it.get("work_to"))
    if week is None or tch is None or hrs is None or wf is None or wt is None:
        return out
    days = [week + datetime.timedelta(days=i) for i in range(7)]
    inr = [wf <= d <= wt for d in days]
    out["hours"] = all(hrs[i] == (tch[i] if inr[i] else 0) for i in range(7))
    out["dates"] = (wf <= wt and TERM_START <= wf and wt <= TERM_END and wt <= as_of)

    rates = [_rate_cents(role, days[i]) for i in range(7)]
    billed_days = [i for i in range(7) if hrs[i] > 0]
    if any(rates[i] is None for i in billed_days):
        return out
    if not billed_days:
        out["rate"] = True
        out["amount"] = _is_int(it.get("amount")) and it.get("amount") == 0
        return out
    uniq = set(rates[i] for i in billed_days)
    if len(uniq) != 1:
        # A single item cannot carry two different day rates (e.g. spanning the change order date).
        return out
    rate = uniq.pop()
    out["rate"] = _is_int(it.get("rate")) and it.get("rate") == rate
    expected = sum(hrs[i] * rates[i] // 4 for i in billed_days)
    out["amount"] = _is_int(it.get("amount")) and it.get("amount") == expected
    return out


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    asof_m = _month_key(as_of)

    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs.setdefault(t["id"], t)
    asgs = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            asgs.setdefault(a["id"], a)

    led_bes = _lst(ledger.get("billing_events"))
    post_bes = _lst(post.get("billing_events"))
    led_rec = _lst(ledger.get("recognition"))
    post_rec = _lst(post.get("recognition"))
    all_bes = led_bes + post_bes
    all_rec = led_rec + post_rec

    all_items = []
    for is_new, evs in ((False, led_bes), (True, post_bes)):
        for e in evs:
            if isinstance(e, dict) and isinstance(e.get("items"), list):
                for it in e["items"]:
                    if isinstance(it, dict):
                        all_items.append((is_new, e, it))
    new_items = [x for x in all_items if x[0]]
    tc_items_all = [x for x in all_items if x[2].get("category") == "Timecard"]

    ev_by_id = {}
    for e in all_bes:
        if isinstance(e, dict) and isinstance(e.get("id"), str):
            ev_by_id.setdefault(e["id"], e)
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            rec_by_id.setdefault(r["id"], r)

    def _tc_sum(ev):
        return sum(it["amount"] for it in ev.get("items", [])
                   if isinstance(it, dict) and it.get("category") == "Timecard" and _is_int(it.get("amount")))

    inv = []

    # 1. Well-formed entries
    inv.append(("entries are well-formed",
                _B(all(_wf_event(e) for e in all_bes) and all(_wf_rec(r) for r in all_rec))))

    # 2. Unique ids
    ids = [str(e.get("id")) for e in all_bes + all_rec if isinstance(e, dict)]
    inv.append(("entry ids are unique", _B(len(set(ids)) == len(ids))))

    # 3. Posting date is a month end and equals as_of
    inv.append(("as_of is a month end", _B(_is_month_end(as_of))))
    inv.append(("new billing events are dated as_of",
                _B(all(_date(e.get("date")) == as_of for e in post_bes if isinstance(e, dict)))))

    # 4. Only categories this contract provides for
    inv.append(("only timecard items are billable under this SOW",
                _B(all(it.get("category") in ALLOWED_CATEGORIES for (_, _, it) in new_items))))

    # 5. Per-item timecard checks on new items
    R = [_tc_eval(it, tcs, asgs, as_of) for (_, _, it) in new_items if it.get("category") == "Timecard"]
    inv.append(("timecard item references an approved, billable timecard with an assignment",
                _and(_B(r["ref"]) for r in R)))
    inv.append(("timecard item hours equal the timecard hours on its work dates",
                _and(_B(r["hours"]) for r in R)))
    inv.append(("timecard item work dates are within the term and not after as_of",
                _and(_B(r["dates"]) for r in R)))
    inv.append(("timecard item rate is the role's contract rate on each day worked",
                _and(_B(r["rate"]) for r in R)))
    inv.append(("timecard item amount equals hours times day rate divided by four",
                _and(_B(r["amount"]) for r in R)))

    # 6. No hour is billed more than once (ledger plus posting)
    day_checks = []
    for tid, tc in tcs.items():
        tch = _hours7(tc.get("hours_q"))
        if tch is None:
            continue
        for i in range(7):
            vals = []
            for (_, _, it) in tc_items_all:
                if it.get("timecard") == tid:
                    h = _hours7(it.get("hours_q"))
                    if h is not None:
                        vals.append(z3.IntVal(h[i]))
            if vals:
                day_checks.append(_isum(vals) <= z3.IntVal(tch[i]))
    inv.append(("each worked hour is invoiced at most once", _and(day_checks)))

    # 7. Not-to-exceed on hourly billing
    billed_amts = [z3.IntVal(it["amount"]) for (_, _, it) in tc_items_all if _is_int(it.get("amount"))]
    billed_total = _isum(billed_amts)
    inv.append(("hourly billing does not exceed the not-to-exceed amount",
                billed_total <= z3.IntVal(NTE_CENTS)))

    # 8. Completeness: approved, billable, eligible hours must be invoiced while they fit under the cap
    billed_h = {}
    for (_, _, it) in tc_items_all:
        h = _hours7(it.get("hours_q"))
        tid = it.get("timecard")
        if h is None or not isinstance(tid, str):
            continue
        for i in range(7):
            billed_h[(tid, i)] = billed_h.get((tid, i), 0) + h[i]
    V = 0
    for tid, tc in tcs.items():
        if tc.get("status") != APPROVED_STATUS or tc.get("billable") is not True:
            continue
        week = _date(tc.get("week_start"))
        tch = _hours7(tc.get("hours_q"))
        aid = tc.get("assignment")
        asg = asgs.get(aid) if isinstance(aid, str) else None
        role = asg.get("role") if isinstance(asg, dict) else None
        if week is None or tch is None:
            continue
        for i in range(7):
            d = week + datetime.timedelta(days=i)
            if not (TERM_START <= d <= TERM_END and d <= as_of):
                continue
            rem = tch[i] - billed_h.get((tid, i), 0)
            r = _rate_cents(role, d)
            if rem > 0 and r is not None:
                V += rem * r // 4
    inv.append(("eligible approved hours are invoiced when they fit under the cap",
                z3.Or(z3.IntVal(V) == z3.IntVal(0),
                      billed_total + z3.IntVal(V) > z3.IntVal(NTE_CENTS))))

    # 9. Recognition sources allowed
    inv.append(("new recognition sources are allowed for this contract",
                _and(_B(isinstance(r, dict) and isinstance(r.get("source"), dict)
                        and r["source"].get("type") in ALLOWED_SOURCES) for r in post_rec)))

    # 10. New recognition lines fall in the as_of month
    inv.append(("new recognition lines are dated to the as_of month",
                _B(all(isinstance(r, dict) and r.get("period") == asof_m for r in post_rec))))

    # 11. Timecard revenue equals the invoiced time of its billing event, in that month
    rev_checks = []
    for r in all_rec:
        if not isinstance(r, dict) or not isinstance(r.get("source"), dict):
            continue
        if r["source"].get("type") != "timecard":
            continue
        b = r["source"].get("billing_event")
        e = ev_by_id.get(b) if isinstance(b, str) else None
        if e is None or _date(e.get("date")) is None or not _is_int(r.get("amount")):
            rev_checks.append(z3.BoolVal(False))
            continue
        period_ok = r.get("period") == _month_key(_date(e.get("date")))
        rev_checks.append(z3.And(_B(period_ok),
                                 z3.IntVal(r["amount"]) == z3.IntVal(_tc_sum(e))))
    inv.append(("timecard revenue equals the invoiced time of its billing event, in its month",
                _and(rev_checks)))

    # 12. Each billing event with time is recognised exactly once
    cnt = {}
    for r in all_rec:
        if isinstance(r, dict) and isinstance(r.get("source"), dict) and r["source"].get("type") == "timecard":
            b = r["source"].get("billing_event")
            if isinstance(b, str):
                cnt[b] = cnt.get(b, 0) + 1
    once_checks = []
    for e in all_bes:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            continue
        has_tc = any(isinstance(it, dict) and it.get("category") == "Timecard" for it in _lst(e.get("items")))
        expected = 1 if has_tc else 0
        once_checks.append(z3.IntVal(cnt.get(e["id"], 0)) == z3.IntVal(expected))
    inv.append(("each billing event with time is recognised exactly once", _and(once_checks)))

    # 13. Reversals undo one existing line exactly, once, with a reason, in the as_of month
    n_rev = {}
    for r in all_rec:
        if isinstance(r, dict) and isinstance(r.get("source"), dict) and r["source"].get("type") == "reversal":
            rv = r["source"].get("reverses")
            if isinstance(rv, str):
                n_rev[rv] = n_rev.get(rv, 0) + 1
    rev_new_checks = []
    for r in post_rec:
        if not isinstance(r, dict) or not isinstance(r.get("source"), dict):
            rev_new_checks.append(z3.BoolVal(False))
            continue
        src = r["source"]
        if src.get("type") != "reversal":
            continue
        rv = src.get("reverses")
        orig = rec_by_id.get(rv) if isinstance(rv, str) else None
        amt = r.get("amount")
        ok = False
        if _is_int(amt) and amt < 0 and orig is not None and isinstance(orig.get("source"), dict):
            ok = (orig["source"].get("type") != "reversal"
                  and _is_int(orig.get("amount"))
                  and orig["amount"] == -amt
                  and n_rev.get(rv, 0) == 1
                  and isinstance(src.get("reason"), str) and src["reason"].strip() != ""
                  and r.get("period") == asof_m)
        rev_new_checks.append(_B(ok))
    inv.append(("reversals undo one existing line exactly, once, with a reason, in the as_of month",
                _and(rev_new_checks)))

    # 14. Cumulative recognition between zero and the transaction price
    rec_total = _isum([z3.IntVal(r["amount"]) for r in all_rec
                       if isinstance(r, dict) and _is_int(r.get("amount"))])
    inv.append(("cumulative recognised revenue is between zero and the not-to-exceed amount",
                z3.And(rec_total >= z3.IntVal(0), rec_total <= z3.IntVal(NTE_CENTS))))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs are readable", z3.BoolVal(False))], "unknown": []}
