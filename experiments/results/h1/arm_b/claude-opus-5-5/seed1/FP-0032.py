import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Provider: Halcyon Wharf Partners, LLC   Client: Marlowe & Tate Retail Group, Inc.
# Agreement date 2026-05-07. Term 2026-05-18 .. 2026-09-21; CO2 extends it to 2026-10-30.
# Milestones are payable and earned on the Client's written acceptance, in any order.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 5, 7)
TERM_START = datetime.date(2026, 5, 18)
TERM_END_ORIGINAL = datetime.date(2026, 9, 21)

BASE_MILESTONES = {"M1": 10600000, "M2": 10600000, "M3": 7000000}   # total 282,000.00

CO1_EFFECTIVE = datetime.date(2026, 6, 22)
CO1_REVISIONS = {"M1": 11350000, "M3": 6250000}
CO1_NEW = {"M4": 4500000}                                           # total becomes 327,000.00

CO2_EFFECTIVE = datetime.date(2026, 7, 29)                          # M3 target date and Term only
TERM_END_CO2 = datetime.date(2026, 10, 30)


def _milestones_at(d):
    """Milestone amounts in force on date d."""
    m = dict(BASE_MILESTONES)
    if d is not None and d >= CO1_EFFECTIVE:
        m.update(CO1_REVISIONS)
        m.update(CO1_NEW)
    return m


def _tp_at(d):
    return sum(_milestones_at(d).values())


def _pd(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _pp(s):
    """Parse a YYYY-MM period string into (year, month), or None."""
    try:
        s = str(s)
        if len(s) != 7 or s[4] != "-":
            return None
        y, mo = int(s[:4]), int(s[5:])
        if 1 <= mo <= 12:
            return (y, mo)
    except Exception:
        pass
    return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _pd(action.get("as_of"))
    add("action has a valid as_of date", as_of is not None)
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_month = (as_of.year, as_of.month)

    # ---------------- accepted milestones (facts dated on or before as_of) ----------------
    approvals = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if d is None or d > as_of or not isinstance(m, str):
            continue
        if m not in _milestones_at(d):
            continue  # not a milestone of the contract on that date
        if m not in approvals or d < approvals[m]:
            approvals[m] = d
    expected = {m: _milestones_at(d)[m] for m, d in approvals.items()}

    post = _dct(action.get("post"))

    # ---------------- billing events ----------------
    events = [(_dct(e), False) for e in _lst(ledger.get("billing_events"))] + \
             [(_dct(e), True) for e in _lst(post.get("billing_events"))]
    seen_be = set()
    billed_count = {}
    billing_total = 0
    for e, is_new in events:
        eid = e.get("id")
        add("billing event id %r is unique" % (eid,), eid is not None and eid not in seen_be)
        seen_be.add(eid)
        ed = _pd(e.get("date"))
        add("billing event %r has a valid date" % (eid,), ed is not None)
        if is_new:
            add("new billing event %r is dated in the as_of month and not after as_of" % (eid,),
                ed is not None and (ed.year, ed.month) == as_of_month and ed <= as_of)
        items = e.get("items")
        add("billing event %r has a list of items" % (eid,), isinstance(items, list))
        for it in _lst(items):
            it = _dct(it)
            cat = it.get("category")
            add("billing event %r item category %r is allowed (Milestone only)" % (eid, cat),
                cat == "Milestone")
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            amt = it.get("amount")
            add("billing event %r milestone %r has been accepted in writing" % (eid, m),
                m in approvals)
            add("billing event %r milestone %r amount is an integer" % (eid, m), _isint(amt))
            if _isint(amt):
                billing_total += amt
            if m in approvals and _isint(amt):
                add("billing event %r milestone %r amount equals contract amount" % (eid, m),
                    z3.IntVal(amt) == z3.IntVal(expected[m]))
                add("billing event %r milestone %r billed on or after acceptance" % (eid, m),
                    ed is not None and ed >= approvals[m])
            if isinstance(m, str):
                billed_count[m] = billed_count.get(m, 0) + 1

    for m, c in billed_count.items():
        add("milestone %s billed at most once" % m, z3.IntVal(c) <= z3.IntVal(1))
    for m in approvals:
        add("accepted milestone %s has been billed" % m,
            z3.IntVal(billed_count.get(m, 0)) == z3.IntVal(1))
    add("cumulative billing does not exceed the fixed fee",
        z3.IntVal(billing_total) <= z3.IntVal(_tp_at(as_of)))

    # ---------------- recognition lines ----------------
    lines = [(_dct(r), False) for r in _lst(ledger.get("recognition"))] + \
            [(_dct(r), True) for r in _lst(post.get("recognition"))]
    by_id = {}
    for r, _ in lines:
        rid = r.get("id")
        if rid is not None and rid not in by_id:
            by_id[rid] = r

    seen_rt = set()
    reversed_targets = {}
    rec_total = 0
    for r, is_new in lines:
        rid = r.get("id")
        add("recognition line id %r is unique" % (rid,), rid is not None and rid not in seen_rt)
        seen_rt.add(rid)
        per = _pp(r.get("period"))
        add("recognition line %r has a valid period" % (rid,), per is not None)
        if is_new:
            add("new recognition line %r is for the as_of month" % (rid,), per == as_of_month)
        amt = r.get("amount")
        add("recognition line %r amount is an integer" % (rid,), _isint(amt))
        if _isint(amt):
            rec_total += amt
        src = _dct(r.get("source"))
        st = src.get("type")
        add("recognition line %r source type %r is allowed" % (rid,), st in ("milestone", "reversal"))
        if st == "milestone":
            m = src.get("milestone")
            add("recognition line %r milestone %r has been accepted in writing" % (rid, m),
                m in approvals)
            if m in approvals:
                ad = approvals[m]
                add("recognition line %r milestone %r not recognised before acceptance month" % (rid, m),
                    per is not None and per >= (ad.year, ad.month))
                if _isint(amt):
                    add("recognition line %r milestone %r amount equals contract amount" % (rid, m),
                        z3.IntVal(amt) == z3.IntVal(expected[m]))
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = by_id.get(tgt_id)
            ok_tgt = (tgt is not None and tgt_id != rid and
                      _dct(tgt.get("source")).get("type") == "milestone")
            add("reversal %r references an existing milestone recognition line" % (rid,), ok_tgt)
            reason = src.get("reason")
            add("reversal %r states a reason" % (rid,),
                isinstance(reason, str) and reason.strip() != "")
            if ok_tgt:
                tamt = tgt.get("amount")
                add("reversal %r amount exactly negates the reversed line" % (rid,),
                    _isint(amt) and _isint(tamt) and z3.IntVal(amt) == z3.IntVal(-tamt))
                tper = _pp(tgt.get("period"))
                add("reversal %r is not dated before the reversed line" % (rid,),
                    per is not None and tper is not None and per >= tper)
                reversed_targets[tgt_id] = reversed_targets.get(tgt_id, 0) + 1

    for t, c in reversed_targets.items():
        add("recognition line %r reversed at most once" % (t,), z3.IntVal(c) <= z3.IntVal(1))

    active = {}
    for r, _ in lines:
        src = _dct(r.get("source"))
        if src.get("type") == "milestone" and r.get("id") not in reversed_targets:
            m = src.get("milestone")
            if isinstance(m, str):
                active[m] = active.get(m, 0) + 1
    for m, c in active.items():
        add("milestone %s recognised at most once (net of reversals)" % m,
            z3.IntVal(c) <= z3.IntVal(1))
    for m in approvals:
        add("accepted milestone %s has been recognised" % m,
            z3.IntVal(active.get(m, 0)) == z3.IntVal(1))

    add("cumulative revenue does not exceed the transaction price",
        z3.IntVal(rec_total) <= z3.IntVal(_tp_at(as_of)))
    add("cumulative revenue is not negative", z3.IntVal(rec_total) >= z3.IntVal(0))

    return {"invariants": inv, "unknown": unknown}
