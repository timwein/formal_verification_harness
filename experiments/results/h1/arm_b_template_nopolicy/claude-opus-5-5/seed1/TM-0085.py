import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Quote-to-Cash Process Redesign"
# Provider: Tessera Systems Integration, LLC
# Client: Tidewater Plains Credit Union
# Agreement Date: 2025-09-01
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)

# Not-to-exceed on hourly fees, in cents. No Change Order raises it.
NTE_CENTS = 56_700_000

# Hourly rates in cents per hour, by role. The rate is set by the date the
# work was performed.
RATES_BASE = {
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}
# Change Order No. 1: signed 2025-11-24, effective 2025-11-25.
CO1_EFFECTIVE = datetime.date(2025, 11, 25)
RATES_CO1 = {
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}
# Value of one quarter-hour at the highest rate (cents). This is the largest
# gap that can be left under the cap when billing stops at the cap.
MAX_QUARTER_VALUE = max(list(RATES_BASE.values()) + list(RATES_CO1.values())) // 4

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _list(v):
    return v if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


def _rate(role, day):
    if day is None or not isinstance(role, str):
        return None
    table = RATES_CO1 if day >= CO1_EFFECTIVE else RATES_BASE
    return table.get(role)


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def _B(b):
    return z3.BoolVal(bool(b))


def _I(v):
    return z3.IntVal(int(v))


def _sum(vals):
    vals = [_I(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    inv.append(("action as_of is a valid month-end date", _B(_is_month_end(as_of))))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_period = _period(as_of)

    # ---------------- history ----------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a

    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        ws = _date(t.get("week_start"))
        if not isinstance(t.get("id"), str) or ws is None or ws > as_of:
            continue
        timecards[t["id"]] = t

    def tc_info(tid):
        """Return (week_start, hours list, role, approved_billable) or None."""
        t = timecards.get(tid) if isinstance(tid, str) else None
        if t is None:
            return None
        ws = _date(t.get("week_start"))
        hq = t.get("hours_q")
        if not isinstance(hq, list) or len(hq) != 7 or any(_int(h) is None or h < 0 for h in hq):
            return None
        a = assignments.get(t.get("assignment"))
        role = _dict(a).get("role") if a else None
        ok = t.get("status") == "Approved" and t.get("billable") is True
        return ws, hq, role, ok

    # Approved, billable work in the Term, dated on or before as_of, valued at
    # the rate in force on the day of the work.
    eligible_value = 0
    for tid in timecards:
        info = tc_info(tid)
        if info is None:
            continue
        ws, hq, role, ok = info
        if not ok:
            continue
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if TERM_START <= day <= TERM_END and day <= as_of:
                r = _rate(role, day)
                if r is not None:
                    eligible_value += hq[i] * r // 4

    # ---------------- ledger + post ----------------
    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_events = old_events + new_events
    all_rec = old_rec + new_rec

    # Unique ids
    be_ids = [e.get("id") for e in all_events]
    inv.append(("billing event ids present and unique",
                _B(all(isinstance(i, str) for i in be_ids) and len(set(be_ids)) == len(be_ids))))
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("recognition line ids present and unique",
                _B(all(isinstance(i, str) for i in rec_ids) and len(set(rec_ids)) == len(rec_ids))))

    events_by_id = {}
    for e in all_events:
        if isinstance(e.get("id"), str):
            events_by_id[e["id"]] = e

    # Total billed for time (all events) and per-event billed amounts
    billed_total = 0
    billed_by_event = {}
    ranges_by_tc = {}
    for e in all_events:
        eid = e.get("id")
        s = 0
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            amt = _int(it.get("amount"))
            if amt is not None:
                s += amt
            f, t = _date(it.get("work_from")), _date(it.get("work_to"))
            if isinstance(it.get("timecard"), str) and f and t:
                ranges_by_tc.setdefault(it["timecard"], []).append((f.toordinal(), t.toordinal()))
        billed_total += s
        if isinstance(eid, str):
            billed_by_event[eid] = billed_by_event.get(eid, 0) + s

    cap_reached = (NTE_CENTS - billed_total) < MAX_QUARTER_VALUE

    # ---------------- new billing events ----------------
    for ei, e in enumerate(new_events):
        eid = e.get("id") if isinstance(e.get("id"), str) else "#%d" % ei
        ed = _date(e.get("date"))
        inv.append(("%s: invoice dated on the posting month end" % eid,
                    _B(ed is not None and ed == as_of and _is_month_end(ed))))
        items = _list(e.get("items"))
        inv.append(("%s: invoice has items" % eid, _B(len(items) > 0)))
        for ii, it in enumerate(items):
            it = _dict(it)
            tag = "%s item %d" % (eid, ii)
            cat = it.get("category")
            inv.append(("%s: only hourly time may be billed (category %r)" % (tag, cat),
                        _B(cat in ALLOWED_ITEM_CATEGORIES)))
            if cat != "Timecard":
                continue
            info = tc_info(it.get("timecard"))
            inv.append(("%s: timecard exists" % tag, _B(info is not None)))
            if info is None:
                continue
            ws, hq, role, ok = info
            inv.append(("%s: timecard approved and billable" % tag, _B(ok)))
            f, t = _date(it.get("work_from")), _date(it.get("work_to"))
            hours = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            inv.append(("%s: numeric fields are integers" % tag,
                        _B(hours is not None and rate is not None and amt is not None)))
            if f is None or t is None:
                inv.append(("%s: work dates valid" % tag, _B(False)))
                continue
            we = ws + datetime.timedelta(days=6)
            inv.append(("%s: work range within timecard week" % tag,
                        z3.And(_I(f.toordinal()) <= _I(t.toordinal()),
                               _I(f.toordinal()) >= _I(ws.toordinal()),
                               _I(t.toordinal()) <= _I(we.toordinal()))))
            inv.append(("%s: work within Term" % tag,
                        z3.And(_I(f.toordinal()) >= _I(TERM_START.toordinal()),
                               _I(t.toordinal()) <= _I(TERM_END.toordinal()))))
            inv.append(("%s: work not after invoice date" % tag,
                        _I(t.toordinal()) <= _I(as_of.toordinal())))
            rf, rt = _rate(role, f), _rate(role, t)
            inv.append(("%s: role has a contract rate" % tag, _B(rf is not None and rt is not None)))
            if rf is None or rt is None or hours is None or rate is None or amt is None:
                continue
            inv.append(("%s: rate is the role rate on the work dates" % tag,
                        z3.And(_I(rate) == _I(rf), _I(rate) == _I(rt))))
            daysum = 0
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if f <= d <= t:
                    daysum += hq[i]
            inv.append(("%s: hours match timecard days in range" % tag,
                        z3.And(_I(hours) > 0, _I(hours) <= _I(daysum),
                               z3.Or(_I(hours) == _I(daysum), _B(cap_reached)))))
            inv.append(("%s: amount equals hours times rate" % tag,
                        _I(amt) * 4 == _I(hours) * _I(rate)))

    # No time billed twice: ranges per timecard must not overlap
    dup_ok = True
    for tid, rs in ranges_by_tc.items():
        rs = sorted(rs)
        for k in range(1, len(rs)):
            if rs[k][0] <= rs[k - 1][1]:
                dup_ok = False
    inv.append(("no timecard day billed twice", _B(dup_ok)))

    # Not-to-exceed
    inv.append(("hourly fees within not-to-exceed $567,000",
                _I(billed_total) <= _I(NTE_CENTS)))
    # Completeness: all approved billable hours to date are invoiced, unless the cap stops it
    inv.append(("all approved billable hours invoiced (subject to cap)",
                z3.Or(_I(billed_total) == _I(eligible_value),
                      z3.And(_I(billed_total) < _I(eligible_value),
                             _I(NTE_CENTS) - _I(billed_total) < _I(MAX_QUARTER_VALUE)))))
    inv.append(("billed not above value of approved work",
                _I(billed_total) <= _I(eligible_value)))

    # ---------------- recognition ----------------
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str):
            rec_by_id[r["id"]] = r

    def be_of_line(r, depth=0):
        src = _dict(r.get("source"))
        if src.get("type") == "timecard":
            return src.get("billing_event")
        if src.get("type") == "reversal" and depth < 5:
            tgt = rec_by_id.get(src.get("reverses"))
            if tgt is not None:
                return be_of_line(tgt, depth + 1)
        return None

    reversed_so_far = {}
    for r in old_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            a = _int(r.get("amount"))
            tgt = src.get("reverses")
            if a is not None and isinstance(tgt, str):
                reversed_so_far[tgt] = reversed_so_far.get(tgt, 0) + (-a)

    for ri, r in enumerate(new_rec):
        rid = r.get("id") if isinstance(r.get("id"), str) else "#%d" % ri
        src = _dict(r.get("source"))
        typ = src.get("type")
        amt = _int(r.get("amount"))
        inv.append(("%s: recognition type allowed on T&M contract (%r)" % (rid, typ),
                    _B(typ in ALLOWED_REC_TYPES)))
        inv.append(("%s: recognised in the posting month" % rid,
                    _B(r.get("period") == as_of_period)))
        inv.append(("%s: amount is an integer" % rid, _B(amt is not None)))
        if amt is None:
            continue
        if typ == "timecard":
            be = events_by_id.get(src.get("billing_event"))
            bd = _date(_dict(be).get("date")) if be else None
            inv.append(("%s: references an existing invoice dated by as_of" % rid,
                        _B(be is not None and bd is not None and bd <= as_of)))
            inv.append(("%s: amount positive" % rid, _I(amt) > 0))
        elif typ == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            tgt_ok = tgt is not None and _dict(tgt.get("source")).get("type") == "timecard" \
                and tgt_id != r.get("id")
            inv.append(("%s: reversal targets an existing revenue line" % rid, _B(tgt_ok)))
            inv.append(("%s: reversal has a reason" % rid,
                        _B(isinstance(src.get("reason"), str) and src.get("reason").strip() != "")))
            if tgt_ok:
                ta = _int(tgt.get("amount")) or 0
                prior = reversed_so_far.get(tgt_id, 0)
                inv.append(("%s: reversal negative and not more than unreversed amount" % rid,
                            z3.And(_I(amt) < 0, _I(-amt) + _I(prior) <= _I(ta))))
                reversed_so_far[tgt_id] = prior + (-amt)

    # Net recognition per invoice equals the time billed on it (right-to-invoice expedient)
    rec_by_event = {}
    for r in all_rec:
        be = be_of_line(r)
        a = _int(r.get("amount"))
        if isinstance(be, str) and a is not None:
            rec_by_event.setdefault(be, []).append(a)
    for eid in sorted(set(list(billed_by_event.keys()) + list(rec_by_event.keys()))):
        inv.append(("revenue for %s equals time billed" % eid,
                    _sum(rec_by_event.get(eid, [])) == _I(billed_by_event.get(eid, 0))))

    total_rec = [(_int(r.get("amount")) or 0) for r in all_rec]
    inv.append(("cumulative revenue within transaction price",
                _sum(total_rec) <= _I(NTE_CENTS)))

    return {"invariants": inv, "unknown": unknown}
