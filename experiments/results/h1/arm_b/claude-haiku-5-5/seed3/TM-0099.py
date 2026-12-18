import z3
import datetime
import calendar

# ---- Contract figures (cents / dates) ----
TERM_START = "2025-07-28"
TERM_END = "2026-01-26"
CO1_EFFECTIVE = "2025-09-29"
NTE_BASE_CENTS = 47700000      # $477,000 original Not-to-Exceed
NTE_CO1_CENTS = 64900000       # $649,000 replaced by Change Order No. 1
RATES_CENTS = {                # cents per hour, by role
    "Engagement Manager": 29000,
    "Consultant": 19000,
    "Senior Consultant": 19000,
}
ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x, default=0):
    if isinstance(x, bool):
        return default
    if isinstance(x, int):
        return x
    try:
        return int(x)
    except Exception:
        return default


def _lst(x):
    return x if isinstance(x, list) else []


def _ok(x):
    return z3.BoolVal(bool(x))


def _all(xs):
    return z3.And([z3.BoolVal(True)] + list(xs))


def _zsum(xs):
    e = z3.IntVal(0)
    for x in xs:
        e = e + x
    return e


def check(history: dict, ledger: dict, action: dict) -> dict:
    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    A = action if isinstance(action, dict) else {}

    as_of = A.get("as_of")
    as_of_d = _d(as_of)
    P_raw = A.get("post")
    P = P_raw if isinstance(P_raw, dict) else {}
    p_bills_raw = _lst(P.get("billing_events"))
    p_recs_raw = _lst(P.get("recognition"))
    p_bills = [e for e in p_bills_raw if isinstance(e, dict)]
    p_recs = [r for r in p_recs_raw if isinstance(r, dict)]
    l_bills = [e for e in _lst(L.get("billing_events")) if isinstance(e, dict)]
    l_recs = [r for r in _lst(L.get("recognition")) if isinstance(r, dict)]

    TS = _d(TERM_START)
    TE = _d(TERM_END)
    EFF = _d(CO1_EFFECTIVE)

    cap = NTE_CO1_CENTS if (as_of_d is not None and EFF is not None and as_of_d >= EFF) else NTE_BASE_CENTS

    # ---- shape and month-end ----
    shape_ok = (
        isinstance(P_raw, dict)
        and as_of_d is not None
        and len(p_bills) == len(p_bills_raw)
        and len(p_recs) == len(p_recs_raw)
        and all(isinstance(e.get("items"), list) and all(isinstance(i, dict) for i in e.get("items"))
                for e in p_bills)
    )
    month_end = bool(as_of_d is not None and as_of_d.day == calendar.monthrange(as_of_d.year, as_of_d.month)[1])
    dates_ok = all(e.get("date") == as_of for e in p_bills)

    # ---- lookups ----
    tcs = {}
    for t in _lst(H.get("timecards")):
        if isinstance(t, dict):
            tcs[str(t.get("id"))] = t
    asgs = {}
    for a in _lst(H.get("assignments")):
        if isinstance(a, dict):
            asgs[str(a.get("id"))] = a

    def info_for(tc_id):
        tc = tcs.get(tc_id)
        if tc is None:
            return None
        asg = asgs.get(str(tc.get("assignment")))
        if asg is None:
            return None
        rate = RATES_CENTS.get(asg.get("role"))
        wk = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if rate is None or wk is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        return {"tc": tc, "rate": rate, "wk": wk, "hrs": [_int(h) for h in hrs]}

    def day_units(info, wf, wt):
        out = []
        for i, h in enumerate(info["hrs"]):
            d = info["wk"] + datetime.timedelta(days=i)
            if wf <= d <= wt and h > 0:
                out.append((d, h))
        return out

    # ---- ledger billing: amounts and already-billed days ----
    billed = set()
    led_tc_amounts = []
    for e in l_bills:
        for it in _lst(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            tid = str(it.get("timecard"))
            led_tc_amounts.append(_int(it.get("amount")))
            info = info_for(tid)
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if info is not None and wf is not None and wt is not None:
                for d, _h in day_units(info, wf, wt):
                    billed.add((tid, d.isoformat()))

    # ---- proposed billing items ----
    def tc_valid(it, info, wf, wt, exp_h):
        if info is None or wf is None or wt is None or as_of_d is None or TS is None or TE is None:
            return False
        tc = info["tc"]
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            return False
        if wf > wt or wf < TS or wt > TE or wt > as_of_d:
            return False
        if _int(it.get("rate"), -1) != info["rate"]:
            return False
        hq = it.get("hours_q")
        if not isinstance(hq, list) or sum(_int(h) for h in hq) != exp_h:
            return False
        return True

    py_valid = []
    amt_checks = []
    post_tc_amounts = []
    overlap_ok = True
    for e in p_bills:
        for it in _lst(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            tid = str(it.get("timecard"))
            info = info_for(tid)
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            days = day_units(info, wf, wt) if (info is not None and wf is not None and wt is not None) else []
            exp_h = sum(h for _d2, h in days)
            py_valid.append(tc_valid(it, info, wf, wt, exp_h))
            amt = _int(it.get("amount"))
            if info is not None:
                amt_checks.append(z3.IntVal(4) * z3.IntVal(amt) == z3.IntVal(exp_h) * z3.IntVal(info["rate"]))
            else:
                amt_checks.append(z3.BoolVal(False))
            for d, _h in days:
                key = (tid, d.isoformat())
                if key in billed:
                    overlap_ok = False
                billed.add(key)
            post_tc_amounts.append(z3.IntVal(amt))

    # ---- cumulative fees against NTE ----
    total_after = _zsum([z3.IntVal(sum(led_tc_amounts))] + post_tc_amounts)
    nte_ok = total_after <= z3.IntVal(cap)

    # ---- unbilled eligible hours that would still fit under the cap ----
    leftover = []
    if as_of_d is not None and TS is not None and TE is not None:
        for tid, tc in tcs.items():
            info = info_for(tid)
            if info is None or tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            for i, h in enumerate(info["hrs"]):
                d = info["wk"] + datetime.timedelta(days=i)
                if h > 0 and TS <= d <= TE and d <= as_of_d and (tid, d.isoformat()) not in billed:
                    unit = h * info["rate"] // 4
                    leftover.append(total_after + z3.IntVal(unit) > z3.IntVal(cap))
    else:
        leftover.append(z3.BoolVal(False))

    # ---- recognition ----
    bill_by_id = {}
    for e in l_bills + p_bills:
        bill_by_id.setdefault(str(e.get("id")), e)

    def ev_tc_items(ev):
        return [it for it in _lst(ev.get("items"))
                if isinstance(it, dict) and it.get("category") == "Timecard"]

    def ev_tc_total(ev):
        return sum(_int(it.get("amount")) for it in ev_tc_items(ev))

    all_recs = l_recs + p_recs
    rec_by_id = {}
    for r in all_recs:
        rec_by_id.setdefault(str(r.get("id")), r)

    def src_of(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    tc_rec_count = {}
    rev_count = {}
    for r in all_recs:
        s = src_of(r)
        if s.get("type") == "timecard":
            k = str(s.get("billing_event"))
            tc_rec_count[k] = tc_rec_count.get(k, 0) + 1
        if s.get("type") == "reversal":
            k = str(s.get("reverses"))
            rev_count[k] = rev_count.get(k, 0) + 1

    rec_sources_ok = all(src_of(r).get("type") in ALLOWED_REC_SOURCES for r in p_recs)
    bill_cats_ok = all(
        isinstance(it, dict) and it.get("category") in ALLOWED_BILLING_CATEGORIES
        for e in p_bills for it in _lst(e.get("items"))
    )

    rec_terms = []
    rev_terms = []
    for r in p_recs:
        s = src_of(r)
        typ = s.get("type")
        amt = _int(r.get("amount"))
        if typ == "timecard":
            ev_id = str(s.get("billing_event"))
            ev = bill_by_id.get(ev_id)
            if ev is None or not ev_tc_items(ev):
                rec_terms.append(z3.BoolVal(False))
                continue
            ok = (tc_rec_count.get(ev_id, 0) == 1
                  and r.get("period") == str(ev.get("date"))[:7])
            rec_terms.append(z3.And(z3.BoolVal(ok),
                                    z3.IntVal(amt) == z3.IntVal(ev_tc_total(ev))))
        elif typ == "reversal":
            orig_id = str(s.get("reverses"))
            orig = rec_by_id.get(orig_id)
            if orig is None or orig is r or src_of(orig).get("type") == "reversal":
                rev_terms.append(z3.BoolVal(False))
                continue
            ok = (rev_count.get(orig_id, 0) == 1
                  and bool(str(s.get("reason") or "").strip())
                  and r.get("period") == (as_of or "")[:7])
            rev_terms.append(z3.And(z3.BoolVal(ok),
                                    z3.IntVal(amt) == -z3.IntVal(_int(orig.get("amount")))))
        # other sources are rejected by rec_sources_ok

    # each new billing event with time items must be recognised in its month, exactly once
    fee_terms = []
    for e in p_bills:
        if not ev_tc_items(e):
            continue
        ev_id = str(e.get("id"))
        matching = [r for r in p_recs if src_of(r).get("type") == "timecard"
                    and str(src_of(r).get("billing_event")) == ev_id]
        exact_one = len(matching) == 1 and tc_rec_count.get(ev_id, 0) == 1
        line_amt = _int(matching[0].get("amount")) if len(matching) == 1 else 0
        fee_terms.append(z3.And(z3.BoolVal(exact_one),
                                z3.IntVal(line_amt) == z3.IntVal(ev_tc_total(e))))

    # recognised amounts may not exceed billed amounts
    rec_total = _zsum([z3.IntVal(_int(r.get("amount"))) for r in all_recs])
    rec_ok = rec_total <= total_after

    # ---- id uniqueness ----
    led_bill_ids = {str(e.get("id")) for e in l_bills}
    led_rec_ids = {str(r.get("id")) for r in l_recs}
    p_bill_ids = [str(e.get("id")) for e in p_bills]
    p_rec_ids = [str(r.get("id")) for r in p_recs]
    ids_ok = (len(set(p_bill_ids)) == len(p_bill_ids)
              and len(set(p_rec_ids)) == len(p_rec_ids)
              and not (set(p_bill_ids) & led_bill_ids)
              and not (set(p_rec_ids) & led_rec_ids))

    invariants = [
        ("well_formed_posting", _ok(shape_ok and ids_ok)),
        ("billing_dated_at_month_end", _ok(month_end and dates_ok)),
        ("billing_categories_allowed", _ok(bill_cats_ok)),
        ("recognition_sources_allowed", _ok(rec_sources_ok)),
        ("timecard_items_valid", _all([_ok(v) for v in py_valid])),
        ("timecard_amount_exact", _all(amt_checks)),
        ("no_double_billed_days", _ok(overlap_ok)),
        ("fees_not_above_nte", nte_ok),
        ("no_fitting_hours_left_unbilled", _all(leftover)),
        ("fees_recognised_when_invoiced", _all(fee_terms)),
        ("recognition_matches_billing", _all(rec_terms)),
        ("reversal_valid", _all(rev_terms)),
        ("recognised_not_above_billed", rec_ok),
    ]

    return {"invariants": invariants, "unknown": []}
