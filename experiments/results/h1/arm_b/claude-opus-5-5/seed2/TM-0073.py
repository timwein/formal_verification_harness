import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program
# Halcyon Wharf Partners, LLC (Provider) / Tidewater Plains Credit Union (Client)
# Statement of Work (Time and Materials), Agreement Date 2025-11-17
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Tidewater Plains Credit Union"
AGREEMENT_DATE = datetime.date(2025, 11, 17)
TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)

# Hourly rates in cents per hour, by role.
RATES = {
    "Solution Architect": 24500,
    "Senior Consultant": 22500,
    "QA Analyst": 12500,
}

# Not-to-Exceed amount in cents: (effective date, amount).
# Each Change Order applies only from its effective date.
NTE_SCHEDULE = [
    (AGREEMENT_DATE, 26700000),               # SOW: $267,000
    (datetime.date(2026, 1, 22), 34600000),   # CO1: $346,000
    (datetime.date(2026, 2, 24), 41300000),   # CO2: $413,000
    (datetime.date(2026, 3, 16), 47200000),   # CO3: $472,000
]

MONTHLY_MINIMUM = 4750000                     # $47,500 of hourly fees per month in Term

ALLOWED_RT_TYPES = ("timecard", "minimum_topup", "reversal")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _g(d, k):
    """Field lookup that tolerates non-dict records."""
    if isinstance(d, dict):
        return d.get(k)
    return None


def _toi(x):
    """Return x if it is a genuine int (not bool), else None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _pd(s):
    """Parse a YYYY-MM-DD string, or return None."""
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _I(v):
    return z3.IntVal(int(v))


def _S(vals):
    """Z3 sum of integer values; zero for an empty list."""
    vals = [_I(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


def _mkey(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_in_term(y, m):
    first = datetime.date(y, m, 1)
    last = datetime.date(y, m, calendar.monthrange(y, m)[1])
    return first <= TERM_END and last >= TERM_START


def _nte_at(d):
    val = NTE_SCHEDULE[0][1]
    for eff, amt in NTE_SCHEDULE:
        if d >= eff:
            val = amt
    return val


def _tc_hours(tc):
    """Return the timecard's 7 daily quarter-hour values, or None if malformed."""
    h = _g(tc, "hours_q")
    if not isinstance(h, list) or len(h) != 7:
        return None
    out = []
    for x in h:
        xi = _toi(x)
        if xi is None or xi < 0:
            return None
        out.append(xi)
    return out


def _range_info(tc, wf, wt, as_of):
    """Hours in [wf, wt] on the timecard week, and hours in that range that
    fall outside the billable window (outside Term, or after as_of)."""
    ws = _pd(_g(tc, "week_start"))
    hrs = _tc_hours(tc)
    if ws is None or hrs is None or wf is None or wt is None:
        return None
    rng = 0
    outside = 0
    for i in range(7):
        d = ws + datetime.timedelta(days=i)
        if wf <= d <= wt:
            rng += hrs[i]
            if d < TERM_START or d > TERM_END or d > as_of:
                outside += hrs[i]
    return ws, rng, outside


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    inv = []
    unknown = []
    F = z3.BoolVal(False)

    as_of = _pd(_g(action, "as_of"))
    if as_of is None:
        return {"invariants": [("action as_of is a valid date", F)],
                "unknown": []}

    # Postings are made at a month end and cover that month.
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting date is a month end",
                _I(as_of.day) == _I(last_day)))

    mkey = _mkey(as_of)
    nte = _nte_at(as_of)

    post = _g(action, "post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = _g(d, k)
        return v if isinstance(v, list) else []

    new_bes = _lst(post, "billing_events")
    new_rts = _lst(post, "recognition")
    led_bes = _lst(ledger, "billing_events")
    led_rts = _lst(ledger, "recognition")

    # Only facts dated on or before as_of.
    hist = history if isinstance(history, dict) else {}
    assignments = {}
    for a in _lst(hist, "assignments"):
        aid = _g(a, "id")
        if isinstance(aid, str):
            assignments[aid] = a
    timecards = {}
    for tc in _lst(hist, "timecards"):
        tid = _g(tc, "id")
        ws = _pd(_g(tc, "week_start"))
        if isinstance(tid, str) and ws is not None and ws <= as_of:
            timecards[tid] = tc

    def _role_rate(tc):
        a = assignments.get(_g(tc, "assignment"))
        if a is None:
            return None
        role = _g(a, "role")
        if not isinstance(role, str):
            return None
        return RATES.get(role)

    # ---- unique ids -------------------------------------------------------
    be_ids = [_g(b, "id") for b in led_bes + new_bes]
    rt_ids = [_g(r, "id") for r in led_rts + new_rts]
    be_dup = len(be_ids) - len(set(x for x in be_ids if isinstance(x, str)))
    rt_dup = len(rt_ids) - len(set(x for x in rt_ids if isinstance(x, str)))
    inv.append(("billing event ids are unique and present", _I(be_dup) == 0))
    inv.append(("recognition line ids are unique and present", _I(rt_dup) == 0))

    # ---- first pass: aggregate billing across ledger + post ---------------
    billed_all = []        # every billed amount counting toward the NTE
    hourly_month = []      # timecard fees invoiced in this month
    topup_month = []       # minimum top-ups invoiced in this month
    tc_billed = {}         # timecard id -> list of billed quarter-hours
    tc_items = []          # (tcid, wf, wt, partial, is_new, key)
    new_tc_items = []      # (be_id, idx, item)
    new_topups = []        # (be_id, idx, item)
    bad_items = []         # names of malformed / disallowed new items

    all_bes = [(b, False) for b in led_bes] + [(b, True) for b in new_bes]
    for bi, (be, is_new) in enumerate(all_bes):
        be_id = _g(be, "id")
        bdate = _pd(_g(be, "date"))
        if is_new:
            inv.append(("billing event %s dated on the posting date" % be_id,
                        z3.BoolVal(bdate is not None and bdate == as_of)))
        in_month = bdate is not None and _mkey(bdate) == mkey
        items = _g(be, "items")
        if not isinstance(items, list):
            items = []
            if is_new:
                bad_items.append("billing event %s has an item list" % be_id)
        for idx, it in enumerate(items):
            cat = _g(it, "category")
            if cat == "Timecard":
                amt = _toi(_g(it, "amount"))
                hq = _toi(_g(it, "hours_q"))
                tcid = _g(it, "timecard")
                billed_all.append(amt if amt is not None else 0)
                if in_month:
                    hourly_month.append(amt if amt is not None else 0)
                if isinstance(tcid, str):
                    tc_billed.setdefault(tcid, []).append(hq if hq is not None else 0)
                wf = _pd(_g(it, "work_from"))
                wt = _pd(_g(it, "work_to"))
                partial = False
                tc = timecards.get(tcid) if isinstance(tcid, str) else None
                if tc is not None and hq is not None:
                    ri = _range_info(tc, wf, wt, as_of)
                    if ri is not None and hq < ri[1]:
                        partial = True
                tc_items.append((tcid, wf, wt, partial, is_new, (bi, idx)))
                if is_new:
                    new_tc_items.append((be_id, idx, it, (bi, idx)))
                    if amt is None or hq is None:
                        bad_items.append("timecard item %s/%d has integer amounts" % (be_id, idx))
            elif cat == "Miscellaneous Adjustment" and _g(it, "component") == "minimum_topup":
                amt = _toi(_g(it, "amount"))
                billed_all.append(amt if amt is not None else 0)
                if in_month:
                    topup_month.append(amt if amt is not None else 0)
                if is_new:
                    new_topups.append((be_id, idx, it))
                    if amt is None or amt <= 0:
                        bad_items.append("minimum top-up %s/%d has a positive integer amount" % (be_id, idx))
            else:
                if is_new:
                    bad_items.append("item %s/%d is of a kind this contract allows" % (be_id, idx))

    for name in bad_items:
        inv.append((name, F))

    cum_billed = _S(billed_all)
    room_after = _I(nte) - cum_billed

    # ---- Not-to-Exceed ----------------------------------------------------
    inv.append(("cumulative billing within Not-to-Exceed in effect on %s" % as_of.isoformat(),
                cum_billed <= _I(nte)))

    # ---- timecard item checks ---------------------------------------------
    for be_id, idx, it, key in new_tc_items:
        tag = "%s/%d" % (be_id, idx)
        tcid = _g(it, "timecard")
        tc = timecards.get(tcid) if isinstance(tcid, str) else None
        if tc is None:
            inv.append(("timecard item %s refers to a known timecard" % tag, F))
            continue
        rate_c = _role_rate(tc)
        if rate_c is None:
            inv.append(("timecard item %s has an assignment with a contract role" % tag, F))
            continue
        inv.append(("timecard item %s is approved and billable" % tag,
                    z3.BoolVal(_g(tc, "status") == "Approved" and _g(tc, "billable") is True)))
        wf = _pd(_g(it, "work_from"))
        wt = _pd(_g(it, "work_to"))
        ri = _range_info(tc, wf, wt, as_of)
        if ri is None:
            inv.append(("timecard item %s has a valid work range" % tag, F))
            continue
        ws, rng, outside = ri
        inv.append(("timecard item %s work range inside the timecard week" % tag,
                    z3.BoolVal(ws <= wf <= wt <= ws + datetime.timedelta(days=6))))
        inv.append(("timecard item %s bills only work in Term and on or before %s" % (tag, as_of.isoformat()),
                    _I(outside) == 0))
        hq = _toi(_g(it, "hours_q"))
        rate = _toi(_g(it, "rate"))
        amt = _toi(_g(it, "amount"))
        if hq is None or rate is None or amt is None:
            continue
        inv.append(("timecard item %s rate equals role rate" % tag, _I(rate) == _I(rate_c)))
        inv.append(("timecard item %s amount = hours x rate" % tag,
                    _I(amt) * 4 == _I(hq) * _I(rate_c)))
        inv.append(("timecard item %s hours positive" % tag, _I(hq) > 0))
        inv.append(("timecard item %s hours do not exceed hours worked in range" % tag,
                    _I(hq) <= _I(rng)))
        # Billing fewer hours than worked in the range is only allowed when
        # the Not-to-Exceed amount leaves no room for another quarter-hour.
        inv.append(("timecard item %s bills all hours in range unless capped by NTE" % tag,
                    z3.Or(_I(hq) == _I(rng), room_after * 4 < _I(rate_c))))

    # ---- no time invoiced twice -------------------------------------------
    for (tcid, wf, wt, partial, is_new, key) in tc_items:
        if not is_new:
            continue
        dup = 0
        for (tcid2, wf2, wt2, partial2, is_new2, key2) in tc_items:
            if key2 == key or tcid2 != tcid:
                continue
            if wf is None or wt is None or wf2 is None or wt2 is None:
                continue
            if wf <= wt2 and wf2 <= wt:
                if is_new2 or not partial2:
                    dup += 1
        inv.append(("timecard %s time not invoiced twice (item %s/%d)" % (tcid, key[0], key[1]),
                    _I(dup) == 0))

    # ---- billed hours vs. worked hours; completeness ----------------------
    window_end = min(TERM_END, as_of)
    touched = set(t[0] for t in tc_items if t[4] and isinstance(t[0], str))
    for tcid, tc in timecards.items():
        hrs = _tc_hours(tc)
        ws = _pd(_g(tc, "week_start"))
        if hrs is None or ws is None:
            continue
        E = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= window_end:
                E += hrs[i]
        B = tc_billed.get(tcid, [])
        if tcid in touched:
            inv.append(("timecard %s billed hours do not exceed hours worked" % tcid,
                        _S(B) <= _I(E)))
        eligible = (_g(tc, "status") == "Approved" and _g(tc, "billable") is True)
        rate_c = _role_rate(tc)
        if eligible and rate_c is not None:
            if E - sum(B) > 0:
                inv.append(("approved billable hours on timecard %s invoiced unless NTE reached" % tcid,
                            z3.Or(_I(E) - _S(B) <= 0, room_after * 4 < _I(rate_c))))

    # ---- monthly minimum --------------------------------------------------
    inv.append(("at most one minimum top-up for %s" % mkey,
                _I(len(topup_month)) <= 1))
    if _month_in_term(as_of.year, as_of.month):
        hourly = _S(hourly_month)
        other_cum = cum_billed - _S(topup_month)
        diff = z3.If(hourly < _I(MONTHLY_MINIMUM), _I(MONTHLY_MINIMUM) - hourly, _I(0))
        rem = _I(nte) - other_cum
        rem_pos = z3.If(rem > 0, rem, _I(0))
        required = z3.If(diff < rem_pos, diff, rem_pos)
        inv.append(("minimum top-up for %s equals shortfall below $47,500 limited by NTE" % mkey,
                    _S(topup_month) == required))
    else:
        inv.append(("no minimum top-up for %s (month outside Term)" % mkey,
                    _S(topup_month) == 0))

    # ---- recognition ------------------------------------------------------
    rt_by_id = {}
    for r in led_rts + new_rts:
        rid = _g(r, "id")
        if isinstance(rid, str) and rid not in rt_by_id:
            rt_by_id[rid] = r

    new_be_ids = set(_g(b, "id") for b in new_bes if isinstance(_g(b, "id"), str))
    rev_amounts = []
    for r in led_rts:
        a = _toi(_g(r, "amount"))
        rev_amounts.append(a if a is not None else 0)

    reversal_targets = {}
    for r in led_rts + new_rts:
        src = _g(r, "source")
        if _g(src, "type") == "reversal":
            t = _g(src, "reverses")
            if isinstance(t, str):
                reversal_targets[t] = reversal_targets.get(t, 0) + 1

    for r in new_rts:
        rid = _g(r, "id")
        amt = _toi(_g(r, "amount"))
        src = _g(r, "source")
        st = _g(src, "type")
        if amt is None:
            inv.append(("recognition %s has an integer amount" % rid, F))
            amt = 0
        rev_amounts.append(amt)
        inv.append(("recognition %s in period %s" % (rid, mkey),
                    z3.BoolVal(_g(r, "period") == mkey)))
        if st not in ALLOWED_RT_TYPES:
            inv.append(("recognition %s source type allowed by contract" % rid, F))
            continue
        if st in ("timecard", "minimum_topup"):
            inv.append(("recognition %s refers to an invoice posted now" % rid,
                        z3.BoolVal(_g(src, "billing_event") in new_be_ids)))
        elif st == "reversal":
            tgt_id = _g(src, "reverses")
            tgt = rt_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is None or tgt_id == rid:
                inv.append(("reversal %s refers to an earlier line" % rid, F))
                continue
            tamt = _toi(_g(tgt, "amount"))
            if tamt is None:
                inv.append(("reversal %s target has an integer amount" % rid, F))
                continue
            inv.append(("reversal %s does not reverse a reversal" % rid,
                        z3.BoolVal(_g(_g(tgt, "source"), "type") != "reversal")))
            inv.append(("reversal %s amount is the negative of the reversed line" % rid,
                        _I(amt) == -_I(tamt)))
            inv.append(("reversal %s line reversed only once" % rid,
                        _I(reversal_targets.get(tgt_id, 0)) <= 1))
            reason = _g(src, "reason")
            inv.append(("reversal %s has a stated reason" % rid,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))

    # Fees are earned when invoiced: each new invoice's timecard fees and
    # minimum top-up are recognised in full, once, in the invoice month.
    for be in new_bes:
        be_id = _g(be, "id")
        items = _g(be, "items")
        if not isinstance(items, list):
            items = []
        tc_amts = []
        tu_amts = []
        for it in items:
            cat = _g(it, "category")
            a = _toi(_g(it, "amount"))
            if cat == "Timecard":
                tc_amts.append(a if a is not None else 0)
            elif cat == "Miscellaneous Adjustment" and _g(it, "component") == "minimum_topup":
                tu_amts.append(a if a is not None else 0)
        for st, amts, label in (("timecard", tc_amts, "time fees"),
                                ("minimum_topup", tu_amts, "minimum top-up")):
            lines = [r for r in new_rts
                     if _g(_g(r, "source"), "type") == st
                     and _g(_g(r, "source"), "billing_event") == be_id]
            line_amts = [(_toi(_g(r, "amount")) or 0) for r in lines]
            if amts:
                inv.append(("%s of invoice %s recognised once in full" % (label, be_id),
                            z3.And(_I(len(lines)) == 1, _S(line_amts) == _S(amts))))
            else:
                inv.append(("no %s recognition for invoice %s without such items" % (label, be_id),
                            _I(len(lines)) == 0))

    # Cumulative revenue cannot exceed what has been invoiced / the NTE.
    cum_rev = _S(rev_amounts)
    inv.append(("cumulative revenue does not exceed cumulative billing",
                cum_rev <= cum_billed))
    inv.append(("cumulative revenue within Not-to-Exceed", cum_rev <= _I(nte)))

    return {"invariants": inv, "unknown": unknown}
