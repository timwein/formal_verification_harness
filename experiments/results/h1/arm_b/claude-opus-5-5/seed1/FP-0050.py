import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Fixed Fee)
# Billing System Replacement
# Provider: Sablewood Analytics, Inc.   Client: Larkspur Medical Devices, Inc.
# Agreement Date: 2025-08-22   Term: 2025-09-01 .. 2026-02-03
# No Change Orders have been recorded for this contract.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Larkspur Medical Devices, Inc."
AGREEMENT_DATE = "2025-08-22"
TERM_START = "2025-09-01"
TERM_END = "2026-02-03"

FIXED_FEE = 39600000  # $396,000.00 in cents

MILESTONES = {
    "M1": 10800000,  # Solution Design Approval, target 2025-10-06
    "M2": 9000000,   # Configuration Complete, target 2025-10-29
    "M3": 9000000,   # System Integration Testing Complete, target 2025-11-26
    "M4": 10800000,  # Production Go-Live, target 2026-01-16
}
MILESTONE_TARGETS = {
    "M1": "2025-10-06",
    "M2": "2025-10-29",
    "M3": "2025-11-26",
    "M4": "2026-01-16",
}

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "reversal"}

T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _iv(x):
    return z3.IntVal(int(x))


def _S(lst):
    return z3.Sum([z3.IntVal(0)] + list(lst))


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    """'YYYY-MM' -> month index, or None."""
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y = int(s[:4])
        m = int(s[5:])
        if m < 1 or m > 12:
            return None
        return y * 12 + m
    except Exception:
        return None


def _month_idx(d):
    return d.year * 12 + d.month


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _all(exprs):
    exprs = list(exprs)
    if not exprs:
        return T
    return z3.And(*exprs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    invariants.append(("action as_of is a valid date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        return {"invariants": invariants, "unknown": unknown}
    as_of_ord = as_of.toordinal()
    as_of_month = _month_idx(as_of)

    # ---------------- approvals known at as_of (earliest per milestone) -----
    approvals = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approvals or d < approvals[m]:
                approvals[m] = d

    # ---------------- gather ledger + post ---------------------------------
    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_events = old_events + new_events
    all_rec = old_rec + new_rec

    # ---------------- unique ids -------------------------------------------
    ev_ids = [e.get("id") for e in all_events]
    ok = all(isinstance(i, str) and i for i in ev_ids) and len(set(ev_ids)) == len(ev_ids)
    invariants.append(("billing event ids unique", z3.BoolVal(ok)))
    rec_ids = [r.get("id") for r in all_rec]
    ok = all(isinstance(i, str) and i for i in rec_ids) and len(set(rec_ids)) == len(rec_ids)
    invariants.append(("recognition line ids unique", z3.BoolVal(ok)))

    # ---------------- new billing events: per-item checks -------------------
    cat_checks, amt_checks, appr_checks, date_checks = [], [], [], []
    for e in new_events:
        d = _date(e.get("date"))
        if d is None:
            date_checks.append(F)
        else:
            date_checks.append(z3.And(_iv(d.toordinal()) <= _iv(as_of_ord),
                                      _iv(_month_idx(d)) == _iv(as_of_month)))
        items = e.get("items")
        if not isinstance(items, list) or len(items) == 0:
            cat_checks.append(F)
            continue
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            cat_checks.append(z3.BoolVal(cat in ALLOWED_BILLING_CATEGORIES))
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if m not in MILESTONES or amt is None:
                amt_checks.append(F)
                appr_checks.append(F)
                continue
            amt_checks.append(_iv(amt) == _iv(MILESTONES[m]))
            if m not in approvals or d is None:
                appr_checks.append(F)
            else:
                appr_checks.append(_iv(approvals[m].toordinal()) <= _iv(d.toordinal()))

    invariants.append(("billing items are contract milestones only", _all(cat_checks)))
    invariants.append(("milestone billed at contract amount", _all(amt_checks)))
    invariants.append(("milestone billed only after written acceptance", _all(appr_checks)))
    invariants.append(("billing event dated in action month and not after as_of", _all(date_checks)))

    # ---------------- cumulative billing -----------------------------------
    billed_count = {m: 0 for m in MILESTONES}
    billed_amounts = []
    for e in all_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is not None:
                billed_amounts.append(_iv(amt))
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                billed_count[it.get("milestone")] += 1

    invariants.append(("each milestone billed at most once",
                       _all([_iv(billed_count[m]) <= _iv(1) for m in MILESTONES])))
    invariants.append(("cumulative billing within fixed fee",
                       _S(billed_amounts) <= _iv(FIXED_FEE)))
    invariants.append(("every accepted milestone is billed",
                       _all([_iv(billed_count[m]) >= _iv(1) for m in approvals])))

    # ---------------- new recognition lines: per-line checks ----------------
    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    src_checks, period_checks, mamt_checks, mappr_checks, rev_checks = [], [], [], [], []
    for r in new_rec:
        src = _dict(r.get("source"))
        st = src.get("type")
        src_checks.append(z3.BoolVal(st in ALLOWED_REC_SOURCES))
        p = _period(r.get("period"))
        amt = _int(r.get("amount"))
        if p is None:
            period_checks.append(F)
        else:
            period_checks.append(_iv(p) == _iv(as_of_month))
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES or amt is None:
                mamt_checks.append(F)
                mappr_checks.append(F)
                continue
            mamt_checks.append(_iv(amt) == _iv(MILESTONES[m]))
            if m not in approvals or p is None:
                mappr_checks.append(F)
            else:
                mappr_checks.append(_iv(_month_idx(approvals[m])) <= _iv(p))
        elif st == "reversal":
            target = rec_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if (target is None or target is r or amt is None
                    or not isinstance(reason, str) or not reason.strip()):
                rev_checks.append(F)
                continue
            tsrc = _dict(target.get("source"))
            tamt = _int(target.get("amount"))
            if tsrc.get("type") == "reversal" or tamt is None:
                rev_checks.append(F)
                continue
            rev_checks.append(z3.And(_iv(amt) == _iv(-tamt), _iv(amt) < _iv(0)))

    invariants.append(("recognition sources allowed by contract", _all(src_checks)))
    invariants.append(("recognition posted in action month", _all(period_checks)))
    invariants.append(("milestone revenue at contract amount", _all(mamt_checks)))
    invariants.append(("milestone revenue only after written acceptance", _all(mappr_checks)))
    invariants.append(("reversal explicit, supported and exact", _all(rev_checks)))

    # each line reversed at most once
    rev_counts = {}
    for r in all_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                rev_counts[t] = rev_counts.get(t, 0) + 1
    invariants.append(("no line reversed more than once",
                       _all([_iv(c) <= _iv(1) for c in rev_counts.values()])))

    # ---------------- net revenue per milestone ----------------------------
    net = {m: [] for m in MILESTONES}
    total = []
    for r in all_rec:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        total.append(_iv(amt))
        src = _dict(r.get("source"))
        st = src.get("type")
        if st == "milestone" and src.get("milestone") in MILESTONES:
            net[src.get("milestone")].append(_iv(amt))
        elif st == "reversal":
            t = rec_by_id.get(src.get("reverses"))
            if t is not None:
                tsrc = _dict(t.get("source"))
                if tsrc.get("type") == "milestone" and tsrc.get("milestone") in MILESTONES:
                    net[tsrc.get("milestone")].append(_iv(amt))

    net_checks = []
    for m in MILESTONES:
        expected = MILESTONES[m] if m in approvals else 0
        net_checks.append(_S(net[m]) == _iv(expected))
    invariants.append(("net milestone revenue equals accepted milestones (no omission, no duplicate)",
                       _all(net_checks)))
    invariants.append(("cumulative revenue within fixed fee",
                       z3.And(_S(total) <= _iv(FIXED_FEE), _S(total) >= _iv(0))))

    return {"invariants": invariants, "unknown": unknown}
