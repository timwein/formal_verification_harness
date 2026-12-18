import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Reporting and Analytics Uplift"
# Alder & Finch Consulting, LLP -> Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 12, 8)
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)

# Hourly rates in cents per hour, by role
BASE_RATES = {
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}

# Change Order No. 1: signed 2026-05-04, effective 2026-05-13
CO1_SIGNED = datetime.date(2026, 5, 4)
CO1_EFFECTIVE = datetime.date(2026, 5, 13)
CO1_RATES = {"Engagement Manager": 31500}

# Not-to-exceed for hourly services, in cents (not raised by any change order)
NTE_CAP = 45400000

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


def _rate_for(role, day):
    """Contract rate (cents/hour) for a role on a day, or None if not billable."""
    if day is None or day < TERM_START or day > TERM_END:
        return None
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role in CO1_RATES and day >= CO1_EFFECTIVE:
        return CO1_RATES[role]
    return None


def _check(history, ledger, action):
    inv = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    inv.append(("action as_of is a valid date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        return inv
    as_of_ord = as_of.toordinal()
    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    def _lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    led_be = _lst(ledger, "billing_events")
    post_be = _lst(post, "billing_events")
    led_rec = _lst(ledger, "recognition")
    post_rec = _lst(post, "recognition")
    raw_post_be = post.get("billing_events") if isinstance(post.get("billing_events"), list) else []
    raw_post_rec = post.get("recognition") if isinstance(post.get("recognition"), list) else []
    inv.append(("post entries are well-formed records",
                z3.BoolVal(len(raw_post_be) == len(post_be) and len(raw_post_rec) == len(post_rec))))
    all_be = led_be + post_be
    all_rec = led_rec + post_rec

    # ---- history indices (facts only on or before as_of) ----
    assignments = {}
    for a in _lst(history, "assignments"):
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history, "timecards"):
        ws = _d(t.get("week_start"))
        if isinstance(t.get("id"), str) and ws is not None and ws <= as_of:
            timecards[t["id"]] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if isinstance(a, dict) else None

    def tc_days(tc):
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        out = []
        if ws is None or not isinstance(hq, list):
            return out
        for i, h in enumerate(hq[:7]):
            hi = _int(h)
            out.append((ws + datetime.timedelta(days=i), hi if hi is not None else 0))
        return out

    def tc_eligible(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    # ---- unique ids ----
    be_ids = [e.get("id") for e in all_be]
    post_be_ids = [e.get("id") for e in post_be]
    inv.append(("billing event ids unique (no duplicate invoice)",
                z3.BoolVal(all(isinstance(i, str) for i in post_be_ids)
                           and all(be_ids.count(i) == 1 for i in post_be_ids))))
    rec_ids = [r.get("id") for r in all_rec]
    post_rec_ids = [r.get("id") for r in post_rec]
    inv.append(("recognition ids unique",
                z3.BoolVal(all(isinstance(i, str) for i in post_rec_ids)
                           and all(rec_ids.count(i) == 1 for i in post_rec_ids))))

    # ---- collect all timecard items ----
    def items_of(e):
        it = e.get("items")
        return [x for x in it if isinstance(x, dict)] if isinstance(it, list) else []

    all_tc_items = []  # (event_id, is_post, item)
    for e in led_be:
        for it in items_of(e):
            if it.get("category") == "Timecard":
                all_tc_items.append((e.get("id"), False, it))
    for e in post_be:
        for it in items_of(e):
            if it.get("category") == "Timecard":
                all_tc_items.append((e.get("id"), True, it))

    tc_amounts = [_int(it.get("amount")) for _, _, it in all_tc_items]
    cum_after = _zsum([a for a in tc_amounts if a is not None])
    cap = z3.IntVal(NTE_CAP)

    inv.append(("hourly fees within not-to-exceed $454,000", cum_after <= cap))

    # ---- billing events in post ----
    for e in post_be:
        eid = str(e.get("id"))
        ed = _d(e.get("date"))
        inv.append(("invoice %s dated on the month-end as_of" % eid,
                    z3.And(z3.BoolVal(ed is not None and month_end),
                           z3.IntVal(ed.toordinal() if ed else -1) == z3.IntVal(as_of_ord))))
        raw_items = e.get("items")
        items = items_of(e)
        inv.append(("invoice %s has items" % eid,
                    z3.BoolVal(isinstance(raw_items, list) and len(items) > 0
                               and len(items) == len(raw_items))))
        for k, it in enumerate(items):
            cat = it.get("category")
            tag = "%s item %d" % (eid, k)
            if cat not in ALLOWED_ITEM_CATEGORIES:
                inv.append(("%s: category %r not allowed under T&M SOW" % (tag, cat), z3.BoolVal(False)))
                continue
            tcid = it.get("timecard")
            tc = timecards.get(tcid)
            inv.append(("%s: timecard exists" % tag, z3.BoolVal(tc is not None)))
            if tc is None:
                continue
            inv.append(("%s: timecard approved and billable" % tag, z3.BoolVal(tc_eligible(tc))))
            role = tc_role(tc)
            inv.append(("%s: timecard has an assignment role" % tag, z3.BoolVal(role is not None)))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            hq, rate, amt = _int(it.get("hours_q")), _int(it.get("rate")), _int(it.get("amount"))
            ok_fields = None not in (wf, wt, hq, rate, amt)
            inv.append(("%s: fields well-formed" % tag, z3.BoolVal(ok_fields)))
            if not ok_fields:
                continue
            days = tc_days(tc)
            if days:
                wk0, wk6 = days[0][0], days[-1][0]
            else:
                wk0 = wk6 = None
            inv.append(("%s: work range within timecard week, not after as_of" % tag,
                        z3.BoolVal(wk0 is not None and wk0 <= wf <= wt <= wk6 and wt <= as_of)))
            in_range = [(d, h) for d, h in days if wf <= d <= wt]
            range_sum = _zsum([h for _, h in in_range])
            # rate per day worked
            day_conds = []
            for d, h in in_range:
                if h > 0:
                    r = _rate_for(role, d)
                    day_conds.append(z3.And(z3.BoolVal(r is not None),
                                            z3.IntVal(rate) == z3.IntVal(r if r is not None else -1)))
            inv.append(("%s: rate matches contract rate for role on each work day within term" % tag,
                        z3.And(day_conds) if day_conds else z3.BoolVal(True)))
            inv.append(("%s: amount = hours x rate" % tag,
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)))
            # hours equal the timecard hours in range, or fewer only where NTE stops billing
            inv.append(("%s: hours match timecard (partial only at NTE)" % tag,
                        z3.And(z3.IntVal(hq) > 0,
                               z3.Or(z3.IntVal(hq) == range_sum,
                                     z3.And(z3.IntVal(hq) < range_sum,
                                            cum_after + z3.IntVal(rate // 4) > cap)))))
            # no double billing: no overlap with any other item on same timecard
            overlap = False
            for (oeid, _, oit) in all_tc_items:
                if oit is it or oit.get("timecard") != tcid:
                    continue
                of, ot = _d(oit.get("work_from")), _d(oit.get("work_to"))
                if of is None or ot is None:
                    continue
                if not (ot < wf or of > wt):
                    overlap = True
            inv.append(("%s: time not already invoiced" % tag, z3.BoolVal(not overlap)))

    # ---- completeness: all approved billable hours invoiced (subject to NTE) ----
    billing_action = action.get("type") == "billing_schedule" or len(post_be) > 0
    if billing_action:
        omit_conds = []
        for tcid, tc in timecards.items():
            if not tc_eligible(tc):
                continue
            role = tc_role(tc)
            covered_ranges = []
            for (_, _, it) in all_tc_items:
                if it.get("timecard") == tcid:
                    f, t = _d(it.get("work_from")), _d(it.get("work_to"))
                    if f and t:
                        covered_ranges.append((f, t))
            for d, h in tc_days(tc):
                if h <= 0 or d > as_of:
                    continue
                r = _rate_for(role, d)
                if r is None:
                    continue
                if any(f <= d <= t for f, t in covered_ranges):
                    continue
                omit_conds.append(cum_after + z3.IntVal(r // 4) > cap)
        inv.append(("all approved billable hours to date invoiced (unless NTE reached)",
                    z3.And(omit_conds) if omit_conds else z3.BoolVal(True)))

    # ---- recognition ----
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str):
            rec_by_id.setdefault(r["id"], r)
    be_by_id = {}
    for e in all_be:
        if isinstance(e.get("id"), str):
            be_by_id.setdefault(e["id"], e)

    def be_tc_total(e):
        return [a for a in (_int(it.get("amount")) for it in items_of(e)
                            if it.get("category") == "Timecard") if a is not None]

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    for r in post_rec:
        rid = str(r.get("id"))
        s = src(r)
        st = s.get("type")
        amt = _int(r.get("amount"))
        inv.append(("recognition %s amount is an integer" % rid, z3.BoolVal(amt is not None)))
        if amt is None:
            continue
        inv.append(("recognition %s in the as_of period" % rid,
                    z3.BoolVal(r.get("period") == as_of_period)))
        if st not in ALLOWED_REC_SOURCES:
            inv.append(("recognition %s: source %r not allowed under T&M SOW" % (rid, st),
                        z3.BoolVal(False)))
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            inv.append(("recognition %s references an existing invoice" % rid,
                        z3.BoolVal(isinstance(beid, str) and beid in be_by_id)))
            inv.append(("recognition %s positive" % rid, z3.IntVal(amt) > 0))
        else:
            tgt_id = s.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = s.get("reason")
            inv.append(("reversal %s references an existing non-reversal line" % rid,
                        z3.BoolVal(tgt is not None and tgt is not r and src(tgt).get("type") != "reversal"
                                   and _int(tgt.get("amount")) is not None)))
            inv.append(("reversal %s is negative with a reason" % rid,
                        z3.And(z3.IntVal(amt) < 0,
                               z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))))
            if tgt is not None and _int(tgt.get("amount")) is not None:
                revs = [_int(x.get("amount")) for x in all_rec
                        if src(x).get("type") == "reversal" and src(x).get("reverses") == tgt_id]
                revs = [v for v in revs if v is not None]
                inv.append(("reversal %s does not exceed reversed line" % rid,
                            z3.IntVal(_int(tgt.get("amount"))) + _zsum(revs) >= 0))

    # net recognition per invoice
    def net_for_event(beid):
        vals = []
        for r in all_rec:
            s = src(r)
            a = _int(r.get("amount"))
            if a is None:
                continue
            if s.get("type") == "timecard" and s.get("billing_event") == beid:
                vals.append(a)
                for x in all_rec:
                    xs = src(x)
                    xa = _int(x.get("amount"))
                    if (xa is not None and xs.get("type") == "reversal"
                            and xs.get("reverses") == r.get("id") and isinstance(r.get("id"), str)):
                        vals.append(xa)
        return _zsum(vals)

    for e in post_be:
        beid = e.get("id")
        if not isinstance(beid, str):
            continue
        inv.append(("invoice %s revenue recognised in full, once (as invoiced)" % beid,
                    net_for_event(beid) == _zsum(be_tc_total(e))))
    referenced = set()
    for r in post_rec:
        s = src(r)
        if s.get("type") == "timecard" and isinstance(s.get("billing_event"), str):
            referenced.add(s["billing_event"])
        if s.get("type") == "reversal":
            t = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if t is not None and isinstance(src(t).get("billing_event"), str):
                referenced.add(src(t)["billing_event"])
    for beid in sorted(referenced):
        e = be_by_id.get(beid)
        if e is None or e in post_be:
            continue
        inv.append(("invoice %s revenue not above amount invoiced" % beid,
                    z3.And(net_for_event(beid) <= _zsum(be_tc_total(e)), net_for_event(beid) >= 0)))

    total_rev = _zsum([a for a in (_int(r.get("amount")) for r in all_rec) if a is not None])
    inv.append(("cumulative revenue not above amounts invoiced for time", total_rev <= cum_after))
    inv.append(("cumulative revenue not above NTE", total_rev <= cap))
    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        inv = _check(history, ledger, action)
    except Exception:
        inv = [("well-formed input", z3.BoolVal(False))]
    return {"invariants": inv, "unknown": []}
