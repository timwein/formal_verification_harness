import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign
# Quorum Peak Technologies, Inc. -> Bellamy Foods Corporation
# SOW (Time and Materials) dated 2025-07-18, with Change Order No. 1
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "Bellamy Foods Corporation"
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)

RATES = {                      # cents per hour
    "Engagement Manager": 29000,
    "Consultant": 19000,
    "Senior Consultant": 19000,
}

NTE_ORIGINAL = 47700000        # $477,000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)
NTE_CO1 = 64900000             # $649,000 from 2025-09-29

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


def _nte_at(d):
    if d is not None and d >= CO1_EFFECTIVE:
        return NTE_CO1
    return NTE_ORIGINAL


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _hours7(tc):
    h = tc.get("hours_q")
    if isinstance(h, list) and len(h) == 7 and all(_is_int(v) and v >= 0 for v in h):
        return list(h)
    return [0] * 7


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _check(history, ledger, action):
    inv = []

    def add(name, expr):
        inv.append((name, expr))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", z3.BoolVal(False))
        return inv
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history (facts dated on or before as_of) -------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assignments:
            assignments[aid] = a

    timecards = {}
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        tid = tc.get("id")
        ws = _date(tc.get("week_start"))
        if isinstance(tid, str) and ws is not None and ws <= as_of and tid not in timecards:
            timecards[tid] = tc

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if r in RATES else None

    def tc_billable(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    # ---------------- ledger + post ---------------------------------------
    led_events = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_events = [_dct(e) for e in _lst(post.get("billing_events"))]
    led_lines = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_lines = [_dct(r) for r in _lst(post.get("recognition"))]
    all_events = led_events + new_events
    all_lines = led_lines + new_lines

    # Posting date must be a month end (invoices on the last day of each month)
    if new_events or new_lines:
        add("posting is made at a month end", z3.BoolVal(_month_end(as_of)))

    # ---------------- billing event ids and dates --------------------------
    led_event_ids = [e.get("id") for e in led_events]
    seen = set(x for x in led_event_ids if isinstance(x, str))
    for k, e in enumerate(new_events):
        eid = e.get("id")
        nm = eid if isinstance(eid, str) else "new event #%d" % k
        ok_id = isinstance(eid, str) and eid not in seen
        add("%s: unique billing event id" % nm, z3.BoolVal(ok_id))
        if isinstance(eid, str):
            seen.add(eid)
        add("%s: dated on the posting month end %s" % (nm, as_of.isoformat()),
            z3.BoolVal(e.get("date") == as_of.isoformat() and _month_end(as_of)))
        add("%s: items is a list" % nm, z3.BoolVal(isinstance(e.get("items"), list)))

    # ---------------- item parsing helper ---------------------------------
    def item_range(it, tc):
        ws = _date(tc.get("week_start"))
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        if ws is None or wf is None or wt is None:
            return None
        a = (wf - ws).days
        b = (wt - ws).days
        if a < 0 or b > 6 or a > b:
            return None
        return (a, b, wf, wt)

    # ---------------- new item checks -------------------------------------
    for k, e in enumerate(new_events):
        eid = e.get("id") if isinstance(e.get("id"), str) else "new event #%d" % k
        for i, it in enumerate(_lst(e.get("items"))):
            it = _dct(it)
            nm = "%s item %d" % (eid, i)
            cat = it.get("category")
            add("%s: category allowed by contract (hourly Timecard only)" % nm,
                z3.BoolVal(cat in ALLOWED_ITEM_CATEGORIES))
            if cat != "Timecard":
                continue
            tid = it.get("timecard")
            tc = timecards.get(tid)
            add("%s: timecard %s exists" % (nm, tid), z3.BoolVal(tc is not None))
            if tc is None:
                continue
            add("%s: timecard approved and billable" % nm, z3.BoolVal(tc_billable(tc)))
            role = tc_role(tc)
            add("%s: assignment role has a contract rate" % nm, z3.BoolVal(role is not None))
            rate = it.get("rate")
            hq = it.get("hours_q")
            amt = it.get("amount")
            ints_ok = _is_int(rate) and _is_int(hq) and _is_int(amt)
            add("%s: integer rate, hours and amount" % nm, z3.BoolVal(ints_ok))
            if role is not None and _is_int(rate):
                add("%s: rate equals %s rate" % (nm, role),
                    z3.IntVal(rate) == z3.IntVal(RATES[role]))
            rng = item_range(it, tc)
            add("%s: work range valid and inside timecard week" % nm, z3.BoolVal(rng is not None))
            if rng is not None:
                a, b, wf, wt = rng
                add("%s: work within Term" % nm,
                    z3.And(z3.IntVal(wf.toordinal()) >= z3.IntVal(TERM_START.toordinal()),
                           z3.IntVal(wt.toordinal()) <= z3.IntVal(TERM_END.toordinal())))
                add("%s: work dated on or before as_of" % nm,
                    z3.IntVal(wt.toordinal()) <= z3.IntVal(as_of.toordinal()))
                hrs = _hours7(tc)
                if _is_int(hq):
                    add("%s: hours positive and not above timecard hours in range" % nm,
                        z3.And(z3.IntVal(hq) > 0,
                               z3.IntVal(hq) <= z3.Sum([z3.IntVal(hrs[d]) for d in range(a, b + 1)])))
            if ints_ok:
                add("%s: amount = hours x rate" % nm,
                    z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))

    # ---------------- collect all timecard items -------------------------
    all_tc_items = []   # (tid, hq, amount, range or None, is_new)
    total_billed_terms = []
    for idx, e in enumerate(all_events):
        is_new = idx >= len(led_events)
        for it in _lst(e.get("items")):
            it = _dct(it)
            amt = it.get("amount")
            if _is_int(amt):
                total_billed_terms.append(amt)
            if it.get("category") != "Timecard":
                continue
            tid = it.get("timecard")
            hq = it.get("hours_q")
            if not _is_int(hq):
                continue
            tc = timecards.get(tid)
            rng = item_range(it, tc) if tc is not None else None
            all_tc_items.append((tid, hq, amt if _is_int(amt) else 0, rng, is_new))

    # ---------------- no duplicate billing of the same hours -------------
    touched = set(t[0] for t in all_tc_items if t[4])
    for tid in sorted(x for x in touched if isinstance(x, str)):
        tc = timecards.get(tid)
        if tc is None:
            continue
        hrs = _hours7(tc)
        items = [t for t in all_tc_items if t[0] == tid and t[3] is not None]
        conds = []
        for a in range(7):
            for b in range(a, 7):
                inside = [z3.IntVal(t[1]) for t in items if t[3][0] >= a and t[3][1] <= b]
                if not inside:
                    continue
                conds.append(z3.Sum(inside) <= z3.Sum([z3.IntVal(hrs[d]) for d in range(a, b + 1)]))
        if conds:
            add("timecard %s: hours not billed more than once" % tid, z3.And(conds))

    # ---------------- Not-to-Exceed ---------------------------------------
    cap = _nte_at(as_of)
    total_billed = z3.Sum([z3.IntVal(x) for x in total_billed_terms]) if total_billed_terms else z3.IntVal(0)
    if new_events:
        add("cumulative fees within Not-to-Exceed in effect on %s" % as_of.isoformat(),
            total_billed <= z3.IntVal(cap))

    # ---------------- completeness: all approved billable hours invoiced --
    if _month_end(as_of):
        billed_by_tc = {}
        for t in all_tc_items:
            billed_by_tc[t[0]] = billed_by_tc.get(t[0], 0) + t[1]
        unbilled_terms = []
        min_quarter = None
        for tid, tc in timecards.items():
            if not tc_billable(tc):
                continue
            role = tc_role(tc)
            if role is None:
                continue
            ws = _date(tc.get("week_start"))
            hrs = _hours7(tc)
            elig = 0
            for d in range(7):
                day = ws + datetime.timedelta(days=d)
                if TERM_START <= day <= TERM_END and day <= as_of:
                    elig += hrs[d]
            ub = elig - billed_by_tc.get(tid, 0)
            if ub > 0:
                unbilled_terms.append(z3.IntVal(ub))
                q = RATES[role] // 4
                min_quarter = q if min_quarter is None else min(min_quarter, q)
        if unbilled_terms:
            add("all approved billable hours invoiced up to the Not-to-Exceed",
                z3.Or(z3.Sum(unbilled_terms) == 0,
                      z3.IntVal(cap) - total_billed < z3.IntVal(min_quarter)))

    # ---------------- recognition lines ----------------------------------
    event_by_id = {}
    for e in all_events:
        eid = e.get("id")
        if isinstance(eid, str) and eid not in event_by_id:
            event_by_id[eid] = e
    line_by_id = {}
    for r in all_lines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in line_by_id:
            line_by_id[rid] = r

    seen_lines = set(r.get("id") for r in led_lines if isinstance(r.get("id"), str))
    for k, r in enumerate(new_lines):
        rid = r.get("id")
        nm = rid if isinstance(rid, str) else "new recognition #%d" % k
        add("%s: unique recognition id" % nm, z3.BoolVal(isinstance(rid, str) and rid not in seen_lines))
        if isinstance(rid, str):
            seen_lines.add(rid)
        add("%s: period is posting month %s" % (nm, as_of_period),
            z3.BoolVal(r.get("period") == as_of_period))
        amt = r.get("amount")
        add("%s: integer amount" % nm, z3.BoolVal(_is_int(amt)))
        src = _dct(r.get("source"))
        st = src.get("type")
        add("%s: source type allowed by contract" % nm, z3.BoolVal(st in ALLOWED_RECOGNITION_SOURCES))
        if st == "timecard":
            be = event_by_id.get(src.get("billing_event"))
            ok = be is not None and _date(be.get("date")) is not None and _date(be.get("date")) <= as_of
            add("%s: references an invoice dated on or before as_of" % nm, z3.BoolVal(ok))
            if _is_int(amt):
                add("%s: positive amount" % nm, z3.IntVal(amt) > 0)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = line_by_id.get(tgt_id)
            ok = (tgt is not None and tgt_id != rid
                  and _dct(tgt.get("source")).get("type") != "reversal"
                  and _is_int(tgt.get("amount")))
            add("%s: reverses an existing non-reversal line" % nm, z3.BoolVal(ok))
            reason = src.get("reason")
            add("%s: reversal has a stated reason" % nm,
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            if ok and _is_int(amt):
                add("%s: reversal amount negates reversed line" % nm,
                    z3.IntVal(amt) == -z3.IntVal(tgt.get("amount")))
                cnt = sum(1 for x in all_lines
                          if _dct(x.get("source")).get("type") == "reversal"
                          and _dct(x.get("source")).get("reverses") == tgt_id)
                add("%s: line %s reversed at most once" % (nm, tgt_id), z3.IntVal(cnt) <= 1)

    # ---------------- revenue equals amounts invoiced (earned when invoiced)
    net_by_event = {}
    for r in all_lines:
        src = _dct(r.get("source"))
        amt = r.get("amount")
        if not _is_int(amt):
            continue
        if src.get("type") == "timecard":
            beid = src.get("billing_event")
        elif src.get("type") == "reversal":
            tgt = line_by_id.get(src.get("reverses"))
            if tgt is None or _dct(tgt.get("source")).get("type") != "timecard":
                continue
            beid = _dct(tgt.get("source")).get("billing_event")
        else:
            continue
        net_by_event.setdefault(beid, []).append(amt)

    for eid, e in event_by_id.items():
        d = _date(e.get("date"))
        if d is None or d > as_of:
            continue
        billed = [_dct(it).get("amount") for it in _lst(e.get("items"))
                  if _dct(it).get("category") == "Timecard" and _is_int(_dct(it).get("amount"))]
        billed_sum = z3.Sum([z3.IntVal(x) for x in billed]) if billed else z3.IntVal(0)
        rec = net_by_event.get(eid, [])
        rec_sum = z3.Sum([z3.IntVal(x) for x in rec]) if rec else z3.IntVal(0)
        add("invoice %s: revenue recognised equals fees invoiced" % eid, rec_sum == billed_sum)

    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        inv = _check(history, ledger, action)
    except Exception:
        inv = [("input well-formed", z3.BoolVal(False))]
    if not inv:
        inv = [("nothing to check", z3.BoolVal(True))]
    return {"invariants": inv, "unknown": []}
