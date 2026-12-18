import z3
import datetime
import calendar

# Contract figures (SOW Exhibit A and Sections 3, 4, 5, 6, 7, 8).
_RATE_CARD_DOLLARS = {
    "Engagement Manager": 320,
    "Solution Architect": 290,
    "Developer": 205,
    "Senior Consultant": 195,
    "QA Analyst": 135,
}
_VOLUME_DISCOUNT_PCT = 5
_VOLUME_THRESHOLD_HOURS = 4240          # Section 7.1
_VOLUME_THRESHOLD_Q = _VOLUME_THRESHOLD_HOURS * 4
_NTE_CENTS = 1739000 * 100              # Exhibit A, Part 2
_TERM_START = datetime.date(2025, 9, 15)  # Section 3.1
_TERM_END = datetime.date(2026, 7, 13)    # Section 3.1
_ALLOWED_ITEM_CATEGORIES = {"Timecard"}   # Only hourly Services are billed (Sections 4, 5, 6)
_ALLOWED_RECOGNITION_TYPES = {"timecard", "reversal"}


def _disc_dollars(rate):
    # Section 7.1: rate less 5%, rounded down to a whole dollar.
    return (rate * (100 - _VOLUME_DISCOUNT_PCT)) // 100


_DISC_RATE_DOLLARS = {r: _disc_dollars(v) for r, v in _RATE_CARD_DOLLARS.items()}


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _E(x):
    if isinstance(x, z3.ExprRef):
        return x
    return z3.BoolVal(bool(x))


def _conj(exprs):
    if not exprs:
        return z3.BoolVal(True)
    if len(exprs) == 1:
        return exprs[0]
    return z3.And(*exprs)


def _evaluate(history, ledger, action):
    fails = {}

    def req(name, cond):
        fails.setdefault(name, []).append(_E(cond))

    as_of = _parse_date(action.get("as_of"))
    ref_date = as_of or _TERM_START
    req("as_of_is_month_end", as_of is not None and _is_month_end(as_of))

    post = action.get("post") or {}
    led_events = list(ledger.get("billing_events") or [])
    post_events = list(post.get("billing_events") or [])
    led_rec = list(ledger.get("recognition") or [])
    post_rec = list(post.get("recognition") or [])

    tcs = {}
    for t in history.get("timecards") or []:
        if isinstance(t, dict):
            tcs.setdefault(t.get("id"), t)
    asg = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict):
            asg.setdefault(a.get("id"), a)

    all_events = [(e, False) for e in led_events] + [(e, True) for e in post_events]
    ids = [e.get("id") for e, _ in all_events]
    req("billing_event_ids_unique", len(ids) == len(set(ids)))
    event_by_id = {}
    for e, _ in all_events:
        event_by_id.setdefault(e.get("id"), e)

    invoiced_days = set()
    cum_hours = 0
    nte_total = 0
    has_tc = {}
    tc_total = {}

    for e, is_post in all_events:
        eid = e.get("id")
        edate = _parse_date(e.get("date"))
        req("billing_event_dated", edate is not None)
        if is_post:
            req("post_billing_dated_as_of_month_end",
                edate is not None and as_of is not None and edate == as_of)
        total = 0
        any_tc = False
        for it in e.get("items") or []:
            cat = it.get("category")
            req("only_contract_billing_categories", cat in _ALLOWED_ITEM_CATEGORIES)
            if cat not in _ALLOWED_ITEM_CATEGORIES:
                continue
            hq = it.get("hours_q")
            rate = it.get("rate")
            amt = it.get("amount")
            wf = _parse_date(it.get("work_from"))
            wt = _parse_date(it.get("work_to"))
            tc = tcs.get(it.get("timecard"))
            well = (tc is not None and wf is not None and wt is not None
                    and _is_int(hq) and hq >= 0 and _is_int(rate) and _is_int(amt))
            req("timecard_item_well_formed", well)
            if not well:
                continue
            any_tc = True
            req("timecard_approved_and_billable",
                tc.get("status") == "Approved" and tc.get("billable") is True)
            a = asg.get(tc.get("assignment"))
            role = a.get("role") if isinstance(a, dict) else None
            req("timecard_role_on_rate_card", role in _RATE_CARD_DOLLARS)
            req("work_dates_in_term_and_by_as_of",
                as_of is not None and wf <= wt and _TERM_START <= wf
                and wt <= _TERM_END and wt <= ref_date)
            ws = _parse_date(tc.get("week_start"))
            req("timecard_week_valid", ws is not None)
            tch = tc.get("hours_q") or []
            days = []
            if ws is not None:
                for i, h in enumerate(tch[:7]):
                    d = ws + datetime.timedelta(days=i)
                    hv = h if _is_int(h) else 0
                    if wf <= d <= wt:
                        days.append(((tc.get("id"), d), hv))
            avail = sum(hv for _, hv in days)
            req("hours_equal_timecard_days", hq == avail)
            req("hours_not_invoiced_before",
                not any(k in invoiced_days for k, _ in days))
            for k, _ in days:
                invoiced_days.add(k)

            rd = _RATE_CARD_DOLLARS.get(role)
            dd = _DISC_RATE_DOLLARS.get(role)
            if rd is None or dd is None:
                continue
            reg_q = max(0, min(hq, _VOLUME_THRESHOLD_Q - cum_hours))
            disc_q = hq - reg_q
            # rate in dollars * 100 cents * quarter-hours / 4  ==  dollars * 25 * quarter-hours
            expected = reg_q * rd * 25 + disc_q * dd * 25
            req("amount_at_rate_card_and_volume_discount",
                z3.IntVal(amt) == z3.IntVal(expected))
            reg_c = rd * 100
            disc_c = dd * 100
            if disc_q == 0:
                rate_ok = rate == reg_c
            elif reg_q == 0:
                rate_ok = rate == disc_c
            else:
                rate_ok = rate in (reg_c, disc_c)
            req("rate_field_shows_applied_rate", rate_ok)
            cum_hours += hq
            total += amt
            nte_total += amt
        has_tc[eid] = any_tc
        tc_total[eid] = total

    req_total = z3.IntVal(nte_total) <= z3.IntVal(_NTE_CENTS)
    req("total_hourly_fees_within_not_to_exceed", req_total)

    # Every approved, billable hour in the term up to as_of must have been invoiced.
    for tid, t in tcs.items():
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        ws = _parse_date(t.get("week_start"))
        req("approved_billable_hours_invoiced_by_month_end", ws is not None)
        if ws is None:
            continue
        for i, h in enumerate((t.get("hours_q") or [])[:7]):
            if not _is_int(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < _TERM_START or d > _TERM_END or as_of is None or d > as_of:
                continue
            req("approved_billable_hours_invoiced_by_month_end", (tid, d) in invoiced_days)

    # Recognition
    all_rec = [(r, False) for r in led_rec] + [(r, True) for r in post_rec]
    rids = [r.get("id") for r, _ in all_rec]
    req("recognition_ids_unique", len(rids) == len(set(rids)))
    rec_by_id = {}
    for r, _ in all_rec:
        rec_by_id.setdefault(r.get("id"), r)

    tc_lines = {}
    rev_count = {}
    sum_rec = 0
    for r, is_post in all_rec:
        src = r.get("source") or {}
        st = src.get("type")
        amt = r.get("amount")
        req("only_contract_recognition_sources", st in _ALLOWED_RECOGNITION_TYPES)
        req("recognition_amount_integer", _is_int(amt))
        if _is_int(amt):
            sum_rec += amt
        if st == "timecard":
            be = src.get("billing_event")
            tc_lines.setdefault(be, []).append(r)
            ev = event_by_id.get(be)
            evd = _parse_date(ev.get("date")) if ev is not None else None
            req("timecard_revenue_in_billing_month",
                evd is not None and r.get("period") == _ym(evd))
            req("timecard_revenue_positive", _is_int(amt) and amt > 0)
        elif st == "reversal":
            rv = src.get("reverses")
            rev_count[rv] = rev_count.get(rv, 0) + 1
            tgt = rec_by_id.get(rv)
            okt = (tgt is not None and tgt is not r
                   and isinstance(tgt.get("source"), dict)
                   and tgt["source"].get("type") == "timecard"
                   and _is_int(amt) and _is_int(tgt.get("amount"))
                   and amt == -tgt["amount"]
                   and isinstance(src.get("reason"), str)
                   and src["reason"].strip() != "")
            req("reversal_explicit_exact_and_supported", okt)
            if is_post:
                req("reversal_posted_in_as_of_month",
                    as_of is not None and r.get("period") == _ym(as_of))

    req("reversal_at_most_once", all(c == 1 for c in rev_count.values()))

    for eid, _ in [(e.get("id"), None) for e, _ in all_events]:
        lines = tc_lines.get(eid, [])
        if has_tc.get(eid):
            ok = (len(lines) == 1 and _is_int(lines[0].get("amount"))
                  and lines[0].get("amount") == tc_total.get(eid))
            req("each_billed_timecard_recognised_once_in_full", ok)
        else:
            req("no_timecard_revenue_without_timecard_billing", len(lines) == 0)

    req("recognised_not_above_billed",
        z3.IntVal(sum_rec) <= z3.IntVal(nte_total))

    return fails


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        fails = _evaluate(history, ledger, action)
        invariants = [(name, _conj(exprs)) for name, exprs in fails.items()]
    except Exception:
        invariants = [("well_formed_input", z3.BoolVal(False))]
    return {"invariants": invariants, "unknown": []}
