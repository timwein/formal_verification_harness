import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program (T&M SOW dated 2025-11-17)
# Provider: Halcyon Wharf Partners, LLC; Client: Tidewater Plains Credit Union
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)

# Rates are cents per hour.
RATES = {
    "Solution Architect": 24500,
    "Senior Consultant": 22500,
    "QA Analyst": 12500,
}

# Not-to-Exceed amounts in cents, each applying from its effective date.
NTE_SCHEDULE = [
    (datetime.date(2025, 11, 17), 26700000),  # SOW
    (datetime.date(2026, 1, 22), 34600000),   # CO1
    (datetime.date(2026, 2, 24), 41300000),   # CO2
    (datetime.date(2026, 3, 16), 47200000),   # CO3
]

MONTHLY_MINIMUM = 4750000  # $47,500 in cents


def _term_months():
    months = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        months.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


TERM_MONTHS = _term_months()


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _amt(x):
    v = _int(x)
    return v if v is not None else 0


def _S(vals):
    vs = [z3.IntVal(v) for v in vals]
    if not vs:
        return z3.IntVal(0)
    if len(vs) == 1:
        return vs[0]
    return z3.Sum(vs)


def _nte_at(d):
    val = 0
    for eff, amt in NTE_SCHEDULE:
        if d >= eff:
            val = amt
    return val


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, z3.BoolRef):
            inv.append((name, cond))
        else:
            inv.append((name, z3.BoolVal(bool(cond))))

    try:
        history = _dct(history)
        ledger = _dct(ledger)
        action = _dct(action)

        as_of = _pd(action.get("as_of"))
        if as_of is None:
            add("action has a valid as_of date", False)
            return {"invariants": inv, "unknown": unknown}
        month_key = as_of.strftime("%Y-%m")
        last_day = calendar.monthrange(as_of.year, as_of.month)[1]
        add("posting is made on the last day of a month", as_of.day == last_day)

        post = _dct(action.get("post"))
        new_events = [e for e in _lst(post.get("billing_events"))]
        new_rec = [r for r in _lst(post.get("recognition"))]
        old_events = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
        old_rec = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]

        # ---------------- history ----------------
        roles = {}
        for a in _lst(history.get("assignments")):
            if isinstance(a, dict) and a.get("id") is not None and a.get("id") not in roles:
                roles[a.get("id")] = a.get("role")

        timecards = {}
        for t in _lst(history.get("timecards")):
            if isinstance(t, dict) and t.get("id") is not None and t.get("id") not in timecards:
                timecards[t.get("id")] = t

        def tc_role(tc):
            return roles.get(tc.get("assignment"))

        eligible = {}  # tc id -> {date: hours_q}
        for tid, tc in timecards.items():
            ws = _pd(tc.get("week_start"))
            hrs = tc.get("hours_q")
            if ws is None or not isinstance(hrs, list):
                continue
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            if tc_role(tc) not in RATES:
                continue
            days = {}
            for i, h in enumerate(hrs[:7]):
                hv = _int(h)
                if hv is None or hv <= 0:
                    continue
                d = ws + datetime.timedelta(days=i)
                if TERM_START <= d <= TERM_END and d <= as_of:
                    days[d] = hv
            if days:
                eligible[tid] = days

        def elig_total(tid):
            return sum(eligible.get(tid, {}).values())

        def elig_range(tid, d1, d2):
            return sum(h for d, h in eligible.get(tid, {}).items() if d1 <= d <= d2)

        # ---------------- billing events ----------------
        old_event_ids = set()
        for e in old_events:
            old_event_ids.add(e.get("id"))
        all_events = {}
        for e in old_events:
            if e.get("id") not in all_events:
                all_events[e.get("id")] = e

        seen_new = set()
        for idx, e in enumerate(new_events):
            if not isinstance(e, dict):
                add("billing event %d is well formed" % idx, False)
                continue
            eid = e.get("id")
            add("billing event %s has a unique id" % eid,
                eid is not None and eid not in old_event_ids and eid not in seen_new)
            seen_new.add(eid)
            if eid not in all_events:
                all_events[eid] = e
            ed = _pd(e.get("date"))
            add("billing event %s is dated on the posting date" % eid, ed is not None and ed == as_of)
            items = e.get("items")
            add("billing event %s has items" % eid, isinstance(items, list) and len(items) > 0)
            for j, it in enumerate(_lst(items)):
                nm = "%s item %d" % (eid, j)
                if not isinstance(it, dict):
                    add(nm + " is well formed", False)
                    continue
                cat = it.get("category")
                if cat == "Timecard":
                    tid = it.get("timecard")
                    tc = timecards.get(tid)
                    if tc is None:
                        add(nm + " references a known timecard", False)
                        continue
                    role = tc_role(tc)
                    rate_ok = role in RATES
                    add(nm + " role has a contract rate", rate_ok)
                    add(nm + " timecard is approved and billable",
                        tc.get("status") == "Approved" and tc.get("billable") is True)
                    r = _int(it.get("rate"))
                    h = _int(it.get("hours_q"))
                    a = _int(it.get("amount"))
                    if rate_ok:
                        add(nm + " rate equals contract rate for " + str(role),
                            z3.IntVal(r if r is not None else -1) == z3.IntVal(RATES[role]))
                    add(nm + " hours are positive", h is not None and h > 0)
                    if r is not None and h is not None and a is not None:
                        add(nm + " amount equals hours times rate",
                            z3.IntVal(4) * z3.IntVal(a) == z3.IntVal(h) * z3.IntVal(r))
                    else:
                        add(nm + " amount equals hours times rate", False)
                    wf = _pd(it.get("work_from"))
                    wt = _pd(it.get("work_to"))
                    ws = _pd(tc.get("week_start"))
                    if wf is None or wt is None or ws is None:
                        add(nm + " has a valid work range", False)
                        continue
                    add(nm + " work range lies within the timecard week",
                        wf <= wt and ws <= wf and wt <= ws + datetime.timedelta(days=6))
                    add(nm + " work is within the Term and not after the invoice date",
                        TERM_START <= wf and wt <= TERM_END and (ed is None or wt <= ed))
                    add(nm + " hours do not exceed approved hours in the range",
                        z3.IntVal(h if h is not None else 0) <= z3.IntVal(elig_range(tid, wf, wt)))
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                    a = _int(it.get("amount"))
                    add(nm + " minimum top-up amount is positive", a is not None and a > 0)
                else:
                    add(nm + " is a charge this contract allows", False)

        def ev_date(e):
            return _pd(e.get("date")) if isinstance(e, dict) else None

        def ev_items(e):
            return [it for it in _lst(e.get("items")) if isinstance(it, dict)] if isinstance(e, dict) else []

        def is_tc(it):
            return it.get("category") == "Timecard"

        def is_topup(it):
            return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup"

        all_event_list = old_events + [e for e in new_events if isinstance(e, dict)]

        # per-timecard total billed hours
        billed_tc = {}
        touched = set()
        for e in all_event_list:
            for it in ev_items(e):
                if is_tc(it):
                    tid = it.get("timecard")
                    billed_tc.setdefault(tid, []).append(_amt(it.get("hours_q")))
        for e in new_events:
            for it in ev_items(e):
                if is_tc(it):
                    touched.add(it.get("timecard"))
        for tid in sorted(touched, key=str):
            add("timecard %s not billed beyond its approved hours (no duplicates)" % tid,
                _S(billed_tc.get(tid, [])) <= z3.IntVal(elig_total(tid)))

        # NTE
        nte = _nte_at(as_of)
        prior_amounts = [_amt(it.get("amount")) for e in old_events for it in ev_items(e)]
        new_hourly = [_amt(it.get("amount")) for e in new_events for it in ev_items(e) if is_tc(it)]
        new_topup = [_amt(it.get("amount")) for e in new_events for it in ev_items(e) if is_topup(it)]
        new_other = [_amt(it.get("amount")) for e in new_events for it in ev_items(e)
                     if not is_tc(it) and not is_topup(it)]
        add("cumulative invoicing within the Not-to-Exceed amount in force",
            _S(prior_amounts) + _S(new_hourly) + _S(new_topup) + _S(new_other) <= z3.IntVal(nte))

        # omission of approved hours (only cap may leave them unbilled)
        cum_after_hourly = _S(prior_amounts) + _S(new_hourly)
        for tid in sorted(eligible.keys(), key=str):
            unbilled = elig_total(tid) - sum(billed_tc.get(tid, []))
            if unbilled > 0:
                rate = RATES[tc_role(timecards[tid])]
                add("approved billable hours on %s invoiced unless the NTE prevents it" % tid,
                    z3.IntVal(4) * (z3.IntVal(nte) - cum_after_hourly) < z3.IntVal(rate))

        # Monthly minimum
        hourly_m = 0
        topup_m_vals = []
        billed_excl_topup_m = 0
        for e in all_event_list:
            d = ev_date(e)
            in_m = d is not None and d.strftime("%Y-%m") == month_key
            for it in ev_items(e):
                a = _amt(it.get("amount"))
                if in_m and is_topup(it):
                    topup_m_vals.append(a)
                else:
                    billed_excl_topup_m += a
                if in_m and is_tc(it):
                    hourly_m += a
        if month_key in TERM_MONTHS:
            required = max(0, min(MONTHLY_MINIMUM - hourly_m, nte - billed_excl_topup_m))
        else:
            required = 0
        add("monthly minimum top-up for %s equals the shortfall limited by the NTE" % month_key,
            _S(topup_m_vals) == z3.IntVal(required))

        # ---------------- recognition ----------------
        old_rec_by_id = {}
        for r in old_rec:
            if r.get("id") not in old_rec_by_id:
                old_rec_by_id[r.get("id")] = r
        all_rec = old_rec + [r for r in new_rec if isinstance(r, dict)]

        affected = set(e.get("id") for e in new_events if isinstance(e, dict))
        seen_rec = set()
        for idx, r in enumerate(new_rec):
            if not isinstance(r, dict):
                add("recognition line %d is well formed" % idx, False)
                continue
            rid = r.get("id")
            nm = "recognition %s" % rid
            add(nm + " has a unique id", rid is not None and rid not in old_rec_by_id and rid not in seen_rec)
            seen_rec.add(rid)
            a = _int(r.get("amount"))
            add(nm + " is recognised in the posting month", r.get("period") == month_key)
            src = _dct(r.get("source"))
            st = src.get("type")
            if st in ("timecard", "minimum_topup"):
                add(nm + " amount is positive", a is not None and a > 0)
                be = all_events.get(src.get("billing_event"))
                if be is None:
                    add(nm + " references a known billing event", False)
                    continue
                affected.add(be.get("id"))
                d = ev_date(be)
                add(nm + " is recognised in the month invoiced",
                    d is not None and d.strftime("%Y-%m") == r.get("period"))
                pred = is_tc if st == "timecard" else is_topup
                add(nm + " billing event has matching items", any(pred(it) for it in ev_items(be)))
            elif st == "reversal":
                tgt = old_rec_by_id.get(src.get("reverses"))
                if tgt is None:
                    add(nm + " reverses a known line", False)
                    continue
                tsrc = _dct(tgt.get("source"))
                add(nm + " does not reverse a reversal", tsrc.get("type") != "reversal")
                add(nm + " has a reason", bool(src.get("reason")))
                add(nm + " exactly negates the reversed line",
                    a is not None and a == -_amt(tgt.get("amount")))
                cnt = sum(1 for x in all_rec
                          if _dct(x.get("source")).get("type") == "reversal"
                          and _dct(x.get("source")).get("reverses") == tgt.get("id"))
                add(nm + " line is reversed only once", cnt <= 1)
                if tsrc.get("billing_event") is not None:
                    affected.add(tsrc.get("billing_event"))
            else:
                add(nm + " source type is allowed by this contract", False)

        def net_for(eid, kind):
            vals = []
            for x in all_rec:
                s = _dct(x.get("source"))
                if s.get("type") == kind and s.get("billing_event") == eid:
                    vals.append(_amt(x.get("amount")))
                    for y in all_rec:
                        sy = _dct(y.get("source"))
                        if sy.get("type") == "reversal" and sy.get("reverses") == x.get("id") \
                                and x.get("id") is not None:
                            vals.append(_amt(y.get("amount")))
            return vals

        for eid in sorted(affected, key=str):
            be = all_events.get(eid)
            if be is None:
                continue
            tc_billed = [_amt(it.get("amount")) for it in ev_items(be) if is_tc(it)]
            tu_billed = [_amt(it.get("amount")) for it in ev_items(be) if is_topup(it)]
            add("revenue for time on %s equals amount invoiced" % eid,
                _S(net_for(eid, "timecard")) == _S(tc_billed))
            add("revenue for minimum top-up on %s equals amount invoiced" % eid,
                _S(net_for(eid, "minimum_topup")) == _S(tu_billed))

        total_billed = [_amt(it.get("amount")) for e in all_event_list for it in ev_items(e)]
        total_rec = [_amt(x.get("amount")) for x in all_rec]
        add("cumulative revenue does not exceed cumulative invoicing",
            _S(total_rec) <= _S(total_billed))
        add("cumulative revenue within the Not-to-Exceed amount",
            _S(total_rec) <= z3.IntVal(nte))

    except Exception:
        add("posting could be evaluated", False)

    return {"invariants": inv, "unknown": unknown}
