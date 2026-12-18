import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Time and Materials), Service Desk Platform Migration
# Provider: Sablewood Analytics, Inc.   Client: Orchard Valley Health System
# Agreement date 2026-04-27. No change orders have been provided.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)

# Hourly rates in cents per hour, by role.
RATES = {
    "Senior Consultant": 20500,
    "Developer": 19500,
    "Business Analyst": 15000,
    "QA Analyst": 13000,
    "Project Coordinator": 13000,
}

# Not-to-exceed amount for hourly services, in cents.
NTE = 110200000

ALLOWED_ITEM_CATEGORIES = ("Timecard",)
ALLOWED_REC_TYPES = ("timecard", "reversal")


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _i(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _lst(v):
    return v if isinstance(v, list) else []


def _dct(v):
    return v if isinstance(v, dict) else {}


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _check(history, ledger, action):
    invs = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, expr):
        invs.append((name, expr))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", F)
        return {"invariants": invs, "unknown": []}
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    add("posting is made on the last day of a month",
        z3.IntVal(as_of.day) == z3.IntVal(last_day))
    as_of_month = _month(as_of)

    # ---------------- history ----------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        ws = _d(t.get("week_start"))
        if not isinstance(t.get("id"), str) or ws is None:
            continue
        if ws > as_of:  # only facts on or before as_of
            continue
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or any(_i(h) is None for h in hrs):
            continue
        timecards[t["id"]] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if isinstance(r, str) else None

    def tc_days(tc):
        ws = _d(tc.get("week_start"))
        return [(ws + datetime.timedelta(days=k), tc["hours_q"][k]) for k in range(7)]

    def tc_eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and tc_role(tc) in RATES)

    # ---------------- billing events ----------------
    old_bes = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    new_bes = [_dct(b) for b in _lst(post.get("billing_events"))]
    all_bes = [(b, False) for b in old_bes] + [(b, True) for b in new_bes]

    be_ids = [b.get("id") for b, _ in all_bes]
    dup_be = len(be_ids) != len(set(map(repr, be_ids)))
    add("billing event ids are unique", z3.BoolVal(not dup_be))

    be_map = {}
    for b, _ in all_bes:
        if isinstance(b.get("id"), str):
            be_map[b["id"]] = b

    # Aggregate all timecard items
    total_billed = 0
    be_tc_total = {}
    billed_hours_by_tc = {}
    day_cover = {}  # (tc, date) -> count, for days with hours > 0
    for b, is_new in all_bes:
        bid = b.get("id")
        tot = 0
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") != "Timecard":
                continue
            amt = _i(it.get("amount"))
            if amt is not None:
                tot += amt
            h = _i(it.get("hours_q"))
            tcid = it.get("timecard")
            if isinstance(tcid, str) and h is not None:
                billed_hours_by_tc[tcid] = billed_hours_by_tc.get(tcid, 0) + h
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if tc is not None and wf is not None and wt is not None:
                for day, hq in tc_days(tc):
                    if wf <= day <= wt and hq > 0:
                        day_cover[(tcid, day)] = day_cover.get((tcid, day), 0) + 1
        total_billed += tot
        if isinstance(bid, str):
            be_tc_total[bid] = be_tc_total.get(bid, 0) + tot

    headroom = NTE - total_billed

    # Per-new-event and per-new-item checks
    for b in new_bes:
        bid = b.get("id")
        label = str(bid)
        bd = _d(b.get("date"))
        add("invoice %s is dated on the posting month end" % label,
            z3.BoolVal(bd is not None and bd == as_of))
        items = b.get("items")
        add("invoice %s has an item list" % label, z3.BoolVal(isinstance(items, list)))
        for n, it in enumerate(_lst(items)):
            it = _dct(it)
            nm = "%s item %d" % (label, n + 1)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                add("%s: only hourly timecard charges are billable under this SOW" % nm, F)
                continue
            tcid = it.get("timecard")
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            if tc is None:
                add("%s: timecard exists" % nm, F)
                continue
            add("%s: timecard is approved" % nm, z3.BoolVal(tc.get("status") == "Approved"))
            add("%s: timecard is billable" % nm, z3.BoolVal(tc.get("billable") is True))
            role = tc_role(tc)
            if role not in RATES:
                add("%s: role has a contract rate" % nm, F)
                continue
            rate_c = RATES[role]
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            ws = _d(tc.get("week_start"))
            if wf is None or wt is None:
                add("%s: valid work dates" % nm, F)
                continue
            add("%s: work range lies within the timecard week" % nm,
                z3.BoolVal(ws <= wf <= wt <= ws + datetime.timedelta(days=6)))
            range_sum = 0
            bad_days = False
            for day, hq in tc_days(tc):
                if wf <= day <= wt:
                    range_sum += hq
                    if hq > 0 and (day < TERM_START or day > TERM_END or day > as_of):
                        bad_days = True
            add("%s: billed work was performed within the Term and by the invoice date" % nm,
                z3.BoolVal(not bad_days))
            h = _i(it.get("hours_q"))
            r = _i(it.get("rate"))
            a = _i(it.get("amount"))
            if h is None or r is None or a is None:
                add("%s: hours, rate and amount are integers" % nm, F)
                continue
            add("%s: rate equals contract rate for %s" % (nm, role),
                z3.IntVal(r) == z3.IntVal(rate_c))
            add("%s: amount equals hours times rate" % nm,
                z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r))
            add("%s: hours are non-negative" % nm, z3.IntVal(h) >= 0)
            # Full hours of the range, or a partial amount only when stopping at the NTE.
            add("%s: hours equal timecard hours in range (partial only at the NTE)" % nm,
                z3.Or(z3.IntVal(h) == z3.IntVal(range_sum),
                      z3.And(z3.IntVal(h) < z3.IntVal(range_sum),
                             (z3.IntVal(NTE) - z3.IntVal(total_billed)) * 4 < z3.IntVal(rate_c))))

    # No day of work invoiced twice
    dups = [(k, c) for k, c in day_cover.items() if c > 1]
    add("no timecard day is invoiced twice",
        z3.And(*[z3.IntVal(c) <= 1 for _, c in dups]) if dups else T)

    # Not-to-exceed
    add("cumulative hourly fees do not exceed NTE $1,102,000",
        z3.IntVal(total_billed) <= z3.IntVal(NTE))

    # Completeness: all approved billable hours through as_of are invoiced, unless NTE reached
    unbilled_rates = []
    unbilled_total = 0
    for tcid, tc in timecards.items():
        if not tc_eligible(tc):
            continue
        elig = 0
        for day, hq in tc_days(tc):
            if TERM_START <= day <= TERM_END and day <= as_of:
                elig += hq
        ub = elig - billed_hours_by_tc.get(tcid, 0)
        if ub > 0:
            unbilled_total += ub
            unbilled_rates.append(RATES[tc_role(tc)])
    if unbilled_rates:
        mr = min(unbilled_rates)
        add("all approved billable hours to date are invoiced (or NTE reached)",
            z3.Or(z3.IntVal(unbilled_total) == 0,
                  (z3.IntVal(NTE) - z3.IntVal(total_billed)) * 4 < z3.IntVal(mr)))
    else:
        add("all approved billable hours to date are invoiced (or NTE reached)", T)

    # ---------------- recognition ----------------
    old_rec = [_dct(x) for x in _lst(ledger.get("recognition"))]
    new_rec = [_dct(x) for x in _lst(post.get("recognition"))]
    all_rec = [(x, False) for x in old_rec] + [(x, True) for x in new_rec]
    rec_ids = [x.get("id") for x, _ in all_rec]
    add("recognition line ids are unique",
        z3.BoolVal(len(rec_ids) == len(set(map(repr, rec_ids)))))
    rec_map = {}
    for x, _ in all_rec:
        if isinstance(x.get("id"), str):
            rec_map[x["id"]] = x

    rev_count = {}
    for x, _ in all_rec:
        s = _dct(x.get("source"))
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_count[s["reverses"]] = rev_count.get(s["reverses"], 0) + 1

    for x in new_rec:
        nm = "recognition %s" % str(x.get("id"))
        s = _dct(x.get("source"))
        typ = s.get("type")
        amt = _i(x.get("amount"))
        add("%s: recognised in the posting month" % nm,
            z3.BoolVal(x.get("period") == as_of_month))
        if amt is None:
            add("%s: amount is an integer" % nm, F)
            continue
        if typ not in ALLOWED_REC_TYPES:
            add("%s: only hourly fees are revenue under this SOW" % nm, F)
            continue
        if typ == "timecard":
            beid = s.get("billing_event")
            be = be_map.get(beid) if isinstance(beid, str) else None
            if be is None:
                add("%s: references an existing invoice" % nm, F)
                continue
            bd = _d(be.get("date"))
            add("%s: fees recognised in the month invoiced" % nm,
                z3.BoolVal(bd is not None and _month(bd) == x.get("period")))
        else:
            tid = s.get("reverses")
            tgt = rec_map.get(tid) if isinstance(tid, str) else None
            if tgt is None or tgt is x:
                add("%s: reverses an existing line" % nm, F)
                continue
            ts = _dct(tgt.get("source"))
            ta = _i(tgt.get("amount"))
            add("%s: reversed line is not itself a reversal" % nm,
                z3.BoolVal(ts.get("type") != "reversal"))
            add("%s: reversal amount negates the reversed line" % nm,
                z3.BoolVal(ta is not None) if ta is None else
                z3.IntVal(amt) == -z3.IntVal(ta))
            add("%s: line is reversed at most once" % nm,
                z3.IntVal(rev_count.get(tid, 0)) <= 1)
            add("%s: reversal has a reason" % nm,
                z3.BoolVal(isinstance(s.get("reason"), str) and s.get("reason").strip() != ""))

    # Net recognised per invoice equals hourly fees invoiced
    net_by_be = {}
    total_rec = 0
    for x, _ in all_rec:
        amt = _i(x.get("amount"))
        if amt is None:
            continue
        total_rec += amt
        s = _dct(x.get("source"))
        if s.get("type") == "timecard":
            beid = s.get("billing_event")
        elif s.get("type") == "reversal":
            tgt = rec_map.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            ts = _dct(tgt.get("source")) if tgt is not None else {}
            beid = ts.get("billing_event") if ts.get("type") == "timecard" else None
        else:
            beid = None
        if isinstance(beid, str):
            net_by_be[beid] = net_by_be.get(beid, 0) + amt
    for bid in set(list(be_tc_total.keys()) + list(net_by_be.keys())):
        add("revenue recognised for invoice %s equals its hourly fees" % bid,
            z3.IntVal(net_by_be.get(bid, 0)) == z3.IntVal(be_tc_total.get(bid, 0)))
    add("cumulative revenue does not exceed the NTE transaction price",
        z3.IntVal(total_rec) <= z3.IntVal(NTE))

    return {"invariants": invs, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs are well formed", z3.BoolVal(False))],
                "unknown": []}
