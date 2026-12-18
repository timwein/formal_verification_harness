import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Halcyon Wharf Partners, LLC / Pinecrest Mutual Insurance
# SOW "Order Management Implementation and Stabilization", dated 2026-05-01.
# No Change Orders have been provided, so the base terms apply throughout.
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Pinecrest Mutual Insurance Company"
AGREEMENT_DATE = datetime.date(2026, 5, 1)
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)

TOTAL_FIXED_FEE = 15100000            # $151,000
MILESTONES = {                        # payable and earned on written acceptance
    "M1": 1600000,                    # $16,000
    "M2": 4800000,                    # $48,000
    "M3": 3200000,                    # $32,000
    "M4": 3235000,                    # $32,350
}
HOLDBACK = 2265000                    # 15% of the fixed fee, earned on Final Acceptance

SUPPORT_START = datetime.date(2026, 11, 2)   # hourly support from this date
RATES = {"Consultant": 18500, "QA Analyst": 13500}   # cents per hour
NTE = 12500000                        # $125,000 cap on hourly fees

ALLOWED_CATEGORIES = {"Timecard", "Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}
ALLOWED_SOURCES = {"milestone", "holdback", "timecard", "reversal"}


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _zsum(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _src(line):
    s = line.get("source")
    return s if isinstance(s, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invs = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        invs.append((name, cond))

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    add("valid as_of date", as_of is not None)
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_month = as_of.strftime("%Y-%m")

    # -------------------- history (only facts dated <= as_of) --------------
    accepted = {}
    for a in _lst(history.get("approvals")):
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in accepted or d < accepted[m]:
                accepted[m] = d
    final_acceptance = all(m in accepted for m in MILESTONES)

    assignments = {}
    for a in _lst(history.get("assignments")):
        if a.get("id") is not None:
            assignments[a.get("id")] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        if t.get("id") is not None:
            timecards[t.get("id")] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if isinstance(a, dict) else None

    def tc_day_hours(tc):
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        out = {}
        if ws is None or not isinstance(hq, list):
            return out
        for i in range(min(7, len(hq))):
            h = _i(hq[i])
            out[ws + datetime.timedelta(days=i)] = h if (h is not None and h > 0) else 0
        return out

    # -------------------- ledger + post ------------------------------------
    L_be = _lst(ledger.get("billing_events"))
    P_be = _lst(post.get("billing_events"))
    L_rt = _lst(ledger.get("recognition"))
    P_rt = _lst(post.get("recognition"))
    all_be = [(b, False) for b in L_be] + [(b, True) for b in P_be]
    all_rt = [(r, False) for r in L_rt] + [(r, True) for r in P_rt]

    be_by_id = {}
    for b, _ in all_be:
        be_by_id.setdefault(b.get("id"), b)

    # unique ids
    be_ids = [b.get("id") for b, _ in all_be]
    add("billing event ids unique", len(be_ids) == len(set(be_ids)) and None not in be_ids)
    rt_ids = [r.get("id") for r, _ in all_rt]
    add("recognition line ids unique", len(rt_ids) == len(set(rt_ids)) and None not in rt_ids)

    # new billing events dated on the action date
    for b in P_be:
        add("invoice %s dated on as_of %s" % (b.get("id"), as_of.isoformat()),
            _d(b.get("date")) == as_of)

    # gather items
    all_items = []
    for b, new in all_be:
        for it in _lst(b.get("items")):
            all_items.append((b, it, new))
        if not isinstance(b.get("items"), list):
            add("invoice %s has an items list" % b.get("id"), False)

    # allowed kinds for new items
    for b, it, new in all_items:
        if not new:
            continue
        cat = it.get("category")
        ok = cat in ALLOWED_CATEGORIES
        if cat == "Miscellaneous Adjustment":
            ok = it.get("component") in ALLOWED_MISC_COMPONENTS
        if cat == "Milestone":
            ok = it.get("milestone") in MILESTONES
        add("item kind allowed on this contract (%s: %s %s)" %
            (b.get("id"), cat, it.get("component") or it.get("milestone") or ""), ok)

    # ---------------- timecard billing ------------------------------------
    tc_items = [(b, it, new) for b, it, new in all_items if it.get("category") == "Timecard"]
    billed_total_vals = [(_i(it.get("amount")) or 0) for _, it, _ in tc_items]
    billed_total = _zsum(billed_total_vals)
    billed_total_py = sum(billed_total_vals)

    add("hourly fees within not-to-exceed $125,000",
        billed_total <= z3.IntVal(NTE))

    coverage = {}   # (tc_id, date) -> count
    for b, it, new in tc_items:
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        tid = it.get("timecard")
        if wf is None or wt is None or wf > wt or (wt - wf).days > 6:
            continue
        d = wf
        while d <= wt:
            coverage[(tid, d)] = coverage.get((tid, d), 0) + 1
            d += datetime.timedelta(days=1)
    dup = [k for k, c in coverage.items() if c > 1]
    add("no timecard day invoiced twice", z3.IntVal(len(dup)) == z3.IntVal(0))

    for b, it, new in tc_items:
        if not new:
            continue
        name = "timecard item %s/%s" % (b.get("id"), it.get("timecard"))
        tc = timecards.get(it.get("timecard"))
        if not isinstance(tc, dict):
            add(name + " refers to a known timecard", False)
            continue
        add(name + " is Approved and billable",
            tc.get("status") == "Approved" and tc.get("billable") is True)
        role = tc_role(tc)
        rate = _i(it.get("rate"))
        hq = _i(it.get("hours_q"))
        amt = _i(it.get("amount"))
        if role not in RATES or rate is None or hq is None or amt is None:
            add(name + " has a contract role, rate, hours and amount", False)
            continue
        add(name + " rate equals %s rate" % role, z3.IntVal(rate) == z3.IntVal(RATES[role]))
        add(name + " amount = hours x rate",
            z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
        add(name + " hours not negative", z3.IntVal(hq) >= 0)
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        ws = _d(tc.get("week_start"))
        bdate = _d(b.get("date"))
        if wf is None or wt is None or ws is None or bdate is None:
            add(name + " has valid dates", False)
            continue
        add(name + " work range within the timecard week",
            ws <= wf <= wt <= ws + datetime.timedelta(days=6))
        add(name + " work on or after support start 2026-11-02", wf >= SUPPORT_START)
        add(name + " work within term ending 2027-04-29", wt <= TERM_END)
        add(name + " work not after invoice date", wt <= bdate and bdate <= as_of)
        days = tc_day_hours(tc)
        rng = []
        d = wf
        while d <= wt and (d - wf).days <= 6:
            rng.append(days.get(d, 0))
            d += datetime.timedelta(days=1)
        rng_sum = _zsum(rng)
        # full hours, or fewer only when the NTE cap is thereby reached
        add(name + " hours match the timecard (less only at the NTE cap)",
            z3.Or(z3.IntVal(hq) == rng_sum,
                  z3.And(z3.IntVal(hq) < rng_sum,
                         (z3.IntVal(NTE) - billed_total) * 4 < z3.IntVal(rate))))

    # completeness: approved, billable, support-period hours must be invoiced
    limit = min(as_of, TERM_END)
    missing = []
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = tc_role(tc)
        if role not in RATES:
            continue
        for d, h in tc_day_hours(tc).items():
            if h > 0 and SUPPORT_START <= d <= limit and (tid, d) not in coverage:
                missing.append(RATES[role])
    if missing:
        add("all approved billable support hours invoiced (up to the NTE)",
            z3.And([(z3.IntVal(NTE) - billed_total) * 4 < z3.IntVal(r) for r in missing]))

    # ---------------- milestone and holdback billing ------------------------
    for m, amt in MILESTONES.items():
        vals = [(_i(it.get("amount")) or 0) for _, it, _ in all_items
                if it.get("category") == "Milestone" and it.get("milestone") == m]
        exp = amt if m in accepted else 0
        add("%s invoiced %s (accepted: %s)" % (m, exp, m in accepted),
            _zsum(vals) == z3.IntVal(exp))
    for b, it, new in all_items:
        if new and it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
            a = _i(it.get("amount"))
            add("%s item on %s equals full milestone amount" % (it.get("milestone"), b.get("id")),
                a is not None and a == MILESTONES[it.get("milestone")])
    hb_vals = [(_i(it.get("amount")) or 0) for _, it, _ in all_items
               if it.get("category") == "Miscellaneous Adjustment"
               and it.get("component") == "holdback_release"]
    exp_hb = HOLDBACK if final_acceptance else 0
    add("holdback invoiced %s (final acceptance: %s)" % (exp_hb, final_acceptance),
        _zsum(hb_vals) == z3.IntVal(exp_hb))
    for b, it, new in all_items:
        if new and it.get("category") == "Miscellaneous Adjustment" \
                and it.get("component") == "holdback_release":
            a = _i(it.get("amount"))
            add("holdback item on %s equals $22,650" % b.get("id"),
                a is not None and a == HOLDBACK)

    # ---------------- recognition ------------------------------------------
    rt_by_id = {}
    for r, _ in all_rt:
        rt_by_id.setdefault(r.get("id"), r)

    def key(line, depth=0):
        s = _src(line)
        t = s.get("type")
        if t == "milestone":
            return ("ms", s.get("milestone"))
        if t == "holdback":
            return ("hb",)
        if t == "timecard":
            return ("tc", s.get("billing_event"))
        if t == "reversal" and depth < 5:
            ref = rt_by_id.get(s.get("reverses"))
            if isinstance(ref, dict):
                return key(ref, depth + 1)
            return ("bad", "reversal-of-unknown")
        return ("bad", t)

    net = {}
    for r, _ in all_rt:
        k = key(r)
        net.setdefault(k, []).append(_i(r.get("amount")) or 0)

    rev_count = {}
    for r, _ in all_rt:
        s = _src(r)
        if s.get("type") == "reversal":
            rev_count[s.get("reverses")] = rev_count.get(s.get("reverses"), 0) + 1

    for r in P_rt:
        rid = r.get("id")
        s = _src(r)
        t = s.get("type")
        amt = _i(r.get("amount"))
        add("recognition %s source type allowed" % rid, t in ALLOWED_SOURCES)
        add("recognition %s in period %s" % (rid, as_of_month), r.get("period") == as_of_month)
        if amt is None:
            add("recognition %s has an integer amount" % rid, False)
            continue
        if t == "reversal":
            ref = rt_by_id.get(s.get("reverses"))
            ok = isinstance(ref, dict) and ref is not r and _i(ref.get("amount")) is not None
            add("reversal %s references an existing line" % rid, ok)
            if ok:
                add("reversal %s negates the original amount" % rid,
                    z3.And(z3.IntVal(amt) < 0,
                           z3.IntVal(amt) == -z3.IntVal(_i(ref.get("amount")))))
            add("reversal %s reverses a line only once" % rid,
                rev_count.get(s.get("reverses"), 0) <= 1)
            add("reversal %s states a reason" % rid,
                isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
        else:
            add("recognition %s amount positive" % rid, z3.IntVal(amt) > 0)
        if t == "milestone":
            add("recognition %s names a contract milestone" % rid, s.get("milestone") in MILESTONES)
        if t == "timecard":
            be = be_by_id.get(s.get("billing_event"))
            bd = _d(be.get("date")) if isinstance(be, dict) else None
            add("recognition %s in month of its invoice" % rid,
                bd is not None and bd.strftime("%Y-%m") == r.get("period"))

    for m, amt in MILESTONES.items():
        exp = amt if m in accepted else 0
        add("%s revenue recognised %s" % (m, exp),
            _zsum(net.get(("ms", m), [])) == z3.IntVal(exp))
    add("holdback revenue recognised %s" % exp_hb,
        _zsum(net.get(("hb",), [])) == z3.IntVal(exp_hb))

    tc_be_amounts = {}
    for b, it, new in tc_items:
        tc_be_amounts.setdefault(b.get("id"), []).append(_i(it.get("amount")) or 0)
    for bid, vals in tc_be_amounts.items():
        add("time revenue for %s equals its invoiced time" % bid,
            _zsum(net.get(("tc", bid), [])) == _zsum(vals))
    for k, vals in net.items():
        if k[0] == "tc" and k[1] not in tc_be_amounts:
            add("no time revenue without invoiced time (%s)" % k[1], _zsum(vals) == z3.IntVal(0))
        if k[0] == "ms" and k[1] not in MILESTONES:
            add("no revenue for unknown milestone %s" % k[1], _zsum(vals) == z3.IntVal(0))
        if k[0] == "bad":
            add("no revenue of a kind this contract lacks (%s)" % k[1], _zsum(vals) == z3.IntVal(0))

    # overall ceiling
    all_amounts = [(_i(r.get("amount")) or 0) for r, _ in all_rt]
    add("total revenue within fixed fee plus hourly NTE",
        _zsum(all_amounts) <= z3.IntVal(TOTAL_FIXED_FEE + NTE))

    return {"invariants": invs, "unknown": unknown}
