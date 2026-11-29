import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Quote-to-Cash Process Redesign"
# Provider: Quorum Peak Technologies, Inc.; Client: City of Easton Falls
# Agreement date 2026-03-13. No change orders are recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)

RATES = {                       # cents per hour
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
NTE = 89_900_000                # $899,000 not-to-exceed for hourly fees
# Smallest billable step at the highest rate (one quarter hour). Used only to
# allow a stop just short of the cap when the cap is reached.
CAP_SLACK = max(RATES.values()) // 4

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if type(x) is int else None


def _I(x):
    return z3.IntVal(int(x))


def _F():
    return z3.BoolVal(False)


def _T():
    return z3.BoolVal(True)


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    inv = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    inv.append(("posting dated at a month end",
                z3.BoolVal(_is_month_end(as_of))))
    if as_of is None:
        return inv
    as_of_ord = as_of.toordinal()
    period_now = as_of.strftime("%Y-%m")

    # --- history (only facts on or before as_of) --------------------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        ws = _d(t.get("week_start"))
        if isinstance(t.get("id"), str) and ws is not None and ws <= as_of \
                and t["id"] not in timecards:
            timecards[t["id"]] = t

    def tc_role(t):
        a = assignments.get(t.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if r in RATES else None

    def tc_hours(t):
        h = t.get("hours_q")
        if not isinstance(h, list) or len(h) != 7:
            return None
        if any(_int(x) is None or x < 0 for x in h):
            return None
        return h

    def tc_eligible(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    # --- ledger + post ------------------------------------------------------
    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_events = [(e, False) for e in old_events] + [(e, True) for e in new_events]
    all_rec = [(r, False) for r in old_rec] + [(r, True) for r in new_rec]

    # unique ids
    ev_ids = [e.get("id") for e, _ in all_events]
    inv.append(("billing event ids unique and present",
                z3.BoolVal(all(isinstance(i, str) for i in ev_ids)
                           and len(set(ev_ids)) == len(ev_ids))))
    rec_ids = [r.get("id") for r, _ in all_rec]
    inv.append(("recognition line ids unique and present",
                z3.BoolVal(all(isinstance(i, str) for i in rec_ids)
                           and len(set(rec_ids)) == len(rec_ids))))

    events_by_id = {}
    for e, _ in all_events:
        if isinstance(e.get("id"), str) and e["id"] not in events_by_id:
            events_by_id[e["id"]] = e

    # --- new billing events ------------------------------------------------
    for e in new_events:
        eid = str(e.get("id"))
        inv.append((f"{eid}: invoice dated on the posting month end",
                    z3.BoolVal(_d(e.get("date")) == as_of and _is_month_end(as_of))))
        items = e.get("items")
        inv.append((f"{eid}: invoice has items",
                    z3.BoolVal(isinstance(items, list) and len(items) > 0)))
        for k, it in enumerate(_list(items)):
            it = _dict(it)
            tag = f"{eid} item {k}"
            if it.get("category") not in ALLOWED_ITEM_CATEGORIES:
                inv.append((f"{tag}: only hourly timecard items are billable", _F()))
                continue
            t = timecards.get(it.get("timecard"))
            inv.append((f"{tag}: timecard exists and dated by as_of",
                        z3.BoolVal(t is not None)))
            if t is None:
                continue
            inv.append((f"{tag}: timecard approved and billable",
                        z3.BoolVal(tc_eligible(t))))
            role = tc_role(t)
            inv.append((f"{tag}: role has a contract rate",
                        z3.BoolVal(role is not None)))
            ws = _d(t.get("week_start"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            hrs = tc_hours(t)
            if wf is None or wt is None or ws is None:
                inv.append((f"{tag}: work dates valid", _F()))
                continue
            inv.append((f"{tag}: work range within timecard week",
                        z3.And(_I(ws.toordinal()) <= _I(wf.toordinal()),
                               _I(wf.toordinal()) <= _I(wt.toordinal()),
                               _I(wt.toordinal()) <= _I(ws.toordinal() + 6))))
            inv.append((f"{tag}: work within term",
                        z3.And(_I(wf.toordinal()) >= _I(TERM_START.toordinal()),
                               _I(wt.toordinal()) <= _I(TERM_END.toordinal()))))
            inv.append((f"{tag}: work performed by as_of",
                        _I(wt.toordinal()) <= _I(as_of_ord)))
            h = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            if h is None or rate is None or amt is None or hrs is None:
                inv.append((f"{tag}: hours, rate and amount are integers", _F()))
                continue
            lo = max(0, (wf - ws).days)
            hi = min(6, (wt - ws).days)
            rng = sum(hrs[i] for i in range(lo, hi + 1)) if lo <= hi else 0
            inv.append((f"{tag}: hours positive and not above timecard hours",
                        z3.And(_I(h) > 0, _I(h) <= _I(rng))))
            if role is not None:
                inv.append((f"{tag}: rate equals {role} rate",
                            _I(rate) == _I(RATES[role])))
            inv.append((f"{tag}: amount = hours x rate",
                        _I(amt) * 4 == _I(h) * _I(rate)))

    # --- duplicates: no timecard day billed twice ---------------------------
    ranges = {}
    for e, _ in all_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            tcid = it.get("timecard")
            if wf is None or wt is None or not isinstance(tcid, str):
                continue
            ranges.setdefault(tcid, []).append((wf.toordinal(), wt.toordinal()))
    for tcid, rs in ranges.items():
        conds = []
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                conds.append(z3.Or(_I(a[1]) < _I(b[0]), _I(b[1]) < _I(a[0])))
        if conds:
            inv.append((f"timecard {tcid} days not invoiced twice", z3.And(*conds)))

    # --- totals ----------------------------------------------------------------
    ev_total = {}
    billed_all = 0
    billed_eligible = 0
    for e, _ in all_events:
        tot = 0
        for it in _list(e.get("items")):
            it = _dict(it)
            a = _int(it.get("amount"))
            if a is None:
                continue
            tot += a
            billed_all += a
            t = timecards.get(it.get("timecard"))
            if it.get("category") == "Timecard" and t is not None and tc_eligible(t):
                billed_eligible += a
        if isinstance(e.get("id"), str):
            ev_total[e["id"]] = ev_total.get(e["id"], 0) + tot

    inv.append(("cumulative hourly fees within not-to-exceed $899,000",
                _I(billed_all) <= _I(NTE)))

    # completeness: all approved billable in-term hours through as_of invoiced
    eligible_value = 0
    for t in timecards.values():
        if not tc_eligible(t):
            continue
        role = tc_role(t)
        hrs = tc_hours(t)
        ws = _d(t.get("week_start"))
        if role is None or hrs is None or ws is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                eligible_value += hrs[i] * RATES[role] // 4
    inv.append(("all approved billable hours to date invoiced (unless cap reached)",
                z3.Or(_I(billed_eligible) >= _I(eligible_value),
                      _I(billed_all) >= _I(NTE - CAP_SLACK))))

    # --- recognition ---------------------------------------------------------
    rec_by_id = {}
    for r, _ in all_rec:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r

    rec_total = 0
    net_by_event = {}
    reversed_sum = {}
    for r, is_new in all_rec:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        if amt is not None:
            rec_total += amt
        if is_new:
            inv.append((f"{rid}: recognised in the posting month",
                        z3.BoolVal(r.get("period") == period_now)))
            if st not in ALLOWED_REC_SOURCES:
                inv.append((f"{rid}: revenue source allowed by contract", _F()))
                continue
            if amt is None:
                inv.append((f"{rid}: amount is an integer", _F()))
                continue
        if st == "timecard":
            be = src.get("billing_event")
            ev = events_by_id.get(be)
            if is_new:
                inv.append((f"{rid}: references an existing invoice",
                            z3.BoolVal(ev is not None)))
                inv.append((f"{rid}: positive amount", _I(amt) > 0))
                if ev is not None:
                    ed = _d(ev.get("date"))
                    inv.append((f"{rid}: recognised in the month invoiced",
                                z3.BoolVal(ed is not None and
                                           ed.strftime("%Y-%m") == r.get("period"))))
            if isinstance(be, str) and amt is not None:
                net_by_event[be] = net_by_event.get(be, 0) + amt
        elif st == "reversal":
            orig = rec_by_id.get(src.get("reverses"))
            if is_new:
                ok = (orig is not None and orig is not r
                      and _dict(orig.get("source")).get("type") != "reversal"
                      and _int(orig.get("amount")) is not None)
                inv.append((f"{rid}: reverses an existing line with a reason",
                            z3.BoolVal(ok and isinstance(src.get("reason"), str)
                                       and src.get("reason").strip() != "")))
                inv.append((f"{rid}: reversal amount negative", _I(amt) < 0))
            if orig is not None and amt is not None:
                oid = orig.get("id")
                reversed_sum[oid] = reversed_sum.get(oid, 0) + amt
                osrc = _dict(orig.get("source"))
                if osrc.get("type") == "timecard" and isinstance(osrc.get("billing_event"), str):
                    be = osrc["billing_event"]
                    net_by_event[be] = net_by_event.get(be, 0) + amt
        elif is_new:
            inv.append((f"{rid}: revenue source allowed by contract", _F()))

    for oid, s in reversed_sum.items():
        o = rec_by_id.get(oid)
        oa = _int(o.get("amount")) if o is not None else None
        if oa is not None:
            inv.append((f"reversals of {oid} do not exceed the line",
                        _I(oa) + _I(s) >= 0))

    # revenue for each invoice equals its fees (earned when invoiced)
    for eid, tot in ev_total.items():
        inv.append((f"revenue for {eid} equals invoiced fees",
                    _I(net_by_event.get(eid, 0)) == _I(tot)))
    for be in net_by_event:
        if be not in ev_total:
            inv.append((f"revenue references unknown invoice {be}",
                        _I(net_by_event[be]) == 0))

    inv.append(("cumulative revenue within transaction price",
                _I(rec_total) <= _I(NTE)))
    inv.append(("cumulative revenue equals cumulative billing",
                _I(rec_total) == _I(billed_all)))
    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invariants = _check(history, ledger, action)
    except Exception:
        invariants = [("posting is well formed", z3.BoolVal(False))]
    return {"invariants": invariants, "unknown": []}
