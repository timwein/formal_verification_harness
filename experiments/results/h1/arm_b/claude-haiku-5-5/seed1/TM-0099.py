import z3
import datetime
import calendar
import collections

# ---- Contract figures (SOW dated July 18, 2025, and Change Order No. 1) ----
ROLE_RATE_CENTS = {
    "Engagement Manager": 29000,   # $290/hour
    "Consultant": 19000,           # $190/hour
    "Senior Consultant": 19000,    # $190/hour
}
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
NTE_ORIGINAL_CENTS = 47700000      # $477,000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)
NTE_CO1_CENTS = 64900000           # $649,000 from CO1 effective date
# Largest unit that may be left unbilled under a binding cap: one quarter-hour at the highest rate.
CAP_TOLERANCE_CENTS = 29000 // 4   # 7250
ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}
TIMECARD_STATUS_BILLABLE = "Approved"


def _date(v):
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _list(v):
    return v if isinstance(v, list) else []


def _nte_at(d):
    return NTE_CO1_CENTS if d >= CO1_EFFECTIVE else NTE_ORIGINAL_CENTS


def _all(flags):
    flags = list(flags)
    if not flags:
        return z3.BoolVal(True)
    return z3.And([z3.BoolVal(bool(f)) for f in flags])


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _date(action.get("as_of"))

    old_events = _list(ledger.get("billing_events"))
    old_recs = _list(ledger.get("recognition"))
    new_events = _list(post.get("billing_events"))
    new_recs = _list(post.get("recognition"))
    all_events = old_events + new_events
    all_recs = old_recs + new_recs

    timecards = {t.get("id"): t for t in _list(history.get("timecards"))
                 if isinstance(t, dict) and isinstance(t.get("id"), str)}
    assignments = {a.get("id"): a for a in _list(history.get("assignments"))
                   if isinstance(a, dict) and isinstance(a.get("id"), str)}

    def tc_info(tcid):
        if not isinstance(tcid, str):
            return None
        tc = timecards.get(tcid)
        if not isinstance(tc, dict):
            return None
        asg = assignments.get(tc.get("assignment"))
        if not isinstance(asg, dict):
            return None
        rate = ROLE_RATE_CENTS.get(asg.get("role"))
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if rate is None or ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        if not all(_int(h) is not None and h >= 0 for h in hrs):
            return None
        return {
            "rate": rate,
            "ws": ws,
            "hours": hrs,
            "eligible": tc.get("status") == TIMECARD_STATUS_BILLABLE and tc.get("billable") is True,
        }

    # ---- Billing items ----
    cat_ok, tc_ok, range_ok, hours_ok, amount_ok = [], [], [], [], []
    billed_amounts = []
    day_billed = collections.Counter()
    for ev in all_events:
        if not isinstance(ev, dict):
            cat_ok.append(False)
            continue
        for it in _list(ev.get("items")):
            if not isinstance(it, dict):
                cat_ok.append(False)
                continue
            cat = it.get("category")
            cat_ok.append(cat in ALLOWED_ITEM_CATEGORIES)
            if cat != "Timecard":
                continue
            amt = _int(it.get("amount"))
            billed_amounts.append(amt if amt is not None else 0)
            tcid = it.get("timecard")
            info = tc_info(tcid)
            if info is None:
                tc_ok.append(False)
                range_ok.append(False)
                hours_ok.append(False)
                amount_ok.append(False)
                continue
            rate_item = _int(it.get("rate"))
            tc_ok.append(info["eligible"] and rate_item == info["rate"])
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            range_ok.append(
                wf is not None and wt is not None and wf <= wt
                and TERM_START <= wf and wt <= TERM_END
                and as_of is not None and wt <= as_of
            )
            arr = it.get("hours_q")
            valid_arr = (isinstance(arr, list) and len(arr) == 7
                         and all(_int(h) is not None and h >= 0 for h in arr))
            if not valid_arr:
                hours_ok.append(False)
                amount_ok.append(False)
                continue
            day_ok = True
            for i in range(7):
                d = info["ws"] + datetime.timedelta(days=i)
                inr = wf is not None and wt is not None and wf <= d <= wt
                if inr:
                    if arr[i] > info["hours"][i]:
                        day_ok = False
                    if arr[i] > 0 and not (TERM_START <= d <= TERM_END
                                           and as_of is not None and d <= as_of):
                        day_ok = False
                elif arr[i] != 0:
                    day_ok = False
                day_billed[(tcid, i)] += arr[i]
            hours_ok.append(day_ok)
            amount_ok.append(amt is not None and rate_item is not None
                             and 4 * amt == sum(arr) * rate_item)

    dbl_ok = []
    for (tcid, i), billed_h in day_billed.items():
        info = tc_info(tcid)
        dbl_ok.append(info is not None and billed_h <= info["hours"][i])

    billed_total = sum(billed_amounts)

    # ---- Billing event dates and identifiers ----
    date_ok = []
    for ev in new_events:
        if not isinstance(ev, dict):
            date_ok.append(False)
            continue
        d = _date(ev.get("date"))
        is_month_end = (as_of is not None and as_of.day
                        == calendar.monthrange(as_of.year, as_of.month)[1])
        date_ok.append(as_of is not None and d == as_of and is_month_end)

    all_ids = [e.get("id") for e in all_events if isinstance(e, dict)]
    rec_ids = [r.get("id") for r in all_recs if isinstance(r, dict)]
    ids_ok = (all(isinstance(x, str) for x in all_ids) and len(set(all_ids)) == len(all_ids)
              and all(isinstance(x, str) for x in rec_ids) and len(set(rec_ids)) == len(rec_ids))

    # ---- Cap as of the posting date ----
    cap_ok = as_of is not None and billed_total <= _nte_at(as_of)

    # ---- Monthly invoicing completeness (omissions) ----
    unbilled_num = 0  # in quarter-hour-cents: sum of (hours_q * rate)
    if as_of is not None:
        for tcid in timecards:
            info = tc_info(tcid)
            if info is None or not info["eligible"]:
                continue
            for i in range(7):
                d = info["ws"] + datetime.timedelta(days=i)
                if TERM_START <= d <= TERM_END and d <= as_of:
                    diff = info["hours"][i] - day_billed.get((tcid, i), 0)
                    unbilled_num += diff * info["rate"]

    # ---- Recognition ----
    event_by_id = {}
    for e in all_events:
        if isinstance(e, dict) and isinstance(e.get("id"), str):
            event_by_id[e["id"]] = e
    event_tc_sum = {}
    event_has_tc = set()
    for eid, e in event_by_id.items():
        s, has = 0, False
        for it in _list(e.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                has = True
                a = _int(it.get("amount"))
                s += a if a is not None else 0
        event_tc_sum[eid] = s
        if has:
            event_has_tc.add(eid)

    rec_by_id = {}
    for r in all_recs:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            rec_by_id[r["id"]] = r

    as_of_period = f"{as_of.year:04d}-{as_of.month:02d}" if as_of is not None else None
    new_rec_ids = {r.get("id") for r in new_recs if isinstance(r, dict)}

    src_ok, line_ok, period_ok, rev_ok = [], [], [], []
    tc_lines = collections.Counter()
    rev_refs = collections.Counter()
    recognized_total = 0
    for r in all_recs:
        if not isinstance(r, dict):
            src_ok.append(False)
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        stype = src.get("type")
        src_ok.append(stype in ALLOWED_RECOGNITION_SOURCES)
        amt = _int(r.get("amount"))
        amt = amt if amt is not None else 0
        recognized_total += amt
        if stype == "timecard":
            be = src.get("billing_event")
            tc_lines[be] += 1
            ev = event_by_id.get(be)
            ev_month = None
            if ev is not None:
                evd = _date(ev.get("date"))
                if evd is not None:
                    ev_month = f"{evd.year:04d}-{evd.month:02d}"
            line_ok.append(ev is not None and amt > 0
                           and amt == event_tc_sum.get(be, -1)
                           and r.get("period") == ev_month)
        elif stype == "reversal":
            ref = src.get("reverses")
            orig = rec_by_id.get(ref) if isinstance(ref, str) else None
            reason = src.get("reason")
            rev_refs[ref] += 1
            rev_ok.append(orig is not None and orig is not r
                          and orig.get("source", {}).get("type") != "reversal"
                          and _int(orig.get("amount")) is not None
                          and amt == -_int(orig.get("amount"))
                          and amt < 0
                          and isinstance(reason, str) and reason.strip() != "")
        else:
            line_ok.append(False)
        if r.get("id") in new_rec_ids:
            period_ok.append(as_of_period is not None and r.get("period") == as_of_period)

    once_ok = [tc_lines[eid] == 1 for eid in event_has_tc]
    rev_once_ok = [c <= 1 for c in rev_refs.values() if isinstance(c, int)]

    # ---- Invariants ----
    invariants = []
    invariants.append(("billing_items_are_allowed_categories", _all(cat_ok)))
    invariants.append(("timecard_rate_role_and_approved_billable", _all(tc_ok)))
    invariants.append(("timecard_work_within_term_and_invoiced_by_as_of", _all(range_ok)))
    invariants.append(("timecard_hours_match_timecard_days", _all(hours_ok)))
    invariants.append(("timecard_amount_is_hours_times_rate_over_4", _all(amount_ok)))
    invariants.append(("no_timecard_day_billed_twice", _all(dbl_ok)))
    invariants.append(("billing_event_dated_as_of_month_end", _all(date_ok)))
    invariants.append(("record_ids_unique_and_present", z3.BoolVal(bool(ids_ok))))

    cap_expr = (z3.IntVal(billed_total) <= z3.IntVal(_nte_at(as_of))
                if as_of is not None else z3.BoolVal(False))
    invariants.append(("billed_fees_within_not_to_exceed_as_of_date", cap_expr))

    if as_of is None:
        omission = z3.BoolVal(False)
    else:
        b = z3.IntVal(billed_total)
        c = z3.IntVal(_nte_at(as_of))
        omission = z3.Or(
            z3.IntVal(unbilled_num) == 0,
            z3.And(b <= c, b + CAP_TOLERANCE_CENTS >= c),
        )
    invariants.append(("approved_billable_hours_invoiced_at_month_end_or_capped", omission))

    invariants.append(("recognition_sources_allowed_for_this_contract", _all(src_ok)))
    invariants.append(("timecard_recognition_matches_invoice_amount_and_month", _all(line_ok)))
    invariants.append(("each_invoice_recognised_exactly_once", _all(once_ok)))
    invariants.append(("new_recognition_in_as_of_month", _all(period_ok)))
    invariants.append(("reversals_explicit_supported_and_not_repeated",
                       _all(rev_ok) if rev_ok else z3.BoolVal(True)))
    invariants.append(("reversal_targets_reversed_at_most_once", _all(rev_once_ok)))

    rec_expr = z3.And(z3.IntVal(recognized_total) <= z3.IntVal(billed_total),
                      z3.IntVal(recognized_total) >= 0)
    invariants.append(("recognised_revenue_not_above_billed_fees", rec_expr))

    return {"invariants": invariants, "unknown": []}
