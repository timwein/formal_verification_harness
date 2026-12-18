import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) "Billing System Replacement"
# Provider: Sablewood Analytics, Inc.   Client: Larkspur Medical Devices, Inc.
# Agreement date 2025-08-22. Term 2025-09-01 to 2026-02-03. No change orders.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Larkspur Medical Devices, Inc."
AGREEMENT_DATE = "2025-08-22"
TERM_START = "2025-09-01"
TERM_END = "2026-02-03"

FIXED_FEE = 39600000  # $396,000.00 in cents

# Each milestone is payable, and earned at a point in time, on the client's
# written acceptance. Milestones may be accepted in any order.
MILESTONES = {
    "M1": {"desc": "Solution Design Approval", "target": "2025-10-06", "amount": 10800000},
    "M2": {"desc": "Configuration Complete", "target": "2025-10-29", "amount": 9000000},
    "M3": {"desc": "System Integration Testing Complete", "target": "2025-11-26", "amount": 9000000},
    "M4": {"desc": "Production Go-Live", "target": "2026-01-16", "amount": 10800000},
}

ALLOWED_BILL_CATEGORIES = {"Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "reversal"}


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7:
        return None
    try:
        y, m = s.split("-")
        if len(y) != 4 or len(m) != 2:
            return None
        y, m = int(y), int(m)
        if not 1 <= m <= 12:
            return None
        return (y, m)
    except Exception:
        return None


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    invariants = []
    unknown = []

    as_of = _date(action.get("as_of"))
    invariants.append(("as_of date valid", T if as_of is not None else F))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_ym = (as_of.year, as_of.month)
    as_of_ord = as_of.toordinal()

    # ---- written acceptances known as of the action date -------------------
    approved = {}  # milestone -> earliest acceptance date (<= as_of)
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_events = old_events + new_events
    all_rec = old_rec + new_rec

    # ---- unique ids ---------------------------------------------------------
    be_ids = [e.get("id") for e in all_events]
    old_be_ids = set(e.get("id") for e in old_events if isinstance(e.get("id"), str))
    conds = []
    seen = set()
    for e in new_events:
        i = e.get("id")
        ok = isinstance(i, str) and i not in old_be_ids and i not in seen
        seen.add(i)
        conds.append(T if ok else F)
    invariants.append(("billing event ids unique", _all(conds)))

    old_rt_ids = set(r.get("id") for r in old_rec if isinstance(r.get("id"), str))
    conds = []
    seen = set()
    for r in new_rec:
        i = r.get("id")
        ok = isinstance(i, str) and i not in old_rt_ids and i not in seen
        seen.add(i)
        conds.append(T if ok else F)
    invariants.append(("recognition ids unique", _all(conds)))

    # ---- new billing events: date in posting month, not after as_of --------
    conds = []
    for e in new_events:
        d = _date(e.get("date"))
        if d is None:
            conds.append(F)
            continue
        conds.append(z3.IntVal(d.toordinal()) <= z3.IntVal(as_of_ord))
        conds.append(z3.IntVal(d.year * 100 + d.month) == z3.IntVal(as_of.year * 100 + as_of.month))
    invariants.append(("billing event dated in posting month", _all(conds)))

    # ---- new billing items: only milestone items, right amount, accepted ---
    cat_conds, amt_conds, acc_conds = [], [], []
    for e in new_events:
        d = _date(e.get("date"))
        items = e.get("items")
        if not isinstance(items, list) or not items:
            cat_conds.append(F)
            continue
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            m = it.get("milestone")
            if cat not in ALLOWED_BILL_CATEGORIES or m not in MILESTONES:
                cat_conds.append(F)
                continue
            cat_conds.append(T)
            amt = _int(it.get("amount"))
            if amt is None:
                amt_conds.append(F)
            else:
                amt_conds.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]["amount"]))
            if m not in approved or d is None:
                acc_conds.append(F)
            else:
                acc_conds.append(z3.IntVal(approved[m].toordinal()) <= z3.IntVal(d.toordinal()))
    invariants.append(("only milestone billing items allowed", _all(cat_conds)))
    invariants.append(("milestone billed at contract amount", _all(amt_conds)))
    invariants.append(("milestone billed only after written acceptance", _all(acc_conds)))

    # ---- cumulative billing per milestone ----------------------------------
    bill_count = {m: 0 for m in MILESTONES}
    bill_total = []
    for e in all_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            m = it.get("milestone")
            if it.get("category") == "Milestone" and m in MILESTONES:
                bill_count[m] += 1
            a = _int(it.get("amount"))
            if a is not None:
                bill_total.append(z3.IntVal(a))
    invariants.append(("each milestone billed at most once",
                       _all(z3.IntVal(bill_count[m]) <= z3.IntVal(1) for m in MILESTONES)))
    invariants.append(("accepted milestones billed",
                       _all(z3.IntVal(bill_count[m]) >= z3.IntVal(1) for m in approved)))
    tot_b = z3.Sum(*bill_total) if bill_total else z3.IntVal(0)
    invariants.append(("cumulative billing within fixed fee", tot_b <= z3.IntVal(FIXED_FEE)))

    # ---- recognition lines --------------------------------------------------
    by_id = {}
    for r in all_rec:
        i = r.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = r

    src_conds, per_conds, mrec_conds, rev_conds = [], [], [], []
    reversed_targets = {}
    for r in all_rec:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal":
            t = s.get("reverses")
            reversed_targets[t] = reversed_targets.get(t, 0) + 1

    new_ids_order = [r.get("id") for r in new_rec]
    for idx, r in enumerate(new_rec):
        s = _dict(r.get("source"))
        st = s.get("type")
        amt = _int(r.get("amount"))
        p = _period(r.get("period"))
        if p is None:
            per_conds.append(F)
        else:
            per_conds.append(z3.IntVal(p[0] * 100 + p[1]) == z3.IntVal(as_of_ym[0] * 100 + as_of_ym[1]))
        if st not in ALLOWED_REC_SOURCES:
            src_conds.append(F)
            continue
        src_conds.append(T)
        if st == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES or amt is None:
                mrec_conds.append(F)
                continue
            mrec_conds.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]["amount"]))
            if m not in approved:
                mrec_conds.append(F)
            else:
                ad = approved[m]
                mrec_conds.append(z3.IntVal(ad.year * 100 + ad.month) <=
                                  z3.IntVal(as_of_ym[0] * 100 + as_of_ym[1]))
        else:  # reversal
            t = s.get("reverses")
            reason = s.get("reason")
            target = by_id.get(t) if isinstance(t, str) else None
            # target must be posted before (ledger or earlier in this post)
            prior = isinstance(t, str) and (t in old_rt_ids or t in new_ids_order[:idx])
            if target is None or not prior or amt is None:
                rev_conds.append(F)
                continue
            ts = _dict(target.get("source"))
            tamt = _int(target.get("amount"))
            if ts.get("type") == "reversal" or tamt is None:
                rev_conds.append(F)
                continue
            rev_conds.append(z3.IntVal(amt) == z3.IntVal(-tamt))
            rev_conds.append(z3.IntVal(amt) < z3.IntVal(0))
            rev_conds.append(T if isinstance(reason, str) and reason.strip() else F)
            rev_conds.append(z3.IntVal(reversed_targets.get(t, 0)) <= z3.IntVal(1))
    invariants.append(("recognition source allowed", _all(src_conds)))
    invariants.append(("recognition in posting month", _all(per_conds)))
    invariants.append(("milestone revenue at amount after acceptance", _all(mrec_conds)))
    invariants.append(("reversal explicit and matches original", _all(rev_conds)))

    # ---- net recognition per milestone --------------------------------------
    net = {m: [] for m in MILESTONES}
    other = []
    total = []
    for r in all_rec:
        s = _dict(r.get("source"))
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        total.append(z3.IntVal(amt))
        if s.get("type") == "milestone" and s.get("milestone") in MILESTONES:
            net[s.get("milestone")].append(z3.IntVal(amt))
        elif s.get("type") == "reversal":
            target = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            ts = _dict(target.get("source")) if target else {}
            if ts.get("type") == "milestone" and ts.get("milestone") in MILESTONES:
                net[ts.get("milestone")].append(z3.IntVal(amt))
            else:
                other.append(z3.IntVal(amt))
        else:
            other.append(z3.IntVal(amt))
    conds = []
    for m in MILESTONES:
        n = z3.Sum(*net[m]) if net[m] else z3.IntVal(0)
        expected = MILESTONES[m]["amount"] if m in approved else 0
        conds.append(n == z3.IntVal(expected))
    invariants.append(("net milestone revenue equals accepted amount", _all(conds)))
    oth = z3.Sum(*other) if other else z3.IntVal(0)
    invariants.append(("no revenue outside milestones", oth == z3.IntVal(0)))
    tot = z3.Sum(*total) if total else z3.IntVal(0)
    invariants.append(("cumulative revenue within fixed fee",
                       z3.And(tot <= z3.IntVal(FIXED_FEE), tot >= z3.IntVal(0))))

    return {"invariants": invariants, "unknown": unknown}
