import datetime
import calendar
import z3

# ---- Contract figures (Statement of Work, Time and Materials) ----
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)
NOT_TO_EXCEED_CENTS = 48400000       # $484,000.00; no change order raises it
MONTHLY_MINIMUM_CENTS = 8250000      # $82,500.00 per month during the Term
ROLE_RATE_CENTS = {
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}
ALLOWED_CATEGORIES = ("Timecard", "Miscellaneous Adjustment")
ALLOWED_COMPONENTS = ("minimum_topup",)
ALLOWED_SOURCES = ("timecard", "minimum_topup", "reversal")
DAYS = 7


def _date(s):
    return datetime.date.fromisoformat(str(s))


def _month_bounds(y, m):
    return datetime.date(y, m, 1), datetime.date(y, m, calendar.monthrange(y, m)[1])


def _ym(d):
    return (d.year, d.month)


def _ym_label(d):
    return "%04d-%02d" % (d.year, d.month)


def _b(x):
    if isinstance(x, bool):
        return z3.BoolVal(x)
    return x


def _and(items):
    items = [_b(x) for x in items]
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _isum(vals):
    vals = [int(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _build(history, ledger, action):
    invs = []
    unknown = []

    as_of = _date(action["as_of"])
    post = action.get("post") or {}
    new_events = list(post.get("billing_events") or [])
    new_lines = list(post.get("recognition") or [])
    old_events = list(ledger.get("billing_events") or [])
    old_lines = list(ledger.get("recognition") or [])
    all_events = old_events + new_events
    all_lines = old_lines + new_lines

    timecards = {t["id"]: t for t in (history.get("timecards") or [])}
    assignments = {a["id"]: a for a in (history.get("assignments") or [])}

    as_of_is_month_end = as_of == _month_bounds(as_of.year, as_of.month)[1]

    def role_rate(tid):
        tc = timecards.get(tid)
        if tc is None:
            return None
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        return ROLE_RATE_CENTS.get(a.get("role"))

    def day_of(tc, i):
        return _date(tc["week_start"]) + datetime.timedelta(days=i)

    def eligible(tc, i):
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            return False
        d = day_of(tc, i)
        return TERM_START <= d <= TERM_END and d <= as_of

    # Approved, billable hours per timecard per day, dated within the Term and on/before as_of
    elig = {}
    for tid, tc in timecards.items():
        hrs = [int(x) for x in tc["hours_q"]]
        elig[tid] = [hrs[i] if eligible(tc, i) else 0 for i in range(DAYS)]

    # Hours already invoiced in the ledger, and hours in the proposed posting
    billed_before = {tid: [0] * DAYS for tid in timecards}
    for ev in old_events:
        for it in ev.get("items") or []:
            if it.get("category") == "Timecard" and it.get("timecard") in billed_before:
                for i in range(DAYS):
                    billed_before[it["timecard"]][i] += int(it["hours_q"][i])
    billed_new = {tid: [0] * DAYS for tid in timecards}
    new_tc_items = []
    for ev in new_events:
        for it in ev.get("items") or []:
            if it.get("category") == "Timecard":
                new_tc_items.append(it)
                if it.get("timecard") in billed_new:
                    for i in range(DAYS):
                        billed_new[it["timecard"]][i] += int(it["hours_q"][i])

    # 1. Billing date
    date_ok = as_of_is_month_end and all(_date(ev["date"]) == as_of for ev in new_events)
    invs.append(("billing events dated on the as_of month end", _b(bool(date_ok))))

    # 2. Allowed billing categories
    cat_ok = True
    for ev in new_events:
        for it in ev.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                continue
            if cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_COMPONENTS:
                continue
            cat_ok = False
    invs.append(("only timecard fees and minimum top-ups may be billed", _b(cat_ok)))

    # 3. Timecard items reference approved, billable timecards
    ref_ok = all(
        it.get("timecard") in timecards
        and timecards[it["timecard"]].get("status") == "Approved"
        and timecards[it["timecard"]].get("billable") is True
        for it in new_tc_items
    )
    invs.append(("timecard items cite approved billable timecards", _b(ref_ok)))

    # 4. Rate is the role rate
    rate_ok = all(
        role_rate(it.get("timecard")) is not None and int(it["rate"]) == role_rate(it.get("timecard"))
        for it in new_tc_items
    )
    invs.append(("timecard rate is the role rate", _b(rate_ok)))

    # 5. Amount = hours x rate / 4, exact
    amount_checks = []
    for it in new_tc_items:
        hours_total = sum(int(h) for h in it["hours_q"])
        amount_checks.append(_eq(int(it["amount"]) * 4, hours_total * int(it["rate"])))
    invs.append(("timecard amount equals quarter-hours x rate / 4", _and(amount_checks)))

    # 6. Hours are the unbilled approved hours within the item's work range
    hours_checks = []
    for it in new_tc_items:
        tid = it.get("timecard")
        tc = timecards.get(tid)
        if tc is None:
            hours_checks.append(False)
            continue
        wf = _date(it["work_from"])
        wt = _date(it["work_to"])
        rem = [elig[tid][i] - billed_before[tid][i] for i in range(DAYS)]
        for i in range(DAYS):
            h = int(it["hours_q"][i])
            d = day_of(tc, i)
            if wf <= d <= wt:
                hours_checks.append(0 <= h <= max(rem[i], 0))
            else:
                hours_checks.append(h == 0)
    invs.append(("timecard hours are unbilled approved hours in the work range", _and(hours_checks)))

    # 7. No hours invoiced twice or beyond approved hours
    dbl_checks = []
    for tid in timecards:
        for i in range(DAYS):
            allowed = max(elig[tid][i] - billed_before[tid][i], 0)
            dbl_checks.append(_le(billed_new[tid][i], allowed))
    invs.append(("no hours invoiced twice or beyond approved hours", _and(dbl_checks)))

    # Hourly fees (timecards and minimum top-ups) across ledger and posting
    hourly_amounts = []
    for ev in all_events:
        for it in ev.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard" or (cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup"):
                hourly_amounts.append(int(it["amount"]))
    total_hourly = sum(hourly_amounts)

    # 8. Not-to-exceed
    nte_expr = _isum(hourly_amounts) <= z3.IntVal(NOT_TO_EXCEED_CENTS)
    invs.append(("hourly fees within the not-to-exceed amount", nte_expr))

    # 9. Approved billable hours not invoiced only because the cap is reached
    headroom = NOT_TO_EXCEED_CENTS - total_hourly
    cap_checks = []
    for tid in timecards:
        rate = role_rate(tid)
        for i in range(DAYS):
            rem_after = elig[tid][i] - billed_before[tid][i] - billed_new[tid][i]
            if rem_after > 0:
                if rate is None:
                    cap_checks.append(False)
                else:
                    # a further quarter-hour could still be billed unless headroom < rate / 4
                    cap_checks.append(_le(4 * headroom + 1, rate))
    invs.append(("approved billable hours are invoiced up to the not-to-exceed amount", _and(cap_checks)))

    # 10. Monthly minimum top-up, month by month across the Term
    months = []
    y, m = TERM_START.year, TERM_START.month
    as_of_key = _ym(as_of)
    while (y, m) <= as_of_key:
        months.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1

    cum = 0
    topup_checks = []
    for (y, m) in months:
        first, last = _month_bounds(y, m)
        H = 0
        T = 0
        for ev in all_events:
            d = _date(ev["date"])
            if _ym(d) != (y, m):
                continue
            for it in ev.get("items") or []:
                if it.get("category") == "Timecard":
                    H += int(it["amount"])
                elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                    T += int(it["amount"])
        overlaps = first <= TERM_END and last >= TERM_START
        full = first >= TERM_START and last <= TERM_END
        if not overlaps:
            topup_checks.append(_eq(T, 0))
        elif full:
            expected = max(0, min(MONTHLY_MINIMUM_CENTS - H, NOT_TO_EXCEED_CENTS - cum - H))
            topup_checks.append(_eq(T, expected))
        else:
            if (y, m) == as_of_key:
                unknown.append(
                    "%04d-%02d is only partly inside the Term; the Agreement does not say "
                    "whether the monthly minimum applies to a partial month, and no decision is recorded"
                    % (y, m)
                )
        cum += H + T
    invs.append(("monthly minimum topped up to $82,500 within the not-to-exceed amount", _and(topup_checks)))

    # ---- Recognition ----
    billed = {}
    event_date = {}
    for ev in all_events:
        eid = ev.get("id")
        event_date[eid] = _date(ev["date"])
        for it in ev.get("items") or []:
            cat = it.get("category")
            kind = None
            if cat == "Timecard":
                kind = "timecard"
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                kind = "minimum_topup"
            if kind:
                billed[(eid, kind)] = billed.get((eid, kind), 0) + int(it["amount"])
    new_ids = {ev.get("id") for ev in new_events}

    # Source types
    src_ok = all(((ln.get("source") or {}).get("type") in ALLOWED_SOURCES) for ln in new_lines)
    invs.append(("recognition sources are allowed for this contract", _b(bool(src_ok))))

    # Resolve each line to a billing key
    orig_amount = {}
    line_key = {}
    for ln in all_lines:
        src = ln.get("source") or {}
        t = src.get("type")
        if t in ("timecard", "minimum_topup"):
            line_key[ln.get("id")] = (src.get("billing_event"), t)
        orig_amount[ln.get("id")] = int(ln["amount"])
    resolved = []
    for ln in all_lines:
        src = ln.get("source") or {}
        t = src.get("type")
        if t in ("timecard", "minimum_topup"):
            key = (src.get("billing_event"), t)
        elif t == "reversal":
            key = line_key.get(src.get("reverses"), ("unresolved", src.get("reverses")))
        else:
            key = ("unresolved", t)
        resolved.append((ln, key))

    net = {}
    for ln, key in resolved:
        net[key] = net.get(key, 0) + int(ln["amount"])

    # Period and reference checks on new lines
    period_checks = []
    for ln in new_lines:
        src = ln.get("source") or {}
        t = src.get("type")
        if t in ("timecard", "minimum_topup"):
            be = src.get("billing_event")
            if be not in event_date:
                period_checks.append(False)
            else:
                period_checks.append(ln.get("period") == _ym_label(event_date[be]))
        elif t == "reversal":
            reason = src.get("reason")
            ok = isinstance(reason, str) and reason.strip() != ""
            rid = src.get("reverses")
            if rid not in orig_amount:
                ok = False
            else:
                period_checks.append(_eq(int(ln["amount"]), -orig_amount[rid]))
            period_checks.append(ok)
            period_checks.append(ln.get("period") == _ym_label(as_of))
        else:
            period_checks.append(False)
    invs.append(("recognition lines match their billing event and period, reversals are explicit", _and(period_checks)))

    # Recognition never exceeds what was billed
    over_checks = []
    for key, amt in net.items():
        if key[0] not in event_date:
            over_checks.append(False)
        else:
            over_checks.append(_le(amt, billed.get(key, 0)))
    invs.append(("recognition does not exceed billed amounts per billing event", _and(over_checks)))

    # Fees earned when invoiced: posted billings recognised in full
    full_checks = []
    for key, amt in billed.items():
        if key[0] in new_ids:
            full_checks.append(_eq(net.get(key, 0), amt))
    invs.append(("posted billings are recognised in full when invoiced", _and(full_checks)))

    return invs, unknown


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invs, unknown = _build(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed posting", z3.BoolVal(False))], "unknown": []}
    return {"invariants": invs, "unknown": unknown}
