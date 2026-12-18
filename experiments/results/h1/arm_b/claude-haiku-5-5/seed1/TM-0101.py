import datetime
import calendar
import collections
import z3

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration, T&M SOW
# All money in integer cents.
# ---------------------------------------------------------------------------
RATES_DOLLARS = {
    "Senior Consultant": 205,
    "Developer": 195,
    "Business Analyst": 150,
    "QA Analyst": 130,
    "Project Coordinator": 130,
}
RATES_CENTS = {k: v * 100 for k, v in RATES_DOLLARS.items()}
NTE_CENTS = 1102000 * 100
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
ALLOWED_CATEGORIES = {"Timecard"}
ALLOWED_RECOG_TYPES = {"timecard", "reversal"}
APPROVED_STATUS = "Approved"


def _d(s):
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


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _bv(b):
    return z3.BoolVal(bool(b))


def _zsum(exprs):
    if not exprs:
        return z3.IntVal(0)
    return z3.Sum(exprs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _d(action.get("as_of"))

    def _list(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    ledger_events = _list(ledger, "billing_events")
    post_events = _list(post, "billing_events")
    events = ledger_events + post_events
    post_event_ids = {e.get("id") for e in post_events}

    ledger_recs = _list(ledger, "recognition")
    post_recs = _list(post, "recognition")
    recs = ledger_recs + post_recs

    timecards = {t.get("id"): t for t in _list(history, "timecards")}
    assignments = {a.get("id"): a for a in _list(history, "assignments")}

    event_by_id = {}
    for e in events:
        event_by_id.setdefault(e.get("id"), e)

    # ---- Time items -------------------------------------------------------
    time_items = []  # (event, item)
    for e in events:
        items = e.get("items")
        if not isinstance(items, list):
            continue
        for it in items:
            if isinstance(it, dict) and it.get("category") == "Timecard":
                time_items.append((e, it))

    def item_ok(ev, it):
        ev_date = _d(ev.get("date"))
        if ev_date is None or as_of is None:
            return False
        tc_id = it.get("timecard")
        t = timecards.get(tc_id)
        if t is None:
            return False
        if t.get("status") != APPROVED_STATUS or t.get("billable") is not True:
            return False
        a = assignments.get(t.get("assignment"))
        if a is None:
            return False
        role = a.get("role")
        if role not in RATES_CENTS:
            return False
        rate = _int(it.get("rate"))
        if rate != RATES_CENTS[role]:
            return False
        week_start = _d(t.get("week_start"))
        if week_start is None:
            return False
        week_end = week_start + datetime.timedelta(days=6)
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if wf is None or wt is None:
            return False
        if wf != week_start or wt != week_end:
            return False
        th = t.get("hours_q")
        ih = it.get("hours_q")
        if not isinstance(th, list) or ih != th:
            return False
        if not all(_int(h) is not None and h >= 0 for h in th):
            return False
        total_q = sum(th)
        amount = _int(it.get("amount"))
        if amount is None:
            return False
        # amount = hours_q * rate / 4, exact in integer cents
        amt_ok = z3.simplify(
            z3.IntVal(amount) * 4 == z3.IntVal(total_q) * z3.IntVal(rate)
        )
        if not z3.is_true(amt_ok):
            return False
        if wf < TERM_START or wt > TERM_END:
            return False
        if wt > ev_date or wt > as_of:
            return False
        return True

    item_checks = [_bv(item_ok(e, it)) for e, it in time_items]
    time_amounts = []
    for e, it in time_items:
        amt = _int(it.get("amount"))
        time_amounts.append(z3.IntVal(amt if amt is not None else 0))

    # Each timecard billed at most once
    tc_counts = collections.Counter(it.get("timecard") for _, it in time_items)
    once_ok = all(c <= 1 for c in tc_counts.values())

    # ---- Billing event checks ---------------------------------------------
    event_date_ok = True
    for e in events:
        d = _d(e.get("date"))
        if d is None or not _is_month_end(d):
            event_date_ok = False
        if as_of is None or d is None or d > as_of:
            event_date_ok = False
    for e in post_events:
        if _d(e.get("date")) != as_of:
            event_date_ok = False

    cat_ok = True
    for e in events:
        items = e.get("items")
        if not isinstance(items, list):
            cat_ok = False
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") not in ALLOWED_CATEGORIES:
                cat_ok = False

    ids = [e.get("id") for e in events]
    event_ids_unique = len(ids) == len(set(ids)) and all(i is not None for i in ids)

    # ---- Recognition checks -----------------------------------------------
    rec_ids = [r.get("id") for r in recs]
    rec_ids_unique = len(rec_ids) == len(set(rec_ids)) and all(i is not None for i in rec_ids)

    # time amount per event
    event_time_sum = {}
    for e in events:
        s = 0
        has = False
        for it in (e.get("items") or []):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                has = True
                a = _int(it.get("amount"))
                s += a if a is not None else 0
        if has:
            event_time_sum[e.get("id")] = s

    tc_recog_per_event = collections.Counter()
    rec_ok = True
    for r in recs:
        src = r.get("source")
        if not isinstance(src, dict):
            rec_ok = False
            continue
        typ = src.get("type")
        amt = _int(r.get("amount"))
        if amt is None:
            rec_ok = False
            continue
        if typ not in ALLOWED_RECOG_TYPES:
            rec_ok = False
            continue
        if typ == "timecard":
            be = src.get("billing_event")
            ev = event_by_id.get(be)
            if ev is None or be not in event_time_sum:
                rec_ok = False
                continue
            tc_recog_per_event[be] += 1
            ev_date = _d(ev.get("date"))
            r_period = r.get("period")
            if ev_date is None or r_period != ev_date.strftime("%Y-%m"):
                rec_ok = False
            if amt != event_time_sum[be]:
                rec_ok = False
        elif typ == "reversal":
            orig_id = src.get("reverses")
            reason = src.get("reason")
            orig = None
            for o in recs:
                if o.get("id") == orig_id and o is not r:
                    orig = o
                    break
            if orig is None or not isinstance(reason, str) or not reason.strip():
                rec_ok = False
                continue
            oa = _int(orig.get("amount"))
            if oa is None or amt != -oa:
                rec_ok = False

    # every event with time items recognised exactly once
    recog_matches = all(tc_recog_per_event.get(be, 0) == 1 for be in event_time_sum)

    rec_amounts = []
    for r in recs:
        a = _int(r.get("amount"))
        rec_amounts.append(z3.IntVal(a if a is not None else 0))

    invariants = [
        ("billing_items_are_contract_categories", _bv(cat_ok)),
        ("timecard_billing_items_valid_rate_hours_amount_term",
         z3.And(item_checks) if item_checks else _bv(True)),
        ("each_timecard_billed_at_most_once", _bv(once_ok)),
        ("billing_event_dates_month_end_not_future_post_on_as_of", _bv(event_date_ok)),
        ("billing_event_ids_unique", _bv(event_ids_unique)),
        ("hourly_billing_within_not_to_exceed",
         _zsum(time_amounts) <= z3.IntVal(NTE_CENTS)),
        ("recognition_lines_valid_type_period_amount", _bv(rec_ok)),
        ("each_billed_event_recognised_once_for_billed_amount", _bv(recog_matches)),
        ("recognition_ids_unique", _bv(rec_ids_unique)),
        ("recognition_within_not_to_exceed",
         _zsum(rec_amounts) <= z3.IntVal(NTE_CENTS)),
    ]

    unknown = []
    return {"invariants": invariants, "unknown": unknown}
