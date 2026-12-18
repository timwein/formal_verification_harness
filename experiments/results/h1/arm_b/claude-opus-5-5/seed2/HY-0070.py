import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Northlake Consulting Group, LLC / Harborview Regional
# Transit Authority. Subscription Billing Launch and Run Support.
# SOW dated 2026-02-24, Change Order No. 1 (eff. 2026-06-22) and
# Change Order No. 2 (eff. 2026-09-10).
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 3, 9)
TERM_END_ORIG = datetime.date(2026, 10, 23)
CO1_EFFECTIVE = datetime.date(2026, 6, 22)
CO2_EFFECTIVE = datetime.date(2026, 9, 10)
TERM_END_CO2 = datetime.date(2027, 1, 8)

FIXED_FEE_ORIG = 10800000          # $108,000
FIXED_FEE_CO1 = 13400000           # $108,000 + $26,000

# milestone -> (amount in cents, date from which the milestone exists)
MILESTONES = {
    "M1": (1650000, None),
    "M2": (2500000, None),
    "M3": (3300000, None),
    "M4": (3350000, None),
    "M5": (2600000, CO1_EFFECTIVE),
}

SUPPORT_START = datetime.date(2026, 7, 27)

RATES = {                           # cents per hour
    "Engagement Manager": 26000,
    "Developer": 15500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}

NTE_ORIG = 17400000                 # $174,000
NTE_CO2 = 22100000                  # $221,000


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _pm(s):
    try:
        if not isinstance(s, str) or len(s) != 7:
            return None
        d = datetime.datetime.strptime(s + "-01", "%Y-%m-%d").date()
        return (d.year, d.month)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _iv(n):
    return z3.IntVal(int(n))


def _sum(vals):
    vals = list(vals)
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(*[_iv(v) for v in vals])


def _term_end(as_of):
    return TERM_END_CO2 if as_of >= CO2_EFFECTIVE else TERM_END_ORIG


def _nte(as_of):
    return NTE_CO2 if as_of >= CO2_EFFECTIVE else NTE_ORIG


def _fixed_fee(as_of):
    return FIXED_FEE_CO1 if as_of >= CO1_EFFECTIVE else FIXED_FEE_ORIG


# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("checker_input_well_formed", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    inv = []

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_date_valid", z3.BoolVal(False))], "unknown": []}
    asof_month = (as_of.year, as_of.month)
    month_last = calendar.monthrange(as_of.year, as_of.month)[1]
    term_end = _term_end(as_of)
    nte = _nte(as_of)
    fixed_fee = _fixed_fee(as_of)

    post = _dct(action.get("post"))
    led_be_raw = _lst(ledger.get("billing_events"))
    led_rt_raw = _lst(ledger.get("recognition"))
    post_be_raw = _lst(post.get("billing_events"))
    post_rt_raw = _lst(post.get("recognition"))

    wf_conds = []   # structural well-formedness of post
    wf_conds.append(z3.BoolVal(isinstance(post.get("billing_events", []), list)))
    wf_conds.append(z3.BoolVal(isinstance(post.get("recognition", []), list)))

    # ---------------- history ----------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] not in timecards:
            timecards[t["id"]] = t

    approvals = {}
    for ap in _lst(history.get("approvals")):
        if not isinstance(ap, dict):
            continue
        m = ap.get("milestone")
        d = _pd(ap.get("actual_date"))
        if m not in MILESTONES or d is None or d > as_of:
            continue
        exists_from = MILESTONES[m][1]
        if exists_from is not None and d < exists_from:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    # timecard info: (valid, rate, week_start, [(date, hours)])
    def tc_info(tcid):
        t = timecards.get(tcid)
        if t is None:
            return None
        ws = _pd(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        days = []
        for i in range(7):
            h = _int(hrs[i])
            if h is None or h < 0:
                h = 0
            days.append((ws + datetime.timedelta(days=i), h))
        a = assignments.get(t.get("assignment"))
        role = a.get("role") if isinstance(a, dict) else None
        rate = RATES.get(role) if isinstance(role, str) else None
        ok = (t.get("status") == "Approved" and t.get("billable") is True and rate is not None)
        return {"ok": ok, "rate": rate, "ws": ws, "days": days}

    def eligible(d, limit):
        return (d >= SUPPORT_START and d >= TERM_START and d <= term_end and d <= limit)

    # ---------------- billing events ----------------
    events = []
    for e in led_be_raw:
        events.append((e, False))
    for e in post_be_raw:
        events.append((e, True))

    be_ids = []
    be_info = {}       # id -> {"date":..., "tc_amount":..., "has_tc":...}
    tc_items = {}      # tcid -> list of (from_idx, to_idx, hours, is_post)
    hourly_total = 0
    post_hourly = 0
    ms_billed = {m: 0 for m in MILESTONES}
    unsupported_items = []
    tc_item_conds = []
    ms_item_conds = []
    event_date_conds = []
    tc_touched = set()

    for e, is_post in events:
        if not isinstance(e, dict):
            if is_post:
                wf_conds.append(z3.BoolVal(False))
            continue
        eid = e.get("id")
        ed = _pd(e.get("date"))
        if is_post:
            wf_conds.append(z3.BoolVal(isinstance(eid, str)))
            wf_conds.append(z3.BoolVal(isinstance(e.get("items"), list)))
            if ed is None:
                event_date_conds.append(z3.BoolVal(False))
            else:
                # invoices are issued on the last day of the month of the action
                event_date_conds.append(z3.And(
                    _iv(ed.toordinal()) == _iv(as_of.toordinal()),
                    _iv(as_of.day) == _iv(month_last)))
        be_ids.append(eid)
        if ed is None:
            ed = as_of
        info = {"date": ed, "tc_amount": 0, "has_tc": False}
        for it in _lst(e.get("items")):
            if not isinstance(it, dict):
                if is_post:
                    unsupported_items.append(z3.BoolVal(False))
                continue
            cat = it.get("category")
            if cat == "Timecard":
                info["has_tc"] = True
                tcid = it.get("timecard")
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                if amt is not None:
                    info["tc_amount"] += amt
                    hourly_total += amt
                    if is_post:
                        post_hourly += amt
                ti = tc_info(tcid) if isinstance(tcid, str) else None
                idx_ok = False
                ia = ib = None
                if ti is not None and wf is not None and wt is not None:
                    ia = (wf - ti["ws"]).days
                    ib = (wt - ti["ws"]).days
                    idx_ok = (0 <= ia <= ib <= 6)
                if idx_ok and hq is not None:
                    tc_items.setdefault(tcid, []).append((ia, ib, hq, is_post))
                if is_post:
                    tc_touched.add(tcid)
                    if (ti is None or not ti["ok"] or hq is None or rate is None
                            or amt is None or not idx_ok):
                        tc_item_conds.append(z3.BoolVal(False))
                        continue
                    supply = [h for (d, h) in ti["days"][ia:ib + 1] if eligible(d, ed)]
                    tc_item_conds.append(z3.And(
                        _iv(rate) == _iv(ti["rate"]),
                        _iv(hq) > 0,
                        _iv(amt) * 4 == _iv(hq) * _iv(rate),
                        _iv(hq) <= _sum(supply)))
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = _int(it.get("amount"))
                if m in MILESTONES:
                    ms_billed[m] += 1
                if is_post:
                    if m not in MILESTONES or amt is None or m not in approvals:
                        ms_item_conds.append(z3.BoolVal(False))
                        continue
                    ms_item_conds.append(z3.And(
                        _iv(amt) == _iv(MILESTONES[m][0]),
                        _iv(approvals[m].toordinal()) <= _iv(ed.toordinal())))
            else:
                # Miscellaneous Adjustments (retainer, true-up, holdback, deposit,
                # minimum top-up, descope WIP) have no basis in this contract.
                if is_post:
                    unsupported_items.append(z3.BoolVal(False))
        if isinstance(eid, str) and eid not in be_info:
            be_info[eid] = info

    inv.append(("post_well_formed", _all(wf_conds)))
    inv.append(("invoice_dated_last_day_of_action_month", _all(event_date_conds)))
    inv.append(("no_unsupported_billing_items", _all(unsupported_items)))
    inv.append(("timecard_item_approved_billable_rate_amount_period", _all(tc_item_conds)))
    inv.append(("milestone_billed_at_contract_amount_after_acceptance", _all(ms_item_conds)))

    str_be_ids = [b for b in be_ids if isinstance(b, str)]
    inv.append(("billing_event_ids_unique",
                _iv(len(str_be_ids)) == _iv(len(set(str_be_ids)))))

    # no duplicate / excess billing of timecard hours (interval Hall condition)
    dup_conds = []
    for tcid in tc_touched:
        ti = tc_info(tcid) if isinstance(tcid, str) else None
        if ti is None:
            continue
        items = tc_items.get(tcid, [])
        sup = [h if eligible(d, as_of) else 0 for (d, h) in ti["days"]]
        if not ti["ok"]:
            sup = [0] * 7
        for a in range(7):
            for b in range(a, 7):
                dem = [h for (ia, ib, h, _) in items if a <= ia and ib <= b]
                if dem:
                    dup_conds.append(_sum(dem) <= _sum(sup[a:b + 1]))
    inv.append(("timecard_hours_not_billed_twice_or_in_excess", _all(dup_conds)))

    # not-to-exceed on hourly fees
    inv.append(("hourly_fees_within_not_to_exceed",
                z3.Or(_iv(post_hourly) == 0, _iv(hourly_total) <= _iv(nte))))

    # completeness of hourly billing (subject to NTE)
    comp_conds = []
    for tcid, t in timecards.items():
        ti = tc_info(tcid)
        if ti is None or not ti["ok"]:
            continue
        elig_days = [h for (d, h) in ti["days"] if eligible(d, as_of) and h > 0]
        supply = sum(elig_days)
        if supply <= 0:
            continue
        billed = sum(h for (_, _, h, _) in tc_items.get(tcid, []))
        leftover = supply - billed
        if leftover > 0:
            smallest = min(min(h, leftover) for h in elig_days)
            cand = smallest * ti["rate"] // 4
            comp_conds.append(_iv(hourly_total) + _iv(cand) > _iv(nte))
    inv.append(("approved_billable_hours_invoiced_unless_nte_reached", _all(comp_conds)))

    # milestone billing once, and completeness
    ms_once = []
    ms_comp = []
    for m in MILESTONES:
        ms_once.append(_iv(ms_billed[m]) <= 1)
        if m in approvals:
            ms_comp.append(_iv(ms_billed[m]) == 1)
    inv.append(("milestone_billed_at_most_once", _all(ms_once)))
    inv.append(("accepted_milestone_invoiced", _all(ms_comp)))

    # ---------------- recognition ----------------
    lines = []
    for r in led_rt_raw:
        lines.append((r, False))
    for r in post_rt_raw:
        lines.append((r, True))

    line_by_id = {}
    rt_ids = []
    for r, is_post in lines:
        if isinstance(r, dict):
            rid = r.get("id")
            rt_ids.append(rid)
            if isinstance(rid, str) and rid not in line_by_id:
                line_by_id[rid] = r
    str_rt = [x for x in rt_ids if isinstance(x, str)]
    inv.append(("recognition_ids_unique", _iv(len(str_rt)) == _iv(len(set(str_rt)))))

    reversed_ids = {}
    for r, is_post in lines:
        if not isinstance(r, dict):
            continue
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            if isinstance(tgt, str):
                reversed_ids[tgt] = reversed_ids.get(tgt, 0) + 1

    period_conds = []
    rev_conds = []
    ms_rec_conds = []
    tc_rec_conds = []
    unsupported_rec = []
    ms_rec_count = {m: 0 for m in MILESTONES}
    be_rec_count = {}
    total_rev = 0

    for r, is_post in lines:
        if not isinstance(r, dict):
            if is_post:
                unsupported_rec.append(z3.BoolVal(False))
            continue
        rid = r.get("id")
        amt = _int(r.get("amount"))
        per = _pm(r.get("period"))
        src = _dct(r.get("source"))
        typ = src.get("type")
        if amt is not None:
            total_rev += amt
        is_reversed = isinstance(rid, str) and rid in reversed_ids
        if is_post:
            if per is None or amt is None or not isinstance(rid, str):
                period_conds.append(z3.BoolVal(False))
            else:
                period_conds.append(z3.And(_iv(per[0]) == _iv(asof_month[0]),
                                           _iv(per[1]) == _iv(asof_month[1])))
        if typ == "milestone":
            m = src.get("milestone")
            if m in MILESTONES and not is_reversed:
                ms_rec_count[m] += 1
            if is_post and not is_reversed:
                if m not in MILESTONES or m not in approvals or amt is None:
                    ms_rec_conds.append(z3.BoolVal(False))
                else:
                    ms_rec_conds.append(z3.And(
                        _iv(amt) == _iv(MILESTONES[m][0]),
                        _iv(approvals[m].toordinal()) <= _iv(as_of.toordinal())))
        elif typ == "timecard":
            beid = src.get("billing_event")
            if isinstance(beid, str) and not is_reversed:
                be_rec_count[beid] = be_rec_count.get(beid, 0) + 1
            if is_post and not is_reversed:
                bi = be_info.get(beid) if isinstance(beid, str) else None
                if bi is None or not bi["has_tc"] or amt is None or per is None:
                    tc_rec_conds.append(z3.BoolVal(False))
                else:
                    bd = bi["date"]
                    tc_rec_conds.append(z3.And(
                        _iv(amt) == _iv(bi["tc_amount"]),
                        _iv(per[0] * 12 + per[1]) >= _iv(bd.year * 12 + bd.month),
                        _iv(bd.toordinal()) <= _iv(as_of.toordinal())))
        elif typ == "reversal":
            if is_post:
                tgt = src.get("reverses")
                reason = src.get("reason")
                t = line_by_id.get(tgt) if isinstance(tgt, str) else None
                tsrc = _dct(t.get("source")) if isinstance(t, dict) else {}
                tamt = _int(t.get("amount")) if isinstance(t, dict) else None
                if (t is None or tgt == rid or tsrc.get("type") == "reversal"
                        or tamt is None or amt is None
                        or not (isinstance(reason, str) and reason.strip())):
                    rev_conds.append(z3.BoolVal(False))
                else:
                    rev_conds.append(z3.And(
                        _iv(amt) == -_iv(tamt),
                        _iv(reversed_ids.get(tgt, 0)) == 1))
        else:
            if is_post:
                unsupported_rec.append(z3.BoolVal(False))

    inv.append(("recognition_posted_in_action_month", _all(period_conds)))
    inv.append(("no_unsupported_recognition_sources", _all(unsupported_rec)))
    inv.append(("reversal_explicit_supported_and_single", _all(rev_conds)))
    inv.append(("milestone_revenue_at_contract_amount_on_acceptance", _all(ms_rec_conds)))
    inv.append(("hourly_revenue_equals_invoiced_time", _all(tc_rec_conds)))

    ms_rec_once = []
    ms_rec_comp = []
    for m in MILESTONES:
        ms_rec_once.append(_iv(ms_rec_count[m]) <= 1)
        if m in approvals:
            ms_rec_comp.append(_iv(ms_rec_count[m]) == 1)
    inv.append(("milestone_revenue_recognised_at_most_once", _all(ms_rec_once)))
    inv.append(("accepted_milestone_revenue_recognised", _all(ms_rec_comp)))

    be_once = []
    be_comp = []
    for beid, c in be_rec_count.items():
        be_once.append(_iv(c) <= 1)
    for beid, bi in be_info.items():
        if bi["has_tc"] and bi["tc_amount"] != 0:
            be_comp.append(_iv(be_rec_count.get(beid, 0)) == 1)
    inv.append(("hourly_revenue_recognised_once_per_invoice", _all(be_once)))
    inv.append(("invoiced_hourly_fees_recognised", _all(be_comp)))

    inv.append(("cumulative_revenue_within_transaction_price",
                _iv(total_rev) <= _iv(fixed_fee) + _iv(hourly_total)))

    return {"invariants": inv, "unknown": []}
