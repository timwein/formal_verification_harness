import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Quote-to-Cash Process Redesign"
# Provider: Tessera Systems Integration, LLC
# Client:   Wexford Hollow University
# Agreement date: 2025-09-02. No change orders are recorded.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 9, 2)
TERM_START = datetime.date(2025, 9, 15)
TERM_END = datetime.date(2026, 7, 13)

# Hourly rates, in cents per hour
RATES = {
    "Engagement Manager": 32000,
    "Solution Architect": 29000,
    "Developer": 20500,
    "Senior Consultant": 19500,
    "QA Analyst": 13500,
}

NTE_CENTS = 173_900_000              # $1,739,000 not-to-exceed for hourly fees
DISCOUNT_THRESHOLD_Q = 4240 * 4      # 4240 hours, in quarter-hours
DISCOUNT_PCT = 5                     # 5% off, rounded down to a whole dollar


def discounted_rate(rate_cents):
    dollars = rate_cents // 100
    return (dollars * (100 - DISCOUNT_PCT) // 100) * 100


ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _gi(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _L(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    return v if isinstance(v, list) else []


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", z3.BoolVal(False))
        return {"invariants": inv, "unknown": unknown}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    add("postings are made on a month end",
        z3.BoolVal(_is_month_end(as_of)))

    # ------------------------------------------------------------------
    # History: assignments and timecards
    # ------------------------------------------------------------------
    assignments = {}
    for a in _L(history, "assignments"):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a

    timecards = {}
    for t in _L(history, "timecards"):
        if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] not in timecards:
            timecards[t["id"]] = t

    tc_cache = {}

    def tc_info(tid):
        """Return (week_start, role, eligible_hours[7]) for an approved, billable
        timecard with a known role; else None."""
        if not isinstance(tid, str):
            return None
        if tid in tc_cache:
            return tc_cache[tid]
        res = None
        t = timecards.get(tid)
        try:
            if t is not None and t.get("status") == "Approved" and t.get("billable") is True:
                ws = _pd(t.get("week_start"))
                hrs = t.get("hours_q")
                a = assignments.get(t.get("assignment"))
                role = a.get("role") if isinstance(a, dict) else None
                if (ws is not None and isinstance(hrs, list) and len(hrs) == 7
                        and all(_gi(h) is not None and h >= 0 for h in hrs)
                        and role in RATES):
                    elig = []
                    for i in range(7):
                        d = ws + datetime.timedelta(days=i)
                        ok = TERM_START <= d <= TERM_END and d <= as_of
                        elig.append(hrs[i] if ok else 0)
                    res = (ws, role, elig)
        except Exception:
            res = None
        tc_cache[tid] = res
        return res

    # ------------------------------------------------------------------
    # Collect billing events and items
    # ------------------------------------------------------------------
    ledger_events = [e for e in _L(ledger, "billing_events") if isinstance(e, dict)]
    post_events_raw = _L(post, "billing_events")
    post_events = [e for e in post_events_raw if isinstance(e, dict)]
    add("posted billing events are well-formed records",
        z3.BoolVal(len(post_events) == len(post_events_raw)))

    ledger_event_ids = set(e.get("id") for e in ledger_events if isinstance(e.get("id"), str))
    all_events = {}
    for e in ledger_events + post_events:
        eid = e.get("id")
        if isinstance(eid, str) and eid not in all_events:
            all_events[eid] = e

    # Billing event id uniqueness and dating
    seen = set()
    for e in post_events:
        eid = e.get("id")
        ok_id = isinstance(eid, str) and eid not in ledger_event_ids and eid not in seen
        if isinstance(eid, str):
            seen.add(eid)
        add("billing event %s has a new, unique id" % eid, z3.BoolVal(ok_id))
        add("billing event %s is dated on the posting month end %s" % (eid, as_of.isoformat()),
            z3.BoolVal(_pd(e.get("date")) == as_of))
        add("billing event %s has an item list" % eid,
            z3.BoolVal(isinstance(e.get("items"), list)))

    def event_items(e):
        it = e.get("items")
        return [i for i in it if isinstance(i, dict)] if isinstance(it, list) else []

    def event_tc_total(e):
        tot = 0
        for it in event_items(e):
            if it.get("category") == "Timecard":
                a = _gi(it.get("amount"))
                if a is not None:
                    tot += a
        return tot

    def event_total(e):
        tot = 0
        for it in event_items(e):
            a = _gi(it.get("amount"))
            if a is not None:
                tot += a
        return tot

    # Ledger timecard items
    ledger_tc_items = []
    for e in ledger_events:
        for it in event_items(e):
            if it.get("category") == "Timecard":
                ledger_tc_items.append(it)

    post_items = []
    for e in post_events:
        raw = e.get("items") if isinstance(e.get("items"), list) else []
        add("billing event %s items are well-formed records" % e.get("id"),
            z3.BoolVal(all(isinstance(i, dict) for i in raw)))
        for it in event_items(e):
            post_items.append((e, it))

    # ------------------------------------------------------------------
    # Per-item checks on proposed items
    # ------------------------------------------------------------------
    post_tc_items = []
    for idx, (e, it) in enumerate(post_items):
        tag = "%s item %d" % (e.get("id"), idx)
        cat = it.get("category")
        add("%s: category %r is allowed on this T&M contract (hourly time only)" % (tag, cat),
            z3.BoolVal(cat in ALLOWED_ITEM_CATEGORIES))
        if cat != "Timecard":
            continue
        post_tc_items.append(it)
        tid = it.get("timecard")
        info = tc_info(tid)
        add("%s: timecard %s exists, is Approved and billable, with a contract role" % (tag, tid),
            z3.BoolVal(info is not None))
        h = _gi(it.get("hours_q"))
        r = _gi(it.get("rate"))
        amt = _gi(it.get("amount"))
        add("%s: hours, rate and amount are integers" % tag,
            z3.BoolVal(h is not None and r is not None and amt is not None))
        if h is None or r is None or amt is None:
            continue
        add("%s: hours are positive" % tag, z3.IntVal(h) > z3.IntVal(0))
        add("%s: amount = hours_q * rate / 4" % tag,
            z3.IntVal(amt) * z3.IntVal(4) == z3.IntVal(h) * z3.IntVal(r))
        wf = _pd(it.get("work_from"))
        wt = _pd(it.get("work_to"))
        add("%s: work range dates are valid" % tag, z3.BoolVal(wf is not None and wt is not None))
        if info is None or wf is None or wt is None:
            continue
        ws, role, elig = info
        full = RATES[role]
        disc = discounted_rate(full)
        add("%s: rate is the %s rate %d or its discounted rate %d" % (tag, role, full, disc),
            z3.Or(z3.IntVal(r) == z3.IntVal(full), z3.IntVal(r) == z3.IntVal(disc)))
        lo = (wf - ws).days
        hi = (wt - ws).days
        in_week = 0 <= lo <= hi <= 6
        add("%s: work range lies within the timecard week" % tag, z3.BoolVal(in_week))
        add("%s: work range lies within the Term %s to %s" % (tag, TERM_START, TERM_END),
            z3.And(z3.IntVal(wf.toordinal()) >= z3.IntVal(TERM_START.toordinal()),
                   z3.IntVal(wt.toordinal()) <= z3.IntVal(TERM_END.toordinal())))
        add("%s: work is not dated after the posting date" % tag,
            z3.IntVal(wt.toordinal()) <= z3.IntVal(as_of.toordinal()))
        if in_week:
            add("%s: hours do not exceed approved hours worked in the range" % tag,
                z3.IntVal(h) <= _zsum(elig[lo:hi + 1]))

    # ------------------------------------------------------------------
    # No double billing: interval Hall condition per timecard (ledger + post)
    # ------------------------------------------------------------------
    per_tc = {}
    billed_q = {}
    for it in ledger_tc_items + post_tc_items:
        tid = it.get("timecard")
        h = _gi(it.get("hours_q"))
        if not isinstance(tid, str) or h is None:
            continue
        billed_q[tid] = billed_q.get(tid, 0) + h
        info = tc_info(tid)
        if info is None:
            continue
        wf = _pd(it.get("work_from"))
        wt = _pd(it.get("work_to"))
        if wf is None or wt is None:
            continue
        lo = (wf - info[0]).days
        hi = (wt - info[0]).days
        if 0 <= lo <= hi <= 6:
            per_tc.setdefault(tid, []).append((lo, hi, h))
    post_tids = set(it.get("timecard") for it in post_tc_items if isinstance(it.get("timecard"), str))
    for tid in sorted(post_tids):
        info = tc_info(tid)
        if info is None or tid not in per_tc:
            continue
        elig = info[2]
        conds = []
        for a in range(7):
            for b in range(a, 7):
                inside = [h for (lo, hi, h) in per_tc[tid] if a <= lo and hi <= b]
                if inside:
                    conds.append(_zsum(inside) <= _zsum(elig[a:b + 1]))
        add("timecard %s: hours are not invoiced more than once" % tid,
            z3.And(conds) if conds else z3.BoolVal(True))
        add("timecard %s: total invoiced hours do not exceed approved hours" % tid,
            z3.IntVal(billed_q.get(tid, 0)) <= _zsum(elig))

    # ------------------------------------------------------------------
    # Not-to-exceed
    # ------------------------------------------------------------------
    all_tc_amounts = [a for a in (_gi(it.get("amount")) for it in ledger_tc_items + post_tc_items)
                      if a is not None]
    cum_amount = _zsum(all_tc_amounts)
    add("cumulative hourly fees do not exceed the NTE of %d cents" % NTE_CENTS,
        cum_amount <= z3.IntVal(NTE_CENTS))

    # ------------------------------------------------------------------
    # Volume discount: hours beyond 4240 cumulative are at the discounted rate
    # ------------------------------------------------------------------
    prior_q = sum(h for h in (_gi(it.get("hours_q")) for it in ledger_tc_items) if h is not None)
    full_q = []
    all_post_q = []
    for it in post_tc_items:
        h = _gi(it.get("hours_q"))
        r = _gi(it.get("rate"))
        info = tc_info(it.get("timecard"))
        if h is None or r is None or info is None:
            continue
        all_post_q.append(h)
        if r == RATES[info[1]]:
            full_q.append(h)
    remaining = z3.IntVal(DISCOUNT_THRESHOLD_Q) - z3.IntVal(prior_q)
    rem_nonneg = z3.If(remaining > 0, remaining, z3.IntVal(0))
    tot_post = _zsum(all_post_q)
    add("volume discount: only the first 4240 invoiced hours are at the full rate",
        _zsum(full_q) == z3.If(rem_nonneg < tot_post, rem_nonneg, tot_post))

    # ------------------------------------------------------------------
    # Completeness: all approved billable hours to date are invoiced,
    # unless the NTE prevents it
    # ------------------------------------------------------------------
    unbilled_terms = []
    min_q_cost = None
    for tid in timecards:
        info = tc_info(tid)
        if info is None:
            continue
        e_tot = sum(info[2])
        ub = e_tot - billed_q.get(tid, 0)
        if ub > 0:
            unbilled_terms.append(ub)
            cost = RATES[info[1]] // 4
            min_q_cost = cost if min_q_cost is None else min(min_q_cost, cost)
    if unbilled_terms:
        add("all approved billable hours to date are invoiced unless the NTE is reached",
            z3.Or(_zsum(unbilled_terms) == z3.IntVal(0),
                  z3.IntVal(NTE_CENTS) - cum_amount < z3.IntVal(min_q_cost)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    ledger_rec = [r for r in _L(ledger, "recognition") if isinstance(r, dict)]
    post_rec_raw = _L(post, "recognition")
    post_rec = [r for r in post_rec_raw if isinstance(r, dict)]
    add("posted recognition lines are well-formed records",
        z3.BoolVal(len(post_rec) == len(post_rec_raw)))

    ledger_rec_ids = {}
    for r in ledger_rec:
        if isinstance(r.get("id"), str) and r["id"] not in ledger_rec_ids:
            ledger_rec_ids[r["id"]] = r
    all_rec = ledger_rec + post_rec

    already_reversed = set()
    for r in ledger_rec:
        s = r.get("source")
        if isinstance(s, dict) and s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            already_reversed.add(s["reverses"])

    seen_ids = set()
    post_reversed = set()
    touched_events = set(e.get("id") for e in post_events if isinstance(e.get("id"), str))
    for r in post_rec:
        rid = r.get("id")
        ok_id = isinstance(rid, str) and rid not in ledger_rec_ids and rid not in seen_ids
        if isinstance(rid, str):
            seen_ids.add(rid)
        add("recognition %s has a new, unique id" % rid, z3.BoolVal(ok_id))
        add("recognition %s is in the posting period %s" % (rid, as_of_period),
            z3.BoolVal(r.get("period") == as_of_period))
        amt = _gi(r.get("amount"))
        add("recognition %s amount is an integer" % rid, z3.BoolVal(amt is not None))
        s = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = s.get("type")
        add("recognition %s source type %r is allowed on this contract" % (rid, st),
            z3.BoolVal(st in ALLOWED_REC_SOURCES))
        if amt is None:
            continue
        if st == "timecard":
            be = s.get("billing_event")
            ev = all_events.get(be) if isinstance(be, str) else None
            add("recognition %s references an existing billing event" % rid, z3.BoolVal(ev is not None))
            if ev is not None:
                touched_events.add(be)
                d = _pd(ev.get("date"))
                add("recognition %s is in the month its billing event was invoiced" % rid,
                    z3.BoolVal(d is not None and "%04d-%02d" % (d.year, d.month) == r.get("period")))
        elif st == "reversal":
            target = s.get("reverses")
            orig = ledger_rec_ids.get(target) if isinstance(target, str) else None
            add("reversal %s reverses an existing ledger line" % rid, z3.BoolVal(orig is not None))
            add("reversal %s states a reason" % rid,
                z3.BoolVal(isinstance(s.get("reason"), str) and s.get("reason").strip() != ""))
            if orig is not None:
                oamt = _gi(orig.get("amount"))
                add("reversal %s undoes exactly the original amount" % rid,
                    z3.BoolVal(oamt is not None) if oamt is None else
                    z3.IntVal(amt) == z3.IntVal(-oamt))
                ok_once = target not in already_reversed and target not in post_reversed
                add("reversal %s does not reverse a line twice" % rid, z3.BoolVal(ok_once))
                post_reversed.add(target)
                os_ = orig.get("source") if isinstance(orig.get("source"), dict) else {}
                add("reversal %s does not reverse a reversal" % rid,
                    z3.BoolVal(os_.get("type") != "reversal"))
                if os_.get("type") == "timecard" and isinstance(os_.get("billing_event"), str):
                    touched_events.add(os_.get("billing_event"))

    # Revenue earned when invoiced: net recognition per billing event = its fees
    for eid in sorted(touched_events):
        ev = all_events.get(eid)
        if ev is None:
            continue
        tc_line_ids = set()
        amts = []
        for r in all_rec:
            s = r.get("source") if isinstance(r.get("source"), dict) else {}
            if s.get("type") == "timecard" and s.get("billing_event") == eid:
                a = _gi(r.get("amount"))
                if a is not None:
                    amts.append(a)
                if isinstance(r.get("id"), str):
                    tc_line_ids.add(r["id"])
        for r in all_rec:
            s = r.get("source") if isinstance(r.get("source"), dict) else {}
            if s.get("type") == "reversal" and s.get("reverses") in tc_line_ids:
                a = _gi(r.get("amount"))
                if a is not None:
                    amts.append(a)
        add("billing event %s: revenue recognised equals fees invoiced" % eid,
            _zsum(amts) == z3.IntVal(event_tc_total(ev)))

    # Cumulative revenue does not exceed cumulative billing / transaction price
    rec_amts = [a for a in (_gi(r.get("amount")) for r in all_rec) if a is not None]
    bill_amts = [event_total(e) for e in all_events.values()]
    add("cumulative revenue does not exceed cumulative invoiced fees",
        _zsum(rec_amts) <= _zsum(bill_amts))
    add("cumulative revenue does not exceed the NTE",
        _zsum(rec_amts) <= z3.IntVal(NTE_CENTS))
    add("cumulative revenue is not negative", _zsum(rec_amts) >= z3.IntVal(0))

    return {"invariants": inv, "unknown": unknown}
