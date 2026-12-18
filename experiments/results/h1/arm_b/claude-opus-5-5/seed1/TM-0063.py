import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Northlake Consulting Group / Marlowe & Tate Retail Group
# SOW (Time and Materials), Integration Platform Build-out, dated 2026-06-12
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)

BASE_RATES = {                       # cents per hour
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}

# Change Order No. 1: signed 2027-01-15, effective 2027-01-16
CO1_EFFECTIVE = datetime.date(2027, 1, 16)
CO1_RATES = {"Senior Consultant": 22000}

NTE_CENTS = 83200000                 # $832,000 not-to-exceed on hourly fees

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}

IV = z3.IntVal
T = z3.BoolVal(True)
F = z3.BoolVal(False)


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


def _rate_for(role, day):
    if not isinstance(role, str) or day is None:
        return None
    r = BASE_RATES.get(role)
    if day >= CO1_EFFECTIVE and role in CO1_RATES:
        r = CO1_RATES[role]
    return r


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well formed", F)], "unknown": []}


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of_s = action.get("as_of")
    as_of = _date(as_of_s)
    if as_of is None:
        return {"invariants": [("as_of is a valid date", F)], "unknown": []}
    period = as_of_s[:7]
    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting at month end",
                IV(as_of.day) == IV(calendar.monthrange(as_of.year, as_of.month)[1])))

    # ----- history -----
    roles = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in roles:
            roles[aid] = a.get("role")

    tcs = {}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        if isinstance(tid, str) and tid not in tcs:
            tcs[tid] = tc

    def tc_info(tid):
        tc = tcs.get(tid)
        if tc is None:
            return None
        ws = _date(tc.get("week_start"))
        if ws is None or ws > as_of:
            return None
        hrs = _list(tc.get("hours_q"))
        days = []
        for i in range(7):
            h = _int(hrs[i]) if i < len(hrs) else None
            days.append((ws + datetime.timedelta(days=i), h if h is not None else 0))
        role = roles.get(tc.get("assignment"))
        ok = tc.get("status") == "Approved" and tc.get("billable") is True
        return {"ws": ws, "days": days, "role": role, "approved": ok}

    def eligible(day, h, role):
        return (h > 0 and TERM_START <= day <= TERM_END and day <= as_of
                and _rate_for(role, day) is not None)

    # ----- ledger / post billing -----
    led_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
    post_bes = [_dict(b) for b in _list(post.get("billing_events"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]

    be_by_id = {}
    for b in led_bes + post_bes:
        bid = b.get("id")
        if isinstance(bid, str) and bid not in be_by_id:
            be_by_id[bid] = b

    def be_time_total(b):
        tot = 0
        for it in _list(b.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                if a is not None:
                    tot += a
        return tot

    # billing event identity/dates
    led_be_ids = set(b.get("id") for b in led_bes)
    seen = set()
    for k, b in enumerate(post_bes):
        bid = b.get("id")
        name = str(bid) if isinstance(bid, str) else "#%d" % k
        okid = isinstance(bid, str) and bid not in led_be_ids and bid not in seen
        seen.add(bid)
        inv.append(("billing event %s id unique" % name, z3.BoolVal(okid)))
        bd = _date(b.get("date"))
        inv.append(("billing event %s dated on as_of month end" % name,
                    z3.BoolVal(bd is not None and bd == as_of and month_end)))

    # collect timecard items
    all_items = []  # (is_post, be_id, idx, tid, wf, wt, hq, rate)
    for is_post, bes in ((False, led_bes), (True, post_bes)):
        for b in bes:
            bid = b.get("id")
            for i, it in enumerate(_list(b.get("items"))):
                it = _dict(it)
                if it.get("category") != "Timecard":
                    continue
                all_items.append((is_post, bid, i, it.get("timecard"),
                                  _date(it.get("work_from")), _date(it.get("work_to")),
                                  _int(it.get("hours_q")), _int(it.get("rate")),
                                  _int(it.get("amount"))))

    # per post item checks
    for b in post_bes:
        bid = b.get("id")
        for i, it in enumerate(_list(b.get("items"))):
            it = _dict(it)
            nm = "%s item %d" % (bid, i)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                inv.append(("%s category %s not allowed on this contract" % (nm, cat), F))
                continue
            tid = it.get("timecard")
            info = tc_info(tid) if isinstance(tid, str) else None
            inv.append(("%s timecard exists, approved and billable" % nm,
                        z3.BoolVal(info is not None and info["approved"])))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            if hq is None or rate is None or amt is None:
                inv.append(("%s numeric fields valid" % nm, F))
                continue
            inv.append(("%s positive hours and rate" % nm,
                        z3.And(IV(hq) > 0, IV(rate) > 0)))
            inv.append(("%s amount = hours x rate" % nm,
                        IV(amt) * 4 == IV(hq) * IV(rate)))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if info is None or wf is None or wt is None:
                inv.append(("%s work range valid" % nm, F))
                continue
            ws = info["ws"]
            inv.append(("%s work range within timecard week" % nm,
                        z3.BoolVal(ws <= wf <= wt <= ws + datetime.timedelta(days=6))))
            range_hours = 0
            conds = []
            for day, h in info["days"]:
                if wf <= day <= wt and h > 0:
                    range_hours += h
                    r = _rate_for(info["role"], day)
                    conds.append(z3.BoolVal(TERM_START <= day <= TERM_END))
                    conds.append(z3.BoolVal(day <= as_of))
                    conds.append(IV(rate) == IV(r) if r is not None else F)
            inv.append(("%s work in term, performed by as_of, at role rate for the day" % nm,
                        z3.And(conds) if conds else T))
            inv.append(("%s hours not above timecard hours in range" % nm,
                        IV(hq) <= IV(range_hours)))

    # no overlapping/duplicate billing of the same timecard days
    for a in range(len(all_items)):
        for c in range(a + 1, len(all_items)):
            x, y = all_items[a], all_items[c]
            if not (x[0] or y[0]):
                continue
            if x[3] != y[3]:
                continue
            if None in (x[4], x[5], y[4], y[5]):
                continue
            overlap = not (x[5] < y[4] or y[5] < x[4])
            inv.append(("no duplicate billing of timecard %s (%s/%s)" % (x[3], x[1], y[1]),
                        z3.BoolVal(not overlap)))

    # NTE cap on cumulative hourly fees
    amts = [IV(t[8]) for t in all_items if t[8] is not None]
    cum = z3.Sum(amts) if amts else IV(0)
    inv.append(("hourly fees within not-to-exceed", cum <= IV(NTE_CENTS)))

    # completeness: all approved billable hours dated by as_of invoiced (unless NTE binds)
    billed_by_tc = {}
    for t in all_items:
        if isinstance(t[3], str) and t[6] is not None:
            billed_by_tc[t[3]] = billed_by_tc.get(t[3], 0) + t[6]
    min_unbilled_rate = None
    for tid in tcs:
        info = tc_info(tid)
        if info is None or not info["approved"]:
            continue
        el = [(d, h) for d, h in info["days"] if eligible(d, h, info["role"])]
        tot = sum(h for _, h in el)
        if tot - billed_by_tc.get(tid, 0) > 0:
            mr = min(_rate_for(info["role"], d) for d, _ in el)
            if min_unbilled_rate is None or mr < min_unbilled_rate:
                min_unbilled_rate = mr
    if min_unbilled_rate is None:
        inv.append(("all approved billable hours invoiced", T))
    else:
        inv.append(("all approved billable hours invoiced",
                    IV(4) * (IV(NTE_CENTS) - cum) < IV(min_unbilled_rate)))

    # ----- recognition -----
    led_rec_by_id = {}
    for r in led_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in led_rec_by_id:
            led_rec_by_id[rid] = r
    reversed_in_ledger = set()
    for r in led_rec:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal":
            reversed_in_ledger.add(s.get("reverses"))

    seen_r = set()
    touched_bes = set(b.get("id") for b in post_bes if isinstance(b.get("id"), str))
    post_tc_lines = {}
    post_reversed = {}
    for k, r in enumerate(post_rec):
        rid = r.get("id")
        nm = str(rid) if isinstance(rid, str) else "#%d" % k
        okid = isinstance(rid, str) and rid not in led_rec_by_id and rid not in seen_r
        seen_r.add(rid)
        inv.append(("recognition %s id unique" % nm, z3.BoolVal(okid)))
        inv.append(("recognition %s in as_of period" % nm,
                    z3.BoolVal(r.get("period") == period)))
        amt = _int(r.get("amount"))
        if amt is None:
            inv.append(("recognition %s amount valid" % nm, F))
            continue
        s = _dict(r.get("source"))
        st = s.get("type")
        if st not in ALLOWED_REC_TYPES:
            inv.append(("recognition %s source %s not allowed on this contract" % (nm, st), F))
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            b = be_by_id.get(beid) if isinstance(beid, str) else None
            inv.append(("recognition %s references existing billing event" % nm,
                        z3.BoolVal(b is not None)))
            if b is None:
                continue
            inv.append(("recognition %s in invoice month (earned when invoiced)" % nm,
                        z3.BoolVal(isinstance(b.get("date"), str)
                                   and b.get("date")[:7] == r.get("period"))))
            touched_bes.add(beid)
            post_tc_lines[beid] = post_tc_lines.get(beid, 0) + 1
        else:
            orig_id = s.get("reverses")
            orig = led_rec_by_id.get(orig_id) if isinstance(orig_id, str) else None
            reason = s.get("reason")
            inv.append(("reversal %s references existing ledger line" % nm,
                        z3.BoolVal(orig is not None)))
            inv.append(("reversal %s has a reason" % nm,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            if orig is None:
                continue
            oamt = _int(orig.get("amount"))
            osrc = _dict(orig.get("source"))
            inv.append(("reversal %s reverses a timecard revenue line" % nm,
                        z3.BoolVal(osrc.get("type") == "timecard")))
            inv.append(("reversal %s amount negates original" % nm,
                        IV(amt) == -IV(oamt) if oamt is not None else F))
            post_reversed[orig_id] = post_reversed.get(orig_id, 0) + 1
            inv.append(("reversal %s not a duplicate reversal" % nm,
                        z3.BoolVal(orig_id not in reversed_in_ledger
                                   and post_reversed[orig_id] == 1)))
            if osrc.get("type") == "timecard" and isinstance(osrc.get("billing_event"), str):
                touched_bes.add(osrc.get("billing_event"))

    for beid, n in post_tc_lines.items():
        inv.append(("at most one revenue line for billing event %s in posting" % beid,
                    IV(n) <= IV(1)))

    # net revenue per touched billing event equals invoiced time fees
    all_rec = led_rec + post_rec
    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    def line_be(r):
        s = _dict(r.get("source"))
        if s.get("type") == "timecard":
            return s.get("billing_event")
        if s.get("type") == "reversal":
            o = rec_by_id.get(s.get("reverses"))
            if o is not None:
                os_ = _dict(o.get("source"))
                if os_.get("type") == "timecard":
                    return os_.get("billing_event")
        return None

    for beid in sorted(x for x in touched_bes if isinstance(x, str)):
        b = be_by_id.get(beid)
        if b is None:
            continue
        vals = []
        for r in all_rec:
            if line_be(r) == beid:
                a = _int(r.get("amount"))
                if a is not None:
                    vals.append(IV(a))
        net = z3.Sum(vals) if vals else IV(0)
        inv.append(("revenue for billing event %s equals invoiced fees" % beid,
                    net == IV(be_time_total(b))))

    # cumulative revenue bounds
    rv = [IV(_int(r.get("amount"))) for r in all_rec if _int(r.get("amount")) is not None]
    cum_rev = z3.Sum(rv) if rv else IV(0)
    inv.append(("cumulative revenue within not-to-exceed", cum_rev <= IV(NTE_CENTS)))
    inv.append(("cumulative revenue not ahead of invoicing", cum_rev <= cum))

    return {"invariants": inv, "unknown": unknown}
