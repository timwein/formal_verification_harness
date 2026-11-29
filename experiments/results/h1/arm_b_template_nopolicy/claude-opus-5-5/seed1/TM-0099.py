import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quorum Peak Technologies / Bellamy Foods
# SOW (T&M) "Quote-to-Cash Process Redesign", dated 2025-07-18, plus CO No. 1
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 18)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)

# Hourly rates in cents per hour, by role
RATES = {
    "Engagement Manager": 29000,
    "Consultant": 19000,
    "Senior Consultant": 19000,
}

# Not-to-exceed amount on hourly fees, in cents, by effective date
NTE_SCHEDULE = [
    (AGREEMENT_DATE, 47700000),               # original SOW: $477,000
    (datetime.date(2025, 9, 29), 64900000),   # Change Order No. 1: $649,000
]

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_TYPES = {"timecard", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _nte(day):
    cap = NTE_SCHEDULE[0][1]
    for eff, val in NTE_SCHEDULE:
        if day >= eff:
            cap = val
    return cap


def _B(b):
    return z3.BoolVal(bool(b))


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    invariants.append(("posting at a month end", _B(is_month_end)))
    period = "%04d-%02d" % (as_of.year, as_of.month)
    cap = _nte(as_of)

    # ------------------------------------------------------------------
    # History (only facts dated on or before as_of)
    # ------------------------------------------------------------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assignments:
            assignments[aid] = a

    timecards = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        tid = t.get("id")
        ws = _d(t.get("week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        if tid not in timecards:
            timecards[tid] = t

    def tc_info(tid):
        """Return (week_start, hours list of 7 ints, rate or None, eligible bool) or None."""
        t = timecards.get(tid) if isinstance(tid, str) else None
        if t is None:
            return None
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        hrs2 = []
        for h in hrs:
            hi = _i(h)
            if hi is None or hi < 0:
                return None
            hrs2.append(hi)
        asg = assignments.get(t.get("assignment"))
        role = _dct(asg).get("role") if asg is not None else None
        rate = RATES.get(role) if isinstance(role, str) else None
        eligible = (t.get("status") == "Approved" and t.get("billable") is True
                    and rate is not None)
        return ws, hrs2, rate, eligible

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    ledger_bes = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    post_bes = [_dct(b) for b in _lst(post.get("billing_events"))]

    ledger_be_ids = [b.get("id") for b in ledger_bes]
    post_be_ids = [b.get("id") for b in post_bes]
    all_be_ids = ledger_be_ids + post_be_ids
    uniq_ok = all(isinstance(x, str) for x in post_be_ids) and \
        all(all_be_ids.count(x) == 1 for x in post_be_ids)
    invariants.append(("billing event ids unique", _B(uniq_ok)))

    be_date_conds = []
    for b in post_bes:
        be_date_conds.append(_B(_d(b.get("date")) == as_of))
        be_date_conds.append(_B(len(_lst(b.get("items"))) > 0 and isinstance(b.get("items"), list)))
    invariants.append(("invoice dated on posting month end and non-empty", _all(be_date_conds)))

    # Collect all timecard items (ledger + post) with parsed ranges
    def parse_item(it):
        it = _dct(it)
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        return it, wf, wt

    all_items = []  # (is_post, be_id, item, wf, wt)
    for b in ledger_bes:
        for it in _lst(b.get("items")):
            it, wf, wt = parse_item(it)
            all_items.append((False, b.get("id"), it, wf, wt))
    for b in post_bes:
        for it in _lst(b.get("items")):
            it, wf, wt = parse_item(it)
            all_items.append((True, b.get("id"), it, wf, wt))

    # Category check on posted items
    cat_conds = []
    for is_post, beid, it, wf, wt in all_items:
        if is_post:
            cat_conds.append(_B(it.get("category") in ALLOWED_ITEM_CATEGORIES))
    invariants.append(("only hourly timecard items are billable", _all(cat_conds)))

    # Validity of each posted timecard item
    item_conds = []
    for is_post, beid, it, wf, wt in all_items:
        if not is_post or it.get("category") != "Timecard":
            continue
        info = tc_info(it.get("timecard"))
        hq = _i(it.get("hours_q"))
        rate = _i(it.get("rate"))
        amt = _i(it.get("amount"))
        if info is None or wf is None or wt is None or hq is None or rate is None or amt is None:
            item_conds.append(z3.BoolVal(False))
            continue
        ws, hrs, crate, eligible = info
        week_end = ws + datetime.timedelta(days=6)
        range_ok = (wf <= wt and ws <= wf and wt <= week_end
                    and wf >= TERM_START and wt <= TERM_END and wt <= as_of)
        item_conds.append(_B(eligible))
        item_conds.append(_B(range_ok))
        if not range_ok or crate is None:
            item_conds.append(z3.BoolVal(False))
            continue
        days_hours = sum(hrs[(wf - ws).days:(wt - ws).days + 1])
        item_conds.append(z3.IntVal(hq) == z3.IntVal(days_hours))
        item_conds.append(z3.IntVal(hq) > z3.IntVal(0))
        item_conds.append(z3.IntVal(rate) == z3.IntVal(crate))
        item_conds.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(crate))
    invariants.append(("timecard items: approved billable time at contract rate", _all(item_conds)))

    # Coverage map: (timecard, date) -> count of items covering it
    coverage = {}
    for is_post, beid, it, wf, wt in all_items:
        if it.get("category") != "Timecard" or wf is None or wt is None or wf > wt:
            continue
        tid = it.get("timecard")
        if not isinstance(tid, str):
            continue
        d = wf
        n = 0
        while d <= wt and n < 400:
            coverage.setdefault((tid, d), [0, False])
            coverage[(tid, d)][0] += 1
            if is_post:
                coverage[(tid, d)][1] = True
            d += datetime.timedelta(days=1)
            n += 1

    dup_conds = []
    for (tid, d), (cnt, touched) in coverage.items():
        if not touched:
            continue
        info = tc_info(tid)
        if info is None:
            continue
        ws, hrs, crate, eligible = info
        idx = (d - ws).days
        if 0 <= idx < 7 and hrs[idx] > 0:
            dup_conds.append(z3.IntVal(cnt) == z3.IntVal(1))
    invariants.append(("no hours invoiced twice", _all(dup_conds)))

    # Not-to-exceed cap on cumulative hourly fees
    billed_amounts = []
    for is_post, beid, it, wf, wt in all_items:
        if it.get("category") == "Timecard":
            a = _i(it.get("amount"))
            billed_amounts.append(z3.IntVal(a if a is not None else 0))
    total_billed = z3.Sum(*billed_amounts) if billed_amounts else z3.IntVal(0)
    invariants.append(("cumulative hourly fees within not-to-exceed",
                       total_billed <= z3.IntVal(cap)))

    # Completeness: approved billable hours not yet invoiced must be invoiced,
    # unless the not-to-exceed leaves no room for even one quarter-hour.
    omit_conds = []
    for tid in sorted(timecards.keys()):
        info = tc_info(tid)
        if info is None:
            continue
        ws, hrs, crate, eligible = info
        if not eligible:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if hrs[i] <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                continue
            if coverage.get((tid, d), [0, False])[0] == 0:
                omit_conds.append(z3.IntVal(cap) - total_billed < z3.IntVal(crate // 4))
    invariants.append(("all approved billable hours invoiced (subject to cap)", _all(omit_conds)))

    # ------------------------------------------------------------------
    # Revenue recognition
    # ------------------------------------------------------------------
    ledger_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
    post_rec = [_dct(r) for r in _lst(post.get("recognition"))]
    all_rec = ledger_rec + post_rec
    rec_ids = [r.get("id") for r in all_rec]
    post_rec_ids = [r.get("id") for r in post_rec]
    invariants.append(("recognition ids unique",
                       _B(all(isinstance(x, str) for x in post_rec_ids)
                          and all(rec_ids.count(x) == 1 for x in post_rec_ids))))

    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    be_totals = {}
    for is_post, beid, it, wf, wt in all_items:
        if isinstance(beid, str) and it.get("category") == "Timecard":
            a = _i(it.get("amount"))
            be_totals[beid] = be_totals.get(beid, 0) + (a if a is not None else 0)
    for b in ledger_bes + post_bes:
        if isinstance(b.get("id"), str):
            be_totals.setdefault(b.get("id"), 0)

    def src(r):
        return _dct(r.get("source"))

    reversal_counts = {}
    for r in all_rec:
        s = src(r)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            reversal_counts[s["reverses"]] = reversal_counts.get(s["reverses"], 0) + 1

    rec_conds = []
    for r in post_rec:
        s = src(r)
        t = s.get("type")
        amt = _i(r.get("amount"))
        rec_conds.append(_B(r.get("period") == period))
        rec_conds.append(_B(t in ALLOWED_RECOGNITION_TYPES))
        if amt is None:
            rec_conds.append(z3.BoolVal(False))
            continue
        if t == "timecard":
            rec_conds.append(_B(s.get("billing_event") in be_totals))
            rec_conds.append(z3.IntVal(amt) > z3.IntVal(0))
        elif t == "reversal":
            tgt_id = s.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = s.get("reason")
            if tgt is None or tgt is r or src(tgt).get("type") == "reversal" \
                    or _i(tgt.get("amount")) is None:
                rec_conds.append(z3.BoolVal(False))
                continue
            rec_conds.append(z3.IntVal(amt) == -z3.IntVal(_i(tgt.get("amount"))))
            rec_conds.append(z3.IntVal(amt) < z3.IntVal(0))
            rec_conds.append(_B(isinstance(reason, str) and reason.strip() != ""))
            rec_conds.append(z3.IntVal(reversal_counts.get(tgt_id, 0)) == z3.IntVal(1))
    invariants.append(("recognition lines well-formed and in posting period", _all(rec_conds)))

    def line_be(r, depth=0):
        s = src(r)
        if s.get("type") == "timecard":
            return s.get("billing_event") if isinstance(s.get("billing_event"), str) else None
        if s.get("type") == "reversal" and depth == 0:
            tgt = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if tgt is not None and tgt is not r:
                return line_be(tgt, 1)
        return None

    net = {}
    for r in all_rec:
        be = line_be(r)
        a = _i(r.get("amount"))
        if be is not None and a is not None:
            net.setdefault(be, []).append(a)

    touched_bes = set(x for x in post_be_ids if isinstance(x, str))
    for r in post_rec:
        be = line_be(r)
        if be is not None:
            touched_bes.add(be)

    net_conds = []
    for be in sorted(touched_bes):
        n = z3.Sum(*[z3.IntVal(a) for a in net.get(be, [])]) if net.get(be) else z3.IntVal(0)
        total = z3.IntVal(be_totals.get(be, 0))
        if be in post_be_ids:
            net_conds.append(n == total)
        else:
            net_conds.append(z3.And(n <= total, n >= z3.IntVal(0)))
    invariants.append(("revenue equals amounts invoiced for time", _all(net_conds)))

    # Cumulative revenue cannot exceed cumulative invoiced hourly fees (and so the NTE)
    all_amts = [_i(r.get("amount")) for r in all_rec]
    tot_rev = z3.Sum(*[z3.IntVal(a) for a in all_amts if a is not None]) if any(
        a is not None for a in all_amts) else z3.IntVal(0)
    invariants.append(("cumulative revenue within invoiced fees and cap",
                       z3.And(tot_rev <= total_billed, tot_rev <= z3.IntVal(cap))))

    return {"invariants": invariants, "unknown": unknown}
