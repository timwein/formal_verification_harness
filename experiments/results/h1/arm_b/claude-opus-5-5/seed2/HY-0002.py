import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Tidewater Plains Credit Union
# Case Management Replacement Program, SOW dated 2026-04-06
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 20)
TERM_END = datetime.date(2027, 1, 1)          # inclusive last day of Term
SUPPORT_START = datetime.date(2026, 8, 31)    # hourly support charged from this date
FIXED_FEE = 30900000                          # $309,000.00
MILESTONES = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
RATES = {"Consultant": 16500, "Project Coordinator": 11000}   # cents per hour
NTE = 31200000                                # $312,000.00 hourly not-to-exceed
MAX_RATE = 16500                              # tolerance at the NTE boundary (one hour, top rate)
ALLOWED_CATEGORIES = ("Timecard", "Milestone")
ALLOWED_SOURCES = ("milestone", "timecard", "reversal")


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _period_ok(p):
    try:
        if not isinstance(p, str) or len(p) != 7:
            return False
        datetime.datetime.strptime(p + "-01", "%Y-%m-%d")
        return True
    except Exception:
        return False


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _key(x):
    try:
        hash(x)
        return x
    except Exception:
        return repr(x)


def _tc_days(tc):
    """Return list of (date, hours_q) for a timecard, or None if malformed."""
    ws = _d(tc.get("week_start")) if isinstance(tc, dict) else None
    hq = tc.get("hours_q") if isinstance(tc, dict) else None
    if ws is None or not isinstance(hq, list) or len(hq) != 7:
        return None
    out = []
    for i, h in enumerate(hq):
        hi = _i(h)
        if hi is None or hi < 0:
            return None
        out.append((ws + datetime.timedelta(days=i), hi))
    return out


def _eligible_day(d, as_of):
    return d >= SUPPORT_START and d >= TERM_START and d <= TERM_END and d <= as_of


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, e):
        if not isinstance(e, z3.BoolRef):
            e = z3.BoolVal(bool(e))
        inv.append((name, e))

    I = z3.IntVal

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("valid as_of date", False)
        as_of = datetime.date(1900, 1, 31)
    as_of_month = _month(as_of)
    add("action posted at month end",
        as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def _lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return v if isinstance(v, list) else []

    old_be = _lst(ledger, "billing_events")
    new_be = _lst(post, "billing_events")
    old_rt = _lst(ledger, "recognition")
    new_rt = _lst(post, "recognition")

    # ---------------- history (only facts on or before as_of) ---------------
    approvals = {}
    for a in _lst(history, "approvals"):
        if not isinstance(a, dict):
            continue
        ad = _d(a.get("actual_date"))
        m = a.get("milestone")
        if ad is None or ad > as_of or not isinstance(m, str):
            continue
        if m not in approvals or ad < approvals[m]:
            approvals[m] = ad

    roles = {}
    for a in _lst(history, "assignments"):
        if isinstance(a, dict) and _key(a.get("id")) not in roles:
            roles[_key(a.get("id"))] = a.get("role")

    tcs = {}
    for tc in _lst(history, "timecards"):
        if isinstance(tc, dict):
            k = _key(tc.get("id"))
            if k not in tcs:
                tcs[k] = tc

    def tc_valid(tc):
        ws = _d(tc.get("week_start"))
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and ws is not None and ws <= as_of)

    def tc_rate(tc):
        return RATES.get(roles.get(_key(tc.get("assignment"))))

    def tc_eligible_q(tc):
        days = _tc_days(tc)
        if days is None:
            return 0
        return sum(h for d, h in days if _eligible_day(d, as_of))

    # ---------------- billing events ----------------------------------------
    all_be = [(b, False) for b in old_be] + [(b, True) for b in new_be]
    be_ids = []
    be_dates = {}
    be_tc_amounts = {}          # be id -> list of IntVal amounts
    tc_billed_q = {}            # timecard id -> list of IntVal hours
    hourly_amounts = []
    ms_billed = {m: 0 for m in MILESTONES}

    for idx, (be, is_new) in enumerate(all_be):
        if not isinstance(be, dict):
            add("billing event %d well formed" % idx, False)
            continue
        bid = _key(be.get("id"))
        be_ids.append(bid)
        bdate = _d(be.get("date"))
        tag = "billing event %s" % (bid,)
        if bdate is None:
            add(tag + ": valid date", False)
            continue
        be_dates[bid] = bdate
        if is_new:
            add(tag + ": dated on the action month end", bdate == as_of)
        items = be.get("items")
        if not isinstance(items, list):
            add(tag + ": items list", False)
            continue
        for j, it in enumerate(items):
            itag = "%s item %d" % (tag, j)
            if not isinstance(it, dict):
                add(itag + ": well formed", False)
                continue
            cat = it.get("category")
            if cat not in ALLOWED_CATEGORIES:
                add(itag + ": category %r not provided for by contract" % (cat,), False)
                continue
            amt = _i(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if not isinstance(m, str) or m not in MILESTONES:
                    add(itag + ": known milestone", False)
                    continue
                ms_billed[m] += 1
                add(itag + ": milestone amount per contract",
                    z3.BoolVal(False) if amt is None else I(amt) == I(MILESTONES[m]))
                ap = approvals.get(m)
                add(itag + ": %s billed only after written acceptance" % m,
                    ap is not None and ap <= bdate)
                continue
            # Timecard item
            tcid = _key(it.get("timecard"))
            tc = tcs.get(tcid)
            if tc is None:
                add(itag + ": timecard exists", False)
                continue
            add(itag + ": timecard approved", tc.get("status") == "Approved")
            add(itag + ": timecard billable", tc.get("billable") is True)
            ws = _d(tc.get("week_start"))
            add(itag + ": timecard dated on or before as_of", ws is not None and ws <= as_of)
            exp_rate = tc_rate(tc)
            rate = _i(it.get("rate"))
            hq = _i(it.get("hours_q"))
            if exp_rate is None or rate is None or hq is None or amt is None:
                add(itag + ": role, rate, hours and amount valid", False)
                continue
            add(itag + ": rate for role", I(rate) == I(exp_rate))
            add(itag + ": amount = hours x rate", I(amt) * 4 == I(hq) * I(rate))
            add(itag + ": positive hours", I(hq) > 0)
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            days = _tc_days(tc)
            if wf is None or wt is None or days is None or ws is None:
                add(itag + ": valid work range", False)
                continue
            add(itag + ": work range ordered and inside timecard week",
                wf <= wt and wf >= ws and wt <= ws + datetime.timedelta(days=6))
            add(itag + ": no charge for work before support phase", wf >= SUPPORT_START)
            add(itag + ": work within Term", wf >= TERM_START and wt <= TERM_END)
            add(itag + ": work not after invoice date", wt <= bdate and wt <= as_of)
            range_q = sum(h for d, h in days if wf <= d <= wt)
            add(itag + ": hours not above timecard hours in range", I(hq) <= I(range_q))
            tc_billed_q.setdefault(tcid, []).append(I(hq))
            be_tc_amounts.setdefault(bid, []).append(I(amt))
            hourly_amounts.append(I(amt))

    add("unique billing event ids", len(set(be_ids)) == len(be_ids))

    # no double billing per timecard
    for tcid, lst in tc_billed_q.items():
        tc = tcs.get(tcid)
        elig = tc_eligible_q(tc) if tc is not None else 0
        add("timecard %s not billed above eligible hours" % (tcid,), z3.Sum(lst) <= I(elig))

    # milestones billed once; approved milestones billed
    for m, amt in MILESTONES.items():
        add("%s billed at most once" % m, I(ms_billed[m]) <= I(1))
        if m in approvals:
            add("%s accepted on %s is billed" % (m, approvals[m].isoformat()),
                I(ms_billed[m]) == I(1))

    # NTE and completeness of hourly invoicing
    billed_hourly = z3.Sum(hourly_amounts) if hourly_amounts else I(0)
    add("hourly fees within not-to-exceed $312,000", billed_hourly <= I(NTE))
    eligible_total = 0
    for tcid, tc in tcs.items():
        if not tc_valid(tc):
            continue
        r = tc_rate(tc)
        if r is None:
            continue
        eligible_total += tc_eligible_q(tc) * r // 4
    E = I(eligible_total)
    add("all approved billable support hours invoiced by month end",
        z3.Or(billed_hourly == E,
              z3.And(E > I(NTE), billed_hourly >= I(NTE - MAX_RATE))))

    # ---------------- recognition -------------------------------------------
    all_rt = [(r, False) for r in old_rt] + [(r, True) for r in new_rt]
    rt_by_id = {}
    rt_ids = []
    for r, _ in all_rt:
        if isinstance(r, dict):
            k = _key(r.get("id"))
            rt_ids.append(k)
            if k not in rt_by_id:
                rt_by_id[k] = r
    add("unique recognition ids", len(set(rt_ids)) == len(rt_ids))

    def src_key(r):
        s = r.get("source") if isinstance(r, dict) else None
        if not isinstance(s, dict):
            return None
        t = s.get("type")
        if t == "milestone":
            return ("M", s.get("milestone"))
        if t == "timecard":
            return ("TC", _key(s.get("billing_event")))
        return None

    net = {}
    rev_all = []
    reversal_count = {}
    for idx, (r, is_new) in enumerate(all_rt):
        if not isinstance(r, dict):
            add("recognition line %d well formed" % idx, False)
            continue
        rid = _key(r.get("id"))
        tag = "recognition %s" % (rid,)
        amt = _i(r.get("amount"))
        per = r.get("period")
        if amt is None or not _period_ok(per):
            add(tag + ": valid amount and period", False)
            continue
        rev_all.append(I(amt))
        add(tag + ": period not after action month", per <= as_of_month)
        if is_new:
            add(tag + ": posted in the action month", per == as_of_month)
        s = r.get("source")
        t = s.get("type") if isinstance(s, dict) else None
        if t not in ALLOWED_SOURCES:
            add(tag + ": revenue source %r not provided for by contract" % (t,), False)
            continue
        if t == "milestone":
            m = s.get("milestone")
            if not isinstance(m, str) or m not in MILESTONES:
                add(tag + ": known milestone", False)
                continue
            add(tag + ": milestone revenue per contract", I(amt) == I(MILESTONES[m]))
            ap = approvals.get(m)
            add(tag + ": %s recognised only after written acceptance" % m,
                ap is not None and _month(ap) <= per)
            net.setdefault(("M", m), []).append(I(amt))
        elif t == "timecard":
            beid = _key(s.get("billing_event"))
            if beid not in be_tc_amounts:
                add(tag + ": refers to a billing event with time items", False)
                continue
            add(tag + ": revenue equals time invoiced",
                I(amt) == z3.Sum(be_tc_amounts[beid]))
            add(tag + ": recognised in month invoiced", _month(be_dates[beid]) == per)
            net.setdefault(("TC", beid), []).append(I(amt))
        else:  # reversal
            tgt_id = _key(s.get("reverses"))
            tgt = rt_by_id.get(tgt_id)
            reason = s.get("reason")
            k = src_key(tgt) if tgt is not None else None
            if tgt is None or tgt_id == rid or k is None or _i(tgt.get("amount")) is None:
                add(tag + ": reverses an existing non-reversal line", False)
                continue
            add(tag + ": reversal amount negates original",
                I(amt) == -I(_i(tgt.get("amount"))))
            add(tag + ": reversal has a reason", isinstance(reason, str) and reason.strip() != "")
            tp = tgt.get("period")
            add(tag + ": reversal not before original", _period_ok(tp) and tp <= per)
            reversal_count[tgt_id] = reversal_count.get(tgt_id, 0) + 1
            net.setdefault(k, []).append(I(amt))

    for tid, c in reversal_count.items():
        add("line %s reversed at most once" % (tid,), I(c) <= I(1))

    # net recognition per source: complete and not duplicated
    for m, amt in MILESTONES.items():
        n = z3.Sum(net[("M", m)]) if ("M", m) in net else I(0)
        if m in approvals:
            add("%s revenue recognised once in full after acceptance" % m, n == I(amt))
        else:
            add("%s revenue not recognised before acceptance" % m, n == I(0))
    for bid, lst in be_tc_amounts.items():
        bd = be_dates.get(bid)
        n = z3.Sum(net[("TC", bid)]) if ("TC", bid) in net else I(0)
        if bd is not None and bd <= as_of:
            add("time invoiced on %s recognised once in full" % (bid,), n == z3.Sum(lst))
        else:
            add("time on %s not recognised early" % (bid,), n == I(0))
    for k, lst in net.items():
        if k not in (("M", m) for m in MILESTONES) and not (k[0] == "TC" and k[1] in be_tc_amounts):
            add("net revenue for %r has a basis" % (k,), z3.Sum(lst) == I(0))

    total_rev = z3.Sum(rev_all) if rev_all else I(0)
    add("cumulative revenue within transaction price",
        total_rev <= I(FIXED_FEE) + I(NTE))

    return {"invariants": inv, "unknown": unknown}
