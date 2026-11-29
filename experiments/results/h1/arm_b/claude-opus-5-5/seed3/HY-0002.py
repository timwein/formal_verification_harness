import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Tidewater Plains Credit Union
# Case Management Replacement Program SOW, dated 2026-04-06.
# No change orders are recorded for this contract.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 20)
TERM_END = datetime.date(2027, 1, 1)
FIXED_FEE = 30900000  # cents

MILESTONES = {
    "M1": 11250000,
    "M2": 8450000,
    "M3": 11200000,
}

# Hours worked before this date are covered by the fixed fee.
SUPPORT_START = datetime.date(2026, 8, 31)
RATES = {"Consultant": 16500, "Project Coordinator": 11000}  # cents per hour
NTE_HOURLY = 31200000  # cents
# Largest single quarter-hour charge, used as the tolerance at the not-to-exceed cap.
MAX_QUARTER_HOUR_CHARGE = max(RATES.values()) // 4

ALLOWED_BILLING_CATEGORIES = {"Timecard", "Milestone"}
ALLOWED_REC_TYPES = {"milestone", "timecard", "reversal"}


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _S(lst):
    lst = list(lst)
    if not lst:
        return z3.IntVal(0)
    return z3.Sum(lst)


def _B(x):
    if isinstance(x, bool):
        return z3.BoolVal(x)
    return x


def _D(d):
    return z3.IntVal(d.toordinal())


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        inv.append((name, _B(cond)))

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", False)
        return {"invariants": inv, "unknown": []}
    period = "%04d-%02d" % (as_of.year, as_of.month)

    post = action.get("post")
    post = post if isinstance(post, dict) else {}

    def _lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    old_bes = _lst(ledger, "billing_events")
    old_rec = _lst(ledger, "recognition")
    new_bes = _lst(post, "billing_events")
    new_rec = _lst(post, "recognition")
    all_bes = old_bes + new_bes
    all_rec = old_rec + new_rec

    # ---------------- history (only facts dated on or before as_of) ----------------
    approved = {}
    for a in _lst(history, "approvals"):
        d = _pd(a.get("actual_date"))
        m = a.get("milestone")
        if d is not None and d <= as_of and m in MILESTONES:
            if m not in approved or d < approved[m]:
                approved[m] = d

    roles = {}
    for a in _lst(history, "assignments"):
        roles[a.get("id")] = a.get("role")

    tcs = {}
    for t in _lst(history, "timecards"):
        tid = t.get("id")
        if isinstance(tid, str):
            tcs[tid] = t

    def tc_days(tc):
        ws = _pd(tc.get("week_start"))
        hq = tc.get("hours_q")
        out = []
        if ws is None or not isinstance(hq, list):
            return out
        for i, h in enumerate(hq[:7]):
            hi = _int(h)
            if hi is None or hi < 0:
                continue
            out.append((ws + datetime.timedelta(days=i), hi))
        return out

    def eligible_day(d):
        return SUPPORT_START <= d <= TERM_END and d <= as_of

    def tc_valid(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and roles.get(tc.get("assignment")) in RATES)

    def elig_hours(tc, lo, hi):
        return sum(h for d, h in tc_days(tc) if lo <= d <= hi and eligible_day(d))

    # ---------------- id uniqueness ----------------
    old_be_ids = [b.get("id") for b in old_bes]
    old_rec_ids = [r.get("id") for r in old_rec]
    new_be_ids = [b.get("id") for b in new_bes]
    new_rec_ids = [r.get("id") for r in new_rec]
    add("new billing event ids are unique and not previously used",
        all(isinstance(i, str) for i in new_be_ids)
        and len(set(new_be_ids)) == len(new_be_ids)
        and not (set(new_be_ids) & set(old_be_ids)))
    add("new recognition line ids are unique and not previously used",
        all(isinstance(i, str) for i in new_rec_ids)
        and len(set(new_rec_ids)) == len(new_rec_ids)
        and not (set(new_rec_ids) & set(old_rec_ids)))

    # ---------------- collect timecard items ----------------
    def items_of(be):
        it = be.get("items")
        return [x for x in it if isinstance(x, dict)] if isinstance(it, list) else []

    all_tc_items = []  # (be, item, is_new)
    for be in old_bes:
        for it in items_of(be):
            if it.get("category") == "Timecard":
                all_tc_items.append((be, it, False))
    for be in new_bes:
        for it in items_of(be):
            if it.get("category") == "Timecard":
                all_tc_items.append((be, it, True))

    # ---------------- new billing events ----------------
    for bi, be in enumerate(new_bes):
        bid = be.get("id")
        bdate = _pd(be.get("date"))
        add("billing event %s dated on the month-end posting date" % bid,
            bdate is not None and _D(bdate) == _D(as_of))
        its = items_of(be)
        add("billing event %s has items" % bid,
            len(its) > 0 and isinstance(be.get("items"), list)
            and len(its) == len(be.get("items")))
        for ii, it in enumerate(its):
            cat = it.get("category")
            tag = "%s item %d" % (bid, ii)
            if cat not in ALLOWED_BILLING_CATEGORIES:
                add("%s: category %r not allowed by contract" % (tag, cat), False)
                continue
            amt = _int(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES or amt is None:
                    add("%s: valid milestone and amount" % tag, False)
                    continue
                add("%s: milestone %s billed at contract amount" % (tag, m),
                    z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                ad = approved.get(m)
                add("%s: milestone %s billed only after written acceptance" % (tag, m),
                    ad is not None and _D(ad) <= _D(as_of))
                continue
            # Timecard item
            tid = it.get("timecard")
            tc = tcs.get(tid)
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            if tc is None or wf is None or wt is None or hq is None or rate is None or amt is None:
                add("%s: timecard item well formed and references a known timecard" % tag, False)
                continue
            add("%s: timecard %s approved and billable" % (tag, tid),
                tc.get("status") == "Approved" and tc.get("billable") is True)
            role = roles.get(tc.get("assignment"))
            if role not in RATES:
                add("%s: timecard role %r has a contract rate" % (tag, role), False)
                continue
            add("%s: rate equals contract rate for %s" % (tag, role),
                z3.IntVal(rate) == z3.IntVal(RATES[role]))
            add("%s: amount equals hours times rate" % tag,
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            add("%s: hours positive" % tag, z3.IntVal(hq) > 0)
            ws = _pd(tc.get("week_start"))
            if ws is None:
                add("%s: timecard week valid" % tag, False)
                continue
            we = ws + datetime.timedelta(days=6)
            add("%s: work range within the timecard week" % tag,
                z3.And(_D(ws) <= _D(wf), _D(wf) <= _D(wt), _D(wt) <= _D(we)))
            add("%s: work dated on or after support phase start 2026-08-31" % tag,
                _D(wf) >= _D(SUPPORT_START))
            add("%s: work dated within term and not after posting date" % tag,
                z3.And(_D(wt) <= _D(TERM_END), _D(wt) <= _D(as_of)))
            add("%s: hours do not exceed eligible hours worked in range" % tag,
                z3.IntVal(hq) <= z3.IntVal(elig_hours(tc, wf, wt)))
            # no double billing of the same days on the same timecard
            overlap = False
            for (obe, oit, _n) in all_tc_items:
                if oit is it or oit.get("timecard") != tid:
                    continue
                of, ot = _pd(oit.get("work_from")), _pd(oit.get("work_to"))
                if of is None or ot is None:
                    continue
                if of <= wt and wf <= ot:
                    overlap = True
            add("%s: time on timecard %s not already invoiced" % (tag, tid), not overlap)

    # ---------------- recognition lines ----------------
    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r
    be_by_id = {}
    for be in all_bes:
        bid = be.get("id")
        if isinstance(bid, str) and bid not in be_by_id:
            be_by_id[bid] = be

    def be_tc_sum(be):
        s = 0
        for it in items_of(be):
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                s += a if a is not None else 0
        return s

    def be_has_tc(be):
        return any(it.get("category") == "Timecard" for it in items_of(be))

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    for r in new_rec:
        rid = r.get("id")
        s = src(r)
        st = s.get("type")
        amt = _int(r.get("amount"))
        tag = "recognition %s" % rid
        add("%s: period is the posting month %s" % (tag, period), r.get("period") == period)
        if st not in ALLOWED_REC_TYPES:
            add("%s: source type %r not allowed by contract" % (tag, st), False)
            continue
        if amt is None:
            add("%s: amount is an integer" % tag, False)
            continue
        if st == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES:
                add("%s: known milestone" % tag, False)
                continue
            add("%s: milestone %s recognised at contract amount" % (tag, m),
                z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
            ad = approved.get(m)
            add("%s: milestone %s recognised only after written acceptance" % (tag, m),
                ad is not None and _D(ad) <= _D(as_of))
        elif st == "timecard":
            be = be_by_id.get(s.get("billing_event"))
            if be is None or not be_has_tc(be):
                add("%s: references a billing event with time items" % tag, False)
                continue
            bd = _pd(be.get("date"))
            add("%s: recognised in the month the time was invoiced" % tag,
                bd is not None and "%04d-%02d" % (bd.year, bd.month) == r.get("period"))
            add("%s: amount equals invoiced time" % tag,
                z3.IntVal(amt) == z3.IntVal(be_tc_sum(be)))
        else:  # reversal
            orig = rec_by_id.get(s.get("reverses"))
            if orig is None or orig is r or src(orig).get("type") == "reversal":
                add("%s: reverses an existing non-reversal line" % tag, False)
                continue
            oamt = _int(orig.get("amount"))
            add("%s: reversal amount negates original" % tag,
                oamt is not None and z3.IntVal(amt) == -z3.IntVal(oamt))
            reason = s.get("reason")
            add("%s: reversal has a reason" % tag, isinstance(reason, str) and reason.strip() != "")
            cnt = sum(1 for x in all_rec if src(x).get("type") == "reversal"
                      and src(x).get("reverses") == s.get("reverses"))
            add("%s: line reversed at most once" % tag, z3.IntVal(cnt) <= 1)

    # Net recognition keyed by underlying source
    def key_of(r, depth=0):
        s = src(r)
        st = s.get("type")
        if st == "reversal":
            if depth > 0:
                return None
            o = rec_by_id.get(s.get("reverses"))
            return key_of(o, 1) if o is not None and o is not r else None
        if st == "milestone":
            return ("milestone", s.get("milestone"))
        if st == "timecard":
            return ("timecard", s.get("billing_event"))
        return (st,)

    net = {}
    for r in all_rec:
        a = _int(r.get("amount"))
        if a is None:
            continue
        k = key_of(r)
        net.setdefault(k, []).append(z3.IntVal(a))

    # ---------------- cumulative milestone rules ----------------
    for m, mamt in MILESTONES.items():
        expected = mamt if m in approved else 0
        billed = []
        for be in all_bes:
            for it in items_of(be):
                if it.get("category") == "Milestone" and it.get("milestone") == m:
                    a = _int(it.get("amount"))
                    billed.append(z3.IntVal(a if a is not None else 0))
        add("milestone %s billed exactly once if and only if accepted" % m,
            z3.And(_S(billed) == z3.IntVal(expected), z3.IntVal(len(billed)) <= 1))
        add("milestone %s revenue recognised in full if and only if accepted" % m,
            _S(net.get(("milestone", m), [])) == z3.IntVal(expected))

    # ---------------- cumulative hourly rules ----------------
    for bid, be in be_by_id.items():
        if be_has_tc(be):
            add("invoiced time on %s recognised exactly when invoiced" % bid,
                _S(net.get(("timecard", bid), [])) == z3.IntVal(be_tc_sum(be)))
    for k in net:
        if k is not None and k[0] == "timecard":
            be = be_by_id.get(k[1])
            if be is None or not be_has_tc(be):
                add("time revenue for %s has a matching invoice" % (k[1],), False)

    billed_hourly = _S(z3.IntVal(_int(it.get("amount")) or 0) for (_b, it, _n) in all_tc_items)
    add("hourly fees within not-to-exceed amount $312,000",
        billed_hourly <= z3.IntVal(NTE_HOURLY))

    eligible = 0
    for tid, tc in tcs.items():
        if not tc_valid(tc):
            continue
        rate = RATES[roles.get(tc.get("assignment"))]
        for d, h in tc_days(tc):
            if eligible_day(d):
                eligible += h * rate // 4
    E = z3.IntVal(eligible)
    add("all approved billable support hours through posting date invoiced (up to NTE)",
        z3.If(E <= z3.IntVal(NTE_HOURLY),
              billed_hourly == E,
              billed_hourly + z3.IntVal(MAX_QUARTER_HOUR_CHARGE) > z3.IntVal(NTE_HOURLY)))

    # ---------------- transaction price ceiling ----------------
    total_rec = _S(z3.IntVal(_int(r.get("amount")) or 0) for r in all_rec)
    add("cumulative revenue within transaction price",
        total_rec <= z3.IntVal(FIXED_FEE + NTE_HOURLY))

    return {"invariants": inv, "unknown": []}
