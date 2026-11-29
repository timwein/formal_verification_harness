import z3
import datetime
import calendar
from collections import Counter
from functools import reduce

# ---- Contract constants (SOW plus Change Order No. 1), money in integer cents ----
_TERM_START = datetime.date(2025, 10, 20)
_TERM_END = datetime.date(2026, 9, 21)
_SUPPORT_START = datetime.date(2026, 3, 23)
_CO1_EFFECTIVE = datetime.date(2026, 6, 19)
_NTE_BASE = 53500000      # $535,000
_NTE_CO1 = 76600000       # $766,000 from Change Order No. 1
_FIXED_TOTAL = 4300000    # $43,000 = milestones + holdback
_HOLDBACK = 215000        # $2,150
_MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
_RATES = {
    "Engagement Manager": 29500,
    "Solution Architect": 24500,
    "Developer": 20000,
    "Consultant": 17500,
    "QA Analyst": 14500,
}
_CATEGORIES = {"Timecard", "Milestone", "Miscellaneous Adjustment"}
_MISC_COMPONENTS = {"holdback_release"}
_SOURCES = {"milestone", "holdback", "timecard", "reversal"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_key(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _ii(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _lst(x):
    if not isinstance(x, list):
        return []
    return [v for v in x if isinstance(v, dict)]


def _hours_total(h):
    if isinstance(h, list):
        total = 0
        for v in h:
            iv = _ii(v)
            if iv is None:
                return None
            total += iv
        return total
    return _ii(h)


def _tc_hours(tc):
    hq = tc.get("hours_q")
    if isinstance(hq, list) and len(hq) == 7 and all(_ii(v) is not None for v in hq):
        return hq
    return None


def _week_idx(ws, wf, wt):
    idx = []
    if ws is None or wf is None or wt is None:
        return idx
    for i in range(7):
        d = ws + datetime.timedelta(days=i)
        if wf <= d <= wt:
            idx.append(i)
    return idx


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(*lst)


def _sum_terms(terms):
    return reduce(lambda a, b: a + b, terms, z3.IntVal(0))


def check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    old_be = _lst(ledger.get("billing_events"))
    new_be = _lst(post.get("billing_events"))
    old_rt = _lst(ledger.get("recognition"))
    new_rt = _lst(post.get("recognition"))
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    be_by_id = {}
    for be in all_be:
        if be.get("id") is not None:
            be_by_id.setdefault(be.get("id"), be)
    rt_by_id = {}
    for ln in all_rt:
        if ln.get("id") is not None:
            rt_by_id.setdefault(ln.get("id"), ln)

    # ---- Approvals on or before as_of ----
    approved = {}
    for a in _lst(history.get("approvals")):
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in _MILESTONES and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d
    final_date = max(approved.values()) if len(approved) == len(_MILESTONES) else None

    # ---- Timecards and assignments ----
    tc_map = {}
    for tc in _lst(history.get("timecards")):
        if tc.get("id") is not None:
            tc_map.setdefault(tc.get("id"), tc)
    asg_map = {}
    for a in _lst(history.get("assignments")):
        if a.get("id") is not None:
            asg_map.setdefault(a.get("id"), a)

    # ---- Days already invoiced (from ledger) ----
    invoiced = set()
    for be in old_be:
        for it in _lst(be.get("items")):
            if it.get("category") != "Timecard":
                continue
            tcid = it.get("timecard")
            tc = tc_map.get(tcid)
            if tc is None:
                continue
            ws = _date(tc.get("week_start"))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            for i in _week_idx(ws, wf, wt):
                invoiced.add((tcid, i))

    invariants = []

    # ---- Billing events: dated on invoice day, unique ids ----
    ev_checks = []
    for be in new_be:
        d = _date(be.get("date"))
        ev_checks.append(z3.BoolVal(d is not None and d == as_of and _is_month_end(d)))
        ev_checks.append(z3.BoolVal(be.get("id") is not None and Counter(
            b.get("id") for b in all_be)[be.get("id")] == 1))
        ev_checks.append(z3.BoolVal(isinstance(be.get("items"), list)))
    invariants.append(("billing_event_dated_on_invoice_day_and_unique", _conj(ev_checks)))

    # ---- Item categories and components ----
    type_checks = []
    for be in new_be:
        for it in _lst(be.get("items")):
            cat = it.get("category")
            ok = cat in _CATEGORIES
            if cat == "Miscellaneous Adjustment":
                ok = ok and it.get("component") in _MISC_COMPONENTS
            type_checks.append(z3.BoolVal(ok))
    invariants.append(("billing_item_types_allowed_by_contract", _conj(type_checks)))

    # ---- Timecard items ----
    tc_checks = {
        "timecard_approved_and_billable": [],
        "timecard_within_support_start_and_term": [],
        "timecard_hours_match_work_dates": [],
        "timecard_not_already_invoiced": [],
        "timecard_rate_matches_role": [],
        "timecard_amount_is_hours_times_rate": [],
    }
    seen = set(invoiced)
    for be in new_be:
        for it in _lst(be.get("items")):
            if it.get("category") != "Timecard":
                continue
            tcid = it.get("timecard")
            tc = tc_map.get(tcid)
            if tc is None:
                for k in tc_checks:
                    tc_checks[k].append(z3.BoolVal(False))
                continue
            hq = _tc_hours(tc)
            ws = _date(tc.get("week_start"))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))

            tc_checks["timecard_approved_and_billable"].append(
                z3.BoolVal(tc.get("status") == "Approved" and tc.get("billable") is True))

            win = (ws is not None and wf is not None and wt is not None
                   and wf <= wt and wf >= ws and wt <= ws + datetime.timedelta(days=6)
                   and wf >= max(_SUPPORT_START, _TERM_START)
                   and wt <= min(as_of, _TERM_END))
            tc_checks["timecard_within_support_start_and_term"].append(z3.BoolVal(bool(win)))

            idx = _week_idx(ws, wf, wt) if (ws is not None and wf is not None
                                             and wt is not None and wf <= wt) else []
            hours_range = sum(hq[i] for i in idx) if hq is not None else None

            dbl = False
            if hq is not None:
                for i in idx:
                    if hq[i] > 0 and (tcid, i) in seen:
                        dbl = True
                    seen.add((tcid, i))
            tc_checks["timecard_not_already_invoiced"].append(z3.BoolVal(not dbl and hq is not None))

            hours_item = _hours_total(it.get("hours_q"))
            tc_checks["timecard_hours_match_work_dates"].append(
                z3.And(z3.BoolVal(bool(win)), _eq(hours_item, hours_range)))

            asg = asg_map.get(tc.get("assignment"))
            role = asg.get("role") if asg is not None else None
            rr = _RATES.get(role)
            tc_checks["timecard_rate_matches_role"].append(_eq(_ii(it.get("rate")), rr))

            expected = hours_range * rr // 4 if (hours_range is not None and rr is not None) else None
            tc_checks["timecard_amount_is_hours_times_rate"].append(
                _eq(_ii(it.get("amount")), expected))

    for k in ["timecard_approved_and_billable", "timecard_within_support_start_and_term",
              "timecard_hours_match_work_dates", "timecard_not_already_invoiced",
              "timecard_rate_matches_role", "timecard_amount_is_hours_times_rate"]:
        invariants.append((k, _conj(tc_checks[k])))

    # ---- Not-to-exceed on all hourly billing (ledger + posting) ----
    cap = _NTE_CO1 if as_of >= _CO1_EFFECTIVE else _NTE_BASE
    tc_amount_terms = []
    for be in all_be:
        for it in _lst(be.get("items")):
            if it.get("category") == "Timecard":
                tc_amount_terms.append(z3.IntVal(_ii(it.get("amount")) or 0))
    billed_hourly = _sum_terms(tc_amount_terms)
    invariants.append(("hourly_billing_within_not_to_exceed", billed_hourly <= z3.IntVal(cap)))

    # ---- Milestone billing ----
    ms_bill = []
    for be in new_be:
        d = _date(be.get("date"))
        for it in _lst(be.get("items")):
            if it.get("category") != "Milestone":
                continue
            m = it.get("milestone")
            count = sum(1 for b in all_be for x in _lst(b.get("items"))
                        if x.get("category") == "Milestone" and x.get("milestone") == m)
            ok = (m in _MILESTONES and m in approved and d is not None
                  and approved[m] <= d and count == 1)
            ms_bill.append(z3.And(z3.BoolVal(ok),
                                  _eq(_ii(it.get("amount")), _MILESTONES.get(m))))
    invariants.append(("milestone_billed_only_on_acceptance_once", _conj(ms_bill)))

    # ---- Holdback billing ----
    hb_bill = []
    for be in new_be:
        d = _date(be.get("date"))
        for it in _lst(be.get("items")):
            if it.get("category") != "Miscellaneous Adjustment" or it.get("component") != "holdback_release":
                continue
            count = sum(1 for b in all_be for x in _lst(b.get("items"))
                        if x.get("category") == "Miscellaneous Adjustment"
                        and x.get("component") == "holdback_release")
            ok = (final_date is not None and d is not None and final_date <= d and count == 1)
            hb_bill.append(z3.And(z3.BoolVal(ok), _eq(_ii(it.get("amount")), _HOLDBACK)))
    invariants.append(("holdback_billed_only_on_final_acceptance_once", _conj(hb_bill)))

    # ---- Recognition: unique ids and allowed sources ----
    rt_count = Counter(ln.get("id") for ln in all_rt)
    id_checks = [z3.BoolVal(ln.get("id") is not None and rt_count[ln.get("id")] == 1) for ln in new_rt]
    invariants.append(("recognition_ids_unique", _conj(id_checks)))

    src_checks = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        src_checks.append(z3.BoolVal(s.get("type") in _SOURCES))
    invariants.append(("recognition_sources_allowed_by_contract", _conj(src_checks)))

    pos_checks = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if s.get("type") == "reversal":
            continue
        a = _ii(ln.get("amount"))
        pos_checks.append(z3.BoolVal(a is not None and a > 0))
    invariants.append(("recognition_amount_positive_except_reversal", _conj(pos_checks)))

    # ---- Milestone recognition ----
    ms_rec = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if s.get("type") != "milestone":
            continue
        m = s.get("milestone")
        cnt = sum(1 for x in all_rt if isinstance(x.get("source"), dict)
                  and x["source"].get("type") == "milestone" and x["source"].get("milestone") == m)
        d = approved.get(m)
        ok = (m in _MILESTONES and d is not None and ln.get("period") == _month_key(d) and cnt == 1)
        ms_rec.append(z3.And(z3.BoolVal(ok), _eq(_ii(ln.get("amount")), _MILESTONES.get(m))))
    invariants.append(("milestone_revenue_on_acceptance_once", _conj(ms_rec)))

    # ---- Holdback recognition ----
    hb_rec = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if s.get("type") != "holdback":
            continue
        cnt = sum(1 for x in all_rt if isinstance(x.get("source"), dict)
                  and x["source"].get("type") == "holdback")
        ok = (final_date is not None and ln.get("period") == _month_key(final_date) and cnt == 1)
        hb_rec.append(z3.And(z3.BoolVal(ok), _eq(_ii(ln.get("amount")), _HOLDBACK)))
    invariants.append(("holdback_revenue_on_final_acceptance_once", _conj(hb_rec)))

    # ---- Timecard recognition equals invoiced time of that billing event ----
    tr_checks = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if s.get("type") != "timecard":
            continue
        ev = be_by_id.get(s.get("billing_event"))
        if ev is None:
            tr_checks.append(z3.BoolVal(False))
            continue
        d = _date(ev.get("date"))
        tc_items = [x for x in _lst(ev.get("items")) if x.get("category") == "Timecard"]
        expected_terms = [z3.IntVal(_ii(x.get("amount")) or 0) for x in tc_items]
        cnt = sum(1 for x in all_rt if isinstance(x.get("source"), dict)
                  and x["source"].get("type") == "timecard"
                  and x["source"].get("billing_event") == s.get("billing_event"))
        ok = (d is not None and ln.get("period") == _month_key(d) and len(tc_items) > 0 and cnt == 1)
        amt = _ii(ln.get("amount"))
        tr_checks.append(z3.And(z3.BoolVal(ok),
                                z3.IntVal(amt if amt is not None else 0) == _sum_terms(expected_terms)))
    invariants.append(("timecard_revenue_equals_invoiced_time_once", _conj(tr_checks)))

    # ---- Reversals ----
    rv_checks = []
    for ln in new_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if s.get("type") != "reversal":
            continue
        orig = rt_by_id.get(s.get("reverses"))
        if orig is None or orig is ln:
            rv_checks.append(z3.BoolVal(False))
            continue
        os_ = orig.get("source") if isinstance(orig.get("source"), dict) else {}
        oamt = _ii(orig.get("amount"))
        reversed_count = sum(1 for x in all_rt
                             if isinstance(x.get("source"), dict)
                             and x["source"].get("type") == "reversal"
                             and x["source"].get("reverses") == s.get("reverses"))
        reason = s.get("reason")
        ok = (os_.get("type") != "reversal" and reversed_count == 1
              and isinstance(reason, str) and reason.strip() != "")
        neg = -oamt if oamt is not None else None
        rv_checks.append(z3.And(z3.BoolVal(ok), _eq(_ii(ln.get("amount")), neg)))
    invariants.append(("reversal_explicit_and_supports_original_line", _conj(rv_checks)))

    # ---- Cumulative recognition limits ----
    fixed_terms = []
    hourly_rec_terms = []
    for ln in all_rt:
        s = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = s.get("type")
        amt = _ii(ln.get("amount")) or 0
        if t in ("milestone", "holdback"):
            fixed_terms.append(z3.IntVal(amt))
        elif t == "timecard":
            hourly_rec_terms.append(z3.IntVal(amt))
        elif t == "reversal":
            orig = rt_by_id.get(s.get("reverses"))
            ot = None
            if orig is not None and isinstance(orig.get("source"), dict):
                ot = orig["source"].get("type")
            if ot in ("milestone", "holdback"):
                fixed_terms.append(z3.IntVal(amt))
            elif ot == "timecard":
                hourly_rec_terms.append(z3.IntVal(amt))
    invariants.append(("fixed_fee_revenue_within_transaction_price",
                       _sum_terms(fixed_terms) <= z3.IntVal(_FIXED_TOTAL)))
    invariants.append(("hourly_revenue_within_hourly_billed",
                       _sum_terms(hourly_rec_terms) <= billed_hourly))

    return {"invariants": invariants, "unknown": []}
