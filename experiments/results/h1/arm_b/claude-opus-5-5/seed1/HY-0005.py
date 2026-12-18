import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics, Inc. / Wexford Hollow University
# Order Management Implementation and Stabilization (SOW dated 2026-03-16)
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Wexford Hollow University"
AGREEMENT_DATE = datetime.date(2026, 3, 16)
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 11, 26)

# Hourly support from this date; earlier hours are covered by the fixed fee.
SUPPORT_START = datetime.date(2026, 8, 31)

# Milestones: name -> (amount in cents, date from which the milestone exists)
CO1_EFFECTIVE = datetime.date(2026, 7, 13)
MILESTONES = {
    "M1": (8300000, AGREEMENT_DATE),   # Discovery and Requirements Sign-off
    "M2": (6250000, AGREEMENT_DATE),   # Configuration Complete
    "M3": (12450000, AGREEMENT_DATE),  # System Integration Testing Complete
    "M4": (5400000, CO1_EFFECTIVE),    # Single Sign-On Enablement (CO1)
}
FIXED_FEE_BASE = 27000000
FIXED_FEE_CO1_INCREASE = 5400000

# Rates in cents per hour, by role
ROLE_RATES = {
    "Engagement Manager": 27000,
    "Senior Consultant": 22500,
    "Developer": 19500,
    "Consultant": 18000,
    "QA Analyst": 11500,
}
MAX_QUARTER_AMOUNT = max(ROLE_RATES.values()) // 4

# Not-to-exceed for hourly services (never raised by a change order)
NTE = 39800000

ALLOWED_SOURCE_TYPES = {"milestone", "timecard", "reversal"}


def _L(x):
    return x if isinstance(x, list) else []


def _D(x):
    return x if isinstance(x, dict) else {}


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _D(history)
    ledger = _D(ledger)
    action = _D(action)
    unknown = []
    invariants = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    month_first = as_of.replace(day=1)
    month_last = as_of.replace(day=calendar.monthrange(as_of.year, as_of.month)[1])
    action_period = "%04d-%02d" % (as_of.year, as_of.month)
    post = _D(action.get("post"))

    invariants.append(("posting at month end",
                       z3.BoolVal(as_of == month_last)))

    # Active milestones and fixed fee at as_of
    active_ms = {m: v[0] for m, v in MILESTONES.items() if v[1] <= as_of}
    fixed_fee = FIXED_FEE_BASE + (FIXED_FEE_CO1_INCREASE if as_of >= CO1_EFFECTIVE else 0)

    # Acceptance dates (only facts on/after milestone existence and on/before as_of)
    accept = {}
    for a in _L(history.get("approvals")):
        a = _D(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of and d >= MILESTONES[m][1]:
            if m not in accept or d < accept[m]:
                accept[m] = d

    # Assignments and timecards
    assign_role = {}
    for a in _L(history.get("assignments")):
        a = _D(a)
        if isinstance(a.get("id"), str):
            assign_role[a["id"]] = a.get("role")
    timecards = {}
    for t in _L(history.get("timecards")):
        t = _D(t)
        tid = t.get("id")
        ws = _date(t.get("week_start"))
        hq = t.get("hours_q")
        if not isinstance(tid, str) or ws is None or not isinstance(hq, list) or len(hq) != 7:
            continue
        if any(_int(h) is None or h < 0 for h in hq):
            continue
        timecards[tid] = {"ws": ws, "hq": hq, "status": t.get("status"),
                          "billable": t.get("billable") is True,
                          "assignment": t.get("assignment")}

    def eligible_day(d):
        return SUPPORT_START <= d <= TERM_END and d <= as_of

    def tc_rate(tc):
        role = assign_role.get(tc["assignment"])
        return ROLE_RATES.get(role) if isinstance(role, str) else None

    def tc_billable(tc):
        return tc["status"] == "Approved" and tc["billable"] and tc["assignment"] in assign_role

    # Billing events
    old_bes = [(_D(b), False) for b in _L(ledger.get("billing_events"))]
    new_bes = [(_D(b), True) for b in _L(post.get("billing_events"))]
    all_bes = old_bes + new_bes

    kinds_ok = []
    ids_ok = []
    dates_ok = []
    tc_valid = []
    tc_rate_ok = []
    tc_amt_ok = []
    tc_hours_ok = []
    tc_eom_ok = []
    ms_item_ok = []
    ms_after_accept = []

    old_be_ids = set(b.get("id") for b, _ in old_bes)
    seen_new_be = set()
    be_info = {}  # id -> (date, timecard total, has timecard items)
    tc_days_billed = {}
    overlap_ok = True
    tc_billed_amounts = []
    ms_billed = {m: [] for m in MILESTONES}

    for be, is_new in all_bes:
        bid = be.get("id")
        bdate = _date(be.get("date"))
        items = be.get("items")
        if is_new:
            ok_id = isinstance(bid, str) and bid not in old_be_ids and bid not in seen_new_be
            ids_ok.append(z3.BoolVal(ok_id))
            seen_new_be.add(bid)
            dates_ok.append(z3.BoolVal(bdate is not None and month_first <= bdate <= as_of))
            kinds_ok.append(z3.BoolVal(isinstance(items, list)))
        tc_total = 0
        has_tc = False
        for it in _L(items):
            it = _D(it)
            cat = it.get("category")
            if cat == "Timecard":
                has_tc = True
                tid = it.get("timecard")
                tc = timecards.get(tid) if isinstance(tid, str) else None
                wf = _date(it.get("work_from"))
                wt = _date(it.get("work_to"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                if amt is not None:
                    tc_total += amt
                    tc_billed_amounts.append(amt)
                basic = (tc is not None and wf is not None and wt is not None and hq is not None
                         and rate is not None and amt is not None and hq >= 0)
                if basic:
                    ws = tc["ws"]
                    basic = (ws <= wf <= wt <= ws + datetime.timedelta(days=6))
                if basic:
                    days = []
                    d = wf
                    while d <= wt:
                        days.append(d)
                        d += datetime.timedelta(days=1)
                    s = tc_days_billed.setdefault(tid, set())
                    for d in days:
                        if d in s:
                            overlap_ok = False
                        s.add(d)
                if is_new:
                    if not basic:
                        tc_valid.append(z3.BoolVal(False))
                        continue
                    tc_valid.append(z3.BoolVal(tc_billable(tc) and wt <= as_of
                                               and bdate is not None and wt <= bdate))
                    tc_eom_ok.append(z3.BoolVal(bdate == as_of))
                    r = tc_rate(tc)
                    if r is None:
                        tc_rate_ok.append(z3.BoolVal(False))
                    else:
                        tc_rate_ok.append(z3.IntVal(rate) == z3.IntVal(r))
                    tc_amt_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                    elig = 0
                    for i in range(7):
                        d = tc["ws"] + datetime.timedelta(days=i)
                        if wf <= d <= wt and eligible_day(d):
                            elig += tc["hq"][i]
                    tc_hours_ok.append(z3.IntVal(hq) <= z3.IntVal(elig))
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = _int(it.get("amount"))
                if m in MILESTONES and amt is not None:
                    ms_billed[m].append(amt)
                if is_new:
                    if m not in active_ms or amt is None:
                        ms_item_ok.append(z3.BoolVal(False))
                        continue
                    ms_item_ok.append(z3.IntVal(amt) == z3.IntVal(active_ms[m]))
                    acc = accept.get(m)
                    ms_after_accept.append(z3.BoolVal(acc is not None and bdate is not None
                                                      and acc <= bdate))
            else:
                if is_new:
                    kinds_ok.append(z3.BoolVal(False))
        if isinstance(bid, str) and bid not in be_info:
            be_info[bid] = (bdate, tc_total, has_tc)

    # Completeness of hourly invoicing
    eligible_value = 0
    bad_role = False
    for tid, tc in timecards.items():
        if not tc_billable(tc):
            continue
        r = tc_rate(tc)
        hrs = 0
        for i in range(7):
            d = tc["ws"] + datetime.timedelta(days=i)
            if eligible_day(d):
                hrs += tc["hq"][i]
        if hrs == 0:
            continue
        if r is None:
            bad_role = True
            continue
        eligible_value += hrs * r // 4
    if bad_role:
        unknown.append("approved billable support hours on an assignment whose role is not in the rate card")

    B = _zsum(tc_billed_amounts)
    E = z3.IntVal(eligible_value)
    N = z3.IntVal(NTE)

    # Recognition
    old_rl = [(_D(r), False) for r in _L(ledger.get("recognition"))]
    new_rl = [(_D(r), True) for r in _L(post.get("recognition"))]
    all_rl = old_rl + new_rl
    line_by_id = {}
    for r, _ in all_rl:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in line_by_id:
            line_by_id[rid] = r
    old_rl_ids = set(r.get("id") for r, _ in old_rl)
    seen_new_rl = set()
    period_ok = []
    rev_ok = []
    rec_ref_ok = []
    reversed_count = {}
    ms_net = {m: [] for m in MILESTONES}
    be_net = {}
    all_amounts = []

    def src_key(line):
        s = _D(line.get("source"))
        t = s.get("type")
        if t == "milestone":
            return ("m", s.get("milestone"))
        if t == "timecard":
            return ("b", s.get("billing_event"))
        return None

    for r, is_new in all_rl:
        rid = r.get("id")
        amt = _int(r.get("amount"))
        src = _D(r.get("source"))
        st = src.get("type")
        if amt is not None:
            all_amounts.append(amt)
        if is_new:
            ok_id = isinstance(rid, str) and rid not in old_rl_ids and rid not in seen_new_rl
            ids_ok.append(z3.BoolVal(ok_id))
            seen_new_rl.add(rid)
            period_ok.append(z3.BoolVal(r.get("period") == action_period))
            kinds_ok.append(z3.BoolVal(st in ALLOWED_SOURCE_TYPES and amt is not None))
        if amt is None:
            continue
        if st == "milestone":
            m = src.get("milestone")
            if m in MILESTONES:
                ms_net[m].append(amt)
            if is_new:
                rec_ref_ok.append(z3.BoolVal(m in active_ms and m in accept))
                rec_ref_ok.append(z3.IntVal(amt) > 0)
        elif st == "timecard":
            b = src.get("billing_event")
            be_net.setdefault(b, []).append(amt)
            if is_new:
                info = be_info.get(b) if isinstance(b, str) else None
                ok = info is not None and info[2] and info[0] is not None and \
                    r.get("period") == "%04d-%02d" % (info[0].year, info[0].month)
                rec_ref_ok.append(z3.BoolVal(ok))
                rec_ref_ok.append(z3.IntVal(amt) > 0)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = line_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is not None:
                reversed_count[tgt_id] = reversed_count.get(tgt_id, 0) + 1
                k = src_key(tgt)
                if k is not None and k[0] == "m" and k[1] in MILESTONES:
                    ms_net[k[1]].append(amt)
                elif k is not None and k[0] == "b":
                    be_net.setdefault(k[1], []).append(amt)
            if is_new:
                reason = src.get("reason")
                tamt = _int(tgt.get("amount")) if tgt is not None else None
                tst = _D(tgt.get("source")).get("type") if tgt is not None else None
                if tgt is None or tamt is None or tst == "reversal" or tgt_id == rid:
                    rev_ok.append(z3.BoolVal(False))
                else:
                    rev_ok.append(z3.IntVal(amt) == -z3.IntVal(tamt))
                    rev_ok.append(z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
    for tid_, c in reversed_count.items():
        rev_ok.append(z3.BoolVal(c <= 1))

    # Milestone revenue and billing completeness
    ms_rev_ok = []
    ms_bill_ok = []
    for m in MILESTONES:
        target = active_ms[m] if (m in active_ms and m in accept) else 0
        ms_rev_ok.append(_zsum(ms_net[m]) == z3.IntVal(target))
        ms_bill_ok.append(_zsum(ms_billed[m]) == z3.IntVal(target))

    # Time revenue equals invoiced time
    tc_rev_ok = []
    for b, info in be_info.items():
        if info[2]:
            tc_rev_ok.append(_zsum(be_net.get(b, [])) == z3.IntVal(info[1]))
    for b in be_net:
        if not (isinstance(b, str) and b in be_info and be_info[b][2]):
            tc_rev_ok.append(z3.BoolVal(False))

    invariants += [
        ("allowed entry kinds only", _all(kinds_ok)),
        ("unique ids", _all(ids_ok)),
        ("billing dated in action month", _all(dates_ok)),
        ("timecard items approved billable and dated", _all(tc_valid)),
        ("timecard invoiced on month end", _all(tc_eom_ok)),
        ("contract rate for role", _all(tc_rate_ok)),
        ("timecard amount equals hours times rate", _all(tc_amt_ok)),
        ("hours within worked support-phase hours", _all(tc_hours_ok)),
        ("no time billed twice", z3.BoolVal(overlap_ok)),
        ("hourly fees within not-to-exceed", B <= N),
        ("hourly billing not above approved hours", B <= E),
        ("all approved hours invoiced", z3.Or(B == E, z3.And(E > N, B > N - z3.IntVal(MAX_QUARTER_AMOUNT)))),
        ("milestone item amount", _all(ms_item_ok)),
        ("milestone billed after acceptance", _all(ms_after_accept)),
        ("milestone billed exactly once when accepted", _all(ms_bill_ok)),
        ("recognition in action period", _all(period_ok)),
        ("recognition source valid", _all(rec_ref_ok)),
        ("milestone revenue on acceptance", _all(ms_rev_ok)),
        ("time revenue equals invoiced time", _all(tc_rev_ok)),
        ("reversals explicit and valid", _all(rev_ok)),
        ("revenue within transaction price",
         _zsum(all_amounts) <= z3.IntVal(fixed_fee) + N),
    ]
    return {"invariants": invariants, "unknown": unknown}
