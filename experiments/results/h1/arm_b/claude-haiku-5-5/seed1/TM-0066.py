import z3
import datetime
import calendar

# ---- Contract constants -------------------------------------------------

TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)

# Not-to-Exceed: $751,000, in cents. No change order raises it.
NTE_CENTS = 751000 * 100

# Rates in whole dollars per hour, by effective date (None = from start of Term).
# Change Order No. 1 effective 2026-03-15; Change Order No. 2 effective 2026-05-16.
RATE_SCHEDULE = {
    "Solution Architect": [(None, 285)],
    "Senior Consultant": [(None, 240), (datetime.date(2026, 3, 15), 255)],
    "Developer": [
        (None, 170),
        (datetime.date(2026, 3, 15), 190),
        (datetime.date(2026, 5, 16), 210),
    ],
    "QA Analyst": [
        (None, 140),
        (datetime.date(2026, 3, 15), 150),
        (datetime.date(2026, 5, 16), 155),
    ],
    "Project Coordinator": [(None, 115)],
}

# amount cents = hours_q / 4 hours * rate dollars * 100 cents = hours_q * rate * 25
CENTS_PER_QH_PER_RATE_DOLLAR = 25

INVARIANT_NAMES = [
    "billing_event_ids_unique",
    "as_of_is_month_end",
    "billing_event_dated_month_end",
    "billing_items_are_hourly_timecards",
    "timecard_billable_and_approved",
    "timecard_week_is_monday",
    "work_within_term_and_performed",
    "billed_hours_match_timecard",
    "amount_is_hours_times_role_rate",
    "item_rate_is_single_role_rate",
    "timecard_hours_not_billed_twice",
    "hourly_fees_within_not_to_exceed",
    "recognition_only_timecard_lines",
    "recognition_references_billed_event",
    "recognition_period_is_billing_month",
    "recognised_equals_billed_per_event",
]


# ---- Helpers ------------------------------------------------------------

def _date(s):
    if not isinstance(s, str):
        return None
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


def _dicts(x):
    if not isinstance(x, list):
        return []
    return [d for d in x if isinstance(d, dict)]


def _is_month_end(d):
    if d is None:
        return False
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _rate(role, day):
    if day is None or not isinstance(role, str):
        return None
    sched = RATE_SCHEDULE.get(role)
    if sched is None:
        return None
    rate = None
    for eff, r in sched:  # ascending effective dates; last applicable wins
        if eff is None or day >= eff:
            rate = r
    return rate


def _hours_list(x):
    if not isinstance(x, list) or len(x) != 7:
        return None
    out = []
    for v in x:
        iv = _int(v)
        if iv is None:
            return None
        out.append(iv)
    return out


def _zsum(vals):
    return z3.Sum([z3.IntVal(v) for v in vals] + [z3.IntVal(0)])


# ---- Main ---------------------------------------------------------------

def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _date(action.get("as_of"))

    old_events = _dicts(ledger.get("billing_events"))
    new_events = _dicts(post.get("billing_events"))
    all_events = [(e, False) for e in old_events] + [(e, True) for e in new_events]
    all_recs = _dicts(ledger.get("recognition")) + _dicts(post.get("recognition"))

    timecards = {}
    for t in _dicts(history.get("timecards")):
        tid = t.get("id")
        if isinstance(tid, str):
            timecards.setdefault(tid, t)
    assignments = {}
    for a in _dicts(history.get("assignments")):
        aid = a.get("id")
        if isinstance(aid, str):
            assignments.setdefault(aid, a)

    checks = {n: [] for n in INVARIANT_NAMES}

    def add(name, cond):
        checks[name].append(z3.BoolVal(bool(cond)))

    def add_z(name, expr):
        checks[name].append(expr)

    # Ids
    ids = [str(e.get("id")) for e, _ in all_events]
    add("billing_event_ids_unique", len(ids) == len(set(ids)))
    add("as_of_is_month_end", _is_month_end(as_of))

    billed_by_event = {}
    tc_items = {}      # timecard id -> list of 7-element hour lists billed
    tc_caps = {}       # timecard id -> timecard 7-element hours
    tc_amounts = []    # all timecard item amounts (for NTE)

    # ---- Billing events and items ----
    for e, is_new in all_events:
        eid = str(e.get("id"))
        ev_date = _date(e.get("date"))
        if is_new:
            ok = ev_date is not None and as_of is not None and ev_date == as_of and _is_month_end(ev_date)
        else:
            ok = ev_date is not None and as_of is not None and ev_date <= as_of and _is_month_end(ev_date)
        add("billing_event_dated_month_end", ok)

        raw_items = e.get("items")
        if not isinstance(raw_items, list):
            add("billing_items_are_hourly_timecards", False)
            raw_items = []

        total_billed = 0
        for it in raw_items:
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                add("billing_items_are_hourly_timecards", False)
                continue

            amt = _int(it.get("amount"))
            tc_amounts.append(amt if amt is not None else 0)
            total_billed += amt if amt is not None else 0

            tcid = it.get("timecard")
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            add("timecard_billable_and_approved",
                tc is not None and tc.get("status") == "Approved" and tc.get("billable") is True)
            if tc is None:
                for n in ("timecard_week_is_monday", "work_within_term_and_performed",
                          "billed_hours_match_timecard", "amount_is_hours_times_role_rate",
                          "item_rate_is_single_role_rate"):
                    add(n, False)
                continue

            asg_id = tc.get("assignment")
            asg = assignments.get(asg_id) if isinstance(asg_id, str) else None
            role = asg.get("role") if asg else None

            ws = _date(tc.get("week_start"))
            add("timecard_week_is_monday", ws is not None and ws.weekday() == 0)

            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            add("work_within_term_and_performed",
                wf is not None and wt is not None and wf <= wt
                and TERM_START <= wf and wt <= TERM_END
                and as_of is not None and wt <= as_of
                and ev_date is not None and wt <= ev_date)

            hours = _hours_list(it.get("hours_q"))
            tch = _hours_list(tc.get("hours_q"))
            if (hours is None or tch is None or ws is None or wf is None or wt is None
                    or any(h < 0 for h in tch)):
                add("billed_hours_match_timecard", False)
                add("amount_is_hours_times_role_rate", False)
                add("item_rate_is_single_role_rate", False)
                continue

            expected = []
            for i in range(7):
                day = ws + datetime.timedelta(days=i)
                expected.append(tch[i] if wf <= day <= wt else 0)
            add("billed_hours_match_timecard", hours == expected)

            exp_amt = 0
            rates = set()
            rate_ok = True
            for i in range(7):
                if expected[i] > 0:
                    day = ws + datetime.timedelta(days=i)
                    r = _rate(role, day)
                    if r is None:
                        rate_ok = False
                        continue
                    rates.add(r)
                    exp_amt += expected[i] * r * CENTS_PER_QH_PER_RATE_DOLLAR
            add("amount_is_hours_times_role_rate",
                rate_ok and amt is not None and amt == exp_amt)
            rf = _int(it.get("rate"))
            add("item_rate_is_single_role_rate",
                rate_ok and len(rates) <= 1 and (not rates or rf == next(iter(rates))))

            tc_items.setdefault(tcid, []).append(hours)
            tc_caps[tcid] = tch

        billed_by_event[eid] = total_billed

    # ---- Not billed twice: cumulative billed hours per day within timecard hours ----
    for tcid, lists in tc_items.items():
        cap = tc_caps[tcid]
        for i in range(7):
            add_z("timecard_hours_not_billed_twice",
                  _zsum([h[i] for h in lists]) <= z3.IntVal(cap[i]))
    if not tc_items:
        add("timecard_hours_not_billed_twice", True)

    # ---- Not-to-Exceed ----
    add_z("hourly_fees_within_not_to_exceed",
          _zsum(tc_amounts) <= z3.IntVal(NTE_CENTS))

    # ---- Recognition ----
    ev_map = {}
    for e, _ in all_events:
        ev_map.setdefault(str(e.get("id")), e)

    rec_by_event = {}
    for r in all_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        add("recognition_only_timecard_lines", typ == "timecard")
        if typ != "timecard":
            continue
        ref = src.get("billing_event")
        ev = ev_map.get(str(ref)) if ref is not None else None
        add("recognition_references_billed_event", ev is not None)
        if ev is None:
            continue
        ref_key = str(ref)
        ed = _date(ev.get("date"))
        expected_period = f"{ed.year:04d}-{ed.month:02d}" if ed is not None else None
        add("recognition_period_is_billing_month",
            expected_period is not None and r.get("period") == expected_period)
        ra = _int(r.get("amount"))
        if ra is None:
            add("recognised_equals_billed_per_event", False)
        else:
            rec_by_event.setdefault(ref_key, []).append(ra)

    for eid, billed in billed_by_event.items():
        recs = rec_by_event.get(eid, [])
        add_z("recognised_equals_billed_per_event",
              _zsum(recs) == z3.IntVal(billed))

    invariants = []
    for n in INVARIANT_NAMES:
        lst = checks[n]
        expr = z3.And(lst) if lst else z3.BoolVal(True)
        invariants.append((n, expr))

    return {"invariants": invariants, "unknown": []}
