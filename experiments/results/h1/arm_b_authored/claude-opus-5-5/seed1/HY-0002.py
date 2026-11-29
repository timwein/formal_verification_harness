import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Tidewater Plains Credit Union SOW
# No change orders have been provided, so the base terms apply throughout.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 20)
TERM_END = datetime.date(2027, 1, 1)          # Term ends January 1, 2027
SUPPORT_START = datetime.date(2026, 8, 31)    # Hourly Support Services from this date

MILESTONES = {                                # Exhibit A, in cents
    "M1": 11250000,   # Configuration Complete
    "M2": 8450000,    # System Integration Testing Complete
    "M3": 11200000,   # Hypercare Complete
}
FIXED_FEE = 30900000                          # $309,000

RATES = {                                     # Exhibit B Part 1, cents per hour
    "Consultant": 16500,
    "Project Coordinator": 11000,
}
NTE = 31200000                                # $312,000 Not-to-Exceed for hourly fees

ALLOWED_ITEM_CATEGORIES = {"Timecard", "Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "timecard", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _pd(s):
    """Parse a YYYY-MM-DD date string. Return None if it cannot be parsed."""
    try:
        if not isinstance(s, str) or len(s) != 10:
            return None
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _gi(x):
    """Return x if it is a genuine int (not a bool), otherwise None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def _B(b):
    return z3.BoolVal(bool(b))


def _I(n):
    return z3.IntVal(int(n))


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        inv.append((name, cond))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _pd(action.get("as_of"))
    add("action as_of is a valid date", _B(as_of is not None))
    if as_of is None:
        as_of = datetime.date(1900, 1, 31)
    add("action posted at a month end",
        _B(as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]))
    as_of_period = _period(as_of)

    old_events = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    old_recs = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    raw_new_events = _lst(post.get("billing_events"))
    raw_new_recs = _lst(post.get("recognition"))
    add("post billing events are well-formed records",
        _B(all(isinstance(e, dict) for e in raw_new_events)))
    add("post recognition lines are well-formed records",
        _B(all(isinstance(r, dict) for r in raw_new_recs)))
    new_events = [e for e in raw_new_events if isinstance(e, dict)]
    new_recs = [r for r in raw_new_recs if isinstance(r, dict)]
    all_events = old_events + new_events
    all_recs = old_recs + new_recs

    # ---------------- history (only facts on or before as_of) ----------------
    approvals = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if not isinstance(m, str) or d is None or d > as_of:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    assignments = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a

    timecards = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] not in timecards:
            timecards[t["id"]] = t

    def tc_role(tc):
        asg = assignments.get(tc.get("assignment")) if isinstance(tc.get("assignment"), str) else None
        if asg is None:
            return None
        r = asg.get("role")
        return r if isinstance(r, str) else None

    def tc_day_hours(tc, d):
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            return 0
        i = (d - ws).days
        if i < 0 or i > 6 or i >= len(hrs):
            return 0
        h = _gi(hrs[i])
        return h if h is not None else 0

    # ---------------- structural: dates and ids ----------------
    for e in new_events:
        eid = str(e.get("id"))
        add("billing event %s dated on as_of" % eid, _B(_pd(e.get("date")) == as_of))
        items = e.get("items")
        add("billing event %s has items" % eid,
            _B(isinstance(items, list) and len(items) > 0 and all(isinstance(i, dict) for i in items)))
    for r in new_recs:
        rid = str(r.get("id"))
        add("recognition %s period is the as_of month" % rid, _B(r.get("period") == as_of_period))

    ev_ids = [e.get("id") for e in all_events]
    add("billing event ids are present and unique",
        _B(all(isinstance(i, str) for i in ev_ids) and len(set(i for i in ev_ids if isinstance(i, str))) == len(ev_ids)))
    rec_ids = [r.get("id") for r in all_recs]
    add("recognition ids are present and unique",
        _B(all(isinstance(i, str) for i in rec_ids) and len(set(i for i in rec_ids if isinstance(i, str))) == len(rec_ids)))

    # ---------------- billing items ----------------
    def items_of(e):
        return [i for i in _lst(e.get("items")) if isinstance(i, dict)]

    for e in new_events:
        eid = str(e.get("id"))
        for k, it in enumerate(items_of(e)):
            add("billing event %s item %d category allowed by contract" % (eid, k),
                _B(it.get("category") in ALLOWED_ITEM_CATEGORIES))

    # Milestone items
    ms_bill_count = {}
    for e in all_events:
        for it in items_of(e):
            if it.get("category") == "Milestone":
                m = it.get("milestone")
                ms_bill_count[m] = ms_bill_count.get(m, 0) + 1
    for m, c in ms_bill_count.items():
        add("milestone %s invoiced at most once" % str(m), _I(c) <= _I(1))

    for e in new_events:
        eid = str(e.get("id"))
        ed = _pd(e.get("date"))
        for k, it in enumerate(items_of(e)):
            if it.get("category") != "Milestone":
                continue
            m = it.get("milestone")
            amt = _gi(it.get("amount"))
            tag = "billing event %s milestone item %d" % (eid, k)
            add(tag + " names a contract milestone", _B(m in MILESTONES))
            sched = MILESTONES.get(m, 0)
            add(tag + " amount equals Exhibit A amount",
                _B(amt is not None) if amt is None else (_I(amt) == _I(sched)))
            ap = approvals.get(m)
            add(tag + " invoiced only after written acceptance",
                _B(ap is not None and ed is not None and ap <= ed))

    # Timecard items
    combined_tc_amount = 0
    for e in all_events:
        for it in items_of(e):
            if it.get("category") == "Timecard":
                a = _gi(it.get("amount"))
                combined_tc_amount += a if a is not None else 0
    add("hourly fees within Not-to-Exceed Amount", _I(combined_tc_amount) <= _I(NTE))
    at_nte = (combined_tc_amount == NTE)

    coverage = {}  # (assignment or timecard key, date) -> count
    for e in all_events:
        for it in items_of(e):
            if it.get("category") != "Timecard":
                continue
            tcid = it.get("timecard")
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            key = ("A", tc.get("assignment")) if tc is not None and isinstance(tc.get("assignment"), str) else ("T", str(tcid))
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            if wf is None or wt is None or wt < wf or (wt - wf).days > 6:
                continue
            d = wf
            while d <= wt:
                coverage[(key, d)] = coverage.get((key, d), 0) + 1
                d += datetime.timedelta(days=1)
    dup = [c for c in coverage.values() if c > 1]
    add("no work day invoiced twice",
        z3.And([_I(c) <= _I(1) for c in coverage.values()]) if coverage else _B(True))

    for e in new_events:
        eid = str(e.get("id"))
        ed = _pd(e.get("date"))
        for k, it in enumerate(items_of(e)):
            if it.get("category") != "Timecard":
                continue
            tag = "billing event %s timecard item %d" % (eid, k)
            tcid = it.get("timecard")
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            add(tag + " timecard exists", _B(tc is not None))
            if tc is None:
                continue
            add(tag + " timecard approved and billable",
                _B(tc.get("status") == "Approved" and tc.get("billable") is True))
            role = tc_role(tc)
            add(tag + " role is on the Rate Card", _B(role in RATES))
            rate = _gi(it.get("rate"))
            hq = _gi(it.get("hours_q"))
            amt = _gi(it.get("amount"))
            add(tag + " numeric fields are integers",
                _B(rate is not None and hq is not None and amt is not None))
            rate_v = rate if rate is not None else -1
            hq_v = hq if hq is not None else -1
            amt_v = amt if amt is not None else -1
            add(tag + " rate equals Rate Card rate for role",
                _I(rate_v) == _I(RATES.get(role, -2)))
            add(tag + " amount equals hours times rate",
                _I(amt_v) * _I(4) == _I(hq_v) * _I(rate_v))
            add(tag + " hours positive", _I(hq_v) > _I(0))
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            ws = _pd(tc.get("week_start"))
            ok_dates = (wf is not None and wt is not None and ws is not None and wf <= wt)
            add(tag + " work dates valid", _B(ok_dates))
            if not ok_dates:
                continue
            add(tag + " work within timecard week",
                _B(wf >= ws and wt <= ws + datetime.timedelta(days=6)))
            add(tag + " work on or after Support Services start",
                _B(wf >= SUPPORT_START))
            add(tag + " work within Term", _B(wf >= TERM_START and wt <= TERM_END))
            add(tag + " work not after invoice date", _B(ed is not None and wt <= ed))
            rng = 0
            d = wf
            n = 0
            while d <= wt and n < 8:
                rng += tc_day_hours(tc, d)
                d += datetime.timedelta(days=1)
                n += 1
            add(tag + " hours match timecard for work range",
                z3.Or(_I(hq_v) == _I(rng),
                      z3.And(_I(hq_v) < _I(rng), _B(at_nte))))

    # Completeness: approved billable support hours through as_of must be invoiced
    uncovered = []
    for tcid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = tc_role(tc)
        if role not in RATES:
            continue
        ws = _pd(tc.get("week_start"))
        if ws is None:
            continue
        key = ("A", tc.get("assignment"))
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            h = tc_day_hours(tc, d)
            if h <= 0 or d < SUPPORT_START or d > TERM_END or d > as_of:
                continue
            if coverage.get((key, d), 0) == 0 and coverage.get(("T", str(tcid)), 0) == 0:
                uncovered.append(h * RATES[role] // 4)
    if uncovered:
        add("approved billable hours invoiced at month end (subject to NTE)",
            _I(combined_tc_amount) + _I(min(uncovered)) > _I(NTE))
    else:
        add("approved billable hours invoiced at month end (subject to NTE)", _B(True))

    # ---------------- recognition ----------------
    rec_by_id = {}
    for r in all_recs:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r

    def src(r):
        return _dct(r.get("source"))

    def ramt(r):
        a = _gi(r.get("amount"))
        return a if a is not None else 0

    reversal_count = {}
    for r in all_recs:
        if src(r).get("type") == "reversal":
            t = src(r).get("reverses")
            reversal_count[t] = reversal_count.get(t, 0) + 1

    for r in new_recs:
        rid = str(r.get("id"))
        s = src(r)
        st = s.get("type")
        a = _gi(r.get("amount"))
        add("recognition %s source type allowed by contract" % rid, _B(st in ALLOWED_REC_SOURCES))
        add("recognition %s amount is an integer" % rid, _B(a is not None))
        av = a if a is not None else 0
        if st == "reversal":
            t = s.get("reverses")
            tgt = rec_by_id.get(t) if isinstance(t, str) else None
            add("reversal %s targets an existing line" % rid,
                _B(tgt is not None and tgt is not r and src(tgt).get("type") != "reversal"))
            add("reversal %s negates the target amount" % rid,
                _I(av) == _I(-ramt(tgt)) if tgt is not None else _B(False))
            add("reversal %s target reversed only once" % rid,
                _I(reversal_count.get(t, 0)) <= _I(1))
        else:
            add("recognition %s amount positive" % rid, _I(av) > _I(0))
        if st == "milestone":
            add("recognition %s names a contract milestone" % rid, _B(s.get("milestone") in MILESTONES))
        if st == "timecard":
            beid = s.get("billing_event")
            ev = None
            for e in all_events:
                if e.get("id") == beid:
                    ev = e
                    break
            add("recognition %s references an existing billing event" % rid, _B(ev is not None))
            if ev is not None:
                evd = _pd(ev.get("date"))
                add("recognition %s in month hourly fees were invoiced" % rid,
                    _B(evd is not None and _period(evd) == r.get("period")))

    def base_line(r):
        """Return the non-reversal line r stands for (itself or its reversal target)."""
        s = src(r)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            return rec_by_id.get(t) if isinstance(t, str) else None
        return r

    # Milestone revenue: earned on written acceptance
    ms_net = {}
    for r in all_recs:
        b = base_line(r)
        if b is None or src(b).get("type") != "milestone":
            continue
        m = src(b).get("milestone")
        ms_net.setdefault(m, []).append(ramt(r))
    for m in sorted(set(list(MILESTONES.keys()) + [k for k in ms_net.keys() if isinstance(k, str)])):
        expected = MILESTONES[m] if (m in MILESTONES and m in approvals) else 0
        vals = ms_net.get(m, [])
        total = z3.Sum([_I(v) for v in vals]) if vals else _I(0)
        add("milestone %s revenue equals amount earned by acceptance" % m, total == _I(expected))

    # Hourly revenue: earned when invoiced
    ev_tc_amount = {}
    for e in all_events:
        if not isinstance(e.get("id"), str):
            continue
        s = 0
        for it in items_of(e):
            if it.get("category") == "Timecard":
                a = _gi(it.get("amount"))
                s += a if a is not None else 0
        ev_tc_amount[e["id"]] = ev_tc_amount.get(e["id"], 0) + s
    tc_net = {}
    for r in all_recs:
        b = base_line(r)
        if b is None or src(b).get("type") != "timecard":
            continue
        tc_net.setdefault(src(b).get("billing_event"), []).append(ramt(r))
    keys = set(k for k, v in ev_tc_amount.items() if v != 0) | set(tc_net.keys())
    for k in sorted(keys, key=lambda x: str(x)):
        vals = tc_net.get(k, [])
        total = z3.Sum([_I(v) for v in vals]) if vals else _I(0)
        add("hourly revenue for billing event %s equals invoiced time" % str(k),
            total == _I(ev_tc_amount.get(k, 0) if isinstance(k, str) else 0))

    # Overall cap: revenue cannot exceed fixed fee plus hourly fees invoiced
    total_rev = sum(ramt(r) for r in all_recs)
    add("cumulative revenue within transaction price",
        _I(total_rev) <= _I(FIXED_FEE) + _I(min(combined_tc_amount, NTE)))

    return {"invariants": inv, "unknown": unknown}
