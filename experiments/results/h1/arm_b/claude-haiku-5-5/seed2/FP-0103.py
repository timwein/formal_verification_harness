import z3
import datetime

# ---- Contract constants (Statement of Work and Change Orders 1-3) ----
AGREEMENT_DATE = "2026-03-13"
TERM_START = "2026-03-30"
TERM_END = "2026-11-20"
CO1_EFFECTIVE = "2026-05-01"
CO2_EFFECTIVE = "2026-06-26"
CO3_EFFECTIVE = "2026-08-17"
FEE_ORIGINAL = 626000
FEE_AFTER_CO1 = 747000
HOLDBACK_PERCENT = 10
MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
BASE_AMOUNTS = {
    "M1": 56500,
    "M2": 112500,
    "M3": 112500,
    "M4": 84500,
    "M5": 112500,
    "M6": 84900,
}
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_ADJUSTMENT_COMPONENTS = {"holdback_release"}
ALLOWED_RECOGNITION_TYPES = {"milestone", "holdback", "reversal"}


def _valid_date(x):
    if not isinstance(x, str) or len(x) != 10 or x[4] != "-" or x[7] != "-":
        return False
    try:
        datetime.date.fromisoformat(x)
        return True
    except Exception:
        return False


def _valid_period(x):
    return isinstance(x, str) and len(x) == 7 and _valid_date(x + "-01")


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def milestone_amount(m, d):
    """Contract amount of milestone m in force on date d (YYYY-MM-DD)."""
    amounts = dict(BASE_AMOUNTS)
    if d >= CO1_EFFECTIVE:
        amounts["M1"] = 39000
        amounts["M3"] = 130000
        amounts["M7"] = 108900
    if d >= CO2_EFFECTIVE:
        amounts["M3"] = 107000
        amounts["M5"] = 135500
    if not isinstance(m, str):
        return None
    return amounts.get(m)


def fee_in_force(d):
    return FEE_AFTER_CO1 if d >= CO1_EFFECTIVE else FEE_ORIGINAL


def holdback_for(d):
    return fee_in_force(d) * HOLDBACK_PERCENT // 100


def _bool(c):
    return z3.BoolVal(bool(c))


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _all(conds):
    return z3.And(*(list(conds) + [z3.BoolVal(True)]))


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    as_of = action.get("as_of")
    if not _valid_date(as_of):
        return {"invariants": [("action date is valid", z3.BoolVal(False))], "unknown": []}

    post = _dict(action.get("post"))
    unknown = []

    # Approvals dated on or before as_of (earliest per milestone)
    approved = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = a.get("actual_date")
        if isinstance(m, str) and _valid_date(d) and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    # Judgment determinations with money: no SOW clause supports them
    for dt in _list(history.get("determinations")):
        dt = _dict(dt)
        amt = _int(dt.get("amount"))
        if dt.get("granted") is True and amt and amt > 0 and _valid_date(dt.get("date")) and dt["date"] <= as_of:
            unknown.append(
                "determination %s grants an amount not provided for in the SOW; needs a person's decision"
                % str(dt.get("judgment"))
            )
            break

    # Final acceptance: every milestone (M1-M7) accepted
    if all(m in approved for m in MILESTONES):
        fa_date = max(approved[m] for m in MILESTONES)
    else:
        fa_date = None
    hb_exp = holdback_for(fa_date) if fa_date else None

    # Billing entries (ledger flagged False, new flagged True)
    ev_list = [(_dict(b), False) for b in _list(ledger.get("billing_events"))] + \
              [(_dict(b), True) for b in _list(post.get("billing_events"))]
    items = []
    for b, new in ev_list:
        for it in _list(b.get("items")):
            items.append((b, _dict(it), new))

    # Recognition entries
    rec_list = [(_dict(r), False) for r in _list(ledger.get("recognition"))] + \
               [(_dict(r), True) for r in _list(post.get("recognition"))]

    ms_count = {}
    hb_count = 0
    for b, it, new in items:
        if it.get("category") == "Milestone":
            k = it.get("milestone")
            k = k if isinstance(k, str) else "?"
            ms_count[k] = ms_count.get(k, 0) + 1
        if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            hb_count += 1

    inv = []

    # 1. Billing categories permitted
    conds = []
    for b, it, new in items:
        if not new:
            continue
        cat = it.get("category")
        comp = it.get("component")
        ok = cat in ALLOWED_BILLING_CATEGORIES or (
            cat == "Miscellaneous Adjustment" and comp in ALLOWED_ADJUSTMENT_COMPONENTS)
        conds.append(_bool(ok))
    inv.append(("billing item categories permitted by the SOW", _all(conds)))

    # 2. Billing event dates valid and not after as_of
    conds = []
    for b, new in ev_list:
        if new:
            d = b.get("date")
            conds.append(_bool(_valid_date(d) and d <= as_of))
    inv.append(("billing event dates valid and not after as_of", _all(conds)))

    # 3. Milestone billed amount correct and after acceptance
    conds = []
    for b, it, new in items:
        if new and it.get("category") == "Milestone":
            m = it.get("milestone")
            a = approved.get(m) if isinstance(m, str) else None
            exp = milestone_amount(m, a) if a else None
            ev = b.get("date")
            conds.append(_bool(a is not None and _valid_date(ev) and ev >= a))
            conds.append(_eq(_int(it.get("amount")), exp))
    inv.append(("milestone billed at contract amount on or after acceptance", _all(conds)))

    # 4. Each milestone billed once
    conds = [z3.IntVal(c) <= z3.IntVal(1) for c in ms_count.values()]
    inv.append(("each milestone billed at most once", _all(conds)))

    # 5. Holdback billed at correct amount after final acceptance
    conds = []
    for b, it, new in items:
        if new and it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            ev = b.get("date")
            conds.append(_bool(fa_date is not None and _valid_date(ev) and ev >= fa_date))
            conds.append(_eq(_int(it.get("amount")), hb_exp))
    conds.append(z3.IntVal(hb_count) <= z3.IntVal(1))
    inv.append(("holdback billed once, at correct amount, after final acceptance", _all(conds)))

    # 6. Total billed within fixed fee
    total = z3.IntVal(0)
    for b, it, new in items:
        if it.get("category") == "Milestone" or (
                it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release"):
            total = total + z3.IntVal(_int(it.get("amount")) or 0)
    inv.append(("total billed within fixed fee in force",
                _all([total <= z3.IntVal(fee_in_force(as_of)), total >= z3.IntVal(0)])))

    # 7. Recognition source types permitted
    conds = []
    for r, new in rec_list:
        if new:
            conds.append(_bool(_dict(r.get("source")).get("type") in ALLOWED_RECOGNITION_TYPES))
    inv.append(("recognition types permitted by the SOW", _all(conds)))

    # 8. Recognition periods valid, within term, not after as_of
    conds = []
    for r, new in rec_list:
        if new:
            p = r.get("period")
            conds.append(_bool(_valid_period(p) and p >= TERM_START[:7]
                               and p <= as_of[:7] and p <= TERM_END[:7]))
    inv.append(("recognition periods valid, within term, not after as_of", _all(conds)))

    # 9. Milestone recognition: contract amount, in month of acceptance
    conds = []
    for r, new in rec_list:
        src = _dict(r.get("source"))
        if new and src.get("type") == "milestone":
            m = src.get("milestone")
            a = approved.get(m) if isinstance(m, str) else None
            exp = milestone_amount(m, a) if a else None
            conds.append(_bool(a is not None and _valid_period(r.get("period"))
                               and r.get("period") == a[:7]))
            conds.append(_eq(_int(r.get("amount")), exp))
    inv.append(("milestone revenue at contract amount, in month of acceptance", _all(conds)))

    # 10. Holdback recognition: correct amount, in month of final acceptance
    conds = []
    for r, new in rec_list:
        src = _dict(r.get("source"))
        if new and src.get("type") == "holdback":
            conds.append(_bool(fa_date is not None and _valid_period(r.get("period"))
                               and r.get("period") == fa_date[:7]))
            conds.append(_eq(_int(r.get("amount")), hb_exp))
    inv.append(("holdback revenue at correct amount, in month of final acceptance", _all(conds)))

    # Lines by id and reversal bookkeeping
    lines_by_id = {}
    for r, new in rec_list:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in lines_by_id:
            lines_by_id[rid] = (r, new)

    def _target(r):
        rv = _dict(r.get("source")).get("reverses")
        if isinstance(rv, str) and rv in lines_by_id:
            t = lines_by_id[rv][0]
            if _dict(t.get("source")).get("type") != "reversal":
                return t
        return None

    rev_refs = {}
    for r, new in rec_list:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            rv = src.get("reverses")
            if isinstance(rv, str):
                rev_refs[rv] = rev_refs.get(rv, 0) + 1

    # 11. Reversals valid
    conds = []
    for r, new in rec_list:
        src = _dict(r.get("source"))
        if new and src.get("type") == "reversal":
            t = _target(r)
            rv = src.get("reverses")
            reason = src.get("reason")
            conds.append(_bool(t is not None and isinstance(reason, str) and reason.strip() != ""
                               and isinstance(rv, str) and rev_refs.get(rv, 0) <= 1))
            tam = _int(t.get("amount")) if t is not None else None
            conds.append(_eq(_int(r.get("amount")), -tam if tam is not None else None))
    inv.append(("reversals undo an existing, unreversed line exactly", _all(conds)))

    # Net recognition by key
    def _key(r):
        src = _dict(r.get("source"))
        typ = src.get("type")
        if typ == "milestone":
            return ("milestone", src.get("milestone"))
        if typ == "holdback":
            return ("holdback",)
        if typ == "reversal":
            t = _target(r)
            if t is not None:
                return _key(t)
            return ("unresolved", str(src.get("reverses")))
        return ("other", str(typ))

    net = {}
    for r, new in rec_list:
        k = _key(r)
        amt = _int(r.get("amount")) or 0
        net[k] = net.get(k, 0) + amt

    # 12. Net milestone and holdback recognition within earned amount
    conds = []
    for k, v in net.items():
        if k[0] == "milestone":
            m = k[1]
            a = approved.get(m) if isinstance(m, str) else None
            lim = milestone_amount(m, a) if a else None
            lim = lim if lim is not None else 0
            conds.append(z3.And(z3.IntVal(v) >= z3.IntVal(0), z3.IntVal(v) <= z3.IntVal(lim)))
        elif k[0] == "holdback":
            lim = hb_exp if hb_exp is not None else 0
            conds.append(z3.And(z3.IntVal(v) >= z3.IntVal(0), z3.IntVal(v) <= z3.IntVal(lim)))
        elif k[0] in ("unresolved", "other"):
            conds.append(z3.BoolVal(False))
    inv.append(("recognised revenue per milestone and holdback within earned amount", _all(conds)))

    # 13. Total recognition within transaction price
    total = z3.IntVal(0)
    for r, new in rec_list:
        total = total + z3.IntVal(_int(r.get("amount")) or 0)
    inv.append(("cumulative recognised revenue within transaction price",
                _all([total <= z3.IntVal(fee_in_force(as_of)), total >= z3.IntVal(0)])))

    # 14. Amounts are integers
    conds = []
    for b, it, new in items:
        if new:
            conds.append(_bool(_int(it.get("amount")) is not None))
    for r, new in rec_list:
        if new:
            conds.append(_bool(_int(r.get("amount")) is not None))
    inv.append(("posted amounts are integer cents", _all(conds)))

    # 15. Identifiers unique across ledger and posting
    id_counts = {}
    for b, new in ev_list:
        bid = b.get("id")
        if isinstance(bid, str):
            id_counts[("b", bid)] = id_counts.get(("b", bid), 0) + 1
    for r, new in rec_list:
        rid = r.get("id")
        if isinstance(rid, str):
            id_counts[("r", rid)] = id_counts.get(("r", rid), 0) + 1
    conds = []
    for b, new in ev_list:
        if new:
            bid = b.get("id")
            conds.append(_bool(isinstance(bid, str) and id_counts.get(("b", bid), 0) <= 1))
    for r, new in rec_list:
        if new:
            rid = r.get("id")
            conds.append(_bool(isinstance(rid, str) and id_counts.get(("r", rid), 0) <= 1))
    inv.append(("posted identifiers are new and unique", _all(conds)))

    # Unknown: milestone accepted before the Agreement Date
    m1 = approved.get("M1")
    if m1 is not None and m1 < AGREEMENT_DATE:
        touches = False
        for b, it, new in items:
            if new and it.get("milestone") == "M1":
                touches = True
        for r, new in rec_list:
            if new and _dict(r.get("source")).get("milestone") == "M1":
                touches = True
        if touches:
            unknown.append(
                "M1 acceptance dated %s precedes the Agreement Date; whether it is an acceptance under the SOW needs a person's decision"
                % m1)

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs are readable", z3.BoolVal(False))], "unknown": []}
