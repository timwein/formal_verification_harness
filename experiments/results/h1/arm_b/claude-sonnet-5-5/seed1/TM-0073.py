import z3
import datetime
import calendar

TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)
RATES = {"Solution Architect": 24500, "Senior Consultant": 22500, "QA Analyst": 12500}
MONTHLY_MIN = 4750000
# (effective date, NTE in cents), later ones prevail from their effective date
NTE = [(datetime.date(2025, 11, 17), 26700000),
       (datetime.date(2026, 1, 22), 34600000),
       (datetime.date(2026, 2, 24), 41300000),
       (datetime.date(2026, 3, 16), 47200000)]
FIRST_MONTH = "2025-12"
LAST_MONTH = "2026-05"


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _lst(x):
    return x if isinstance(x, list) else []


def _dc(x):
    return x if isinstance(x, dict) else {}


def _V(n):
    return z3.IntVal(int(n))


def _eq(a, b):
    return _V(a) == _V(b)


def check(history, ledger, action):
    history = _dc(history)
    ledger = _dc(ledger)
    action = _dc(action)
    post = _dc(action.get("post"))
    as_of = _d(action.get("as_of"))
    inv = []
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    month = as_of.strftime("%Y-%m")
    cap = 0
    for eff, amt in NTE:
        if as_of >= eff:
            cap = amt

    led_events = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    post_events = [e for e in _lst(post.get("billing_events")) if isinstance(e, dict)]
    led_rec = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    post_rec = [r for r in _lst(post.get("recognition")) if isinstance(r, dict)]
    all_events = led_events + post_events

    # month end and event dates
    last = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting at month end", z3.BoolVal(as_of.day == last)))
    inv.append(("posting within term months",
                z3.BoolVal(FIRST_MONTH <= month <= LAST_MONTH or
                           (len(post_events) == 0 and len(post_rec) == 0))))
    inv.append(("invoice dated on as_of",
                z3.BoolVal(all(_d(e.get("date")) == as_of for e in post_events))))
    ids = [e.get("id") for e in all_events]
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(map(str, ids))))))
    rids = [r.get("id") for r in led_rec + post_rec]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(map(str, rids))))))

    # allowed item kinds in the post
    ok_kinds = True
    for e in post_events:
        for it in _lst(e.get("items")):
            it = _dc(it)
            cat = it.get("category")
            if cat == "Timecard":
                continue
            if cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                continue
            ok_kinds = False
    inv.append(("only timecard and minimum top-up items", z3.BoolVal(ok_kinds)))

    # timecard eligibility
    asg_role = {}
    for a in _lst(history.get("assignments")):
        a = _dc(a)
        asg_role[a.get("id")] = a.get("role")
    tcs = {}
    for tc in _lst(history.get("timecards")):
        tc = _dc(tc)
        ws = _d(tc.get("week_start"))
        role = asg_role.get(tc.get("assignment"))
        if ws is None:
            continue
        hrs = _lst(tc.get("hours_q"))
        days = {}
        elig = tc.get("status") == "Approved" and tc.get("billable") is True
        for k in range(min(7, len(hrs))):
            d = ws + datetime.timedelta(days=k)
            if elig and TERM_START <= d <= TERM_END and d <= as_of:
                days[d] = max(0, _i(hrs[k]))
        tcs[tc.get("id")] = {"ws": ws, "role": role, "days": days,
                             "rate": RATES.get(role)}

    def tc_items(events):
        out = []
        for e in events:
            for it in _lst(e.get("items")):
                it = _dc(it)
                if it.get("category") == "Timecard":
                    out.append((e, it))
        return out

    item_ok = []
    for e, it in tc_items(post_events):
        t = tcs.get(it.get("timecard"))
        f, to = _d(it.get("work_from")), _d(it.get("work_to"))
        if t is None or t["rate"] is None or f is None or to is None or f > to:
            item_ok.append(False)
            continue
        h = _i(it.get("hours_q"))
        e_in = sum(v for d, v in t["days"].items() if f <= d <= to)
        good = (f >= t["ws"] and to <= t["ws"] + datetime.timedelta(days=6)
                and to <= as_of and _i(it.get("rate")) == t["rate"]
                and 0 <= h <= e_in and _i(it.get("amount")) * 4 == h * t["rate"])
        item_ok.append(good)
    inv.append(("timecard items valid (role rate, approved, billable, in term, amount)",
                z3.And([z3.BoolVal(x) for x in item_ok]) if item_ok else z3.BoolVal(True)))

    led_h = {}
    for e, it in tc_items(led_events):
        led_h[it.get("timecard")] = led_h.get(it.get("timecard"), 0) + _i(it.get("hours_q"))
    post_h = {}
    for e, it in tc_items(post_events):
        post_h[it.get("timecard")] = post_h.get(it.get("timecard"), 0) + _i(it.get("hours_q"))
    cum_ok = []
    for k, v in post_h.items():
        t = tcs.get(k)
        tot = sum(t["days"].values()) if t else 0
        cum_ok.append(z3.Sum([_V(v), _V(led_h.get(k, 0))]) <= _V(tot))
    inv.append(("no duplicate or excess billing of timecard hours",
                z3.And(cum_ok) if cum_ok else z3.BoolVal(True)))

    # completeness and NTE for hourly fees
    unbilled = 0
    for k, t in tcs.items():
        if t["rate"] is None:
            continue
        rem = max(0, sum(t["days"].values()) - led_h.get(k, 0))
        unbilled += rem * t["rate"] // 4
    led_fees = sum(_i(_dc(it).get("amount")) for e in led_events for it in _lst(e.get("items")))
    post_hourly = sum(_i(it.get("amount")) for e, it in tc_items(post_events))
    exp_hourly = min(unbilled, max(0, cap - led_fees))
    inv.append(("all approved billable hours invoiced, up to the Not-to-Exceed",
                _eq(post_hourly, exp_hourly)))

    # monthly minimum
    def is_topup(it):
        return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup"

    h_month = 0
    topup_month = 0
    fees_ex = 0
    for e in all_events:
        em = str(e.get("date"))[:7]
        for it in _lst(e.get("items")):
            it = _dc(it)
            a = _i(it.get("amount"))
            if it.get("category") == "Timecard" and em == month:
                h_month += a
            if is_topup(it) and em == month:
                topup_month += a
            else:
                fees_ex += a
    in_term = FIRST_MONTH <= month <= LAST_MONTH
    shortfall = max(0, MONTHLY_MIN - h_month) if in_term else 0
    exp_top = min(shortfall, max(0, cap - fees_ex))
    inv.append(("monthly minimum top-up exact and limited to remaining NTE",
                _eq(topup_month, exp_top)))

    tot_all = fees_ex + topup_month
    inv.append(("cumulative fees within Not-to-Exceed in effect",
                _V(tot_all) <= _V(cap)))

    # recognition: earned when invoiced
    ev_ids = set(str(e.get("id")) for e in all_events)
    post_ids = set(str(e.get("id")) for e in post_events)
    inv.append(("recognition in posting month",
                z3.BoolVal(all(r.get("period") == month for r in post_rec))))
    types_ok = True
    for r in post_rec:
        s = _dc(r.get("source"))
        if s.get("type") not in ("timecard", "minimum_topup") or str(s.get("billing_event")) not in ev_ids:
            types_ok = False
    inv.append(("recognition only for invoiced time and top-ups", z3.BoolVal(types_ok)))
    inv.append(("recognition only for events in this posting",
                z3.BoolVal(all(str(_dc(r.get("source")).get("billing_event")) in post_ids
                               for r in post_rec))))
    rec_ok = []
    for e in all_events:
        eid = str(e.get("id"))
        bt = sum(_i(_dc(it).get("amount")) for it in _lst(e.get("items"))
                 if _dc(it).get("category") == "Timecard")
        bm = sum(_i(_dc(it).get("amount")) for it in _lst(e.get("items")) if is_topup(_dc(it)))
        rt = rm = 0
        for r in led_rec + post_rec:
            s = _dc(r.get("source"))
            if str(s.get("billing_event")) == eid:
                if s.get("type") == "timecard":
                    rt += _i(r.get("amount"))
                elif s.get("type") == "minimum_topup":
                    rm += _i(r.get("amount"))
        rec_ok.append(z3.And(_eq(rt, bt), _eq(rm, bm)))
    inv.append(("revenue equals amounts invoiced per event",
                z3.And(rec_ok) if rec_ok else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": []}
