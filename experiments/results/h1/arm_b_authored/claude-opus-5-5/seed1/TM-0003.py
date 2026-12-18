import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Ironbridge / Orchard Valley Health System
# Service Desk Platform Migration, T&M SOW dated 2025-11-14, plus CO-1
# ---------------------------------------------------------------------------
PROJECT = "Service Desk Platform Migration"
TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 6, 29)
CO1_EFFECTIVE = datetime.date(2026, 1, 7)

# Rates in cents per hour: (effective-from date or None, rate)
RATE_SCHEDULE = {
    "Engagement Manager": [(None, 28000), (CO1_EFFECTIVE, 29500)],
    "Senior Consultant": [(None, 24000)],
    "Project Coordinator": [(None, 10000), (CO1_EFFECTIVE, 11000)],
}
NTE_CENTS = 54300000  # $543,000; CO-1 does not raise it

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


def _pdate(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ival(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _rate_for(role, d):
    sched = RATE_SCHEDULE.get(role)
    if sched is None:
        return None
    rate = None
    for eff, r in sched:
        if eff is None or d >= eff:
            rate = r
    return rate


def _B(c):
    return z3.BoolVal(bool(c))


def _I(v):
    return z3.IntVal(int(v))


def _tc_days(tc):
    ws = _pdate(tc.get("week_start"))
    hrs = tc.get("hours_q")
    if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
        return None
    out = []
    for i in range(7):
        h = _ival(hrs[i])
        if h is None or h < 0:
            return None
        out.append((ws + datetime.timedelta(days=i), h))
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        _check(history or {}, ledger or {}, action or {}, inv, unknown)
    except Exception:
        inv.append(("well_formed_input", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": unknown}


def _check(history, ledger, action, inv, unknown):
    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        inv.append(("valid_as_of_date", z3.BoolVal(False)))
        return
    month = "%04d-%02d" % (as_of.year, as_of.month)
    inv.append(("posted_at_month_end",
                _I(as_of.day) == _I(calendar.monthrange(as_of.year, as_of.month)[1])))

    post = action.get("post") or {}
    if not isinstance(post, dict):
        post = {}
    new_bes = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    new_rts = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    old_bes = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    old_rts = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    if len(new_bes) != len(post.get("billing_events") or []) or \
            len(new_rts) != len(post.get("recognition") or []):
        inv.append(("well_formed_post", z3.BoolVal(False)))

    # ---------------- history (facts dated on or before as_of) -------------
    assignments = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict) and a.get("id") is not None:
            assignments[a.get("id")] = a
    timecards = {}
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        ws = _pdate(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        timecards[tc.get("id")] = tc

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if isinstance(a, dict) else None

    def tc_eligible(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True \
            and tc_role(tc) in RATE_SCHEDULE

    # ---------------- billing events: ids, dates -----------------------------
    old_be_ids = [e.get("id") for e in old_bes]
    seen = set(old_be_ids)
    for e in new_bes:
        eid = e.get("id")
        inv.append(("unique_billing_event_id[%s]" % eid, _B(eid is not None and eid not in seen)))
        seen.add(eid)
        inv.append(("invoice_dated_as_of_month_end[%s]" % eid, _B(e.get("date") == action.get("as_of"))))
        if not isinstance(e.get("items"), list):
            inv.append(("billing_event_items_list[%s]" % eid, z3.BoolVal(False)))

    # ---------------- per-item validation (new items) -----------------------
    billed = {}           # (tc_id, date) -> quarter hours billed (all events)
    touched = set()       # keys touched by new items

    def item_cover(item):
        """Return list of (key, qh) coverage or None."""
        tc = timecards.get(item.get("timecard"))
        if tc is None:
            return None
        days = _tc_days(tc)
        wf, wt = _pdate(item.get("work_from")), _pdate(item.get("work_to"))
        hq = _ival(item.get("hours_q"))
        if days is None or wf is None or wt is None or hq is None:
            return None
        rng = [(d, h) for d, h in days if wf <= d <= wt]
        if wf == wt:
            return [((tc.get("id"), wf), hq)]
        return [((tc.get("id"), d), h) for d, h in rng if h > 0]

    def all_items(events):
        for e in events:
            items = e.get("items")
            if not isinstance(items, list):
                continue
            for it in items:
                if isinstance(it, dict):
                    yield e, it

    for e, it in all_items(old_bes):
        if it.get("category") == "Timecard":
            cov = item_cover(it)
            if cov:
                for k, h in cov:
                    billed[k] = billed.get(k, 0) + h

    for e in new_bes:
        eid = e.get("id")
        items = e.get("items") if isinstance(e.get("items"), list) else []
        for idx, it in enumerate(items):
            tag = "%s/%d" % (eid, idx)
            if not isinstance(it, dict) or it.get("category") not in ALLOWED_ITEM_CATEGORIES:
                inv.append(("allowed_item_category[%s]" % tag, z3.BoolVal(False)))
                continue
            tc = timecards.get(it.get("timecard"))
            if tc is None:
                inv.append(("timecard_exists[%s]" % tag, z3.BoolVal(False)))
                continue
            inv.append(("timecard_approved_billable[%s]" % tag,
                        _B(tc.get("status") == "Approved" and tc.get("billable") is True)))
            role = tc_role(tc)
            if role not in RATE_SCHEDULE:
                inv.append(("role_in_rate_schedule[%s]" % tag, z3.BoolVal(False)))
                continue
            days = _tc_days(tc)
            wf, wt = _pdate(it.get("work_from")), _pdate(it.get("work_to"))
            hq, rate, amt = _ival(it.get("hours_q")), _ival(it.get("rate")), _ival(it.get("amount"))
            if days is None or wf is None or wt is None or hq is None or rate is None or amt is None:
                inv.append(("well_formed_timecard_item[%s]" % tag, z3.BoolVal(False)))
                continue
            ws = days[0][0]
            inv.append(("work_range_within_timecard_week[%s]" % tag,
                        _B(ws <= wf <= wt <= ws + datetime.timedelta(days=6))))
            rng = [(d, h) for d, h in days if wf <= d <= wt]
            worked = [(d, h) for d, h in rng if h > 0]
            inv.append(("item_has_hours[%s]" % tag, _I(hq) > 0))
            inv.append(("work_within_term[%s]" % tag,
                        _B(all(TERM_START <= d <= TERM_END for d, _ in worked))))
            inv.append(("work_not_after_as_of[%s]" % tag,
                        _B(all(d <= as_of for d, _ in worked))))
            inv.append(("rate_per_schedule_on_work_date[%s]" % tag,
                        z3.And([_I(rate) == _I(_rate_for(role, d)) for d, _ in worked])
                        if worked else z3.BoolVal(False)))
            total_h = sum(h for _, h in rng)
            if wf == wt:
                inv.append(("hours_match_timecard[%s]" % tag,
                            z3.And(_I(hq) > 0, _I(hq) <= _I(total_h))))
            else:
                inv.append(("hours_match_timecard[%s]" % tag, _I(hq) == _I(total_h)))
            inv.append(("amount_equals_hours_times_rate[%s]" % tag,
                        _I(amt) * 4 == _I(hq) * _I(rate)))
            cov = item_cover(it)
            if cov:
                for k, h in cov:
                    billed[k] = billed.get(k, 0) + h
                    touched.add(k)

    # ---------------- duplicates -------------------------------------------
    day_hours = {}
    for tid, tc in timecards.items():
        days = _tc_days(tc)
        if days:
            for d, h in days:
                day_hours[(tid, d)] = h
    for k in sorted(touched, key=lambda x: (str(x[0]), x[1])):
        inv.append(("no_duplicate_billing[%s %s]" % (k[0], k[1].isoformat()),
                    _I(billed.get(k, 0)) <= _I(day_hours.get(k, 0))))

    # ---------------- Not-to-Exceed ----------------------------------------
    def tc_amounts(events):
        out = []
        for e, it in all_items(events):
            if it.get("category") == "Timecard":
                a = _ival(it.get("amount"))
                if a is not None:
                    out.append(a)
        return out

    amounts_all = tc_amounts(old_bes) + tc_amounts(new_bes)
    total_billed = sum(amounts_all)
    total_expr = z3.Sum([_I(a) for a in amounts_all]) if amounts_all else _I(0)

    cap = NTE_CENTS
    cap_known = True
    if total_billed > NTE_CENTS:
        dets = []
        for d in history.get("determinations") or []:
            if isinstance(d, dict):
                dd = _pdate(d.get("date"))
                if dd is not None and dd <= as_of:
                    dets.append((dd, d))
        dets.sort(key=lambda x: x[0])
        if not dets:
            cap_known = False
            unknown.append("Invoicing exceeds the $543,000 Not-to-Exceed Amount; Section 6 allows a "
                           "reasonable excess to complete work in progress only with Client agreement, "
                           "and no determination is recorded")
        else:
            det = dets[-1][1]
            if det.get("granted") is True:
                amt = _ival(det.get("amount"))
                if amt is None:
                    cap_known = False
                    unknown.append("Section 6 excess over the Not-to-Exceed Amount was granted but no "
                                   "agreed amount is recorded")
                else:
                    cap = NTE_CENTS + amt
    if cap_known:
        inv.append(("not_to_exceed", total_expr <= _I(cap)))

    # ---------------- omission: approved billable hours must be invoiced -----
    if cap_known:
        for tid in sorted(timecards, key=lambda x: str(x)):
            tc = timecards[tid]
            if not tc_eligible(tc):
                continue
            days = _tc_days(tc)
            if not days:
                continue
            role = tc_role(tc)
            conds = []
            for d, h in days:
                if h <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                    continue
                rem = h - billed.get((tid, d), 0)
                if rem > 0:
                    r = _rate_for(role, d)
                    conds.append(total_expr * 4 + _I(r) > _I(cap) * 4)
            if conds:
                inv.append(("invoice_all_approved_hours[%s]" % tid, z3.And(conds)))

    # ---------------- recognition ------------------------------------------
    all_events = {}
    for e in old_bes + new_bes:
        all_events.setdefault(e.get("id"), e)

    def event_tc_total(e):
        return sum(tc_amounts([e]))

    all_rts = old_rts + new_rts
    rt_by_id = {}
    for r in all_rts:
        rt_by_id.setdefault(r.get("id"), r)

    seen_rt = set(r.get("id") for r in old_rts)
    events_to_check = set(e.get("id") for e in new_bes)
    for r in new_rts:
        rid = r.get("id")
        inv.append(("unique_recognition_id[%s]" % rid, _B(rid is not None and rid not in seen_rt)))
        seen_rt.add(rid)
        inv.append(("recognition_period_is_as_of_month[%s]" % rid, _B(r.get("period") == month)))
        amt = _ival(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        if amt is None or st not in ALLOWED_RECOGNITION_SOURCES:
            inv.append(("allowed_recognition_source[%s]" % rid, z3.BoolVal(False)))
            continue
        if st == "timecard":
            be = src.get("billing_event")
            ev = all_events.get(be)
            inv.append(("recognition_references_invoice[%s]" % rid,
                        _B(ev is not None and _pdate(ev.get("date")) is not None
                           and _pdate(ev.get("date")) <= as_of)))
            if ev is not None:
                events_to_check.add(be)
        else:
            tgt = rt_by_id.get(src.get("reverses"))
            ok = tgt is not None and tgt is not r and \
                (tgt.get("source") or {}).get("type") != "reversal" and \
                _ival(tgt.get("amount")) is not None
            inv.append(("reversal_targets_existing_line[%s]" % rid, _B(ok)))
            inv.append(("reversal_is_negative[%s]" % rid, _I(amt) < 0))
            inv.append(("reversal_has_reason[%s]" % rid, _B(bool(src.get("reason")))))
            if ok:
                tot_rev = sum(_ival(x.get("amount")) or 0 for x in all_rts
                              if (x.get("source") or {}).get("type") == "reversal"
                              and (x.get("source") or {}).get("reverses") == tgt.get("id"))
                inv.append(("reversal_not_more_than_original[%s]" % rid,
                            _I(tot_rev) + _I(_ival(tgt.get("amount"))) >= 0))
                tsrc = tgt.get("source") or {}
                if tsrc.get("type") == "timecard" and tsrc.get("billing_event") in all_events:
                    events_to_check.add(tsrc.get("billing_event"))

    for be in sorted(events_to_check, key=lambda x: str(x)):
        ev = all_events.get(be)
        if ev is None:
            continue
        lines = []
        tc_line_ids = set()
        for x in all_rts:
            s = x.get("source") or {}
            if s.get("type") == "timecard" and s.get("billing_event") == be:
                a = _ival(x.get("amount"))
                if a is not None:
                    lines.append(a)
                    tc_line_ids.add(x.get("id"))
        for x in all_rts:
            s = x.get("source") or {}
            if s.get("type") == "reversal" and s.get("reverses") in tc_line_ids:
                a = _ival(x.get("amount"))
                if a is not None:
                    lines.append(a)
        net = z3.Sum([_I(a) for a in lines]) if lines else _I(0)
        inv.append(("revenue_equals_invoiced_time[%s]" % be, net == _I(event_tc_total(ev))))

    rec_amts = [_ival(x.get("amount")) for x in all_rts if _ival(x.get("amount")) is not None]
    rec_expr = z3.Sum([_I(a) for a in rec_amts]) if rec_amts else _I(0)
    inv.append(("revenue_not_above_invoiced", rec_expr <= total_expr))
