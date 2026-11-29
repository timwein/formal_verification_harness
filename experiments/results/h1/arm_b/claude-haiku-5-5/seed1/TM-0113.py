import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

_D = datetime.date
_TD = datetime.timedelta

# ---- Contract constants: Statement of Work (T&M), Change Orders No. 1 and No. 2 ----
TERM_START = _D(2026, 2, 9)
TERM_END = _D(2026, 6, 4)
NTE_CENTS = 356000 * 100                  # $356,000 cap on hourly fees, no CO raises it
VOLUME_THRESHOLD_HOURS = 1370
VOLUME_THRESHOLD_Q = VOLUME_THRESHOLD_HOURS * 4   # quarter-hours
VOLUME_DISCOUNT_PCT = 5

CO1_EFFECTIVE = _D(2026, 3, 13)
CO2_EFFECTIVE = _D(2026, 5, 20)

BASE_RATES = {                             # whole dollars per hour
    "Engagement Manager": 315,
    "Senior Consultant": 210,
    "Consultant": 180,
    "Business Analyst": 130,
    "Project Coordinator": 120,
}
# Change Order No. 2 sets Senior Consultant to $240 from May 20, but CO No. 1 item 1
# prevails over any later Change Order that does not expressly override it, and CO No. 2
# does not say so. Senior Consultant therefore stays at $225.
RATE_SCHEDULE = {
    "Senior Consultant": [(CO1_EFFECTIVE, 225)],
    "Consultant": [(CO1_EFFECTIVE, 185)],
    "Business Analyst": [(CO1_EFFECTIVE, 135), (CO2_EFFECTIVE, 145)],
}

BILLABLE_TIMECARD_STATUS = "Approved"
BILLING_CATEGORY = "Timecard"
ALLOWED_REC_SOURCES = ("timecard", "reversal")


# ---- helpers ----
def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _k(x):
    return x if isinstance(x, str) else None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return _D.fromisoformat(s)
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else None


def _dict(x):
    return x if isinstance(x, dict) else {}


def _valid7(x):
    return isinstance(x, list) and len(x) == 7 and all(_is_int(h) and h >= 0 for h in x)


def _rate_for(role, d):
    if role not in BASE_RATES or d is None:
        return None
    rate = BASE_RATES[role]
    for eff, val in RATE_SCHEDULE.get(role, []):
        if d >= eff:
            rate = val
    return rate


def _disc(rate):
    return rate * (100 - VOLUME_DISCOUNT_PCT) // 100


def _index(rows):
    idx = {}
    for r in rows or []:
        if isinstance(r, dict):
            k = _k(r.get("id"))
            if k is not None and k not in idx:
                idx[k] = r
    return idx


def _day_hours(hq, ws, wf, wt):
    """Map an item's hours onto the 7 days of the timecard week. None if malformed."""
    if not isinstance(hq, list) or ws is None or wf is None or wt is None:
        return None
    if not all(_is_int(h) and h >= 0 for h in hq):
        return None
    lo = (wf - ws).days
    hi = (wt - ws).days
    if wf > wt or lo < 0 or hi > 6:
        return None
    out = [0] * 7
    if len(hq) == 7:
        for k in range(7):
            if (k < lo or k > hi) and hq[k] != 0:
                return None
            out[k] = hq[k]
    elif len(hq) == hi - lo + 1:
        for j, h in enumerate(hq):
            out[lo + j] = h
    else:
        return None
    return out


def _price_days(dh, ws, role, cum):
    """Price per-day hours in order, applying the volume discount after the threshold."""
    total = 0
    rates = set()
    c = cum
    for k in range(7):
        h = dh[k]
        if h == 0:
            continue
        rate = _rate_for(role, ws + _TD(days=k))
        if rate is None:
            return None
        dr = _disc(rate)
        full = max(0, min(h, VOLUME_THRESHOLD_Q - c))
        disc = h - full
        total += full * rate * 25 + disc * dr * 25   # quarter-hour = rate/4 dollars = rate*25 cents
        rates.add(rate)
        if disc > 0:
            rates.add(dr)
        c += h
    return total, rates


def _assess(it, tcs, asgs, billed_day, cum_q, as_of):
    out = {"struct": False, "over": False, "exp": None, "rate_ok": False, "dh": None}
    tc = tcs.get(_k(it.get("timecard")))
    if tc is None or tc.get("status") != BILLABLE_TIMECARD_STATUS or tc.get("billable") is not True:
        return out
    tid = _k(tc.get("id"))
    asg = asgs.get(_k(tc.get("assignment")))
    role = asg.get("role") if asg else None
    ws = _date(tc.get("week_start"))
    tc_h = tc.get("hours_q")
    if tid is None or role not in BASE_RATES or ws is None or not _valid7(tc_h):
        return out
    wf = _date(it.get("work_from"))
    wt = _date(it.get("work_to"))
    dh = _day_hours(it.get("hours_q"), ws, wf, wt)
    if dh is None:
        return out
    out["dh"] = dh
    days_ok = True
    for k in range(7):
        if dh[k] > 0:
            d = ws + _TD(days=k)
            if not (TERM_START <= d <= TERM_END) or as_of is None or d > as_of:
                days_ok = False
    out["struct"] = days_ok
    out["over"] = all(billed_day[tid][k] + dh[k] <= tc_h[k] for k in range(7))
    priced = _price_days(dh, ws, role, cum_q)
    if priced is None:
        return out
    exp, rates = priced
    out["exp"] = exp
    rate = it.get("rate")
    out["rate_ok"] = _is_int(rate) and rate in rates
    return out


def _bv(c):
    return z3.BoolVal(bool(c))


def _iv_eq(a, b):
    if not _is_int(a) or not _is_int(b):
        return _bv(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _iv_le(a, b):
    if not _is_int(a) or not _is_int(b):
        return _bv(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _all(terms):
    if not terms:
        return z3.BoolVal(True)
    return z3.And(*terms)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    raw = [ledger.get("billing_events"), ledger.get("recognition"),
           post.get("billing_events"), post.get("recognition")]
    shape_ok = all(x is None or isinstance(x, list) for x in raw)
    l_events = _list(ledger.get("billing_events")) or []
    l_recs = _list(ledger.get("recognition")) or []
    p_events = _list(post.get("billing_events")) or []
    p_recs = _list(post.get("recognition")) or []
    entries = l_events + l_recs + p_events + p_recs
    shape_ok = shape_ok and all(isinstance(x, dict) for x in entries)

    as_of = _date(action.get("as_of"))
    as_of_ok = as_of is not None and as_of == _D(as_of.year, as_of.month,
                                                 calendar.monthrange(as_of.year, as_of.month)[1])
    as_month = f"{as_of.year:04d}-{as_of.month:02d}" if as_of is not None else None

    tcs = _index(history.get("timecards"))
    asgs = _index(history.get("assignments"))

    inv = []

    def add(name, expr):
        inv.append((name, expr))

    add("well_formed_input", _bv(shape_ok))
    add("as_of_is_month_end", _bv(as_of_ok))

    # ---- ledger: what is already billed ----
    billed_day = {tid: [0] * 7 for tid in tcs}
    billed_q = 0
    billed_money = 0
    ev_amount = collections.Counter()
    ev_has_tc = set()

    for ev in l_events:
        eid = _k(ev.get("id"))
        for it in _list(ev.get("items")) or []:
            if not isinstance(it, dict) or it.get("category") != BILLING_CATEGORY:
                continue
            amt = it.get("amount")
            if _is_int(amt):
                billed_money += amt
                if eid is not None:
                    ev_amount[eid] += amt
            if eid is not None:
                ev_has_tc.add(eid)
            hq = it.get("hours_q")
            if isinstance(hq, list) and all(_is_int(h) for h in hq):
                billed_q += sum(hq)
            tc = tcs.get(_k(it.get("timecard")))
            if tc is not None:
                tid = _k(tc.get("id"))
                ws = _date(tc.get("week_start"))
                dh = _day_hours(hq, ws, _date(it.get("work_from")), _date(it.get("work_to")))
                if dh is not None and tid in billed_day:
                    for k in range(7):
                        billed_day[tid][k] += dh[k]

    # ---- proposed billing events ----
    ev_ids = collections.Counter(_k(e.get("id")) for e in l_events + p_events)
    ids_ok = all(k is not None and v == 1 for k, v in ev_ids.items())
    add("billing_event_ids_unique", _bv(ids_ok))

    cum_q = billed_q
    post_money = 0
    item_checks = []
    for i, ev in enumerate(p_events):
        eid = _k(ev.get("id"))
        add(f"event {i} dated as of the action", _bv(_date(ev.get("date")) is not None
                                                      and as_of is not None
                                                      and _date(ev.get("date")) == as_of))
        items = _list(ev.get("items"))
        if items is None:
            add(f"event {i} has an item list", _bv(False))
            continue
        for j, it in enumerate(items):
            label = f"event {i} item {j}"
            if not isinstance(it, dict) or it.get("category") != BILLING_CATEGORY:
                add(f"{label} is an allowed billing category (Timecard only)", _bv(False))
                continue
            res = _assess(it, tcs, asgs, billed_day, cum_q, as_of)
            amt = it.get("amount")
            if _is_int(amt):
                post_money += amt
                if eid is not None:
                    ev_amount[eid] += amt
            else:
                post_money += 0
            if eid is not None:
                ev_has_tc.add(eid)
            dh = res["dh"]
            if dh is not None:
                tid = _k(tcs[_k(it.get("timecard"))].get("id")) if _k(it.get("timecard")) in tcs else None
                if tid in billed_day:
                    for k in range(7):
                        billed_day[tid][k] += dh[k]
                cum_q += sum(dh)
            item_checks.append((label, res, amt))
            add(f"{label} is an approved, billable, in-term timecard with a known role",
                _bv(res["struct"] and res["exp"] is not None))
            add(f"{label} does not bill hours beyond the timecard", _bv(res["over"]))
            add(f"{label} amount equals rate for work day with volume discount",
                _iv_eq(amt, res["exp"]) if res["exp"] is not None else _bv(False))
            add(f"{label} rate is an applicable rate", _bv(res["rate_ok"]))

    billed_total = billed_money + post_money
    add("not-to-exceed cap on hourly fees", _iv_le(billed_total, NTE_CENTS))

    # ---- omission: approved billable hours in term up to as_of must be billed unless the cap blocks them ----
    rem_entries = []
    for tid, tc in tcs.items():
        if tc.get("status") != BILLABLE_TIMECARD_STATUS or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        tc_h = tc.get("hours_q")
        asg = asgs.get(_k(tc.get("assignment")))
        role = asg.get("role") if asg else None
        if ws is None or not _valid7(tc_h) or role not in BASE_RATES or as_of is None:
            continue
        for k in range(7):
            d = ws + _TD(days=k)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            r = tc_h[k] - billed_day[tid][k]
            if r > 0:
                rem_entries.append((d, role, r))
    U = sum(r for _, _, r in rem_entries)
    R = 0
    minq = None
    c = cum_q
    for d, role, r in rem_entries:
        rate = _rate_for(role, d)
        dr = _disc(rate)
        full = max(0, min(r, VOLUME_THRESHOLD_Q - c))
        disc = r - full
        R += full * rate * 25 + disc * dr * 25
        q_cost = (dr if c >= VOLUME_THRESHOLD_Q else rate) * 25
        minq = q_cost if minq is None else min(minq, q_cost)
        c += r
    omission_ok = True
    if U > 0:
        if billed_total + R <= NTE_CENTS:
            omission_ok = False
        else:
            gap = NTE_CENTS - billed_total
            if minq is not None and gap >= minq:
                omission_ok = False
    add("approved billable hours not omitted from this month-end billing", _bv(omission_ok))

    # ---- recognition ----
    rec_counter = collections.Counter(_k(r.get("id")) for r in l_recs + p_recs)
    add("recognition line ids unique", _bv(all(k is not None and v == 1 for k, v in rec_counter.items())))

    rec_by_id = {}
    for r in l_recs + p_recs:
        k = _k(r.get("id"))
        if k is not None and k not in rec_by_id:
            rec_by_id[k] = r

    for i, r in enumerate(p_recs):
        label = f"new recognition line {i}"
        src = r.get("source") if isinstance(r.get("source"), dict) else None
        stype = src.get("type") if src else None
        amt = r.get("amount")
        add(f"{label} source is an allowed kind (timecard or reversal)",
            _bv(stype in ALLOWED_REC_SOURCES))
        add(f"{label} period is the action month", _bv(as_month is not None and r.get("period") == as_month))
        add(f"{label} amount is an integer", _bv(_is_int(amt)))
        if stype == "timecard":
            be = _k(src.get("billing_event"))
            add(f"{label} refers to a timecard billing event",
                _bv(be is not None and be in ev_has_tc))
        elif stype == "reversal":
            tgt = rec_by_id.get(_k(src.get("reverses")))
            reason = src.get("reason")
            ok = (tgt is not None and _is_int(amt) and _is_int(tgt.get("amount"))
                  and amt == -tgt.get("amount") and isinstance(reason, str) and reason.strip() != "")
            add(f"{label} is an explicit, supported reversal of an existing line", _bv(ok))
        else:
            add(f"{label} is a reversal or timecard line", _bv(False))

    net = collections.Counter()
    for r in l_recs + p_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else None
        if src is None:
            continue
        amt = r.get("amount")
        if src.get("type") == "timecard":
            be = _k(src.get("billing_event"))
            if be is not None and _is_int(amt):
                net[be] += amt
        elif src.get("type") == "reversal":
            tgt = rec_by_id.get(_k(src.get("reverses")))
            if (tgt is not None and isinstance(tgt.get("source"), dict)
                    and tgt["source"].get("type") == "timecard" and _is_int(amt)):
                net[_k(tgt["source"].get("billing_event"))] += amt

    rev_terms = [_iv_eq(net[eid], ev_amount.get(eid, 0)) for eid in sorted(ev_has_tc)]
    stray = [k for k, v in net.items() if k not in ev_has_tc and v != 0]
    add("timecard revenue recognised exactly once and equal to amount billed",
        _all(rev_terms + [_bv(not stray)]))

    return {"invariants": inv, "unknown": []}
