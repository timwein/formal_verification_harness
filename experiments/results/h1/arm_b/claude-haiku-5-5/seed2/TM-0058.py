import datetime
import calendar
import z3

TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE_CENTS = 89900000  # $899,000
RATE_CENTS = {
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


def _date(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _list(x):
    return x if isinstance(x, list) else []


def _hours_total(h):
    if isinstance(h, list):
        vals = [_int(v) for v in h]
        if any(v is None for v in vals):
            return None
        return sum(vals)
    return _int(h)


def _B(v):
    return z3.BoolVal(bool(v))


def _all(lst):
    return z3.And(lst) if lst else z3.BoolVal(True)


def _sum(exprs):
    return z3.Sum(exprs) if exprs else z3.IntVal(0)


def _expected_hours(tc, f, t):
    ws = _date(tc.get("week_start"))
    hq = tc.get("hours_q")
    if ws is None or not isinstance(hq, list) or len(hq) != 7:
        return None
    vals = [_int(v) for v in hq]
    if any(v is None for v in vals):
        return None
    total = 0
    for i in range(7):
        d = ws + datetime.timedelta(days=i)
        if f <= d <= t:
            total += vals[i]
    return total


def _overlap_free(time_items):
    by = {}
    for it in time_items:
        f = _date(it.get("work_from"))
        t = _date(it.get("work_to"))
        if f is None or t is None:
            continue
        by.setdefault(it.get("timecard"), []).append((f, t))
    for lst in by.values():
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b = lst[i], lst[j]
                if a[0] <= b[1] and b[0] <= a[1]:
                    return False
    return True


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    led_events = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    post_events = [e for e in _list(post.get("billing_events")) if isinstance(e, dict)]
    led_recog = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    post_recog = [r for r in _list(post.get("recognition")) if isinstance(r, dict)]

    all_events = led_events + post_events
    all_recog = led_recog + post_recog

    tcs = {t.get("id"): t for t in _list(history.get("timecards")) if isinstance(t, dict)}
    assigns = {a.get("id"): a for a in _list(history.get("assignments")) if isinstance(a, dict)}

    def items_of(ev):
        return [i for i in _list(ev.get("items")) if isinstance(i, dict)]

    all_items = [(ev, it) for ev in all_events for it in items_of(ev)]
    post_items = [(ev, it) for ev in post_events for it in items_of(ev)]
    all_time_items = [it for _, it in all_items if it.get("category") == "Timecard"]
    post_time_items = [(ev, it) for ev, it in post_items if it.get("category") == "Timecard"]

    inv = []

    # Billing timing and identity
    month_end = as_of is not None and as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("as_of is a month end", _B(month_end)))
    inv.append(("billing events dated as_of",
                _B(as_of is not None and all(_date(e.get("date")) == as_of for e in post_events))))
    ids = [e.get("id") for e in all_events]
    inv.append(("billing event ids unique", _B(len(set(ids)) == len(ids))))
    rids = [r.get("id") for r in all_recog]
    inv.append(("recognition ids unique", _B(len(set(rids)) == len(rids))))

    # Only hourly Timecard items are allowed under this SOW
    inv.append(("only hourly time items are billed",
                _B(all(it.get("category") in ALLOWED_BILLING_CATEGORIES for _, it in post_items))))

    # Per post time item validity
    valid_ref, term_ok, hours_ok, rate_ok, amount_ok = [], [], [], [], []
    for ev, it in post_time_items:
        tc = tcs.get(it.get("timecard"))
        if tc is None:
            valid_ref.append(z3.BoolVal(False))
            term_ok.append(z3.BoolVal(False))
            hours_ok.append(z3.BoolVal(False))
            rate_ok.append(z3.BoolVal(False))
            amount_ok.append(z3.BoolVal(False))
            continue
        valid_ref.append(_B(tc.get("status") == "Approved" and tc.get("billable") is True))

        f = _date(it.get("work_from"))
        t = _date(it.get("work_to"))
        ok_term = (f is not None and t is not None and as_of is not None
                   and TERM_START <= f <= t <= TERM_END and t <= as_of)
        term_ok.append(_B(ok_term))

        exp = _expected_hours(tc, f, t) if (f is not None and t is not None) else None
        got = _hours_total(it.get("hours_q"))
        hours_ok.append(_B(exp is not None and got is not None and exp == got and exp > 0))

        a = assigns.get(tc.get("assignment"))
        role = a.get("role") if isinstance(a, dict) else None
        rate = RATE_CENTS.get(role)
        item_rate = _int(it.get("rate"))
        rate_ok.append(_B(rate is not None and item_rate == rate))

        amt = _int(it.get("amount"))
        if amt is None or got is None or rate is None:
            amount_ok.append(z3.BoolVal(False))
        else:
            amount_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(got) * z3.IntVal(rate))

    inv.append(("time items cite approved billable timecards", _all(valid_ref)))
    inv.append(("time items within term and invoiced by as_of", _all(term_ok)))
    inv.append(("time items hours equal timecard hours in work range", _all(hours_ok)))
    inv.append(("time items use role rate", _all(rate_ok)))
    inv.append(("time item amount equals hours times rate over 4", _all(amount_ok)))
    inv.append(("no time worked billed twice", _B(_overlap_free(all_time_items))))

    # Cumulative not-to-exceed cap
    amts = [_int(it.get("amount")) for it in all_time_items]
    if any(a is None for a in amts):
        inv.append(("hourly fees within not-to-exceed", z3.BoolVal(False)))
    else:
        inv.append(("hourly fees within not-to-exceed",
                    _sum([z3.IntVal(a) for a in amts]) <= z3.IntVal(NTE_CENTS)))

    # Non-time billing components do not exist in this contract
    inv.append(("no non-time billing components",
                _B(all(it.get("category") in ALLOWED_BILLING_CATEGORIES for _, it in all_items))))

    # Recognition rules
    inv.append(("recognition only for time invoices and reversals",
                _B(all(r.get("source", {}).get("type") in ALLOWED_RECOGNITION_SOURCES
                       if isinstance(r.get("source"), dict) else False for r in post_recog))))

    event_by_id = {}
    for e in all_events:
        event_by_id.setdefault(e.get("id"), e)
    time_by_event = {}
    for e in all_events:
        time_by_event[e.get("id")] = [it for it in items_of(e) if it.get("category") == "Timecard"]

    tc_recog_count = {}
    for r in all_recog:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "timecard":
            k = src.get("billing_event")
            tc_recog_count[k] = tc_recog_count.get(k, 0) + 1

    tc_amt_ok, tc_once_ok, tc_period_ok = [], [], []
    for r in post_recog:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "timecard":
            continue
        ev_id = src.get("billing_event")
        ev = event_by_id.get(ev_id)
        items = time_by_event.get(ev_id, [])
        total = [_int(it.get("amount")) for it in items]
        ramt = _int(r.get("amount"))
        if ev is None or ramt is None or any(x is None for x in total):
            tc_amt_ok.append(z3.BoolVal(False))
        else:
            tc_amt_ok.append(z3.IntVal(ramt) == _sum([z3.IntVal(x) for x in total]))
        tc_once_ok.append(_B(tc_recog_count.get(ev_id, 0) <= 1))
        ed = _date(ev.get("date")) if ev else None
        tc_period_ok.append(_B(ed is not None and r.get("period") == ed.strftime("%Y-%m")))

    inv.append(("time revenue equals billed time of its invoice", _all(tc_amt_ok)))
    inv.append(("time revenue recognised once per invoice", _all(tc_once_ok)))
    inv.append(("time revenue in the invoice month", _all(tc_period_ok)))

    inv.append(("posted recognition dated to as_of month",
                _B(as_of is not None and all(r.get("period") == as_of.strftime("%Y-%m") for r in post_recog))))

    # Reversals explicit and supported; other lines positive
    line_by_id = {r.get("id"): r for r in all_recog}
    rev_ok = []
    for r in post_recog:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal":
            orig = line_by_id.get(src.get("reverses"))
            amt = _int(r.get("amount"))
            oamt = _int(orig.get("amount")) if orig else None
            reason = src.get("reason")
            rev_ok.append(_B(orig is not None and amt is not None and oamt is not None
                             and amt == -oamt and isinstance(reason, str) and reason.strip() != ""))
        else:
            amt = _int(r.get("amount"))
            rev_ok.append(_B(amt is not None and amt > 0))
    inv.append(("reversals explicit and supported; revenue lines positive", _all(rev_ok)))

    # Revenue never exceeds what has been invoiced
    rec_amts = [_int(r.get("amount")) for r in all_recog]
    bill_amts = [_int(it.get("amount")) for _, it in all_items if it.get("category") == "Timecard"]
    if any(a is None for a in rec_amts) or any(a is None for a in bill_amts):
        inv.append(("recognised revenue within amounts invoiced", z3.BoolVal(False)))
    else:
        inv.append(("recognised revenue within amounts invoiced",
                    _sum([z3.IntVal(a) for a in rec_amts]) <= _sum([z3.IntVal(a) for a in bill_amts])))

    return {"invariants": inv, "unknown": []}
