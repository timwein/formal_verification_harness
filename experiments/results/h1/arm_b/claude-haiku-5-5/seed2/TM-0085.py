import z3
import datetime
import calendar

# ---- Contract constants -------------------------------------------------
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)
CO1_EFFECTIVE = datetime.date(2025, 11, 25)
NTE_CENTS = 56700000  # $567,000 for hourly Services; no change order raises it

RATES_ORIGINAL = {  # cents per hour, before Change Order No. 1
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}
RATES_CO1 = {  # cents per hour, for work performed on or after 2025-11-25
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}
ALLOWED_SOURCES = {"timecard", "reversal"}
ALLOWED_CATEGORY = "Timecard"


# ---- Helpers ------------------------------------------------------------
def _date(s):
    if isinstance(s, str):
        try:
            return datetime.datetime.strptime(s, "%Y-%m-%d").date()
        except Exception:
            return None
    return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _valid_hours(h):
    if isinstance(h, list) and len(h) == 7 and all(
            _int(x) is not None and x >= 0 for x in h):
        return list(h)
    return None


def _hours_total(h):
    if isinstance(h, list):
        if all(_int(x) is not None for x in h):
            return sum(h)
        return None
    return _int(h)


def _rate_on(role, d):
    if not isinstance(role, str):
        return None
    table = RATES_CO1 if d >= CO1_EFFECTIVE else RATES_ORIGINAL
    return table.get(role)


def _and(items):
    exprs = []
    for it in items:
        if isinstance(it, bool):
            exprs.append(z3.BoolVal(it))
        else:
            exprs.append(it)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


# ---- Main ---------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of_raw = _date(action.get("as_of"))
    as_of_valid = as_of_raw is not None and _is_month_end(as_of_raw)
    as_of = as_of_raw if as_of_raw is not None else datetime.date(1900, 1, 1)
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    assign_role = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict):
            assign_role[a.get("id")] = a.get("role")

    timecards = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            timecards[t.get("id")] = t

    # Billing state
    cat_flags = []
    event_flags = []
    event_ids = []
    elig_flags = []
    hours_flags = []
    rate_flags = []
    amt_flags = []
    fee_terms = []
    day_use = {}
    event_fee = {}
    event_has_tc = {}
    event_month = {}

    def process_timecard(eid, it):
        tcid = it.get("timecard")
        tc = timecards.get(tcid) if isinstance(tcid, str) else None
        tc_ok = isinstance(tc, dict)
        role = assign_role.get(tc.get("assignment")) if tc_ok else None
        hours = _valid_hours(tc.get("hours_q")) if tc_ok else None
        ws = _date(tc.get("week_start")) if tc_ok else None
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))

        days, idxs = [], []
        if (wf is not None and wt is not None and wf <= wt and ws is not None
                and hours is not None and isinstance(role, str)
                and role in RATES_ORIGINAL):
            n = (wt - wf).days + 1
            days = [wf + datetime.timedelta(k) for k in range(n)]
            idxs = [(d - ws).days for d in days]
            if not all(0 <= i <= 6 for i in idxs):
                days, idxs = [], []
        in_week = bool(days)
        in_term = (in_week and days[0] >= TERM_START
                   and days[-1] <= TERM_END and days[-1] <= as_of)
        status_ok = (tc_ok and tc.get("status") == "Approved"
                     and tc.get("billable") is True)
        elig_flags.append(bool(status_ok and in_term))

        if in_week:
            expected_h = sum(hours[i] for i in idxs)
            hq = _hours_total(it.get("hours_q"))
            hours_flags.append(hq is not None and hq == expected_h)
            rates = [_rate_on(role, d) for d in days]
            rate = _int(it.get("rate"))
            rate_flags.append(rate is not None and all(r == rate for r in rates))
            exp_cents = sum(hours[i] * r for i, r in zip(idxs, rates))
            amt = _int(it.get("amount"))
            amt_flags.append(amt is not None and 4 * amt == exp_cents)
            for i in idxs:
                if hours[i] > 0:
                    day_use[(tcid, i)] = day_use.get((tcid, i), 0) + 1
        else:
            hours_flags.append(False)
            rate_flags.append(False)
            amt_flags.append(False)

    def process_event(e, is_new):
        eid = e.get("id")
        event_ids.append(eid)
        ed = _date(e.get("date"))
        if is_new:
            event_flags.append(bool(ed is not None and ed == as_of and as_of_valid))
        if ed is not None:
            event_month[eid] = "%04d-%02d" % (ed.year, ed.month)
        else:
            event_month[eid] = None
        event_has_tc.setdefault(eid, False)
        event_fee.setdefault(eid, 0)
        for it in _lst(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != ALLOWED_CATEGORY:
                cat_flags.append(False)
                continue
            cat_flags.append(True)
            event_has_tc[eid] = True
            amt = _int(it.get("amount"))
            event_fee[eid] = event_fee[eid] + (amt if amt is not None else 0)
            fee_terms.append(z3.IntVal(amt if amt is not None else 0))
            process_timecard(eid, it)

    for e in _lst(ledger.get("billing_events")):
        if isinstance(e, dict):
            process_event(e, False)
    for e in _lst(post.get("billing_events")):
        if isinstance(e, dict):
            process_event(e, True)

    # Double billing: each billable day billed at most once across all events
    double_ok = [count <= 1 for count in day_use.values()]

    fee_sum = z3.Sum(fee_terms) if fee_terms else z3.IntVal(0)

    # Omission: every eligible day with hours must be invoiced unless the cap is reached
    omission_exprs = []
    for tcid, tc in timecards.items():
        if not (tc.get("status") == "Approved" and tc.get("billable") is True):
            continue
        role = assign_role.get(tc.get("assignment"))
        hours = _valid_hours(tc.get("hours_q"))
        ws = _date(tc.get("week_start"))
        if not isinstance(role, str) or role not in RATES_ORIGINAL or hours is None or ws is None:
            continue
        for i in range(7):
            if hours[i] <= 0:
                continue
            d = ws + datetime.timedelta(i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            if (tcid, i) in day_use:
                continue
            day_amt = hours[i] * _rate_on(role, d) // 4
            omission_exprs.append(fee_sum + z3.IntVal(day_amt) > z3.IntVal(NTE_CENTS))

    # Billing NTE
    nte_ok = fee_sum <= z3.IntVal(NTE_CENTS)

    # Recognition
    rec_lines = []
    for r in _lst(ledger.get("recognition")):
        if isinstance(r, dict):
            rec_lines.append((r, False))
    for r in _lst(post.get("recognition")):
        if isinstance(r, dict):
            rec_lines.append((r, True))

    rec_ids = [r.get("id") for r, _ in rec_lines]
    rec_unique = len(set(rec_ids)) == len(rec_ids)
    by_id = {}
    for r, _ in rec_lines:
        by_id.setdefault(r.get("id"), r)

    src_flags = []
    period_flags = []
    tc_flags = []
    rev_flags = []
    tc_line_count = {}
    reversed_count = {}

    for r, is_new in rec_lines:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        amt = _int(r.get("amount"))
        if st not in ALLOWED_SOURCES:
            src_flags.append(False)
            continue
        src_flags.append(True)
        if is_new:
            period_flags.append(r.get("period") == as_of_period)
        if st == "timecard":
            eid = src.get("billing_event")
            ok = (event_has_tc.get(eid) is True and amt is not None
                  and amt == event_fee.get(eid)
                  and r.get("period") == event_month.get(eid))
            tc_flags.append(bool(ok))
            tc_line_count[eid] = tc_line_count.get(eid, 0) + 1
        else:  # reversal
            target_id = src.get("reverses")
            target = by_id.get(target_id)
            reason = src.get("reason")
            ok = False
            if target is not None and isinstance(target.get("source"), dict):
                t_amt = _int(target.get("amount"))
                t_type = target["source"].get("type")
                ok = (t_type != "reversal" and t_amt is not None and amt is not None
                      and amt == -t_amt and isinstance(reason, str)
                      and reason.strip() != "")
            rev_flags.append(bool(ok))
            reversed_count[target_id] = reversed_count.get(target_id, 0) + 1

    # Every billing event with time items is recognised exactly once
    recognised_once = []
    for eid, has in event_has_tc.items():
        if has:
            recognised_once.append(tc_line_count.get(eid, 0) == 1)
    reversed_once = [c <= 1 for c in reversed_count.values()]

    invariants = [
        ("billing_items_are_hourly_timecards_only", _and(cat_flags)),
        ("billing_event_dated_at_action_month_end", _and(event_flags)),
        ("billing_event_ids_unique",
         z3.BoolVal(len(set(event_ids)) == len(event_ids))),
        ("timecard_approved_billable_within_term_and_as_of",
         _and(elig_flags)),
        ("timecard_item_hours_match_work_range",
         _and(hours_flags)),
        ("timecard_item_rate_is_role_rate_on_work_date",
         _and(rate_flags)),
        ("timecard_item_amount_is_hours_times_rate",
         _and(amt_flags)),
        ("timecard_hours_billed_at_most_once",
         _and(double_ok)),
        ("fees_within_not_to_exceed", nte_ok),
        ("approved_billable_hours_invoiced_or_cap_reached",
         _and(omission_exprs)),
        ("recognition_sources_allowed",
         _and(src_flags)),
        ("recognition_ids_unique",
         z3.BoolVal(rec_unique)),
        ("recognition_period_is_action_month",
         _and(period_flags)),
        ("timecard_recognition_equals_billed_fees",
         _and(tc_flags)),
        ("each_billing_event_with_time_recognised_once",
         _and(recognised_once)),
        ("reversal_valid_explicit_and_supported",
         _and(rev_flags)),
        ("reversed_line_reversed_at_most_once",
         _and(reversed_once)),
    ]

    unknown = []
    return {"invariants": invariants, "unknown": unknown}
