import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Time and Materials)
# Integration Platform Build-out
# Northlake Consulting Group, LLC -> Marlowe & Tate Retail Group, Inc.
# Agreement dated 2026-06-12, with Change Order No. 1
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Marlowe & Tate Retail Group, Inc."
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)

# Hourly rates in cents per hour, from the Statement of Work
BASE_RATES = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}

# Change Order No. 1: signed 2027-01-15, effective 2027-01-16.
# Adds the Senior Consultant role at $220 per hour for work on or after that date.
CO1_EFFECTIVE = datetime.date(2027, 1, 16)
CO1_ROLE = "Senior Consultant"
CO1_RATE = 22000

# Not-to-exceed amount on hourly fees, in cents. No change order raises it.
NTE_CENTS = 83200000

# Largest value of one quarter-hour at any rate ($295 / 4 = 7375 cents).
# Used to recognise when the cap is effectively reached.
MAX_QUARTER_VALUE = 7375


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _gi(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _rate_for(role, day):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == CO1_ROLE and day is not None and day >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _I(v):
    return z3.IntVal(int(v))


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    invs = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _pd(action.get("as_of"))
    month_end_ok = as_of is not None and (as_of + datetime.timedelta(days=1)).day == 1
    invs.append(("action_posted_at_month_end", z3.BoolVal(bool(month_end_ok))))
    if as_of is None:
        return {"invariants": invs, "unknown": unknown}
    as_of_month = as_of.isoformat()[:7]

    post = _dct(action.get("post"))
    led_bes = [b for b in _lst(ledger.get("billing_events")) if isinstance(b, dict)]
    post_bes_raw = _lst(post.get("billing_events"))
    post_bes = [b for b in post_bes_raw if isinstance(b, dict)]
    led_recs = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    post_recs_raw = _lst(post.get("recognition"))
    post_recs = [r for r in post_recs_raw if isinstance(r, dict)]

    invs.append(("post_records_well_formed",
                 z3.BoolVal(len(post_bes) == len(post_bes_raw)
                            and len(post_recs) == len(post_recs_raw))))

    # ------------------------------------------------------------------
    # History (only facts on or before as_of)
    # ------------------------------------------------------------------
    assign_role = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            if a["id"] not in assign_role:
                assign_role[a["id"]] = a.get("role")

    timecards = {}
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        ws = _pd(tc.get("week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        if tid in timecards:
            continue
        timecards[tid] = tc

    def tc_info(tc):
        """Return (week_start, hours list of 7, role, approved_billable)."""
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7:
            hrs = None
        else:
            hrs = [(_gi(h) if _gi(h) is not None and _gi(h) >= 0 else 0) for h in hrs]
        role = assign_role.get(tc.get("assignment"))
        ok = tc.get("status") == "Approved" and tc.get("billable") is True
        return ws, hrs, role, ok

    def day_eligible(day, role):
        return (TERM_START <= day <= TERM_END and day <= as_of
                and _rate_for(role, day) is not None)

    # Eligible (billable, approved, in term, dated by as_of, priced) total
    eligible_total = 0
    for tid, tc in timecards.items():
        ws, hrs, role, ok = tc_info(tc)
        if ws is None or hrs is None or not ok or not isinstance(role, str):
            continue
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if hrs[i] > 0 and day_eligible(day, role):
                eligible_total += hrs[i] * _rate_for(role, day) // 4

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    all_bes = led_bes + post_bes
    be_ids = [b.get("id") for b in all_bes]
    invs.append(("billing_event_ids_unique",
                 z3.BoolVal(all(isinstance(i, str) for i in be_ids)
                            and len(set(be_ids)) == len(be_ids))))

    date_conds = []
    for b in post_bes:
        bd = _pd(b.get("date"))
        date_conds.append(z3.BoolVal(bd is not None and bd == as_of))
    invs.append(("invoice_dated_on_month_end_as_of", z3.And(*date_conds) if date_conds else z3.BoolVal(True)))

    def be_time_items(b):
        return [it for it in _lst(b.get("items"))
                if isinstance(it, dict) and it.get("category") == "Timecard"]

    def be_time_total(b):
        t = 0
        for it in be_time_items(b):
            a = _gi(it.get("amount"))
            t += a if a is not None else 0
        return t

    billed_total = sum(be_time_total(b) for b in all_bes)

    cat_conds = []
    item_conds_exists = []
    item_conds_approved = []
    item_conds_range = []
    item_conds_days = []
    item_conds_hours = []
    item_conds_rate = []
    item_conds_amount = []
    partial_flags = []
    post_ranges = []  # (timecard, from, to, uid)

    uid = 0
    for b in post_bes:
        items = b.get("items")
        if not isinstance(items, list):
            cat_conds.append(z3.BoolVal(False))
            continue
        for it in items:
            uid += 1
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                cat_conds.append(z3.BoolVal(False))
                continue
            tid = it.get("timecard")
            tc = timecards.get(tid) if isinstance(tid, str) else None
            if tc is None:
                item_conds_exists.append(z3.BoolVal(False))
                continue
            ws, hrs, role, ok = tc_info(tc)
            item_conds_approved.append(z3.BoolVal(bool(ok)))
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            hq = _gi(it.get("hours_q"))
            rate = _gi(it.get("rate"))
            amt = _gi(it.get("amount"))
            if ws is None or hrs is None or wf is None or wt is None:
                item_conds_range.append(z3.BoolVal(False))
                continue
            week_end = ws + datetime.timedelta(days=6)
            range_ok = ws <= wf <= wt <= week_end
            item_conds_range.append(z3.BoolVal(bool(range_ok)))
            if not range_ok:
                continue
            post_ranges.append((tid, wf, wt, uid))
            range_sum = 0
            days_ok = True
            rates_in_range = set()
            for i in range(7):
                day = ws + datetime.timedelta(days=i)
                if wf <= day <= wt and hrs[i] > 0:
                    range_sum += hrs[i]
                    if not isinstance(role, str) or not day_eligible(day, role):
                        days_ok = False
                    else:
                        rates_in_range.add(_rate_for(role, day))
            item_conds_days.append(z3.BoolVal(bool(days_ok)))
            if hq is None:
                item_conds_hours.append(z3.BoolVal(False))
                continue
            item_conds_hours.append(z3.And(_I(hq) >= 0, _I(hq) <= _I(range_sum)))
            if hq < range_sum:
                partial_flags.append(True)
            if rate is None:
                item_conds_rate.append(z3.BoolVal(False))
            else:
                exp_rate = list(rates_in_range)[0] if len(rates_in_range) == 1 else None
                if exp_rate is None and range_sum == 0 and isinstance(role, str):
                    exp_rate = _rate_for(role, wf)
                item_conds_rate.append(z3.BoolVal(exp_rate is not None and rate == exp_rate))
            if amt is None or rate is None:
                item_conds_amount.append(z3.BoolVal(False))
            else:
                item_conds_amount.append(_I(4) * _I(amt) == _I(hq) * _I(rate))

    def conj(lst):
        return z3.And(*lst) if lst else z3.BoolVal(True)

    invs.append(("only_timecard_items_allowed", conj(cat_conds)))
    invs.append(("timecard_exists_by_as_of", conj(item_conds_exists)))
    invs.append(("timecard_approved_and_billable", conj(item_conds_approved)))
    invs.append(("work_range_within_timecard_week", conj(item_conds_range)))
    invs.append(("work_days_in_term_by_as_of_with_contract_rate", conj(item_conds_days)))
    invs.append(("hours_match_timecard", conj(item_conds_hours)))
    invs.append(("rate_matches_role_rate_on_work_day", conj(item_conds_rate)))
    invs.append(("amount_equals_hours_times_rate", conj(item_conds_amount)))

    # Duplicate billing: ranges on the same timecard must not overlap
    all_ranges = []
    for b in led_bes:
        for it in be_time_items(b):
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            if wf is not None and wt is not None:
                all_ranges.append((it.get("timecard"), wf, wt, None))
    dup_ok = True
    for idx, r in enumerate(post_ranges):
        others = all_ranges + post_ranges[:idx]
        for o in others:
            if o[0] == r[0] and not (r[2] < o[1] or o[2] < r[1]):
                dup_ok = False
    invs.append(("no_time_billed_twice", z3.BoolVal(dup_ok)))

    # Not-to-exceed cap
    B = _I(billed_total)
    invs.append(("not_to_exceed_832000", B <= _I(NTE_CENTS)))
    at_cap = _I(NTE_CENTS) - B < _I(MAX_QUARTER_VALUE)
    if partial_flags:
        invs.append(("partial_hours_only_at_cap", at_cap))
    # Completeness: all eligible approved billable hours invoiced, unless capped
    invs.append(("all_approved_billable_hours_invoiced",
                 z3.Or(B == _I(eligible_total), at_cap)))

    # ------------------------------------------------------------------
    # Revenue recognition: fees earned when invoiced
    # ------------------------------------------------------------------
    all_recs = led_recs + post_recs
    rec_ids = [r.get("id") for r in all_recs]
    invs.append(("recognition_ids_unique",
                 z3.BoolVal(all(isinstance(i, str) for i in rec_ids)
                            and len(set(rec_ids)) == len(rec_ids))))
    rec_by_id = {}
    for r in all_recs:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r
    be_by_id = {}
    for b in all_bes:
        if isinstance(b.get("id"), str) and b["id"] not in be_by_id:
            be_by_id[b["id"]] = b

    type_conds = []
    period_conds = []
    ref_conds = []
    rev_conds = []
    be_to_check = set(b.get("id") for b in post_bes if isinstance(b.get("id"), str))

    reversed_targets = {}
    for r in all_recs:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            reversed_targets[t] = reversed_targets.get(t, 0) + 1

    for r in post_recs:
        src = _dct(r.get("source"))
        st = src.get("type")
        amt = _gi(r.get("amount"))
        type_conds.append(z3.BoolVal(st in ("timecard", "reversal") and amt is not None))
        period_conds.append(z3.BoolVal(r.get("period") == as_of_month))
        if st == "timecard":
            beid = src.get("billing_event")
            b = be_by_id.get(beid) if isinstance(beid, str) else None
            ok = b is not None and isinstance(b.get("date"), str) and b["date"][:7] == r.get("period")
            ref_conds.append(z3.BoolVal(ok))
            if b is not None:
                be_to_check.add(beid)
        elif st == "reversal":
            t = src.get("reverses")
            orig = rec_by_id.get(t) if isinstance(t, str) else None
            reason = src.get("reason")
            if orig is None or amt is None:
                rev_conds.append(z3.BoolVal(False))
                continue
            osrc = _dct(orig.get("source"))
            oamt = _gi(orig.get("amount"))
            rev_conds.append(z3.And(
                z3.BoolVal(osrc.get("type") != "reversal"
                           and isinstance(reason, str) and reason.strip() != ""
                           and reversed_targets.get(t, 0) == 1
                           and oamt is not None),
                _I(amt) == -_I(oamt if oamt is not None else 0)))
            if osrc.get("type") == "timecard" and isinstance(osrc.get("billing_event"), str):
                be_to_check.add(osrc.get("billing_event"))

    invs.append(("recognition_source_type_allowed", conj(type_conds)))
    invs.append(("recognition_in_as_of_month", conj(period_conds)))
    invs.append(("recognition_matches_invoice_month", conj(ref_conds)))
    invs.append(("reversal_explicit_and_supported", conj(rev_conds)))

    net_conds = []
    for beid in sorted(be_to_check):
        b = be_by_id.get(beid)
        if b is None:
            net_conds.append(z3.BoolVal(False))
            continue
        line_ids = set()
        terms = []
        for r in all_recs:
            src = _dct(r.get("source"))
            if src.get("type") == "timecard" and src.get("billing_event") == beid:
                a = _gi(r.get("amount"))
                terms.append(_I(a if a is not None else 0))
                line_ids.add(r.get("id"))
        for r in all_recs:
            src = _dct(r.get("source"))
            if src.get("type") == "reversal" and src.get("reverses") in line_ids:
                a = _gi(r.get("amount"))
                terms.append(_I(a if a is not None else 0))
        net = z3.Sum(*terms) if terms else _I(0)
        net_conds.append(net == _I(be_time_total(b)))
    invs.append(("revenue_equals_invoiced_time", conj(net_conds)))

    return {"invariants": invs, "unknown": unknown}
