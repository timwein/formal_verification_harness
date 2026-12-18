import datetime
import calendar
import z3

TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NOT_TO_EXCEED_CENTS = 75100000
# One quarter-hour at the highest rate (Solution Architect, 28500 cents/hour).
QUARTER_HOUR_SLACK_CENTS = 7125

BASE_RATES = {
    "Solution Architect": 28500,
    "Senior Consultant": 24000,
    "Developer": 17000,
    "QA Analyst": 14000,
    "Project Coordinator": 11500,
}
# (effective date, role, cents per hour) from Change Orders No. 1 and No. 2.
RATE_CHANGES = [
    (datetime.date(2026, 3, 15), "Senior Consultant", 25500),
    (datetime.date(2026, 3, 15), "Developer", 19000),
    (datetime.date(2026, 3, 15), "QA Analyst", 15000),
    (datetime.date(2026, 5, 16), "Developer", 21000),
    (datetime.date(2026, 5, 16), "QA Analyst", 15500),
]
BILLING_CATEGORIES_ALLOWED = {"Timecard", "Milestone"}
RECOGNITION_SOURCES_ALLOWED = {"milestone", "timecard", "reversal"}


def _dict(x):
    return x if isinstance(x, dict) else {}


def _lst(x):
    return x if isinstance(x, list) else []


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _hours7(x):
    if isinstance(x, list) and len(x) == 7 and all(_int(v) is not None for v in x):
        return [int(v) for v in x]
    return None


def _key(x):
    return x if isinstance(x, str) else None


def _day(ws, i):
    return ws + datetime.timedelta(days=i)


def _month_str(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_end(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def rate_for(role, d):
    if role not in BASE_RATES:
        return None
    r = BASE_RATES[role]
    for eff, rl, cents in sorted(RATE_CHANGES, key=lambda x: x[0]):
        if rl == role and d >= eff:
            r = cents
    return r


def _parse_tc(it):
    tid = _key(it.get("timecard"))
    wf = _date(it.get("work_from"))
    wt = _date(it.get("work_to"))
    hq = _hours7(it.get("hours_q"))
    rate = _int(it.get("rate"))
    amt = _int(it.get("amount"))
    return tid, wf, wt, hq, rate, amt


def _B(x):
    if isinstance(x, z3.BoolRef):
        return x
    return z3.BoolVal(bool(x))


def _conj(exprs):
    exprs = [_B(e) for e in exprs]
    return z3.And(exprs) if exprs else z3.BoolVal(True)


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}

    post = _dict(action.get("post"))
    new_events_raw = post.get("billing_events", [])
    new_lines_raw = post.get("recognition", [])
    old_events_raw = ledger.get("billing_events", [])
    old_lines_raw = ledger.get("recognition", [])

    inv = []
    unk = []

    def add(name, expr):
        inv.append((name, _B(expr)))

    add("posting sections are lists of records",
        z3.BoolVal(isinstance(new_events_raw, list) and isinstance(new_lines_raw, list)
                   and isinstance(old_events_raw, list) and isinstance(old_lines_raw, list)
                   and all(isinstance(x, dict) for x in new_events_raw + new_lines_raw
                           + old_events_raw + old_lines_raw)))

    new_events = [e for e in _lst(new_events_raw) if isinstance(e, dict)]
    new_lines = [l for l in _lst(new_lines_raw) if isinstance(l, dict)]
    old_events = [e for e in _lst(old_events_raw) if isinstance(e, dict)]
    old_lines = [l for l in _lst(old_lines_raw) if isinstance(l, dict)]

    # ---- history lookups ----
    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs[t["id"]] = t
    roles = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    def tc_facts(tid):
        if tid is None or tid not in tcs:
            return None
        t = tcs[tid]
        ws = _date(t.get("week_start"))
        hrs = _hours7(t.get("hours_q"))
        if ws is None or hrs is None:
            return None
        return {
            "ws": ws,
            "hrs": hrs,
            "role": roles.get(t.get("assignment")),
            "approved_billable": t.get("status") == "Approved" and t.get("billable") is True,
        }

    approvals = [a for a in _lst(history.get("approvals")) if isinstance(a, dict)]
    claims = [c for c in _lst(history.get("claims")) if isinstance(c, dict)]
    determinations = [d for d in _lst(history.get("determinations")) if isinstance(d, dict)]

    # ---- earned value: approved billable time through as_of, within term ----
    earned = 0
    for tid in tcs:
        f = tc_facts(tid)
        if f is None or not f["approved_billable"]:
            continue
        for i in range(7):
            d = _day(f["ws"], i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            r = rate_for(f["role"], d)
            if r is None:
                continue
            earned += f["hrs"][i] * r // 4

    # ---- billing events ----
    events = [(ev, False) for ev in old_events] + [(ev, True) for ev in new_events]
    event_date = {}
    for ev in old_events + new_events:
        eid = _key(ev.get("id"))
        ed = _date(ev.get("date"))
        if eid is not None and ed is not None and eid not in event_date:
            event_date[eid] = ed

    billed_h = {}
    billed_amts = []
    event_tc = {}
    ms_billed = {}
    ms_item_count = {}
    new_tc_items = []
    new_ms_items = []
    new_cats = []

    for ev, is_new in events:
        eid = _key(ev.get("id"))
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                if is_new:
                    add("new billing items are records", z3.BoolVal(False))
                continue
            cat = it.get("category")
            if is_new:
                new_cats.append(cat)
            if cat == "Timecard":
                tid, wf, wt, hq, rate, amt = _parse_tc(it)
                billed_amts.append(amt if amt is not None else 0)
                event_tc[eid] = event_tc.get(eid, 0) + (amt if amt is not None else 0)
                f = tc_facts(tid)
                if f is not None and wf is not None and wt is not None and hq is not None:
                    for i in range(7):
                        d = _day(f["ws"], i)
                        if wf <= d <= wt:
                            billed_h[(tid, i)] = billed_h.get((tid, i), 0) + hq[i]
                if is_new:
                    new_tc_items.append((tid, wf, wt, hq, rate, amt, f))
            elif cat == "Milestone":
                m = _key(it.get("milestone"))
                amt = _int(it.get("amount"))
                if m is not None:
                    ms_item_count[m] = ms_item_count.get(m, 0) + 1
                    ms_billed[m] = ms_billed.get(m, 0) + (amt if amt is not None else 0)
                if is_new:
                    new_ms_items.append((m, amt))

    # Billing event checks
    new_ids = [_key(e.get("id")) for e in new_events]
    old_ids = set(_key(e.get("id")) for e in old_events)
    add("invoice is dated on the action date, which is a month end",
        z3.BoolVal(all(_date(e.get("date")) == as_of for e in new_events)
                   and as_of == _month_end(as_of)))
    add("billing event ids are new and unique",
        z3.BoolVal(None not in new_ids and len(set(new_ids)) == len(new_ids)
                   and not any(i in old_ids for i in new_ids)))
    add("only timecard and milestone billing items are permitted under this SOW",
        z3.BoolVal(all(c in BILLING_CATEGORIES_ALLOWED for c in new_cats)))

    # New timecard items: well-formedness against timecard, term, rate and amount
    known_ok, range_ok, hours_ok, rate_ok, amount_exprs = [], [], [], [], []
    for tid, wf, wt, hq, rate, amt, f in new_tc_items:
        known_ok.append(f is not None and f["approved_billable"])
        valid_dates = f is not None and wf is not None and wt is not None
        range_ok.append(valid_dates and wf <= wt and f["ws"] <= wf and wt <= _day(f["ws"], 6)
                        and TERM_START <= wf and wt <= TERM_END and wt <= as_of)
        if valid_dates and hq is not None:
            ok_h = True
            for i in range(7):
                d = _day(f["ws"], i)
                if wf <= d <= wt:
                    ok_h = ok_h and (0 <= hq[i] <= f["hrs"][i])
                else:
                    ok_h = ok_h and hq[i] == 0
            hours_ok.append(ok_h)
        else:
            hours_ok.append(False)

        days_in = []
        if valid_dates:
            for i in range(7):
                d = _day(f["ws"], i)
                if wf <= d <= wt:
                    days_in.append((i, d))
        rate_good = valid_dates and rate is not None and len(days_in) > 0 and all(
            rate_for(f["role"], d) == rate for _, d in days_in)
        rate_ok.append(rate_good)

        if valid_dates and hq is not None and amt is not None and all(
                rate_for(f["role"], d) is not None for _, d in days_in):
            total = sum(hq[i] * rate_for(f["role"], d) for i, d in days_in)
            amount_exprs.append(z3.IntVal(total) == z3.IntVal(amt * 4))
        else:
            amount_exprs.append(z3.BoolVal(False))

    add("timecard billing items are approved, billable and belong to a real timecard",
        _conj([z3.BoolVal(x) for x in known_ok]))
    add("timecard billing items fall in the term, on their timecard week, on or before as_of",
        _conj([z3.BoolVal(x) for x in range_ok]))
    add("timecard billing hours are within the timecard days of the billed range",
        _conj([z3.BoolVal(x) for x in hours_ok]))
    add("timecard billing rate matches the role rate on every day billed (no straddling of rate changes)",
        _conj([z3.BoolVal(x) for x in rate_ok]))
    add("timecard billing amount equals hours times rate on each day, divided by four",
        _conj(amount_exprs))

    # Per-day cap: nothing billed beyond worked hours, no double billing
    cap_exprs = []
    for (tid, i), tot in billed_h.items():
        f = tc_facts(tid)
        cap = f["hrs"][i] if f is not None else 0
        cap_exprs.append(z3.IntVal(tot) <= z3.IntVal(cap))
    add("each timecard day is billed no more than once and no more than worked",
        _conj(cap_exprs))

    # Not-to-exceed and completeness of hourly billing
    billed_sum = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in billed_amts])
    add("hourly billing within the not-to-exceed amount of 75,100,000 cents",
        billed_sum <= z3.IntVal(NOT_TO_EXCEED_CENTS))
    add("all approved billable time through as_of is invoiced, up to the not-to-exceed amount",
        z3.If(z3.IntVal(earned) <= z3.IntVal(NOT_TO_EXCEED_CENTS),
              billed_sum == z3.IntVal(earned),
              billed_sum >= z3.IntVal(NOT_TO_EXCEED_CENTS - QUARTER_HOUR_SLACK_CENTS)))

    # Milestones
    def milestone_supported(m, amt):
        if m is None or amt is None:
            return False
        approved = any(a.get("milestone") == m and (_date(a.get("actual_date")) or datetime.date.max)
                       <= as_of and _date(a.get("actual_date")) is not None for a in approvals)
        judgments = set()
        for c in claims:
            cd = _date(c.get("claimed_date"))
            if c.get("milestone") == m and cd is not None and cd <= as_of:
                judgments.add(c.get("judgment"))
        granted = False
        for d in determinations:
            dd = _date(d.get("date"))
            if (d.get("judgment") in judgments and d.get("granted") is True
                    and dd is not None and dd <= as_of and _int(d.get("amount")) == amt):
                granted = True
        return approved and granted

    add("milestone billing needs a customer approval and a granted determination for its amount",
        _conj([z3.BoolVal(milestone_supported(m, amt)) for m, amt in new_ms_items]))
    add("each milestone is billed once",
        _conj([z3.BoolVal(ms_item_count.get(m, 0) == 1) for m, _ in new_ms_items]))

    # ---- recognition ----
    month = _month_str(as_of)
    line_by_id = {}
    for ln in old_lines + new_lines:
        lid = _key(ln.get("id"))
        if lid is not None:
            line_by_id[lid] = ln
    new_line_ids = [_key(l.get("id")) for l in new_lines]
    old_line_ids = set(_key(l.get("id")) for l in old_lines)
    add("recognition line ids are new and unique",
        z3.BoolVal(None not in new_line_ids and len(set(new_line_ids)) == len(new_line_ids)
                   and not any(i in old_line_ids for i in new_line_ids)))
    add("recognition lines are for the action month",
        z3.BoolVal(all(l.get("period") == month for l in new_lines)))
    add("recognition amounts are whole cents",
        z3.BoolVal(all(_int(l.get("amount")) is not None for l in new_lines)))
    add("recognition source types are permitted under this SOW",
        z3.BoolVal(all(_dict(l.get("source")).get("type") in RECOGNITION_SOURCES_ALLOWED
                       for l in new_lines)))

    tc_line_ok = []
    ms_line_ok = []
    rev_ok = []
    rev_sum_exprs = []
    for ln in new_lines:
        src = _dict(ln.get("source"))
        t = src.get("type")
        amt = _int(ln.get("amount"))
        if t == "timecard":
            be = _key(src.get("billing_event"))
            tc_line_ok.append(be is not None and be in event_date
                              and ln.get("period") == _month_str(event_date[be]))
        elif t == "milestone":
            ms_line_ok.append(milestone_supported(_key(src.get("milestone")), amt))
        elif t == "reversal":
            target = line_by_id.get(_key(src.get("reverses")))
            tsrc = _dict(target.get("source")) if target is not None else {}
            tamt = _int(target.get("amount")) if target is not None else None
            reason = src.get("reason")
            ok = (target is not None and tsrc.get("type") != "reversal" and amt is not None
                  and amt < 0 and isinstance(reason, str) and reason.strip() != "" and tamt is not None)
            rev_ok.append(ok)
            if ok:
                rid = _key(src.get("reverses"))
                rev_amts = []
                for l2 in old_lines + new_lines:
                    s2 = _dict(l2.get("source"))
                    if s2.get("type") == "reversal" and _key(s2.get("reverses")) == rid:
                        a2 = _int(l2.get("amount"))
                        rev_amts.append(a2 if a2 is not None else 0)
                rev_sum_exprs.append(
                    z3.Sum([z3.IntVal(tamt)] + [z3.IntVal(a) for a in rev_amts]) >= 0)
            else:
                rev_sum_exprs.append(z3.BoolVal(False))
            if target is not None and tsrc.get("type") in ("timecard", "milestone"):
                unk.append("reversal of recognised %s revenue: no billing credit or decision recorded"
                           % tsrc.get("type"))
        else:
            rev_ok.append(False)

    add("timecard revenue is posted in the month of its billing event",
        _conj([z3.BoolVal(x) for x in tc_line_ok]))
    add("milestone revenue needs a customer approval and a granted determination for its amount",
        _conj([z3.BoolVal(x) for x in ms_line_ok]))
    add("reversals are explicit, reference an earlier line, are negative, carry a reason and do not exceed the line reversed",
        z3.And(_conj([z3.BoolVal(x) for x in rev_ok]), _conj(rev_sum_exprs)))

    # Timecard revenue reconciles to timecard billing, per billing event
    net = {}
    ms_rec = {}
    for ln in old_lines + new_lines:
        src = _dict(ln.get("source"))
        t = src.get("type")
        amt = _int(ln.get("amount")) or 0
        if t == "timecard":
            be = _key(src.get("billing_event"))
            net[be] = net.get(be, 0) + amt
        elif t == "reversal":
            target = line_by_id.get(_key(src.get("reverses")))
            if target is not None and _dict(target.get("source")).get("type") == "timecard":
                be = _key(_dict(target.get("source")).get("billing_event"))
                net[be] = net.get(be, 0) + amt
        elif t == "milestone":
            m = _key(src.get("milestone"))
            ms_rec[m] = ms_rec.get(m, 0) + amt

    keys = set(event_tc.keys()) | set(net.keys())
    add("timecard revenue equals the timecard billing of each billing event",
        _conj([z3.IntVal(net.get(k, 0)) == z3.IntVal(event_tc.get(k, 0)) for k in keys]))

    mkeys = set(ms_billed.keys()) | set(ms_rec.keys())
    add("milestone revenue equals milestone billing",
        _conj([z3.IntVal(ms_rec.get(m, 0)) == z3.IntVal(ms_billed.get(m, 0)) for m in mkeys]))

    return {"invariants": inv, "unknown": unk}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs are well-formed", z3.BoolVal(False))], "unknown": []}
