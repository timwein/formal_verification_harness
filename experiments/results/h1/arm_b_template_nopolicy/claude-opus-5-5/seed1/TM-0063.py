import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) Integration Platform Build-out,
# Northlake Consulting Group, LLC -> Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Marlowe & Tate Retail Group, Inc."
AGREEMENT_DATE = datetime.date(2026, 6, 12)
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)

# Hourly rates in cents per hour, by role (SOW).
BASE_RATES = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}

# Not-to-exceed on hourly fees, in cents. Never raised by a change order.
NTE_CENTS = 83200000

# Change Order No. 1: signed 2027-01-15, effective 2027-01-16.
# Adds a Senior Consultant rate for work performed on or after the effective date.
CO1_SIGNED = datetime.date(2027, 1, 15)
CO1_EFFECTIVE = datetime.date(2027, 1, 16)
CO1_ROLE = "Senior Consultant"
CO1_RATE = 22000

# Only time can be billed on this contract. Revenue is recognised under the
# right-to-invoice practical expedient, and earlier lines can be reversed.
ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    """Parse a YYYY-MM-DD date. Return None if the value is not a valid date."""
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    """Return x if it is a plain integer (not a bool), otherwise None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def rate_on(role, day):
    """Hourly rate in cents for a role on a work date, or None if no rate applies."""
    if not isinstance(role, str) or day is None:
        return None
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == CO1_ROLE and day >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    add("action as_of is a valid date", as_of is not None)
    if as_of is None:
        as_of_eff = datetime.date(1900, 1, 1)
    else:
        as_of_eff = as_of
    as_of_period = "%04d-%02d" % (as_of_eff.year, as_of_eff.month)
    as_of_month_end = (as_of is not None and
                       as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])

    # ---------------------------------------------------------------- history
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assignments:
            assignments[aid] = a

    timecards = {}
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        tid = tc.get("id")
        if isinstance(tid, str) and tid not in timecards:
            timecards[tid] = tc

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if isinstance(r, str) else None

    def tc_days(tc):
        """Return {date: hours_q} for the seven days of a timecard week."""
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        out = {}
        if ws is None or not isinstance(hrs, list):
            return out
        for k in range(min(7, len(hrs))):
            h = _i(hrs[k])
            if h is None:
                h = 0
            out[ws + datetime.timedelta(days=k)] = h
        return out

    def tc_billable(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    # ---------------------------------------------------------------- ledger
    led_events = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    led_recs = [_dct(r) for r in _lst(ledger.get("recognition"))]
    post_events = [_dct(e) for e in _lst(post.get("billing_events"))]
    post_recs = [_dct(r) for r in _lst(post.get("recognition"))]

    def item_days(it):
        """Return (timecard id, date) pairs for the days covered by an item.

        Days are clipped to the timecard's own week.
        """
        tid = it.get("timecard")
        tc = timecards.get(tid)
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        if tc is None or wf is None or wt is None:
            return []
        days = tc_days(tc)
        return [(tid, d) for d in sorted(days) if wf <= d <= wt]

    def amt(it):
        a = _i(it.get("amount"))
        return a if a is not None else 0

    # Cumulative time billing and day coverage from the existing ledger.
    covered = set()
    led_tc_amounts = []
    for e in led_events:
        for it in _lst(e.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                led_tc_amounts.append(amt(it))
                for key in item_days(it):
                    covered.add(key)

    post_tc_amounts = []
    for e in post_events:
        for it in _lst(e.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                post_tc_amounts.append(amt(it))

    cum_after_val = sum(led_tc_amounts) + sum(post_tc_amounts)
    cum_after = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in led_tc_amounts + post_tc_amounts])
    add("hourly fees within NTE $832,000", cum_after <= z3.IntVal(NTE_CENTS))

    # ------------------------------------------------------- billing events
    led_event_ids = set(e.get("id") for e in led_events)
    seen_post_ids = set()
    for ei, e in enumerate(post_events):
        eid = e.get("id")
        tag = "BE %s" % (eid if isinstance(eid, str) else "#%d" % ei)
        add(tag + ": unique id",
            isinstance(eid, str) and eid not in led_event_ids and eid not in seen_post_ids)
        seen_post_ids.add(eid)
        ed = _d(e.get("date"))
        add(tag + ": dated on posting date", ed is not None and as_of is not None and ed == as_of)
        add(tag + ": invoiced on last day of month", as_of_month_end)
        items = _lst(e.get("items"))
        add(tag + ": has items", len(items) > 0)

        for k, it in enumerate(items):
            it = _dct(it)
            itag = "%s item %d" % (tag, k)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                add(itag + ": category allowed on T&M contract", False)
                continue

            tid = it.get("timecard")
            tc = timecards.get(tid) if isinstance(tid, str) else None
            add(itag + ": timecard exists", tc is not None)
            if tc is None:
                continue
            add(itag + ": timecard approved and billable", tc_billable(tc))
            role = tc_role(tc)
            add(itag + ": assignment/role exists", role is not None)

            ws = _d(tc.get("week_start"))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            range_ok = (ws is not None and wf is not None and wt is not None and
                        ws <= wf <= wt <= ws + datetime.timedelta(days=6))
            add(itag + ": work range within timecard week", range_ok)
            add(itag + ": work not after posting date",
                wt is not None and wt <= as_of_eff)
            if not range_ok:
                continue

            days = tc_days(tc)
            in_range = [(d, h) for d, h in sorted(days.items()) if wf <= d <= wt]
            worked = [(d, h) for d, h in in_range if h > 0]
            range_sum = sum(h for _, h in in_range)

            add(itag + ": work within Term",
                all(TERM_START <= d <= TERM_END for d, _ in worked))

            rate = _i(it.get("rate"))
            hq = _i(it.get("hours_q"))
            a = _i(it.get("amount"))
            add(itag + ": numeric fields are integers",
                rate is not None and hq is not None and a is not None)
            if rate is None or hq is None or a is None:
                continue

            rate_conds = []
            for d, _ in worked:
                r = rate_on(role, d)
                if r is None:
                    rate_conds.append(z3.BoolVal(False))
                else:
                    rate_conds.append(z3.IntVal(rate) == z3.IntVal(r))
            add(itag + ": contract rate for role on work date",
                z3.And([z3.BoolVal(len(worked) > 0)] + rate_conds))

            # Hours must match the timecard. A shortfall is allowed only for the
            # item that reaches the NTE, where not even one more quarter hour fits.
            cap_hit = (z3.IntVal(4) * cum_after + z3.IntVal(rate) >
                       z3.IntVal(4 * NTE_CENTS))
            add(itag + ": hours match timecard",
                z3.And(z3.IntVal(hq) > 0,
                       z3.IntVal(hq) <= z3.IntVal(range_sum),
                       z3.Or(z3.IntVal(hq) == z3.IntVal(range_sum), cap_hit)))
            add(itag + ": amount = hours x rate",
                z3.IntVal(4) * z3.IntVal(a) == z3.IntVal(hq) * z3.IntVal(rate))

            keys = [(tid, d) for d, h in worked]
            dup = any(key in covered for key in keys)
            add(itag + ": time not already invoiced", not dup)
            for key in item_days(it):
                covered.add(key)

    # ------------------------------------- completeness of time invoicing
    unbilled_rates = []
    for tid, tc in timecards.items():
        if not tc_billable(tc):
            continue
        role = tc_role(tc)
        if role is None:
            continue
        for d, h in tc_days(tc).items():
            if h <= 0 or d > as_of_eff or not (TERM_START <= d <= TERM_END):
                continue
            r = rate_on(role, d)
            if r is None:
                continue
            if (tid, d) not in covered:
                unbilled_rates.append(r)
    if unbilled_rates:
        mr = min(unbilled_rates)
        add("all approved billable hours invoiced (unless NTE reached)",
            z3.IntVal(4) * cum_after + z3.IntVal(mr) > z3.IntVal(4 * NTE_CENTS))
    else:
        add("all approved billable hours invoiced (unless NTE reached)", True)

    # ----------------------------------------------------------- recognition
    all_events = {}
    for e in led_events + post_events:
        eid = e.get("id")
        if isinstance(eid, str) and eid not in all_events:
            all_events[eid] = e

    def event_tc_total(e):
        return sum(amt(_dct(it)) for it in _lst(e.get("items"))
                   if _dct(it).get("category") == "Timecard")

    lines_by_id = {}
    for r in led_recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in lines_by_id:
            lines_by_id[rid] = r

    led_rec_ids = set(r.get("id") for r in led_recs)
    seen_rec = set()
    reversal_counts = {}
    for r in led_recs:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            reversal_counts[src.get("reverses")] = reversal_counts.get(src.get("reverses"), 0) + 1

    for ri, r in enumerate(post_recs):
        rid = r.get("id")
        tag = "RT %s" % (rid if isinstance(rid, str) else "#%d" % ri)
        add(tag + ": unique id",
            isinstance(rid, str) and rid not in led_rec_ids and rid not in seen_rec)
        seen_rec.add(rid)
        add(tag + ": period is posting month", r.get("period") == as_of_period)
        a = _i(r.get("amount"))
        add(tag + ": amount is integer", a is not None)
        if a is None:
            a = 0
        src = _dct(r.get("source"))
        st = src.get("type")
        if st not in ALLOWED_REC_SOURCES:
            add(tag + ": revenue source allowed on T&M contract", False)
        elif st == "timecard":
            be = src.get("billing_event")
            e = all_events.get(be) if isinstance(be, str) else None
            add(tag + ": billing event exists", e is not None)
            if e is not None:
                ed = _d(e.get("date"))
                add(tag + ": billing event not after posting date",
                    ed is not None and ed <= as_of_eff)
                add(tag + ": revenue equals time invoiced",
                    z3.IntVal(a) == z3.IntVal(event_tc_total(e)))
        else:  # reversal
            target = src.get("reverses")
            orig = lines_by_id.get(target) if isinstance(target, str) else None
            add(tag + ": reversed line exists", orig is not None)
            reason = src.get("reason")
            add(tag + ": reversal has reason", isinstance(reason, str) and reason.strip() != "")
            if orig is not None:
                oa = _i(orig.get("amount"))
                add(tag + ": reversal negates original",
                    oa is not None and z3.IntVal(a) == z3.IntVal(-oa))
                add(tag + ": original is not a reversal",
                    _dct(orig.get("source")).get("type") != "reversal")
            reversal_counts[target] = reversal_counts.get(target, 0) + 1
            add(tag + ": line not reversed twice", reversal_counts.get(target, 0) <= 1)
        if isinstance(rid, str) and rid not in lines_by_id:
            lines_by_id[rid] = r

    # Net revenue per billing event must equal the time invoiced on it
    # (right-to-invoice practical expedient), so nothing is missing or doubled.
    all_lines = led_recs + post_recs
    net = {}
    for r in all_lines:
        src = _dct(r.get("source"))
        a = _i(r.get("amount"))
        if a is None:
            continue
        if src.get("type") == "timecard":
            be = src.get("billing_event")
            net.setdefault(be, []).append(a)
        elif src.get("type") == "reversal":
            orig = lines_by_id.get(src.get("reverses"))
            if orig is not None:
                osrc = _dct(orig.get("source"))
                if osrc.get("type") == "timecard":
                    net.setdefault(osrc.get("billing_event"), []).append(a)
    for eid, e in all_events.items():
        total = event_tc_total(e)
        parts = net.get(eid, [])
        if total == 0 and not parts:
            continue
        add("revenue recognised for %s equals time invoiced" % eid,
            z3.Sum([z3.IntVal(0)] + [z3.IntVal(p) for p in parts]) == z3.IntVal(total))

    # Total revenue cannot exceed the NTE-capped transaction price.
    all_amounts = [_i(r.get("amount")) for r in all_lines]
    all_amounts = [x for x in all_amounts if x is not None]
    add("cumulative revenue within NTE",
        z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in all_amounts]) <= z3.IntVal(NTE_CENTS))

    return {"invariants": inv, "unknown": unknown}
