import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Ironbridge / Coppermine
# Fractional Solution Architecture, Agreement Date 2025-11-12
# ---------------------------------------------------------------------------
PROVIDER = "Ironbridge Professional Services, LLC"
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2025, 12, 1)
ORIG_TERM_END = datetime.date(2026, 8, 31)
MONTHLY_FEE = 560000                 # $5,600.00 in cents
INCLUDED_Q_PER_MONTH = 160           # 40 hours in quarter-hours
ORIG_OVERAGE_RATE = 17500            # $175 per hour, in cents
CARRY_IN_Q = 0                       # unused hours expire, nothing carries forward

# Change Order No. 1 (signed 2026-05-15, effective 2026-06-01)
CO1_EFFECTIVE = datetime.date(2026, 6, 1)
CO1_TERM_END = datetime.date(2026, 11, 30)
CO1_OVERAGE_RATE = 19000             # $190 per hour, in cents

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _pint(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return (y, m)


def _add_months(y, m, k):
    t = y * 12 + (m - 1) + k
    return (t // 12, t % 12 + 1)


def _month_end(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _term_end(as_of):
    return CO1_TERM_END if as_of >= CO1_EFFECTIVE else ORIG_TERM_END


def _term_months(as_of):
    end = _term_end(as_of)
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = _add_months(y, m, 1)
    return out


def _quarters(as_of):
    end_term = _term_end(as_of)
    out = []
    start = TERM_START
    while start <= end_term:
        ey, em = _add_months(start.year, start.month, 2)
        end = min(_month_end(ey, em), end_term)
        nmonths = (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1
        out.append((start, end, nmonths))
        start = end + datetime.timedelta(days=1)
    return out


def _rate_for(qend):
    return CO1_OVERAGE_RATE if qend >= CO1_EFFECTIVE else ORIG_OVERAGE_RATE


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _cnt(n):
    return z3.IntVal(n)


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        inv.append(("action as_of is a valid date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    as_of_ym = (as_of.year, as_of.month)

    term_months = _term_months(as_of)
    quarters = _quarters(as_of)
    qmap = {q[1]: q for q in quarters}

    # ---------------- hours used per quarter (approved, billable) -------------
    seen_tc = set()
    day_hours = []
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            h = _pint(h)
            if h is None:
                continue
            d = ws + datetime.timedelta(days=i)
            if d <= as_of:
                day_hours.append((d, h))

    overage = {}
    for (qs, qe, nm) in quarters:
        used = sum(h for (d, h) in day_hours if qs <= d <= qe)
        included = INCLUDED_Q_PER_MONTH * nm
        overage[qe] = max(0, used - included - CARRY_IN_Q)

    # ---------------- combine ledger and post ----------------
    events = [_dct(e) for e in _lst(ledger.get("billing_events"))] + \
             [_dct(e) for e in _lst(post.get("billing_events"))]
    recs = [_dct(r) for r in _lst(ledger.get("recognition"))] + \
           [_dct(r) for r in _lst(post.get("recognition"))]

    # unique ids
    ev_ids = [e.get("id") for e in events]
    ok = all(isinstance(i, str) and i for i in ev_ids) and len(set(ev_ids)) == len(ev_ids)
    inv.append(("billing event ids present and unique",
                z3.IntVal(len(set(i for i in ev_ids if isinstance(i, str)))) == z3.IntVal(len(ev_ids))
                if ok else z3.BoolVal(False)))
    rec_ids = [r.get("id") for r in recs]
    ok = all(isinstance(i, str) and i for i in rec_ids) and len(set(rec_ids)) == len(rec_ids)
    inv.append(("recognition ids present and unique",
                z3.IntVal(len(set(i for i in rec_ids if isinstance(i, str)))) == z3.IntVal(len(rec_ids))
                if ok else z3.BoolVal(False)))

    retainer_bill_count = {}
    trueup_bill_count = {}

    for e in events:
        eid = str(e.get("id"))
        ed = _pdate(e.get("date"))
        if ed is None:
            inv.append(("billing event %s has a valid date" % eid, z3.BoolVal(False)))
            continue
        inv.append(("billing event %s not dated after as_of" % eid,
                    z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = e.get("items")
        if not isinstance(items, list) or not items:
            inv.append(("billing event %s has items" % eid, z3.BoolVal(False)))
            continue
        for k, it in enumerate(items):
            it = _dct(it)
            tag = "%s item %d" % (eid, k)
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_COMPONENTS:
                inv.append(("billing %s is an allowed kind (retainer_fee or true_up only)" % tag,
                            z3.BoolVal(False)))
                continue
            amt = _pint(it.get("amount"))
            if amt is None:
                inv.append(("billing %s amount is an integer" % tag, z3.BoolVal(False)))
                continue
            if comp == "retainer_fee":
                mo = _pmonth(it.get("month"))
                if mo is None:
                    inv.append(("retainer %s has a valid month" % tag, z3.BoolVal(False)))
                    continue
                retainer_bill_count[mo] = retainer_bill_count.get(mo, 0) + 1
                inv.append(("retainer %s month within Term" % tag, z3.BoolVal(mo in term_months)))
                inv.append(("retainer %s month not in the future" % tag,
                            z3.IntVal(mo[0] * 12 + mo[1]) <= z3.IntVal(as_of_ym[0] * 12 + as_of_ym[1])))
                first = datetime.date(mo[0], mo[1], 1)
                inv.append(("retainer %s invoiced on first day of month" % tag,
                            z3.IntVal(ed.toordinal()) == z3.IntVal(first.toordinal())))
                inv.append(("retainer %s amount equals monthly fee" % tag,
                            z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
            else:
                qe = _pdate(it.get("quarter_end"))
                if qe is None:
                    inv.append(("true-up %s has a valid quarter_end" % tag, z3.BoolVal(False)))
                    continue
                trueup_bill_count[qe] = trueup_bill_count.get(qe, 0) + 1
                if qe not in qmap:
                    inv.append(("true-up %s quarter_end is a Contract Quarter end" % tag,
                                z3.BoolVal(False)))
                    continue
                inv.append(("true-up %s quarter has ended" % tag,
                            z3.IntVal(qe.toordinal()) <= z3.IntVal(as_of.toordinal())))
                inv.append(("true-up %s invoiced on last day of quarter" % tag,
                            z3.IntVal(ed.toordinal()) == z3.IntVal(qe.toordinal())))
                hq = _pint(it.get("hours_q"))
                rt = _pint(it.get("rate"))
                if hq is None or rt is None:
                    inv.append(("true-up %s hours and rate are integers" % tag, z3.BoolVal(False)))
                    continue
                rate = _rate_for(qe)
                inv.append(("true-up %s rate matches contract rate" % tag,
                            z3.IntVal(rt) == z3.IntVal(rate)))
                inv.append(("true-up %s hours equal quarter overage" % tag,
                            z3.IntVal(hq) == z3.IntVal(overage[qe])))
                inv.append(("true-up %s amount equals overage hours x rate" % tag,
                            z3.IntVal(amt) * 4 == z3.IntVal(overage[qe]) * z3.IntVal(rate)))

    # ---------------- recognition ----------------
    by_id = {}
    for r in recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    reversed_count = {}
    for r in recs:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                reversed_count[t] = reversed_count.get(t, 0) + 1

    for t, n in reversed_count.items():
        inv.append(("line %s reversed at most once" % t, z3.IntVal(n) <= z3.IntVal(1)))

    retainer_rec_count = {}
    trueup_rec_count = {}

    for r in recs:
        rid = r.get("id")
        tag = str(rid)
        src = _dct(r.get("source"))
        st = src.get("type")
        per = _pmonth(r.get("period"))
        amt = _pint(r.get("amount"))
        if per is None or amt is None:
            inv.append(("recognition %s has valid period and amount" % tag, z3.BoolVal(False)))
            continue
        inv.append(("recognition %s period not in the future" % tag,
                    z3.IntVal(per[0] * 12 + per[1]) <= z3.IntVal(as_of_ym[0] * 12 + as_of_ym[1])))
        if st not in ALLOWED_SOURCES:
            inv.append(("recognition %s source type allowed by contract" % tag, z3.BoolVal(False)))
            continue
        active = not (isinstance(rid, str) and reversed_count.get(rid, 0) > 0)
        if st == "retainer_fee":
            mo = _pmonth(src.get("month"))
            if mo is None:
                inv.append(("recognition %s has valid retainer month" % tag, z3.BoolVal(False)))
                continue
            inv.append(("recognition %s retainer month within Term" % tag,
                        z3.BoolVal(mo in term_months)))
            inv.append(("recognition %s retainer earned in its month" % tag,
                        z3.IntVal(per[0] * 12 + per[1]) == z3.IntVal(mo[0] * 12 + mo[1])))
            if active:
                retainer_rec_count[mo] = retainer_rec_count.get(mo, 0) + 1
                inv.append(("recognition %s retainer amount equals monthly fee" % tag,
                            z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
        elif st == "true_up":
            qe = _pdate(src.get("quarter_end"))
            if qe is None or qe not in qmap:
                inv.append(("recognition %s quarter_end is a Contract Quarter end" % tag,
                            z3.BoolVal(False)))
                continue
            inv.append(("recognition %s true-up quarter has ended" % tag,
                        z3.IntVal(qe.toordinal()) <= z3.IntVal(as_of.toordinal())))
            inv.append(("recognition %s true-up earned in final month of quarter" % tag,
                        z3.IntVal(per[0] * 12 + per[1]) == z3.IntVal(qe.year * 12 + qe.month)))
            if active:
                trueup_rec_count[qe] = trueup_rec_count.get(qe, 0) + 1
                rate = _rate_for(qe)
                inv.append(("recognition %s true-up amount equals overage x rate" % tag,
                            z3.IntVal(amt) * 4 == z3.IntVal(overage[qe]) * z3.IntVal(rate)))
        else:  # reversal
            t = src.get("reverses")
            reason = src.get("reason")
            inv.append(("reversal %s has a reason" % tag,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            orig = by_id.get(t) if isinstance(t, str) else None
            if orig is None or t == rid:
                inv.append(("reversal %s references an existing line" % tag, z3.BoolVal(False)))
                continue
            osrc = _dct(orig.get("source"))
            if osrc.get("type") == "reversal":
                inv.append(("reversal %s does not reverse a reversal" % tag, z3.BoolVal(False)))
                continue
            oamt = _pint(orig.get("amount"))
            oper = _pmonth(orig.get("period"))
            if oamt is None or oper is None:
                inv.append(("reversal %s original line is well formed" % tag, z3.BoolVal(False)))
                continue
            inv.append(("reversal %s amount exactly undoes original" % tag,
                        z3.IntVal(amt) == -z3.IntVal(oamt)))
            inv.append(("reversal %s not before original period" % tag,
                        z3.IntVal(per[0] * 12 + per[1]) >= z3.IntVal(oper[0] * 12 + oper[1])))

    # ---------------- completeness / no duplicates ----------------
    for mo in term_months:
        if mo <= as_of_ym:
            lbl = "%04d-%02d" % mo
            inv.append(("retainer for %s billed exactly once" % lbl,
                        _cnt(retainer_bill_count.get(mo, 0)) == z3.IntVal(1)))
            inv.append(("retainer for %s recognised exactly once" % lbl,
                        _cnt(retainer_rec_count.get(mo, 0)) == z3.IntVal(1)))
    for (qs, qe, nm) in quarters:
        if qe <= as_of:
            lbl = qe.isoformat()
            ov = overage[qe]
            bc = _cnt(trueup_bill_count.get(qe, 0))
            rc = _cnt(trueup_rec_count.get(qe, 0))
            if ov > 0:
                inv.append(("true-up for quarter ending %s billed exactly once" % lbl,
                            bc == z3.IntVal(1)))
                inv.append(("true-up for quarter ending %s recognised exactly once" % lbl,
                            rc == z3.IntVal(1)))
            else:
                inv.append(("true-up for quarter ending %s billed at most once" % lbl,
                            bc <= z3.IntVal(1)))
                inv.append(("true-up for quarter ending %s recognised at most once" % lbl,
                            rc <= z3.IntVal(1)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input is well formed", z3.BoolVal(False))], "unknown": []}
