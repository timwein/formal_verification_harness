import z3
import datetime
import calendar
from collections import defaultdict, Counter

# ---- Contract figures (Statement of Work, Exhibits A and B) ----
FIXED_MILESTONES = {"M1": 11250000, "M2": 8450000, "M3": 11200000}  # cents, Exhibit A
FIXED_FEE = 30900000                                                 # $309,000, s.4.1
NTE = 31200000                                                       # $312,000, Exhibit B Part 2
SUPPORT_START = datetime.date(2026, 8, 31)                           # s.6.1 / Exhibit B Part 1
TERM_START = datetime.date(2026, 4, 20)                              # s.2.1
TERM_END = datetime.date(2027, 1, 1)                                 # s.2.1
RATES = {"Consultant": 16500, "Project Coordinator": 11000}          # cents per hour, Exhibit B Part 1
ALLOWED_CATEGORIES = {"Timecard", "Milestone"}                       # no miscellaneous adjustments in this SOW
ALLOWED_SOURCES = {"milestone", "timecard", "reversal"}


def _b(x):
    return z3.BoolVal(bool(x))


def _all(lst):
    lst = list(lst)
    return z3.And(*lst) if lst else z3.BoolVal(True)


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _gt(a, b):
    return z3.IntVal(int(a)) > z3.IntVal(int(b))


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _period_ok(p):
    return isinstance(p, str) and _pd(p + "-01") is not None


def _month_str(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _int(x):
    if isinstance(x, bool):
        return 0
    if isinstance(x, int):
        return x
    return 0


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _hours_ok(h):
    return isinstance(h, list) and len(h) == 7 and all(_is_int(x) and x >= 0 for x in h)


def _src(line):
    s = line.get("source")
    return s if isinstance(s, dict) else {}


def _is_rev(line):
    return _src(line).get("type") == "reversal"


def _key(line):
    s = _src(line)
    t = s.get("type")
    if t == "milestone":
        return ("milestone", s.get("milestone"))
    if t == "timecard":
        return ("timecard", s.get("billing_event"))
    return ("other", line.get("id"))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of_s = action.get("as_of") if isinstance(action.get("as_of"), str) else ""
    as_of_d = _pd(as_of_s)

    # ---- Collect ledger + proposed entries ----
    shape_ok = as_of_d is not None
    events, lines = [], []
    for coll in (ledger, post):
        be = coll.get("billing_events") or []
        rl = coll.get("recognition") or []
        if not isinstance(be, list) or not isinstance(rl, list):
            shape_ok = False
            continue
        for e in be:
            if isinstance(e, dict) and isinstance(e.get("items") or [], list) and \
                    all(isinstance(it, dict) for it in (e.get("items") or [])):
                events.append(e)
            else:
                shape_ok = False
        for l in rl:
            if isinstance(l, dict):
                lines.append(l)
            else:
                shape_ok = False

    # ---- History ----
    approvals = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if d is None or as_of_d is None or d > as_of_d:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    tcs = {}
    for t in history.get("timecards") or []:
        if isinstance(t, dict):
            tcs[t.get("id")] = t
    assignments = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict):
            assignments[a.get("id")] = a

    inv = []
    unknown = []

    inv.append(("well_formed_entries", _b(shape_ok)))

    ids = [e.get("id") for e in events] + [l.get("id") for l in lines]
    inv.append(("unique_ids", _b(len(set(ids)) == len(ids))))

    # ---- Dates and term ----
    dates_ok = True
    for e in events:
        d = _pd(e.get("date"))
        if d is None or as_of_d is None or d > as_of_d or d < TERM_START or d > TERM_END:
            dates_ok = False
    for l in lines:
        p = l.get("period")
        if not _period_ok(p) or p > as_of_s[:7]:
            dates_ok = False
    inv.append(("dates_within_term_and_as_of", _b(dates_ok)))

    # ---- Only kinds this SOW allows ----
    kinds_ok = True
    for e in events:
        for it in e.get("items") or []:
            if it.get("category") not in ALLOWED_CATEGORIES:
                kinds_ok = False
    for l in lines:
        if _src(l).get("type") not in ALLOWED_SOURCES:
            kinds_ok = False
    inv.append(("only_contract_entry_kinds", _b(kinds_ok)))

    # ---- Milestone billing ----
    ms_items = []
    for e in events:
        d_e = _pd(e.get("date"))
        for it in e.get("items") or []:
            if it.get("category") == "Milestone":
                ms_items.append((e, it, d_e))

    ms_exprs = []
    ms_count = Counter()
    ms_total_terms = []
    for e, it, d_e in ms_items:
        m = it.get("milestone")
        ms_count[m] += 1
        approved_before = (m in FIXED_MILESTONES and m in approvals and d_e is not None
                           and approvals[m] <= d_e)
        amt_expr = _eq(_int(it.get("amount")), FIXED_MILESTONES.get(m, -1))
        ms_exprs.append(z3.And(_b(m in FIXED_MILESTONES and approved_before), amt_expr))
        ms_total_terms.append(_int(it.get("amount")))
    inv.append(("milestone_billing_matches_schedule_and_acceptance", _all(ms_exprs)))
    inv.append(("milestone_billed_once",
                _b(all(c <= 1 for c in ms_count.values()))))
    inv.append(("fixed_fee_billing_within_fixed_fee",
                _le(sum(ms_total_terms), FIXED_FEE)))

    # ---- Timecard (hourly) billing ----
    tc_rows = []
    for e in events:
        d_e = _pd(e.get("date"))
        for it in e.get("items") or []:
            if it.get("category") == "Timecard":
                tc_rows.append((e, it, d_e))

    elig_list, dates_list, amt_list, timing_list = [], [], [], []
    cum = defaultdict(int)
    nte_terms = []
    for e, it, d_e in tc_rows:
        tcid = it.get("timecard")
        tc = tcs.get(tcid)
        h = it.get("hours_q")
        h_ok = _hours_ok(h)
        tch = tc.get("hours_q") if isinstance(tc, dict) else None
        tch_ok = _hours_ok(tch)
        asg = assignments.get(tc.get("assignment")) if isinstance(tc, dict) else None
        role = asg.get("role") if isinstance(asg, dict) else None
        rate = RATES.get(role)
        elig = bool(tc is not None and tc.get("status") == "Approved"
                    and tc.get("billable") is True and rate is not None
                    and _int(it.get("rate")) == rate and h_ok and tch_ok)
        elig_list.append(_b(elig))

        ws = _pd(tc.get("week_start")) if isinstance(tc, dict) else None
        wf = _pd(it.get("work_from"))
        wt = _pd(it.get("work_to"))
        dates_good = False
        if h_ok and tch_ok and ws is not None and wf is not None and wt is not None \
                and d_e is not None:
            dates_good = (wf <= wt and wf >= SUPPORT_START and wt <= TERM_END and wt <= d_e)
            for i in range(7):
                di = ws + datetime.timedelta(days=i)
                inside = (wf <= di <= wt) and di >= SUPPORT_START
                if not inside and h[i] != 0:
                    dates_good = False
                if h[i] > tch[i]:
                    dates_good = False
        dates_list.append(_b(dates_good))

        sum_h = sum(h) if h_ok else 0
        amt_expr = (z3.IntVal(sum_h) * z3.IntVal(rate or 0)
                    == z3.IntVal(_int(it.get("amount"))) * z3.IntVal(4))
        amt_list.append(amt_expr)
        timing_list.append(_b(_month_end(d_e) and d_e is not None and wt is not None and wt <= d_e))

        if h_ok:
            for i in range(7):
                cum[(tcid, i)] += h[i]
        nte_terms.append(_int(it.get("amount")))

    inv.append(("hourly_eligibility_status_role_rate", _all(elig_list)))
    inv.append(("hourly_work_dates_in_support_window", _all(dates_list)))
    inv.append(("hourly_amount_is_hours_times_rate", _all(amt_list)))
    inv.append(("hourly_invoice_at_month_end_after_work", _all(timing_list)))

    no_double = []
    for (tcid, i), billed in cum.items():
        tc = tcs.get(tcid)
        if isinstance(tc, dict) and _hours_ok(tc.get("hours_q")):
            no_double.append(_le(billed, tc["hours_q"][i]))
        else:
            no_double.append(_b(False))
    inv.append(("no_double_billing_of_hours", _all(no_double)))

    completeness = []
    for tcid, tc in tcs.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        tch = tc.get("hours_q")
        if ws is None or not _hours_ok(tch):
            continue
        for i in range(7):
            di = ws + datetime.timedelta(days=i)
            if SUPPORT_START <= di and as_of_d is not None and di <= as_of_d:
                completeness.append(_eq(cum.get((tcid, i), 0), tch[i]))
    inv.append(("approved_hours_invoiced_through_as_of", _all(completeness)))
    inv.append(("hourly_fees_within_not_to_exceed", _le(sum(nte_terms), NTE)))

    # ---- Recognition ----
    by_id = {}
    for l in lines:
        if l.get("id") not in by_id:
            by_id[l.get("id")] = l

    net = defaultdict(int)
    gross = defaultdict(list)
    rev_count = Counter()
    for l in lines:
        if not _is_rev(l):
            k = _key(l)
            net[k] += _int(l.get("amount"))
            gross[k].append(l)
    for l in lines:
        if _is_rev(l):
            t = by_id.get(_src(l).get("reverses"))
            if t is not None and not _is_rev(t):
                net[_key(t)] += _int(l.get("amount"))
                rev_count[t.get("id")] += 1

    # Reversals explicit, supported, exact, and once only
    rev_terms = []
    for l in lines:
        if not _is_rev(l):
            continue
        s = _src(l)
        t = by_id.get(s.get("reverses"))
        good = (t is not None and not _is_rev(t)
                and isinstance(s.get("reason"), str) and s.get("reason").strip() != ""
                and rev_count[t.get("id")] == 1)
        if good:
            rev_terms.append(_eq(_int(l.get("amount")), -_int(t.get("amount"))))
        else:
            rev_terms.append(_b(False))
    inv.append(("reversals_explicit_exact_and_once", _all(rev_terms)))

    # Positive amounts on original recognition lines
    inv.append(("recognition_lines_positive", _all(
        [_gt(_int(l.get("amount")), 0) for l in lines if not _is_rev(l)])))

    # Milestone recognition on written acceptance, once, at acceptance month
    ms_rec = []
    ms_keys = set(("milestone", m) for m in FIXED_MILESTONES)
    ms_keys |= set(k for k in net if k[0] == "milestone")
    for k in ms_keys:
        m = k[1]
        expected = FIXED_MILESTONES[m] if (m in FIXED_MILESTONES and m in approvals) else 0
        ms_rec.append(_eq(net.get(k, 0), expected))
        for l in gross.get(k, []):
            if m in FIXED_MILESTONES and m in approvals:
                ok_line = (l.get("period") == _month_str(approvals[m])
                           and _eq(_int(l.get("amount")), FIXED_MILESTONES[m]) is not None)
                ms_rec.append(_b(ok_line and _int(l.get("amount")) == FIXED_MILESTONES[m]))
            else:
                ms_rec.append(_b(False))
    inv.append(("milestone_recognised_on_acceptance_once", _all(ms_rec)))

    # Hourly recognition at invoicing, equal to invoiced amount, in invoice month
    ev_by_id = {}
    ev_tc_sum = defaultdict(int)
    for e in events:
        if e.get("id") not in ev_by_id:
            ev_by_id[e.get("id")] = e
    for e, it, d_e in tc_rows:
        ev_tc_sum[e.get("id")] += _int(it.get("amount"))
    tc_rec = []
    tc_keys = set(("timecard", eid) for eid in ev_tc_sum)
    tc_keys |= set(k for k in net if k[0] == "timecard")
    for k in tc_keys:
        eid = k[1]
        expected = ev_tc_sum.get(eid, 0)
        tc_rec.append(_eq(net.get(k, 0), expected))
        ev = ev_by_id.get(eid)
        for l in gross.get(k, []):
            tc_rec.append(_b(ev is not None and ev.get("date") is not None
                             and isinstance(ev.get("date"), str)
                             and l.get("period") == ev.get("date")[:7]))
    inv.append(("hourly_recognised_on_invoice_equal_and_same_month", _all(tc_rec)))

    total_recognised = sum(net.values())
    hourly_recognised = sum(v for k, v in net.items() if k[0] == "timecard")
    inv.append(("recognised_hourly_within_not_to_exceed", _le(hourly_recognised, NTE)))
    inv.append(("recognised_total_within_transaction_price",
                _le(total_recognised, FIXED_FEE + NTE)))

    return {"invariants": inv, "unknown": unknown}
