import z3
import datetime
import calendar

# ---- Contract figures (integer cents) ----
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)
SUPPORT_START = datetime.date(2026, 11, 2)
MILESTONE_AMOUNTS = {"M1": 1600000, "M2": 4800000, "M3": 3200000, "M4": 3235000}
MILESTONE_NAMES = ["M1", "M2", "M3", "M4"]
HOLDBACK = 2265000
FIXED_FEE = 15100000          # 151,000 total fixed fee (milestones + holdback)
NTE = 12500000                # 125,000 not-to-exceed for hourly fees
TOTAL_PRICE = FIXED_FEE + NTE
RATES = {"Consultant": 18500, "QA Analyst": 13500}   # cents per hour
ALLOWED_CATEGORIES = {"Timecard", "Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC = {"holdback_release"}
ALLOWED_SOURCES = {"milestone", "holdback", "timecard", "reversal"}
ONE_DAY = datetime.timedelta(days=1)


def _dicts(seq):
    if not isinstance(seq, list):
        return []
    return [x for x in seq if isinstance(x, dict)]


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _vec7(v):
    return isinstance(v, list) and len(v) == 7 and all(_is_int(h) for h in v)


def _B(v):
    return z3.BoolVal(bool(v))


def _I(v):
    return z3.IntVal(int(v))


def _all(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def _amt(x):
    if isinstance(x, dict):
        a = x.get("amount")
        return a if _is_int(a) else 0
    return 0


def _src(r):
    s = r.get("source")
    return s.get("type") if isinstance(s, dict) else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("module evaluated without error", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}

    unknown = []
    inv = []

    raw_be = post.get("billing_events", [])
    raw_rt = post.get("recognition", [])
    if raw_be is None:
        raw_be = []
    if raw_rt is None:
        raw_rt = []
    wellformed = (
        isinstance(raw_be, list) and isinstance(raw_rt, list)
        and all(isinstance(b, dict) and isinstance(b.get("items"), list)
                and all(isinstance(i, dict) for i in b["items"]) for b in raw_be)
        and all(isinstance(r, dict) and isinstance(r.get("source"), dict) for r in raw_rt)
    )
    inv.append(("well_formed_postings", _B(wellformed)))

    p_be = _dicts(raw_be)
    p_rt = _dicts(raw_rt)
    l_be = _dicts(ledger.get("billing_events"))
    l_rt = _dicts(ledger.get("recognition"))
    all_be = l_be + p_be
    all_rt = l_rt + p_rt

    def items_of(be):
        return _dicts(be.get("items"))

    def new_items(cat):
        return [it for be in p_be for it in items_of(be) if it.get("category") == cat]

    # ---- Approvals, claims, determinations ----
    approved = {}
    for a in _dicts(history.get("approvals")):
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if d is None or d > as_of:
            continue
        if m not in approved or d < approved[m]:
            approved[m] = d
    final_date = None
    if all(m in approved for m in MILESTONE_NAMES):
        final_date = max(approved[m] for m in MILESTONE_NAMES)

    determinations = _dicts(history.get("determinations"))

    # ---- Timecards and roles ----
    tcs = {}
    for t in _dicts(history.get("timecards")):
        if isinstance(t.get("id"), str):
            tcs[t["id"]] = t
    roles = {a.get("id"): a.get("role") for a in _dicts(history.get("assignments"))}

    # ---- Ledger: days already invoiced per timecard ----
    billed = {}
    for be in l_be:
        for it in items_of(be):
            if it.get("category") != "Timecard":
                continue
            tid = it.get("timecard")
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if wf and wt and wf <= wt and (wt - wf).days <= 400:
                s = billed.setdefault(tid, set())
                d = wf
                while d <= wt:
                    s.add(d)
                    d += ONE_DAY

    # ---- 1. Dates and term ----
    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("as_of is month end within term",
                _B(month_end and TERM_START <= as_of <= TERM_END)))
    inv.append(("billing events dated on as_of (month end invoicing)",
                _all([_B(_date(be.get("date")) == as_of) for be in p_be])))

    # ---- 2. Unique ids ----
    be_ids = [be.get("id") for be in all_be]
    rt_ids = [r.get("id") for r in all_rt]
    uniq = []
    for be in p_be:
        uniq.append(_B(be.get("id") is not None and be_ids.count(be.get("id")) == 1))
    for r in p_rt:
        uniq.append(_B(r.get("id") is not None and rt_ids.count(r.get("id")) == 1))
    inv.append(("unique ids for new billing events and recognition lines", _all(uniq)))

    # ---- 3. Allowed kinds ----
    kind = []
    for be in p_be:
        for it in items_of(be):
            cat = it.get("category")
            if cat not in ALLOWED_CATEGORIES:
                kind.append(_B(False))
            elif cat == "Miscellaneous Adjustment":
                kind.append(_B(it.get("component") in ALLOWED_MISC))
            else:
                kind.append(_B(True))
    for r in p_rt:
        kind.append(_B(_src(r) in ALLOWED_SOURCES))
    inv.append(("only kinds this contract allows", _all(kind)))

    # ---- 4. Milestone billing ----
    ms_bill = []
    for it in new_items("Milestone"):
        name = it.get("milestone")
        n = sum(1 for be in all_be for x in items_of(be)
                if x.get("category") == "Milestone" and x.get("milestone") == name)
        amt = it.get("amount")
        if name in MILESTONE_AMOUNTS and name in approved and _is_int(amt) and n == 1:
            ms_bill.append(_I(amt) == _I(MILESTONE_AMOUNTS[name]))
        else:
            ms_bill.append(_B(False))
    inv.append(("milestone billed only once on written acceptance at contract amount",
                _all(ms_bill)))

    # ---- 5. Milestone recognition ----
    ms_rec = []
    for r in p_rt:
        if _src(r) != "milestone":
            continue
        name = r["source"].get("milestone")
        n = sum(1 for x in all_rt if _src(x) == "milestone" and x.get("source", {}).get("milestone") == name)
        amt = r.get("amount")
        if (name in MILESTONE_AMOUNTS and name in approved and _is_int(amt) and n == 1
                and r.get("period") == _month(approved[name])):
            ms_rec.append(_I(amt) == _I(MILESTONE_AMOUNTS[name]))
        else:
            ms_rec.append(_B(False))
    inv.append(("milestone revenue on acceptance, in acceptance month, once, at amount",
                _all(ms_rec)))

    # ---- 6. Holdback billing ----
    hb_bill = []
    for it in new_items("Miscellaneous Adjustment"):
        if it.get("component") != "holdback_release":
            continue
        n = sum(1 for be in all_be for x in items_of(be)
                if x.get("category") == "Miscellaneous Adjustment"
                and x.get("component") == "holdback_release")
        amt = it.get("amount")
        hb_bill.append(_B(final_date is not None and _is_int(amt) and n == 1)
                       if not (_is_int(amt)) else
                       _all([_B(final_date is not None and n == 1), _I(amt) == _I(HOLDBACK)]))
    inv.append(("holdback billed only on Final Acceptance, once, at 22,650", _all(hb_bill)))

    # ---- 7. Holdback recognition ----
    hb_rec = []
    for r in p_rt:
        if _src(r) != "holdback":
            continue
        n = sum(1 for x in all_rt if _src(x) == "holdback")
        amt = r.get("amount")
        if final_date is not None and _is_int(amt) and n == 1 and r.get("period") == _month(final_date):
            hb_rec.append(_I(amt) == _I(HOLDBACK))
        else:
            hb_rec.append(_B(False))
    inv.append(("holdback revenue only on Final Acceptance, in that month, once", _all(hb_rec)))

    # ---- 8. Timecard items ----
    tc_conf = []
    new_billed = {k: set(v) for k, v in billed.items()}
    for be in p_be:
        for it in items_of(be):
            if it.get("category") != "Timecard":
                continue
            tid = it.get("timecard")
            tc = tcs.get(tid) if isinstance(tid, str) else None
            hq = it.get("hours_q")
            th = tc.get("hours_q") if isinstance(tc, dict) else None
            ws = _date(tc.get("week_start")) if isinstance(tc, dict) else None
            if not (isinstance(tc, dict) and ws is not None and _vec7(hq) and _vec7(th)
                    and _is_int(it.get("rate")) and _is_int(it.get("amount"))):
                tc_conf.append(_B(False))
                continue
            role = roles.get(tc.get("assignment"))
            rate = RATES.get(role)
            active = tc.get("status") == "Approved" and tc.get("billable") is True
            bset = new_billed.setdefault(tid, set())
            exp = []
            for i in range(7):
                d = ws + ONE_DAY * i
                elig = active and SUPPORT_START <= d <= as_of and d not in bset
                exp.append(th[i] if elig else 0)
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if wf and wt and wf <= wt and (wt - wf).days <= 400:
                d = wf
                while d <= wt:
                    bset.add(d)
                    d += ONE_DAY
            conds = [_all([_I(hq[i]) == _I(exp[i]) for i in range(7)])]
            conds.append(_B(rate is not None and it.get("rate") == rate))
            conds.append(_B(active))
            conds.append(_B(wf is not None and wt is not None and SUPPORT_START <= wf <= wt <= as_of))
            conds.append(z3.IntVal(4 * it["amount"]) == z3.IntVal(rate or 0) * z3.IntVal(sum(hq)))
            tc_conf.append(_all(conds))
    inv.append(("timecard items: approved, billable, after support start, unbilled hours, role rate, amount = hours*rate/4",
                _all(tc_conf)))

    # ---- 9. Not-to-exceed ----
    total = z3.IntVal(0)
    for be in all_be:
        for it in items_of(be):
            if it.get("category") == "Timecard":
                total = total + z3.IntVal(_amt(it))
    inv.append(("hourly billing within not-to-exceed amount", total <= z3.IntVal(NTE)))

    # ---- 10. Timecard revenue matches invoiced time, same month ----
    rt_tc = {}
    for r in all_rt:
        if _src(r) == "timecard":
            rt_tc.setdefault(r["source"].get("billing_event"), []).append(r)
    tc_be_ids = set()
    cov = []
    for be in all_be:
        tcitems = [it for it in items_of(be) if it.get("category") == "Timecard"]
        if not tcitems:
            continue
        bid = be.get("id")
        tc_be_ids.add(bid)
        bd = _date(be.get("date"))
        s = sum(_amt(it) for it in tcitems)
        lines = rt_tc.get(bid, [])
        if len(lines) != 1 or bd is None or not _is_int(lines[0].get("amount")):
            cov.append(_B(False))
        else:
            cov.append(_all([_B(lines[0].get("period") == _month(bd)),
                             _I(lines[0]["amount"]) == _I(s)]))
    for r in p_rt:
        if _src(r) == "timecard" and r["source"].get("billing_event") not in tc_be_ids:
            cov.append(_B(False))
    inv.append(("timecard revenue equals invoiced time, recognised in invoice month, once",
                _all(cov)))

    # ---- 11. Reversals ----
    line_by_id = {}
    for r in all_rt:
        if isinstance(r.get("id"), str):
            line_by_id.setdefault(r["id"], r)
    rev = []
    for r in p_rt:
        if _src(r) != "reversal":
            continue
        rid = r["source"].get("reverses")
        orig = None
        for x in l_rt:
            if x.get("id") == rid:
                orig = x
                break
        reason = r["source"].get("reason")
        n = sum(1 for x in all_rt if _src(x) == "reversal" and x["source"].get("reverses") == rid)
        if (orig is None or _src(orig) == "reversal" or not _is_int(orig.get("amount"))
                or not _is_int(r.get("amount")) or n != 1
                or not isinstance(reason, str) or reason.strip() == ""):
            rev.append(_B(False))
        else:
            rev.append(_all([_I(r["amount"]) == _I(-orig["amount"]),
                             _B(r.get("period") == _month(as_of))]))
    inv.append(("reversals explicit, reference an earlier line, exact negative, supported", _all(rev)))

    # ---- 12. Recognition amounts positive for non-reversals ----
    pos = []
    for r in p_rt:
        if _src(r) == "reversal":
            continue
        pos.append(_B(_is_int(r.get("amount")) and r["amount"] > 0))
    inv.append(("recognition amounts are positive", _all(pos)))

    # ---- 13. Cumulative limits ----
    def eff_type(r, depth=0):
        t = _src(r)
        if t == "reversal" and depth < 3:
            o = line_by_id.get(r["source"].get("reverses"))
            return eff_type(o, depth + 1) if o is not None else None
        return t

    net_total = z3.IntVal(0)
    fixed_net = z3.IntVal(0)
    hourly_net = z3.IntVal(0)
    for r in all_rt:
        a = _amt(r)
        net_total = net_total + z3.IntVal(a)
        et = eff_type(r)
        if et in ("milestone", "holdback"):
            fixed_net = fixed_net + z3.IntVal(a)
        if et == "timecard":
            hourly_net = hourly_net + z3.IntVal(a)
    inv.append(("cumulative recognition within transaction price", net_total <= z3.IntVal(TOTAL_PRICE)))
    inv.append(("fixed-fee recognition within 151,000", fixed_net <= z3.IntVal(FIXED_FEE)))
    inv.append(("hourly recognition within not-to-exceed", hourly_net <= z3.IntVal(NTE)))

    fixed_billed = z3.IntVal(0)
    for be in all_be:
        for it in items_of(be):
            if it.get("category") == "Milestone" or (
                    it.get("category") == "Miscellaneous Adjustment"
                    and it.get("component") == "holdback_release"):
                fixed_billed = fixed_billed + z3.IntVal(_amt(it))
    inv.append(("fixed-fee billing within 151,000", fixed_billed <= z3.IntVal(FIXED_FEE)))

    # ---- Unknown: pending judgment on a milestone being posted ----
    posted_ms = set()
    for it in new_items("Milestone"):
        posted_ms.add(it.get("milestone"))
    for r in p_rt:
        if _src(r) == "milestone":
            posted_ms.add(r["source"].get("milestone"))
    for c in _dicts(history.get("claims")):
        d = _date(c.get("claimed_date"))
        if d is None or d > as_of:
            continue
        j = c.get("judgment")
        decided = False
        for x in determinations:
            xd = _date(x.get("date"))
            if x.get("judgment") == j and xd is not None and xd <= as_of:
                decided = True
        if not decided and c.get("milestone") in posted_ms:
            unknown.append("claim on %s under %s has no recorded determination"
                           % (c.get("milestone"), j))

    return {"invariants": inv, "unknown": unknown}
