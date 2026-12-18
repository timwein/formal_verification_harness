import datetime
import calendar
import z3

# ---------------------------------------------------------------------------
# Contract figures (integer cents / quarter-hours / dates)
# ---------------------------------------------------------------------------
ROLE_RATE_CENTS = {
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}
NOT_TO_EXCEED_CENTS = 48400000
MONTHLY_MINIMUM_CENTS = 8250000
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)
TERM_MONTHS = ("2026-04", "2026-05", "2026-06", "2026-07", "2026-08")
ALLOWED_CATEGORIES = ("Timecard", "Miscellaneous Adjustment")
ALLOWED_ADJUSTMENT_COMPONENTS = ("minimum_topup",)
ALLOWED_REC_SOURCES = ("timecard", "minimum_topup", "reversal")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _b(v):
    return z3.BoolVal(bool(v))


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        try:
            return int(v.strip())
        except ValueError:
            return None
    return None


def _hours(v):
    if isinstance(v, (list, tuple)):
        vals = [_int(x) for x in v]
        if any(x is None for x in vals):
            return None
        return sum(vals)
    return _int(v)


def _date(v):
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


def _month(d):
    return f"{d.year:04d}-{d.month:02d}"


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _week_vals(tc):
    hq = tc.get("hours_q")
    if not isinstance(hq, (list, tuple)) or len(hq) != 7:
        return None
    vals = [_int(x) for x in hq]
    if any(x is None for x in vals):
        return None
    return vals


def _tc_hours_in(tc, wf, wt):
    ws = _date(tc.get("week_start"))
    vals = _week_vals(tc)
    if ws is None or vals is None or wf is None or wt is None:
        return None
    total = 0
    for i in range(7):
        d = ws + datetime.timedelta(days=i)
        if wf <= d <= wt:
            total += vals[i]
    return total


def _role_rate(asg):
    if not isinstance(asg, dict):
        return None
    role = asg.get("role")
    if not isinstance(role, str):
        return None
    return ROLE_RATE_CENTS.get(role)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    unknown = []
    inv = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid", z3.BoolVal(False))], "unknown": []}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_month = _month(as_of)

    well = True

    def _list(x):
        nonlocal well
        if x is None:
            return []
        if isinstance(x, list):
            return x
        well = False
        return []

    old_ev = _list(ledger.get("billing_events"))
    new_ev = _list(post.get("billing_events"))
    old_rc = _list(ledger.get("recognition"))
    new_rc = _list(post.get("recognition"))

    assignments = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict):
            assignments.setdefault(a.get("id"), a)
        else:
            well = False
    timecards = {}
    for t in _list(history.get("timecards")):
        if isinstance(t, dict):
            timecards.setdefault(t.get("id"), t)
        else:
            well = False

    events = []
    for e in old_ev:
        if isinstance(e, dict):
            events.append((e, False))
        else:
            well = False
    for e in new_ev:
        if isinstance(e, dict):
            events.append((e, True))
        else:
            well = False

    ev_by_id = {}
    ev_dups = False
    for e, _ in events:
        eid = e.get("id")
        if eid in ev_by_id:
            ev_dups = True
        else:
            ev_by_id[eid] = e

    recs = []
    for r in old_rc:
        if isinstance(r, dict):
            recs.append((r, False))
        else:
            well = False
    for r in new_rc:
        if isinstance(r, dict):
            recs.append((r, True))
        else:
            well = False

    rec_by_id = {}
    rec_dups = False
    for r, _ in recs:
        rid = r.get("id")
        if rid in rec_by_id:
            rec_dups = True
        else:
            rec_by_id[rid] = r

    # ---- structure --------------------------------------------------------
    inv.append(("records_well_formed", _b(well)))
    inv.append(("as_of_is_month_end", _b(_is_month_end(as_of))))
    inv.append(("billing_event_ids_unique", _b(not ev_dups)))
    inv.append(("recognition_ids_unique", _b(not rec_dups)))

    # ---- billing event dates ---------------------------------------------
    ev_date = {}
    date_ok = []
    for e, is_new in events:
        eid = e.get("id")
        d = _date(e.get("date"))
        if d is not None and eid not in ev_date:
            ev_date[eid] = d
        good = (d is not None and _is_month_end(d) and d <= as_of
                and (not is_new or d == as_of))
        date_ok.append(bool(good))
    inv.append(("billing_event_dates_valid", _b(all(date_ok))))

    # ---- items: categories and components ---------------------------------
    bad_cat = False
    milestone = False
    tc_items = []      # (eid, item, date)
    topup_items = []   # (eid, item, date)
    for e, _ in events:
        eid = e.get("id")
        d = ev_date.get(eid)
        items = e.get("items")
        if not isinstance(items, list):
            bad_cat = True
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_cat = True
                continue
            cat = it.get("category")
            if cat == "Timecard":
                tc_items.append((eid, it, d))
            elif cat == "Miscellaneous Adjustment":
                if it.get("component") in ALLOWED_ADJUSTMENT_COMPONENTS and it.get("component") == "minimum_topup":
                    topup_items.append((eid, it, d))
                else:
                    bad_cat = True
            else:
                bad_cat = True
                if cat == "Milestone":
                    milestone = True
    inv.append(("only_timecard_and_minimum_topup_items", _b(not bad_cat)))
    inv.append(("no_milestone_billing", _b(not milestone)))

    # ---- timecard items ---------------------------------------------------
    c_status, c_rate, c_amt, c_hours, c_range, c_nonneg = [], [], [], [], [], []
    tc_ranges = {}
    for eid, it, d in tc_items:
        ref = it.get("timecard")
        tc = timecards.get(ref)
        exists = tc is not None
        approved = bool(exists and tc.get("status") == "Approved" and tc.get("billable") is True)
        c_status.append(_b(approved))

        asg = assignments.get(tc.get("assignment")) if exists else None
        role_rate = _role_rate(asg)
        rate = _int(it.get("rate"))
        amount = _int(it.get("amount"))
        hrs = _hours(it.get("hours_q"))
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))

        c_rate.append(_eq(rate, role_rate))
        if rate is not None and amount is not None and hrs is not None:
            c_amt.append(z3.IntVal(amount) * 4 == z3.IntVal(hrs) * z3.IntVal(rate))
        else:
            c_amt.append(z3.BoolVal(False))
        c_nonneg.append(_b(amount is not None and amount >= 0))

        ws = _date(tc.get("week_start")) if exists else None
        in_range = bool(exists and ws is not None and wf is not None and wt is not None
                        and wf <= wt and ws <= wf and wt <= ws + datetime.timedelta(days=6)
                        and TERM_START <= wf and wt <= TERM_END
                        and d is not None and wt <= d)
        c_range.append(_b(in_range))

        hours_in = _tc_hours_in(tc, wf, wt) if (exists and wf is not None and wt is not None) else None
        c_hours.append(_eq(hrs, hours_in))

        if wf is not None and wt is not None:
            tc_ranges.setdefault(ref, []).append((wf, wt))

    overlap = False
    for ref, ranges in tc_ranges.items():
        for i in range(len(ranges)):
            for j in range(i + 1, len(ranges)):
                a, b = ranges[i], ranges[j]
                if a[0] <= b[1] and b[0] <= a[1]:
                    overlap = True

    inv.append(("timecard_items_approved_and_billable", _all(c_status)))
    inv.append(("timecard_rate_is_role_rate", _all(c_rate)))
    inv.append(("timecard_amount_is_hours_times_rate", _all(c_amt)))
    inv.append(("timecard_hours_match_work_dates", _all(c_hours)))
    inv.append(("timecard_work_in_term_and_billed_after_work", _all(c_range)))
    inv.append(("timecard_hours_billed_once", _b(not overlap)))

    # ---- totals, cap, and top-ups -----------------------------------------
    tc_sum = 0
    for _, it, _ in tc_items:
        tc_sum += _int(it.get("amount")) or 0
    tp_sum = 0
    for _, it, _ in topup_items:
        tp_sum += _int(it.get("amount")) or 0
    total = tc_sum + tp_sum

    topup_nonneg = [_b((_int(it.get("amount")) or 0) >= 0 and _int(it.get("amount")) is not None)
                    for _, it, _ in topup_items]
    inv.append(("fee_amounts_nonnegative", _all(c_nonneg + topup_nonneg)))
    inv.append(("not_to_exceed_cap", _le(total, NOT_TO_EXCEED_CENTS)))

    topup_months_ok = True
    for _, it, d in topup_items:
        if d is None or _month(d) not in TERM_MONTHS:
            topup_months_ok = False
    inv.append(("minimum_topup_dated_in_term_months", _b(topup_months_ok)))

    cum = 0
    for m in TERM_MONTHS:
        if m > as_month:
            break
        H = 0
        for _, it, d in tc_items:
            if d is not None and _month(d) == m:
                H += _int(it.get("amount")) or 0
        A = 0
        for _, it, d in topup_items:
            if d is not None and _month(d) == m:
                A += _int(it.get("amount")) or 0
        remaining = NOT_TO_EXCEED_CENTS - cum - H
        expected = max(0, min(MONTHLY_MINIMUM_CENTS - H, remaining))
        inv.append((f"monthly_minimum_{m}", _eq(A, expected)))
        cum += H + expected

    # ---- omitted approved hours -------------------------------------------
    U4 = 0
    u_bad = False
    for tid, tc in timecards.items():
        if not (tc.get("status") == "Approved" and tc.get("billable") is True):
            continue
        role_rate = _role_rate(assignments.get(tc.get("assignment")))
        ws = _date(tc.get("week_start"))
        vals = _week_vals(tc)
        if role_rate is None or ws is None or vals is None:
            u_bad = True
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            h = vals[i]
            if h <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                continue
            covered = any(wf <= d <= wt for (wf, wt) in tc_ranges.get(tid, []))
            if not covered:
                U4 += h * role_rate

    rem4 = (NOT_TO_EXCEED_CENTS - total) * 4
    u_expr = z3.Or(z3.IntVal(U4) == 0, z3.IntVal(rem4) < z3.IntVal(U4))
    inv.append(("approved_hours_invoiced_through_as_of", z3.And(_b(not u_bad), u_expr)))
    if U4 > 0 and 0 < rem4 < U4:
        unknown.append("approved hours exceed remaining not-to-exceed headroom; "
                       "the split of a partial invoice across days is not specified")

    # ---- recognition -------------------------------------------------------
    rec_src_ok, rec_ref, rev_ok, new_period = [], [], [], []
    rec_tc, rec_tp = {}, {}
    net = 0
    rec_amts_ok = True
    rev_count = {}
    for r, is_new in recs:
        src = r.get("source")
        if not isinstance(src, dict):
            rec_src_ok.append(z3.BoolVal(False))
            rec_amts_ok = rec_amts_ok and True
            continue
        stype = src.get("type")
        rec_src_ok.append(_b(stype in ALLOWED_REC_SOURCES))
        amt = _int(r.get("amount"))
        period = r.get("period")
        if amt is None:
            rec_amts_ok = False
            continue
        net += amt
        if is_new:
            new_period.append(_b(period == as_month))

        if stype in ("timecard", "minimum_topup"):
            E = src.get("billing_event")
            ev = ev_by_id.get(E)
            if ev is None:
                rec_ref.append(z3.BoolVal(False))
                continue
            d = ev_date.get(E)
            if stype == "timecard":
                has = any(eid == E for eid, _, _ in tc_items)
                rec_tc[E] = rec_tc.get(E, 0) + amt
            else:
                has = any(eid == E for eid, _, _ in topup_items)
                rec_tp[E] = rec_tp.get(E, 0) + amt
            rec_ref.append(_b(has and d is not None and period == _month(d)))
        elif stype == "reversal":
            ref = src.get("reverses")
            orig = rec_by_id.get(ref)
            ok = False
            if orig is not None and isinstance(orig.get("source"), dict):
                otype = orig["source"].get("type")
                oamt = _int(orig.get("amount"))
                reason = src.get("reason")
                ok = (otype in ("timecard", "minimum_topup") and oamt is not None
                      and amt == -oamt and isinstance(reason, str) and reason.strip() != "")
                rev_count[ref] = rev_count.get(ref, 0) + 1
                if otype == "timecard":
                    E = orig["source"].get("billing_event")
                    rec_tc[E] = rec_tc.get(E, 0) + amt
                elif otype == "minimum_topup":
                    E = orig["source"].get("billing_event")
                    rec_tp[E] = rec_tp.get(E, 0) + amt
            rev_ok.append(_b(ok))

    rev_once = all(c <= 1 for c in rev_count.values())

    for eid in ev_by_id:
        billed_tc = sum((_int(it.get("amount")) or 0) for e_id, it, _ in tc_items if e_id == eid)
        billed_tp = sum((_int(it.get("amount")) or 0) for e_id, it, _ in topup_items if e_id == eid)
        inv.append((f"recognized_matches_invoice_{eid}",
                    _all([_eq(rec_tc.get(eid, 0), billed_tc),
                          _eq(rec_tp.get(eid, 0), billed_tp)])))

    inv.append(("recognition_sources_allowed", _all(rec_src_ok)))
    inv.append(("recognition_amounts_are_integers", _b(rec_amts_ok)))
    inv.append(("recognition_matches_invoiced_event", _all(rec_ref)))
    inv.append(("reversals_valid_and_single", z3.And(_all(rev_ok), _b(rev_once))))
    inv.append(("new_recognition_in_action_month", _all(new_period)))
    inv.append(("recognized_equals_billed_total", _eq(net, total)))
    inv.append(("recognition_within_transaction_price", _le(net, NOT_TO_EXCEED_CENTS)))

    return {"invariants": inv, "unknown": unknown}
