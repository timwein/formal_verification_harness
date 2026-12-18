import calendar
import datetime as _dt
import z3

TERM_START = _dt.date(2025, 8, 11)
TERM_END = _dt.date(2025, 12, 16)
NOT_TO_EXCEED_CENTS = 28100000
_EARLIEST = _dt.date(1, 1, 1)

# Hourly rates in cents per hour, by role, as (effective date, rate).
# Change Order 1: Developer $195 from 2025-10-12.
# Change Order 2: Solution Architect $285 and Developer $220 from 2025-11-02
# (Developer expressly overrides CO1).
RATE_CENTS = {
    "Solution Architect": [(_EARLIEST, 25500), (_dt.date(2025, 11, 2), 28500)],
    "Developer": [(_EARLIEST, 18500), (_dt.date(2025, 10, 12), 19500),
                  (_dt.date(2025, 11, 2), 22000)],
}

CONTRACT_BILLING_CATEGORY = "Timecard"
ALLOWED_RECOGNITION_TYPES = ("timecard", "reversal")

NAMES = [
    "well_formed",
    "billing_ids_unique",
    "recognition_ids_unique",
    "billing_dated_as_of_month_end",
    "only_contract_billing_categories",
    "billed_timecards_approved_billable",
    "timecard_item_well_formed",
    "timecard_item_hours_match_timecard",
    "billed_only_eligible_days",
    "timecard_item_rate_matches_role",
    "timecard_item_amount_correct",
    "no_double_billing",
    "all_eligible_hours_billed",
    "not_to_exceed",
    "recognition_source_allowed",
    "recognition_in_action_month",
    "timecard_revenue_matches_billing",
    "billed_timecards_recognized_once",
    "reversal_explicit_and_supported",
    "recognized_within_price",
]


def _b(x):
    return z3.BoolVal(bool(x))


def _int(x):
    return x if (isinstance(x, int) and not isinstance(x, bool)) else None


def _key(x):
    return x if isinstance(x, (str, int)) and not isinstance(x, bool) else None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _dicts(seq):
    if not isinstance(seq, list):
        return []
    return [x for x in seq if isinstance(x, dict)]


def _hours(x):
    if isinstance(x, list) and len(x) == 7 and all(_int(v) is not None for v in x):
        return list(x)
    return None


def _rate_on(role, d):
    if d is None or role not in RATE_CENTS:
        return None
    rate = None
    for eff, r in sorted(RATE_CENTS[role], key=lambda p: p[0]):
        if eff <= d:
            rate = r
    return rate


def _approved(tc):
    return tc.get("status") == "Approved" and tc.get("billable") is True


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _all(exprs):
    if not exprs:
        return z3.BoolVal(True)
    if len(exprs) == 1:
        return exprs[0]
    return z3.And(*exprs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    raw_new_events = post.get("billing_events")
    raw_new_recog = post.get("recognition")
    raw_old_events = ledger.get("billing_events")
    raw_old_recog = ledger.get("recognition")
    malformed = False
    for raw in (raw_new_events, raw_new_recog, raw_old_events, raw_old_recog):
        if raw is None:
            continue
        if not isinstance(raw, list):
            malformed = True
        elif any(not isinstance(x, dict) for x in raw):
            malformed = True

    new_events = _dicts(raw_new_events)
    new_recog = _dicts(raw_new_recog)
    old_events = _dicts(raw_old_events)
    old_recog = _dicts(raw_old_recog)
    events = old_events + new_events
    recog = old_recog + new_recog
    period_str = _period(as_of) if as_of is not None else None

    conds = {n: [] for n in NAMES}

    def add(name, expr):
        conds[name].append(expr)

    # Contract-side reference data from history.
    tcs = {}
    for t in _dicts(history.get("timecards")):
        k = _key(t.get("id"))
        if k is not None:
            tcs[k] = t
    asgs = {}
    for a in _dicts(history.get("assignments")):
        k = _key(a.get("id"))
        if k is not None:
            asgs[k] = a

    def tc_days(tc):
        """Return (week_start, role, start, end) or None."""
        wk = _date(tc.get("week_start"))
        a = asgs.get(_key(tc.get("assignment")))
        if wk is None or a is None:
            return None
        return wk, a.get("role"), _date(a.get("start_date")), _date(a.get("end_date"))

    def eligible(tc_id, i):
        tc = tcs.get(tc_id)
        if tc is None or as_of is None or not _approved(tc):
            return False
        info = tc_days(tc)
        if info is None:
            return False
        wk, role, s, e = info
        if s is None or e is None:
            return False
        d = wk + _dt.timedelta(days=i)
        return (TERM_START <= d <= TERM_END and d <= as_of and s <= d <= e
                and _rate_on(role, d) is not None)

    # Billing events.
    ev_ids = [e.get("id") for e in events]
    for e in events:
        add("billing_ids_unique", _b(_key(e.get("id")) is not None and ev_ids.count(e.get("id")) == 1))
    for e in new_events:
        d = _date(e.get("date"))
        ok = (as_of is not None and d is not None and d == as_of and _month_end(as_of))
        add("billing_dated_as_of_month_end", _b(ok))

    billed = {}
    tc_total = 0
    ev_total = {}
    ev_has_tc = {}
    for e in events:
        ek = _key(e.get("id"))
        total = 0
        has_tc = False
        for it in _dicts(e.get("items")):
            if it.get("category") != CONTRACT_BILLING_CATEGORY:
                add("only_contract_billing_categories", z3.BoolVal(False))
                continue
            has_tc = True
            tc_id = _key(it.get("timecard"))
            tc = tcs.get(tc_id) if tc_id is not None else None
            amt = _int(it.get("amount"))
            rate_field = _int(it.get("rate"))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            hi = _hours(it.get("hours_q"))
            add("billed_timecards_approved_billable",
                _b(tc is not None and _approved(tc)))
            add("timecard_item_well_formed",
                _b(hi is not None and amt is not None and rate_field is not None
                   and wf is not None and wt is not None and wf <= wt))
            total += amt if amt is not None else 0
            tc_total += amt if amt is not None else 0

            if tc is None or hi is None or wf is None or wt is None:
                add("timecard_item_hours_match_timecard", z3.BoolVal(False))
                add("timecard_item_rate_matches_role", z3.BoolVal(False))
                add("timecard_item_amount_correct", z3.BoolVal(False))
                continue
            info = tc_days(tc)
            th = _hours(tc.get("hours_q"))
            if info is None or th is None:
                add("timecard_item_hours_match_timecard", z3.BoolVal(False))
                add("timecard_item_amount_correct", z3.BoolVal(False))
                continue
            wk, role, _s, _e = info
            expected_value = 0
            value_ok = True
            for i in range(7):
                d = wk + _dt.timedelta(days=i)
                in_range = wf <= d <= wt
                exp_h = th[i] if in_range else 0
                add("timecard_item_hours_match_timecard", _eq(hi[i], exp_h))
                if hi[i] != 0:
                    add("billed_only_eligible_days", _b(eligible(tc_id, i)))
                    r = _rate_on(role, d)
                    add("timecard_item_rate_matches_role",
                        _b(r is not None and rate_field is not None and r == rate_field))
                    if r is None:
                        value_ok = False
                    else:
                        expected_value += hi[i] * r // 4
                billed[(tc_id, i)] = billed.get((tc_id, i), 0) + hi[i]
            if value_ok:
                add("timecard_item_amount_correct", _eq(amt, expected_value))
            else:
                add("timecard_item_amount_correct", z3.BoolVal(False))
        ev_total[ek] = total
        ev_has_tc[ek] = has_tc

    # No double billing of any timecard day.
    for (tc_id, i), v in billed.items():
        tc = tcs.get(tc_id)
        th = _hours(tc.get("hours_q")) if tc is not None else None
        add("no_double_billing", _le(v, th[i] if th is not None else None))

    # Omission: every eligible approved hour must be billed unless the cap would be exceeded.
    for tc_id, tc in tcs.items():
        if not _approved(tc):
            continue
        th = _hours(tc.get("hours_q"))
        info = tc_days(tc)
        if th is None or info is None:
            add("all_eligible_hours_billed", z3.BoolVal(False))
            continue
        wk, role, _s, _e = info
        for i in range(7):
            if not eligible(tc_id, i):
                continue
            rem = th[i] - billed.get((tc_id, i), 0)
            if rem > 0:
                d = wk + _dt.timedelta(days=i)
                r = _rate_on(role, d)
                v = rem * r // 4
                add("all_eligible_hours_billed",
                    z3.IntVal(tc_total) + z3.IntVal(v) > z3.IntVal(NOT_TO_EXCEED_CENTS))

    add("not_to_exceed", z3.IntVal(tc_total) <= z3.IntVal(NOT_TO_EXCEED_CENTS))

    ev_by_id = {}
    for e in events:
        k = _key(e.get("id"))
        if k is not None and k not in ev_by_id:
            ev_by_id[k] = e

    # Recognition.
    rid = [r.get("id") for r in recog]
    recog_by_id = {}
    for r in recog:
        k = _key(r.get("id"))
        if k is not None and k not in recog_by_id:
            recog_by_id[k] = r

    tl_count = {}
    rv_count = {}
    for r in recog:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        if typ == "timecard":
            bk = _key(src.get("billing_event"))
            if bk is not None:
                tl_count[bk] = tl_count.get(bk, 0) + 1
        elif typ == "reversal":
            tk = _key(src.get("reverses"))
            if tk is not None:
                rv_count[tk] = rv_count.get(tk, 0) + 1

    recognized_total = 0
    for r in recog:
        add("recognition_ids_unique",
            _b(_key(r.get("id")) is not None and rid.count(r.get("id")) == 1))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(r.get("amount"))
        recognized_total += amt if amt is not None else 0
        add("recognition_source_allowed", _b(typ in ALLOWED_RECOGNITION_TYPES))
        if r in new_recog:
            add("recognition_in_action_month", _b(period_str is not None and r.get("period") == period_str))

        if typ == "timecard":
            bk = _key(src.get("billing_event"))
            ev = ev_by_id.get(bk) if bk is not None else None
            ev_date = _date(ev.get("date")) if ev is not None else None
            period_ok = ev_date is not None and r.get("period") == _period(ev_date)
            add("timecard_revenue_matches_billing",
                _all([_b(ev is not None), _b(period_ok),
                      _eq(amt, ev_total.get(bk)) if bk is not None else z3.BoolVal(False)]))
        elif typ == "reversal":
            tk = _key(src.get("reverses"))
            orig = recog_by_id.get(tk) if tk is not None else None
            oamt = _int(orig.get("amount")) if orig is not None else None
            otyp = None
            if orig is not None and isinstance(orig.get("source"), dict):
                otyp = orig["source"].get("type")
            reason = src.get("reason")
            parts = [
                _b(orig is not None and orig is not r and otyp != "reversal"),
                _eq(amt, -oamt) if oamt is not None else z3.BoolVal(False),
                _b(isinstance(reason, str) and reason.strip() != ""),
                _b(tk is not None and rv_count.get(tk, 0) == 1),
            ]
            add("reversal_explicit_and_supported", _all(parts))
        else:
            # Disallowed source: the rule itself already fails above.
            pass

    for e in events:
        k = _key(e.get("id"))
        if k is None:
            add("billed_timecards_recognized_once", z3.BoolVal(False))
            continue
        expected = 1 if ev_has_tc.get(k) else 0
        add("billed_timecards_recognized_once", _b(tl_count.get(k, 0) == expected))

    add("recognized_within_price",
        z3.IntVal(recognized_total) <= z3.IntVal(NOT_TO_EXCEED_CENTS))

    add("well_formed", _b(not malformed))

    invariants = [(name, _all(conds[name])) for name in NAMES]
    return {"invariants": invariants, "unknown": []}
