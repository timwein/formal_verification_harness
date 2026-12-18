import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Legacy Data Remediation, Alder & Finch / City of Easton Falls
# Time and Materials SOW, Agreement Date 2025-10-03. No Change Orders on record.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)

# Hourly rates in cents per hour, by role
RATES = {
    "Engagement Manager": 31500,
    "Consultant": 19000,
}

# Not-to-exceed amount for hourly Services, in cents
NTE = 26600000

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("as_of is a valid date", z3.BoolVal(False))
        return {"invariants": inv, "unknown": unknown}
    add("action posted at a month end", z3.BoolVal(_is_month_end(as_of)))
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history ----------------
    assign_role = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assign_role:
            assign_role[aid] = a.get("role")

    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        tid = t.get("id")
        if isinstance(tid, str) and tid not in timecards:
            timecards[tid] = t

    def tc_rate(t):
        role = assign_role.get(t.get("assignment"))
        if isinstance(role, str) and role in RATES:
            return RATES[role]
        return None

    def tc_day_hours(t, d):
        ws = _d(t.get("week_start"))
        hrs = _list(t.get("hours_q"))
        if ws is None:
            return 0
        i = (d - ws).days
        if 0 <= i < len(hrs):
            h = _int(hrs[i])
            return h if h is not None and h > 0 else 0
        return 0

    def tc_eligible(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    # Value of approved, billable hours worked within the Term up to as_of
    eligible_value = 0
    for tid, t in timecards.items():
        if not tc_eligible(t):
            continue
        rate = tc_rate(t)
        ws = _d(t.get("week_start"))
        if rate is None or ws is None:
            continue
        hrs = _list(t.get("hours_q"))
        for i in range(min(7, len(hrs))):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                h = _int(hrs[i])
                if h is not None and h > 0:
                    eligible_value += h * rate // 4

    # ---------------- billing events ----------------
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_events = [_dict(e) for e in _list(post.get("billing_events"))]
    all_events = led_events + post_events

    led_event_ids = set(e.get("id") for e in led_events)
    seen = set()
    for e in post_events:
        eid = e.get("id")
        ok = isinstance(eid, str) and eid not in led_event_ids and eid not in seen
        add("billing event id %s is new and unique" % eid, z3.BoolVal(ok))
        seen.add(eid)

    event_billed = {}
    event_date = {}
    for e in all_events:
        eid = e.get("id")
        tot = 0
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                if a is not None:
                    tot += a
        if isinstance(eid, str):
            event_billed[eid] = event_billed.get(eid, 0) + tot
            if eid not in event_date:
                event_date[eid] = _d(e.get("date"))

    # all timecard items with their position, for overlap checks
    all_tc_items = []
    for ei, e in enumerate(all_events):
        for ii, it in enumerate(_list(e.get("items"))):
            it = _dict(it)
            if it.get("category") == "Timecard":
                all_tc_items.append(((ei, ii), it))

    n_led = len(led_events)
    for pj, e in enumerate(post_events):
        ei = n_led + pj
        eid = e.get("id")
        ed = _d(e.get("date"))
        add("billing event %s dated on the as_of month end" % eid,
            z3.BoolVal(ed is not None and ed == as_of))
        items = e.get("items")
        add("billing event %s has items" % eid,
            z3.BoolVal(isinstance(items, list) and len(items) > 0))
        for ii, it in enumerate(_list(items)):
            it = _dict(it)
            tag = "%s item %d" % (eid, ii)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                add("%s: category %s not allowed (hourly T&M only)" % (tag, cat),
                    z3.BoolVal(False))
                continue
            tid = it.get("timecard")
            t = timecards.get(tid) if isinstance(tid, str) else None
            if t is None:
                add("%s: timecard exists" % tag, z3.BoolVal(False))
                continue
            add("%s: timecard approved and billable" % tag, z3.BoolVal(tc_eligible(t)))
            rate_exp = tc_rate(t)
            rate = _int(it.get("rate"))
            hq = _int(it.get("hours_q"))
            amt = _int(it.get("amount"))
            if rate_exp is None or rate is None or hq is None or amt is None:
                add("%s: role, rate, hours and amount valid" % tag, z3.BoolVal(False))
                continue
            add("%s: rate equals role rate" % tag, z3.IntVal(rate) == z3.IntVal(rate_exp))
            add("%s: amount = hours x rate" % tag,
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            ws = _d(t.get("week_start"))
            if wf is None or wt is None or ws is None:
                add("%s: work dates valid" % tag, z3.BoolVal(False))
                continue
            add("%s: work range inside timecard week" % tag,
                z3.BoolVal(ws <= wf <= wt <= ws + datetime.timedelta(days=6)))
            add("%s: work dated within the Term" % tag,
                z3.BoolVal(wf >= TERM_START and wt <= TERM_END))
            add("%s: work dated on or before as_of" % tag, z3.BoolVal(wt <= as_of))
            rng = 0
            d = wf
            while d <= wt and (d - wf).days < 8:
                rng += tc_day_hours(t, d)
                d += datetime.timedelta(days=1)
            add("%s: hours positive and not above timecard hours in range" % tag,
                z3.And(z3.IntVal(hq) > 0, z3.IntVal(hq) <= z3.IntVal(rng)))
            # no double billing of the same timecard days
            overlap = False
            for (pos, other) in all_tc_items:
                if pos == (ei, ii) or other.get("timecard") != tid:
                    continue
                of = _d(other.get("work_from"))
                ot = _d(other.get("work_to"))
                if of is None or ot is None:
                    continue
                if not (ot < wf or of > wt):
                    overlap = True
            add("%s: timecard days not already invoiced" % tag, z3.BoolVal(not overlap))

    billed_total = 0
    for (_, it) in all_tc_items:
        a = _int(it.get("amount"))
        if a is not None:
            billed_total += a

    add("cumulative hourly fees within not-to-exceed",
        z3.IntVal(billed_total) <= z3.IntVal(NTE))
    expected_billed = min(NTE, eligible_value)
    add("all approved billable hours to date invoiced (up to NTE)",
        z3.IntVal(billed_total) == z3.IntVal(expected_billed))

    # ---------------- recognition ----------------
    led_recs = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_recs = [_dict(r) for r in _list(post.get("recognition"))]
    all_recs = led_recs + post_recs

    led_rec_ids = set(r.get("id") for r in led_recs)
    seen = set()
    for r in post_recs:
        rid = r.get("id")
        ok = isinstance(rid, str) and rid not in led_rec_ids and rid not in seen
        add("recognition id %s is new and unique" % rid, z3.BoolVal(ok))
        seen.add(rid)

    rec_by_id = {}
    for r in all_recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    touched_events = set(e.get("id") for e in post_events if isinstance(e.get("id"), str))

    for r in post_recs:
        rid = r.get("id")
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        add("recognition %s period is the as_of month" % rid,
            z3.BoolVal(r.get("period") == as_of_period))
        if amt is None:
            add("recognition %s amount valid" % rid, z3.BoolVal(False))
            continue
        if st not in ALLOWED_REC_SOURCES:
            add("recognition %s: source %s not allowed on this contract" % (rid, st),
                z3.BoolVal(False))
            continue
        if st == "timecard":
            be = src.get("billing_event")
            ok = isinstance(be, str) and be in event_billed
            add("recognition %s references a billing event" % rid, z3.BoolVal(ok))
            if ok:
                bd = event_date.get(be)
                add("recognition %s not before invoice (earned when invoiced)" % rid,
                    z3.BoolVal(bd is not None and bd <= as_of))
                touched_events.add(be)
            add("recognition %s amount positive" % rid, z3.IntVal(amt) > 0)
        else:
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            ok = tgt is not None and tgt_id != rid
            reason = src.get("reason")
            add("reversal %s references an earlier line with a reason" % rid,
                z3.BoolVal(ok and isinstance(reason, str) and reason.strip() != ""))
            add("reversal %s amount negative" % rid, z3.IntVal(amt) < 0)
            if ok:
                tsrc = _dict(tgt.get("source"))
                tamt = _int(tgt.get("amount"))
                add("reversal %s does not reverse a reversal" % rid,
                    z3.BoolVal(tsrc.get("type") != "reversal" and tamt is not None))
                if tamt is not None:
                    rev_sum = 0
                    for r2 in all_recs:
                        s2 = _dict(r2.get("source"))
                        if s2.get("type") == "reversal" and s2.get("reverses") == tgt_id:
                            a2 = _int(r2.get("amount"))
                            if a2 is not None:
                                rev_sum += a2
                    add("reversal %s does not exceed the line reversed" % rid,
                        z3.IntVal(tamt) + z3.IntVal(rev_sum) >= 0)
                if tsrc.get("type") == "timecard" and isinstance(tsrc.get("billing_event"), str):
                    touched_events.add(tsrc.get("billing_event"))

    # Net recognition per billing event equals the time invoiced on it
    for be in sorted(touched_events):
        net = 0
        for r in all_recs:
            s = _dict(r.get("source"))
            a = _int(r.get("amount"))
            if a is None:
                continue
            if s.get("type") == "timecard" and s.get("billing_event") == be:
                net += a
            elif s.get("type") == "reversal":
                tgt = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
                if tgt is not None:
                    ts = _dict(tgt.get("source"))
                    if ts.get("type") == "timecard" and ts.get("billing_event") == be:
                        net += a
        add("revenue recognised for %s equals amount invoiced" % be,
            z3.IntVal(net) == z3.IntVal(event_billed.get(be, 0)))

    rec_total = 0
    for r in all_recs:
        a = _int(r.get("amount"))
        if a is not None:
            rec_total += a
    add("cumulative revenue not above cumulative invoiced",
        z3.IntVal(rec_total) <= z3.IntVal(billed_total))
    add("cumulative revenue within not-to-exceed",
        z3.IntVal(rec_total) <= z3.IntVal(NTE))

    return {"invariants": inv, "unknown": unknown}
