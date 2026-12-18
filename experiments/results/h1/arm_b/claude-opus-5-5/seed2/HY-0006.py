import z3
import datetime
import calendar

# ---------------- Contract constants ----------------
TERM_START = datetime.date(2026, 3, 30)
TERM_END_ORIG = datetime.date(2027, 1, 11)
TERM_END_CO1 = datetime.date(2027, 3, 5)
CO1_EFFECTIVE = datetime.date(2026, 9, 9)

SUPPORT_START = datetime.date(2026, 7, 6)

MILESTONES = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
FIXED_FEE = 17000000
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"

RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}

NTE_ORIG = 37700000
NTE_CO1 = 51300000
MAX_QUARTER_HOUR_VALUE = max(RATES.values()) // 4

ALLOWED_REC_TYPES = {"milestone", "timecard", "reversal"}


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _gi(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        invariants.append((name, cond))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", False)
        return {"invariants": invariants, "unknown": unknown}
    period = as_of.strftime("%Y-%m")
    month_end = calendar.monthrange(as_of.year, as_of.month)[1]
    add("action is posted at a month end", z3.IntVal(as_of.day) == z3.IntVal(month_end))

    term_end = TERM_END_CO1 if as_of >= CO1_EFFECTIVE else TERM_END_ORIG
    nte = NTE_CO1 if as_of >= CO1_EFFECTIVE else NTE_ORIG

    post = _dict(action.get("post"))
    new_bes = [b for b in _lst(post.get("billing_events"))]
    new_rts = [r for r in _lst(post.get("recognition"))]
    old_bes = [b for b in _lst(ledger.get("billing_events"))]
    old_rts = [r for r in _lst(ledger.get("recognition"))]

    add("posted billing events are well formed",
        all(isinstance(b, dict) and isinstance(b.get("items"), list) for b in new_bes))
    add("posted recognition lines are well formed",
        all(isinstance(r, dict) and isinstance(r.get("source"), dict) for r in new_rts))
    new_bes = [b for b in new_bes if isinstance(b, dict)]
    new_rts = [r for r in new_rts if isinstance(r, dict)]
    old_bes = [b for b in old_bes if isinstance(b, dict)]
    old_rts = [r for r in old_rts if isinstance(r, dict)]

    # ---------------- Milestone acceptance ----------------
    accepted = {m: False for m in MILESTONES}
    for a in _lst(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m in accepted and dt is not None and dt <= as_of:
            accepted[m] = True

    m2_judgments = set()
    for c in _lst(history.get("claims")):
        c = _dict(c)
        dt = _d(c.get("claimed_date"))
        if c.get("milestone") == SUBSTANTIAL_COMPLETION_MILESTONE and dt is not None and dt <= as_of:
            m2_judgments.add(c.get("judgment"))
    m2_dets = []
    for det in _lst(history.get("determinations")):
        det = _dict(det)
        dt = _d(det.get("date"))
        if det.get("judgment") in m2_judgments and dt is not None and dt <= as_of:
            m2_dets.append((dt, det.get("granted") is True))
    m2_undecided = False
    if not accepted[SUBSTANTIAL_COMPLETION_MILESTONE]:
        if m2_dets:
            m2_dets.sort(key=lambda t: t[0])
            if any(g for _, g in m2_dets):
                accepted[SUBSTANTIAL_COMPLETION_MILESTONE] = True
        elif m2_judgments:
            m2_undecided = True

    # ---------------- Timecards ----------------
    roles = {}
    for a in _lst(history.get("assignments")):
        a = _dict(a)
        if a.get("id") is not None and a.get("id") not in roles:
            roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _lst(history.get("timecards")):
        t = _dict(t)
        if t.get("id") is not None and t.get("id") not in tcs:
            tcs[t.get("id")] = t

    def tc_info(tid):
        t = tcs.get(tid)
        if t is None:
            return None
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7 or any(_gi(h) is None or h < 0 for h in hrs):
            return None
        role = roles.get(t.get("assignment"))
        valid = (t.get("status") == "Approved" and t.get("billable") is True and role in RATES)
        return {"ws": ws, "hrs": hrs, "role": role, "valid": valid,
                "rate": RATES.get(role)}

    def day_eligible(day):
        return SUPPORT_START <= day <= as_of and TERM_START <= day <= term_end

    eligible_hours = {}
    eligible_total = 0
    for tid in tcs:
        info = tc_info(tid)
        if info is None or not info["valid"]:
            continue
        h = 0
        for i in range(7):
            day = info["ws"] + datetime.timedelta(days=i)
            if day_eligible(day):
                h += info["hrs"][i]
        eligible_hours[tid] = h
        eligible_total += h * info["rate"] // 4

    # ---------------- IDs ----------------
    old_be_ids = [b.get("id") for b in old_bes]
    new_be_ids = [b.get("id") for b in new_bes]
    add("billing event ids are new and unique",
        all(i is not None for i in new_be_ids)
        and len(set(new_be_ids)) == len(new_be_ids)
        and not (set(new_be_ids) & set(old_be_ids)))
    old_rt_ids = [r.get("id") for r in old_rts]
    new_rt_ids = [r.get("id") for r in new_rts]
    add("recognition ids are new and unique",
        all(i is not None for i in new_rt_ids)
        and len(set(new_rt_ids)) == len(new_rt_ids)
        and not (set(new_rt_ids) & set(old_rt_ids)))

    for b in new_bes:
        bd = _d(b.get("date"))
        add("invoice %s dated on the month-end as_of" % b.get("id"), bd is not None and bd == as_of)

    # ---------------- Billing items ----------------
    tc_billed_hours = {}
    be_time_total = {}
    timecard_billed_total = 0
    ms_billed = {m: 0 for m in MILESTONES}
    old_ms_billed = {m: 0 for m in MILESTONES}

    for is_new, bes in ((False, old_bes), (True, new_bes)):
        for b in bes:
            bid = b.get("id")
            be_time_total.setdefault(bid, 0)
            for it in _lst(b.get("items")):
                if not isinstance(it, dict):
                    if is_new:
                        add("invoice %s item is well formed" % bid, False)
                    continue
                cat = it.get("category")
                amt = _gi(it.get("amount"))
                if cat == "Timecard":
                    tid = it.get("timecard")
                    hq = _gi(it.get("hours_q"))
                    rate = _gi(it.get("rate"))
                    if amt is not None:
                        be_time_total[bid] += amt
                        timecard_billed_total += amt
                    if hq is not None:
                        tc_billed_hours[tid] = tc_billed_hours.get(tid, 0) + hq
                    if not is_new:
                        continue
                    nm = "timecard item %s on %s" % (tid, bid)
                    info = tc_info(tid)
                    if info is None:
                        add(nm + ": timecard exists", False)
                        continue
                    add(nm + ": timecard approved, billable, role has a rate", info["valid"])
                    wf = _d(it.get("work_from"))
                    wt = _d(it.get("work_to"))
                    ok_range = (wf is not None and wt is not None and wf <= wt
                                and wf >= info["ws"] and wt <= info["ws"] + datetime.timedelta(days=6))
                    add(nm + ": work range within timecard week", ok_range)
                    if not ok_range or hq is None or amt is None or rate is None:
                        add(nm + ": numeric fields present", False)
                        continue
                    elig_in_range = 0
                    bad_day = False
                    day = wf
                    while day <= wt:
                        h = info["hrs"][(day - info["ws"]).days]
                        if h > 0:
                            if day_eligible(day):
                                elig_in_range += h
                            else:
                                bad_day = True
                        day += datetime.timedelta(days=1)
                    add(nm + ": no hours before support start, after as_of or outside term", not bad_day)
                    add(nm + ": hours within worked hours",
                        z3.And(z3.IntVal(hq) >= 0, z3.IntVal(hq) <= z3.IntVal(elig_in_range)))
                    exp_rate = info["rate"] if info["rate"] is not None else -1
                    add(nm + ": rate matches role rate", z3.IntVal(rate) == z3.IntVal(exp_rate))
                    add(nm + ": amount = hours x rate",
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                elif cat == "Milestone":
                    m = it.get("milestone")
                    if m in ms_billed and amt is not None:
                        ms_billed[m] += amt
                        if not is_new:
                            old_ms_billed[m] += amt
                    if not is_new:
                        continue
                    nm = "milestone item %s on %s" % (m, bid)
                    if m not in MILESTONES or amt is None:
                        add(nm + ": known milestone with amount", False)
                        continue
                    add(nm + ": amount equals milestone amount", z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                    add(nm + ": milestone accepted on or before as_of",
                        accepted[m] or (m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_undecided))
                else:
                    if is_new:
                        add("item category %s/%s allowed on this contract" % (cat, it.get("component")), False)

    # per-timecard no double billing
    for tid, h in tc_billed_hours.items():
        add("timecard %s billed hours do not exceed eligible approved hours" % tid,
            z3.IntVal(h) <= z3.IntVal(eligible_hours.get(tid, 0)))

    tb = z3.IntVal(timecard_billed_total)
    add("hourly fees within not-to-exceed", tb <= z3.IntVal(nte))
    E = z3.IntVal(eligible_total)
    add("all approved billable hours invoiced up to the not-to-exceed",
        z3.If(E <= z3.IntVal(nte), tb == E,
              z3.IntVal(nte) - tb < z3.IntVal(MAX_QUARTER_HOUR_VALUE)))

    ms_total = 0
    for m, amt in MILESTONES.items():
        b = z3.IntVal(ms_billed[m])
        if m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_undecided:
            add("milestone %s billed at most once" % m, z3.Or(b == 0, b == z3.IntVal(amt)))
        elif accepted[m]:
            add("accepted milestone %s billed exactly once" % m, b == z3.IntVal(amt))
        else:
            add("unaccepted milestone %s not billed" % m, b == 0)
        ms_total += ms_billed[m]
    add("milestone billing within fixed fee", z3.IntVal(ms_total) <= z3.IntVal(FIXED_FEE))

    # ---------------- Recognition ----------------
    all_rts = old_rts + new_rts
    by_id = {}
    for r in all_rts:
        if r.get("id") not in by_id:
            by_id[r.get("id")] = r
    all_be_ids = set(old_be_ids) | set(new_be_ids)
    reversal_counts = {}
    seen_ids = set(old_rt_ids)
    for r in new_rts:
        rid = r.get("id")
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _gi(r.get("amount"))
        nm = "recognition %s" % rid
        add(nm + ": period is the as_of month", r.get("period") == period)
        if amt is None or st not in ALLOWED_REC_TYPES:
            add(nm + ": source type %s allowed with amount" % st, False)
            seen_ids.add(rid)
            continue
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                add(nm + ": known milestone", False)
            else:
                add(nm + ": amount equals milestone amount", z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                add(nm + ": milestone accepted on or before as_of",
                    accepted[m] or (m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_undecided))
        elif st == "timecard":
            beid = src.get("billing_event")
            add(nm + ": billing event exists", beid in all_be_ids)
            add(nm + ": amount equals invoiced time",
                z3.IntVal(amt) == z3.IntVal(be_time_total.get(beid, 0)))
        elif st == "reversal":
            orig = by_id.get(src.get("reverses"))
            ok = (orig is not None and src.get("reverses") in seen_ids
                  and _dict(orig.get("source")).get("type") != "reversal"
                  and _gi(orig.get("amount")) is not None)
            add(nm + ": reverses an existing non-reversal line", ok)
            if ok:
                add(nm + ": amount negates original", z3.IntVal(amt) == -z3.IntVal(orig.get("amount")))
            add(nm + ": reason given", bool(src.get("reason")))
        seen_ids.add(rid)

    for r in all_rts:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            k = src.get("reverses")
            reversal_counts[k] = reversal_counts.get(k, 0) + 1
    for k, c in reversal_counts.items():
        add("line %s reversed at most once" % k, z3.IntVal(c) <= 1)

    rec_ms = {m: 0 for m in MILESTONES}
    rec_be = {}
    for r in all_rts:
        amt = _gi(r.get("amount"))
        if amt is None:
            continue
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            orig = by_id.get(src.get("reverses"))
            src = _dict(orig.get("source")) if orig is not None else {}
        st = src.get("type")
        if st == "milestone" and src.get("milestone") in rec_ms:
            rec_ms[src.get("milestone")] += amt
        elif st == "timecard":
            k = src.get("billing_event")
            rec_be[k] = rec_be.get(k, 0) + amt

    for m, amt in MILESTONES.items():
        v = z3.IntVal(rec_ms[m])
        if m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_undecided:
            add("milestone %s revenue matches billing" % m, v == z3.IntVal(ms_billed[m]))
        elif accepted[m]:
            add("accepted milestone %s revenue recognised once" % m, v == z3.IntVal(amt))
        else:
            add("unaccepted milestone %s has no revenue" % m, v == 0)
    for k in set(rec_be) | set(be_time_total):
        add("time revenue for invoice %s equals invoiced time" % k,
            z3.IntVal(rec_be.get(k, 0)) == z3.IntVal(be_time_total.get(k, 0)))

    if m2_undecided and old_ms_billed[SUBSTANTIAL_COMPLETION_MILESTONE] == 0:
        unknown.append("M2 substantial completion claimed but no Client determination recorded")

    return {"invariants": invariants, "unknown": unknown}
