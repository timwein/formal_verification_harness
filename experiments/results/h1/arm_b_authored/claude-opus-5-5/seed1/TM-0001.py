import z3
import calendar
from datetime import date, timedelta

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration, LLC / Wexford Hollow University
# SOW (T&M) "Quote-to-Cash Process Redesign", Agreement Date 2025-09-02.
# No change orders have been provided.
# ---------------------------------------------------------------------------
PROVIDER = "Tessera Systems Integration, LLC"
CLIENT = "Wexford Hollow University"
PROJECT = "Quote-to-Cash Process Redesign"

TERM_START = date(2025, 9, 15)   # s.3.1
TERM_END = date(2026, 7, 13)     # s.3.1

# Exhibit A Part 1: hourly rates in cents
RATE_CARD = {
    "Engagement Manager": 32000,
    "Solution Architect": 29000,
    "Developer": 20500,
    "Senior Consultant": 19500,
    "QA Analyst": 13500,
}

NTE_CENTS = 173_900_000          # Exhibit A Part 2: $1,739,000
VD_THRESHOLD_HOURS = 4240        # s.7.1
VD_THRESHOLD_Q = VD_THRESHOLD_HOURS * 4
VD_PERCENT = 5                   # s.7.1


def _disc(rate):
    # rate less 5%, rounded down to a whole dollar (cents in, cents out)
    return ((rate * (100 - VD_PERCENT)) // 100) // 100 * 100


def _d(s):
    try:
        return date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", F)], "unknown": []}


def _check(history, ledger, action):
    inv = []

    def add(name, cond):
        if not isinstance(cond, z3.BoolRef):
            cond = z3.BoolVal(bool(cond))
        inv.append((name, cond))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", F)
        return {"invariants": inv, "unknown": []}
    as_of_period = _period(as_of)

    # s.6.1: invoicing on the last day of each month
    add("posting at month end", _month_end(as_of))

    post = _dict(action.get("post"))
    new_events = [e for e in _list(post.get("billing_events"))]
    new_rec = [r for r in _list(post.get("recognition"))]
    old_events = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    old_rec = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]

    # ---------------- history ----------------
    roles = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict) and a.get("id") is not None:
            roles[a.get("id")] = a.get("role")

    timecards = {}
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _d(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        timecards[tc.get("id")] = tc

    def tc_role(tc):
        return roles.get(tc.get("assignment"))

    def tc_ok(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and tc_role(tc) in RATE_CARD)

    def eligible_days(tc):
        """dict date -> q of approved billable hours within term and <= as_of"""
        out = {}
        if tc is None or not tc_ok(tc):
            return out
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            return out
        for i in range(min(7, len(hq))):
            q = _i(hq[i])
            if q is None or q <= 0:
                continue
            d = ws + timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                out[d] = out.get(d, 0) + q
        return out

    # ---------------- billing events ----------------
    all_events = old_events + [e for e in new_events if isinstance(e, dict)]
    event_by_id = {}
    for e in all_events:
        event_by_id.setdefault(e.get("id"), e)

    old_ev_ids = [e.get("id") for e in old_events]
    seen = set(old_ev_ids)
    for e in new_events:
        if not isinstance(e, dict):
            add("billing event well-formed", F)
            continue
        eid = e.get("id")
        add("billing event id %s unique" % eid, eid is not None and eid not in seen)
        seen.add(eid)
        ed = _d(e.get("date"))
        add("billing event %s dated on posting date" % eid, ed is not None and ed == as_of)
        items = e.get("items")
        add("billing event %s has items" % eid, isinstance(items, list) and len(items) > 0)

    # collect timecard items
    items_all = []  # (is_new, event_id, item)
    for e in old_events:
        for it in _list(e.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                items_all.append((False, e.get("id"), it))
    for e in new_events:
        if not isinstance(e, dict):
            continue
        eid = e.get("id")
        for it in _list(e.get("items")):
            if not isinstance(it, dict):
                add("item well-formed in %s" % eid, F)
                continue
            cat = it.get("category")
            add("only hourly time charges allowed (%s, %s)" % (eid, cat), cat == "Timecard")
            if cat == "Timecard":
                items_all.append((True, eid, it))

    # per-item checks for new items
    touched_tcs = set()
    for is_new, eid, it in items_all:
        if not is_new:
            continue
        tcid = it.get("timecard")
        tag = "%s/%s" % (eid, tcid)
        touched_tcs.add(tcid)
        tc = timecards.get(tcid)
        h = _i(it.get("hours_q"))
        r = _i(it.get("rate"))
        amt = _i(it.get("amount"))
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if h is None or r is None or amt is None or wf is None or wt is None:
            add("time item well-formed %s" % tag, F)
            continue
        add("timecard exists %s" % tag, tc is not None)
        if tc is None:
            continue
        add("timecard approved and billable %s" % tag,
            tc.get("status") == "Approved" and tc.get("billable") is True)
        role = tc_role(tc)
        add("role on rate card %s" % tag, role in RATE_CARD)
        ws = _d(tc.get("week_start"))
        add("work range valid %s" % tag,
            ws is not None and wf <= wt and wf >= ws and wt <= ws + timedelta(days=6)
            and wt <= as_of)
        add("work within term %s" % tag, wf >= TERM_START and wt <= TERM_END)
        add("positive hours %s" % tag, z3.IntVal(h) > 0)
        add("amount = hours x rate %s" % tag,
            z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r))
        if role in RATE_CARD:
            full = RATE_CARD[role]
            add("rate is rate-card or volume-discounted rate %s" % tag,
                z3.Or(z3.IntVal(r) == z3.IntVal(full), z3.IntVal(r) == z3.IntVal(_disc(full))))

    # hours billed within approved time, per timecard (interval Hall condition)
    for tcid in touched_tcs:
        tc = timecards.get(tcid)
        if tc is None:
            continue
        elig = eligible_days(tc)
        its = []
        for _, _, it in items_all:
            if it.get("timecard") != tcid:
                continue
            h = _i(it.get("hours_q"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            if h is None or wf is None or wt is None:
                continue
            its.append((wf, wt, h))
        starts = sorted(set(x[0] for x in its))
        ends = sorted(set(x[1] for x in its))
        conds = []
        for a in starts:
            for b in ends:
                if a > b:
                    continue
                inside = [x[2] for x in its if x[0] >= a and x[1] <= b]
                if not inside:
                    continue
                cap = sum(q for d, q in elig.items() if a <= d <= b)
                conds.append(z3.Sum([z3.IntVal(q) for q in inside]) <= z3.IntVal(cap))
        add("no hours billed beyond approved time / no duplicates (%s)" % tcid,
            z3.And(conds) if conds else T)

    # volume discount (s.7): first 4240 h at full rate, all further hours discounted
    full_q = []
    disc_q = []
    total_amt = []
    for _, _, it in items_all:
        amt = _i(it.get("amount"))
        if amt is not None:
            total_amt.append(z3.IntVal(amt))
        tc = timecards.get(it.get("timecard"))
        h = _i(it.get("hours_q"))
        r = _i(it.get("rate"))
        if tc is None or h is None or r is None:
            continue
        role = tc_role(tc)
        if role not in RATE_CARD:
            continue
        if r == RATE_CARD[role]:
            full_q.append(h)
        elif r == _disc(RATE_CARD[role]):
            disc_q.append(h)
    fq = z3.IntVal(sum(full_q))
    tq = z3.IntVal(sum(full_q) + sum(disc_q))
    VT = z3.IntVal(VD_THRESHOLD_Q)
    add("volume discount applied after 4240 invoiced hours",
        fq == z3.If(tq < VT, tq, VT))
    total_q_py = sum(full_q) + sum(disc_q)

    # NTE (s.5)
    billed_total = z3.Sum(total_amt) if total_amt else z3.IntVal(0)
    billed_total_py = sum(_i(it.get("amount")) or 0 for _, _, it in items_all)
    add("hourly fees within not-to-exceed amount", billed_total <= z3.IntVal(NTE_CENTS))

    # omission (s.6.1): approved billable hours not yet invoiced must be invoiced
    unbilled = 0
    min_qcost = None
    for tcid, tc in timecards.items():
        if not tc_ok(tc):
            continue
        el = sum(eligible_days(tc).values())
        bl = sum(_i(it.get("hours_q")) or 0 for _, _, it in items_all
                 if it.get("timecard") == tcid)
        u = el - bl
        if u > 0:
            unbilled += u
            full = RATE_CARD[tc_role(tc)]
            rate = _disc(full) if total_q_py >= VD_THRESHOLD_Q else full
            qc = rate // 4
            min_qcost = qc if min_qcost is None else min(min_qcost, qc)
    if unbilled > 0:
        headroom = z3.IntVal(NTE_CENTS) - z3.IntVal(billed_total_py)
        add("all approved billable hours invoiced (unless NTE reached)",
            z3.Or(z3.IntVal(unbilled) == 0, headroom < z3.IntVal(min_qcost)))
    else:
        add("all approved billable hours invoiced (unless NTE reached)", T)

    # ---------------- recognition ----------------
    all_rec = old_rec + [r for r in new_rec if isinstance(r, dict)]
    rec_by_id = {}
    for r in all_rec:
        rec_by_id.setdefault(r.get("id"), r)

    seen = set(r.get("id") for r in old_rec)
    events_to_check = set(e.get("id") for e in new_events if isinstance(e, dict))
    reverse_counts = {}
    for r in all_rec:
        if _dict(r.get("source")).get("type") == "reversal":
            k = _dict(r.get("source")).get("reverses")
            reverse_counts[k] = reverse_counts.get(k, 0) + 1

    for r in new_rec:
        if not isinstance(r, dict):
            add("recognition line well-formed", F)
            continue
        rid = r.get("id")
        add("recognition id %s unique" % rid, rid is not None and rid not in seen)
        seen.add(rid)
        add("recognition %s in posting month" % rid, r.get("period") == as_of_period)
        amt = _i(r.get("amount"))
        src = _dict(r.get("source"))
        st = src.get("type")
        if amt is None:
            add("recognition %s amount integer" % rid, F)
            continue
        add("recognition %s source allowed (%s)" % (rid, st), st in ("timecard", "reversal"))
        if st == "timecard":
            be = src.get("billing_event")
            ev = event_by_id.get(be)
            add("recognition %s references existing invoice" % rid, ev is not None)
            if ev is not None:
                ed = _d(ev.get("date"))
                add("recognition %s in month invoiced (earned when invoiced)" % rid,
                    ed is not None and _period(ed) == r.get("period"))
                events_to_check.add(be)
            add("recognition %s positive" % rid, z3.IntVal(amt) > 0)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id)
            ok = (tgt is not None and tgt_id != rid
                  and _dict(tgt.get("source")).get("type") != "reversal"
                  and _i(tgt.get("amount")) is not None)
            add("reversal %s targets an existing line" % rid, ok)
            if ok:
                add("reversal %s negates the original" % rid,
                    z3.IntVal(amt) == -z3.IntVal(_i(tgt.get("amount"))))
                add("line %s reversed at most once" % tgt_id, reverse_counts.get(tgt_id, 0) <= 1)
                be = _dict(tgt.get("source")).get("billing_event")
                if be is not None:
                    events_to_check.add(be)

    # revenue for each invoice equals its time charges (fees earned when invoiced)
    for be in events_to_check:
        ev = event_by_id.get(be)
        if ev is None:
            continue
        billed = [z3.IntVal(_i(it.get("amount")) or 0) for nw, eid, it in items_all if eid == be]
        lines = [r for r in all_rec
                 if _dict(r.get("source")).get("type") == "timecard"
                 and _dict(r.get("source")).get("billing_event") == be]
        line_ids = set(r.get("id") for r in lines)
        revs = [r for r in all_rec
                if _dict(r.get("source")).get("type") == "reversal"
                and _dict(r.get("source")).get("reverses") in line_ids]
        recv = [z3.IntVal(_i(r.get("amount")) or 0) for r in lines + revs]
        add("revenue recognised equals invoiced time for %s" % be,
            (z3.Sum(recv) if recv else z3.IntVal(0)) == (z3.Sum(billed) if billed else z3.IntVal(0)))

    # cumulative revenue cannot exceed the transaction price (NTE)
    rec_amts = [z3.IntVal(_i(r.get("amount")) or 0) for r in all_rec]
    add("cumulative revenue within NTE",
        (z3.Sum(rec_amts) if rec_amts else z3.IntVal(0)) <= z3.IntVal(NTE_CENTS))

    return {"invariants": inv, "unknown": []}
