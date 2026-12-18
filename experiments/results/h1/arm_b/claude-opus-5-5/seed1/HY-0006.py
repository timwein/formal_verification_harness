import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Finance Transformation Program
# Halcyon Wharf Partners, LLC  /  Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Marlowe & Tate Retail Group, Inc."

TERM_START = datetime.date(2026, 3, 30)
TERM_END_ORIG = datetime.date(2027, 1, 11)

FIXED_FEE = 17000000  # $170,000 in cents
MILESTONES = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
JUDGMENT_MILESTONE = "M2"  # substantial completion, determined by Client

SUPPORT_START = datetime.date(2026, 7, 6)
RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}  # cents/hour

NTE_ORIG = 37700000  # $377,000

# Change Order No. 1
CO1_ID = "CO1"
CO1_EFF = datetime.date(2026, 9, 9)
TERM_END_CO1 = datetime.date(2027, 3, 5)
NTE_CO1 = 51300000  # $513,000

ALLOWED_ITEM_CATEGORIES = {"Timecard", "Milestone"}
ALLOWED_REC_TYPES = {"milestone", "timecard", "reversal"}


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    invs = []
    unknown = []

    def add(name, expr):
        if isinstance(expr, bool):
            expr = z3.BoolVal(expr)
        invs.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("valid as_of date", False)
        return {"invariants": invs, "unknown": unknown}
    as_of_month = as_of.strftime("%Y-%m")

    term_end = TERM_END_CO1 if as_of >= CO1_EFF else TERM_END_ORIG
    nte = NTE_CO1 if as_of >= CO1_EFF else NTE_ORIG

    # ------------------------------------------------------------------
    # Milestone acceptance
    # ------------------------------------------------------------------
    accepted = {m: False for m in MILESTONES}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            accepted[m] = True

    m2_judgments = set()
    claimed_refs = set()
    for c in _list(history.get("claims")):
        c = _dict(c)
        d = _pd(c.get("claimed_date"))
        j = c.get("judgment")
        if d is None or d > as_of:
            continue
        if isinstance(j, str):
            claimed_refs.add(j)
            if c.get("milestone") == JUDGMENT_MILESTONE:
                m2_judgments.add(j)

    decided = set()
    for dt in _list(history.get("determinations")):
        dt = _dict(dt)
        d = _pd(dt.get("date"))
        j = dt.get("judgment")
        if d is None or d > as_of or not isinstance(j, str):
            continue
        if j in m2_judgments or j not in claimed_refs:
            decided.add(j)
            if dt.get("granted") is True:
                accepted[JUDGMENT_MILESTONE] = True

    m2_pending = (not accepted[JUDGMENT_MILESTONE]) and any(
        j not in decided for j in m2_judgments)

    accepted_valid = dict(accepted)
    if m2_pending:
        accepted_valid[JUDGMENT_MILESTONE] = True

    # ------------------------------------------------------------------
    # Assignments and timecards
    # ------------------------------------------------------------------
    roles = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        tid = t.get("id")
        ws = _pd(t.get("week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7:
            hrs = [0] * 7
        hrs = [(_int(h) if _int(h) is not None and _int(h) > 0 else 0) for h in hrs]
        timecards[tid] = {"ws": ws, "hours": hrs, "status": t.get("status"),
                          "billable": t.get("billable"),
                          "role": roles.get(t.get("assignment"))}

    def tc_ok(tc):
        return tc["status"] == "Approved" and tc["billable"] is True

    def eligible(tc, a=None, b=None):
        if not tc_ok(tc):
            return 0
        tot = 0
        for i in range(7):
            day = tc["ws"] + datetime.timedelta(days=i)
            if day < SUPPORT_START or day > term_end or day > as_of:
                continue
            if a is not None and day < a:
                continue
            if b is not None and day > b:
                continue
            tot += tc["hours"][i]
        return tot

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    led_ids = [e.get("id") for e in led_events]
    events_by_id = {}
    for e in led_events + new_events:
        if isinstance(e.get("id"), str):
            events_by_id.setdefault(e["id"], e)

    seen_new = set()
    for k, e in enumerate(new_events):
        eid = e.get("id")
        add("billing event %s has unique id" % eid,
            isinstance(eid, str) and eid not in led_ids and eid not in seen_new)
        seen_new.add(eid)
        d = _pd(e.get("date"))
        add("billing event %s dated at month end as_of" % eid, d is not None and d == as_of)

    entries = []
    for e in led_events:
        for it in _list(e.get("items")):
            entries.append((e.get("id"), _dict(it), False))
    for e in new_events:
        for it in _list(e.get("items")):
            entries.append((e.get("id"), _dict(it), True))

    tc_amounts = []
    tc_billed_hours = {}
    tc_prior = {}
    ms_bill_count = {m: 0 for m in MILESTONES}
    post_touches_m2 = False

    for idx, (eid, it, is_new) in enumerate(entries):
        cat = it.get("category")
        tag = "%s item %d" % (eid, idx)
        if is_new and cat not in ALLOWED_ITEM_CATEGORIES:
            add("%s: category/component not allowed by contract (%s/%s)"
                % (tag, cat, it.get("component")), False)
            continue
        if cat == "Timecard":
            tid = it.get("timecard")
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            if amt is not None:
                tc_amounts.append(amt)
            tc = timecards.get(tid)
            if hq is not None and isinstance(tid, str):
                tc_billed_hours[tid] = tc_billed_hours.get(tid, 0) + hq
            prior_overlap = 0
            if wf is not None and wt is not None and isinstance(tid, str):
                for (pf, pt, ph) in tc_prior.get(tid, []):
                    if pf <= wt and wf <= pt:
                        prior_overlap += ph
            if is_new:
                ok_struct = (tc is not None and hq is not None and hq >= 0 and
                             rate is not None and amt is not None and
                             wf is not None and wt is not None and wf <= wt)
                add("%s: timecard item well formed and timecard exists" % tag, ok_struct)
                if tc is not None:
                    add("%s: timecard %s approved and billable" % (tag, tid), tc_ok(tc))
                    role = tc["role"]
                    add("%s: role has contract rate" % tag, role in RATES)
                    if role in RATES and rate is not None:
                        add("%s: rate equals contract rate for %s" % (tag, role),
                            z3.IntVal(rate) == z3.IntVal(RATES[role]))
                if rate is not None and hq is not None and amt is not None:
                    add("%s: amount = hours x rate" % tag,
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                if ok_struct:
                    add("%s: work within timecard week" % tag,
                        wf >= tc["ws"] and wt <= tc["ws"] + datetime.timedelta(days=6))
                    elig = eligible(tc, wf, wt)
                    add("%s: hours only for eligible support-phase work, not double billed" % tag,
                        z3.IntVal(hq) + z3.IntVal(prior_overlap) <= z3.IntVal(elig))
            if wf is not None and wt is not None and hq is not None and isinstance(tid, str):
                tc_prior.setdefault(tid, []).append((wf, wt, hq))
        elif cat == "Milestone":
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if m in MILESTONES:
                ms_bill_count[m] += 1
            if is_new:
                if m == JUDGMENT_MILESTONE:
                    post_touches_m2 = True
                add("%s: milestone is a contract milestone" % tag, m in MILESTONES)
                if m in MILESTONES:
                    add("%s: milestone amount equals contract amount" % tag,
                        amt is not None and z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                    add("%s: milestone %s accepted by as_of" % (tag, m), accepted_valid[m])

    for m in MILESTONES:
        add("milestone %s billed at most once" % m,
            z3.IntVal(ms_bill_count[m]) <= z3.IntVal(1))
        if accepted[m]:
            add("accepted milestone %s billed" % m,
                z3.IntVal(ms_bill_count[m]) >= z3.IntVal(1))

    total_tc = _sum(tc_amounts)
    add("hourly fees within not-to-exceed amount", total_tc <= z3.IntVal(nte))

    for tid, billed in tc_billed_hours.items():
        tc = timecards.get(tid)
        el = eligible(tc) if tc is not None else 0
        add("timecard %s billed hours do not exceed eligible hours" % tid,
            z3.IntVal(billed) <= z3.IntVal(el))

    # omission of approved, billable hours (subject to NTE)
    unbilled_amts = []
    min_q = None
    for tid, tc in timecards.items():
        role = tc["role"]
        if role not in RATES:
            continue
        el = eligible(tc)
        ub = el - tc_billed_hours.get(tid, 0)
        if ub > 0:
            unbilled_amts.append(ub * RATES[role] // 4)
            q = RATES[role] // 4
            min_q = q if min_q is None else min(min_q, q)
    if unbilled_amts:
        U = _sum(unbilled_amts)
        add("approved billable hours invoiced up to not-to-exceed",
            z3.Or(U == z3.IntVal(0),
                  z3.IntVal(nte) - total_tc < z3.IntVal(min_q)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    led_rec_ids = [r.get("id") for r in led_rec]

    lines_by_id = {}
    reversed_targets = {}
    group_net = {}  # key -> list of amounts

    def group_of(line, depth=0):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "milestone":
            return ("milestone", src.get("milestone"))
        if t == "timecard":
            return ("timecard", src.get("billing_event"))
        if t == "reversal" and depth < 5:
            tgt = lines_by_id.get(src.get("reverses"))
            if tgt is not None:
                return group_of(tgt, depth + 1)
        return ("other", t)

    seen_new_rec = set()
    all_rec = [(r, False) for r in led_rec] + [(r, True) for r in new_rec]
    for k, (r, is_new) in enumerate(all_rec):
        rid = r.get("id")
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _int(r.get("amount"))
        tag = "recognition %s" % rid
        if is_new:
            add("%s has unique id" % tag,
                isinstance(rid, str) and rid not in led_rec_ids and rid not in seen_new_rec)
            seen_new_rec.add(rid)
            add("%s period is the as_of month" % tag, r.get("period") == as_of_month)
            add("%s amount is an integer" % tag, amt is not None)
            if t not in ALLOWED_REC_TYPES:
                add("%s: source type not allowed by contract (%s)" % (tag, t), False)
            elif t == "milestone":
                m = src.get("milestone")
                if m == JUDGMENT_MILESTONE:
                    post_touches_m2 = True
                add("%s: milestone is a contract milestone" % tag, m in MILESTONES)
                if m in MILESTONES:
                    add("%s: amount equals milestone amount" % tag,
                        amt is not None and z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                    add("%s: milestone %s accepted by as_of" % (tag, m), accepted_valid[m])
            elif t == "timecard":
                be = events_by_id.get(src.get("billing_event"))
                bd = _pd(be.get("date")) if be is not None else None
                has_tc = be is not None and any(
                    _dict(i).get("category") == "Timecard" for i in _list(be.get("items")))
                add("%s: billing event exists, invoiced by as_of, has time items" % tag,
                    bd is not None and bd <= as_of and has_tc)
                add("%s: amount positive" % tag,
                    amt is not None and z3.IntVal(amt) > z3.IntVal(0))
            elif t == "reversal":
                tgt_id = src.get("reverses")
                tgt = lines_by_id.get(tgt_id)
                reason = src.get("reason")
                add("%s: reverses an existing earlier line" % tag, tgt is not None)
                add("%s: reason stated" % tag, isinstance(reason, str) and reason.strip() != "")
                if tgt is not None:
                    tsrc = _dict(tgt.get("source"))
                    if tsrc.get("type") == "milestone" and tsrc.get("milestone") == JUDGMENT_MILESTONE:
                        post_touches_m2 = True
                    tamt = _int(tgt.get("amount"))
                    add("%s: target is not itself a reversal" % tag, tsrc.get("type") != "reversal")
                    add("%s: amount exactly undoes target" % tag,
                        amt is not None and tamt is not None and
                        z3.IntVal(amt) == z3.IntVal(-tamt))
                    add("%s: target not already reversed" % tag, tgt_id not in reversed_targets)
        if t == "reversal":
            tg = src.get("reverses")
            if isinstance(tg, str) and tg in lines_by_id:
                reversed_targets.setdefault(tg, rid)
        if isinstance(rid, str):
            lines_by_id.setdefault(rid, r)
        if amt is not None:
            group_net.setdefault(group_of(r), []).append(amt)

    for m, a in MILESTONES.items():
        net = _sum(group_net.get(("milestone", m), []))
        if accepted[m]:
            add("milestone %s revenue recognised in full on acceptance" % m,
                net == z3.IntVal(a))
        elif accepted_valid[m]:
            add("milestone %s revenue is zero or the milestone amount" % m,
                z3.Or(net == z3.IntVal(0), net == z3.IntVal(a)))
        else:
            add("milestone %s revenue not recognised before acceptance" % m,
                net == z3.IntVal(0))

    tc_event_ids = set()
    for eid, e in events_by_id.items():
        if any(_dict(i).get("category") == "Timecard" for i in _list(e.get("items"))):
            tc_event_ids.add(eid)
    for key in list(group_net.keys()):
        if key[0] == "timecard":
            tc_event_ids.add(key[1])
    for eid in tc_event_ids:
        e = events_by_id.get(eid, {})
        items_amts = []
        for i in _list(e.get("items")):
            i = _dict(i)
            if i.get("category") == "Timecard" and _int(i.get("amount")) is not None:
                items_amts.append(_int(i.get("amount")))
        net = _sum(group_net.get(("timecard", eid), []))
        add("time revenue for invoice %s equals amount invoiced" % eid,
            net == _sum(items_amts))

    for key, amts in group_net.items():
        if key[0] == "other":
            add("no revenue of a kind the contract does not provide (%s)" % (key[1],),
                _sum(amts) == z3.IntVal(0))

    if m2_pending and post_touches_m2:
        unknown.append("M2 substantial completion claimed; no Client determination recorded")

    return {"invariants": invs, "unknown": unknown}
