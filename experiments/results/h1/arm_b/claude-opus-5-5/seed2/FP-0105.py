import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Provider: Quorum Peak Technologies, Inc.   Client: City of Easton Falls
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)

BASE_FIXED_FEE = 53200000  # $532,000

# Milestone amounts in cents, with the date from which each milestone exists.
# Target dates do not affect billing or revenue, which follow written acceptance.
MILESTONES = {
    "M1": {"amount": 8400000, "effective": datetime.date(2025, 7, 21)},
    "M2": {"amount": 8400000, "effective": datetime.date(2025, 7, 21)},
    "M3": {"amount": 8400000, "effective": datetime.date(2025, 7, 21)},
    "M4": {"amount": 8400000, "effective": datetime.date(2025, 7, 21)},
    "M5": {"amount": 5600000, "effective": datetime.date(2025, 7, 21)},
    "M6": {"amount": 14000000, "effective": datetime.date(2025, 7, 21)},
    # Change Order No. 1, effective 2025-09-26: M7 "Reporting Pack Extension", $52,000
    "M7": {"amount": 5200000, "effective": datetime.date(2025, 9, 26)},
}

CO1_EFFECTIVE = datetime.date(2025, 9, 26)
CO1_FEE_INCREASE = 5200000
# Change Order No. 2 (effective 2025-12-29) only revises target dates of M3, M5, M6;
# the fixed fee and milestone amounts are unchanged.
CO2_EFFECTIVE = datetime.date(2025, 12, 29)


def _total_fee(as_of):
    fee = BASE_FIXED_FEE
    if as_of is not None and as_of >= CO1_EFFECTIVE:
        fee += CO1_FEE_INCREASE
    return fee


def _pd(s):
    try:
        if isinstance(s, str):
            return datetime.date.fromisoformat(s[:10])
    except Exception:
        pass
    return None


def _period_end(p):
    try:
        if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
            return None
        y = int(p[:4])
        m = int(p[5:7])
        if not (1 <= m <= 12):
            return None
        return datetime.date(y, m, calendar.monthrange(y, m)[1])
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _ord(d):
    return z3.IntVal(d.toordinal())


def _all(terms):
    terms = [t for t in terms]
    if not terms:
        return z3.BoolVal(True)
    return z3.And(*terms)


def _lst(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    return v if isinstance(v, list) else []


def _milestone_active(m, on_date):
    if m not in MILESTONES or on_date is None:
        return False
    return on_date >= MILESTONES[m]["effective"]


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _pd(action.get("as_of"))
    as_of_ok = as_of is not None
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    inv.append(("action as_of date is valid", z3.BoolVal(as_of_ok)))
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)
    total_fee = _total_fee(as_of)

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    # ---------------- acceptances known as of as_of ----------------
    acceptance = {}
    for a in _lst(history, "approvals"):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if not isinstance(m, str) or d is None or d > as_of:
            continue
        if m not in MILESTONES:
            continue
        # A milestone cannot be accepted before it exists in the contract.
        if d < MILESTONES[m]["effective"]:
            continue
        if m not in acceptance or d < acceptance[m]:
            acceptance[m] = d

    # ---------------- billing events ----------------
    events = []
    for e in _lst(ledger, "billing_events"):
        events.append((e, False))
    for e in _lst(post, "billing_events"):
        events.append((e, True))

    cat_terms = []
    amt_terms = []
    accept_terms = []
    date_terms = []
    id_terms = []
    billed_by_ms = {m: [] for m in MILESTONES}
    billed_count = {m: [] for m in MILESTONES}
    all_billed = []

    seen_be_ids = set()
    for e, is_new in events:
        if not isinstance(e, dict):
            cat_terms.append(z3.BoolVal(False))
            continue
        eid = e.get("id")
        if is_new:
            id_terms.append(z3.BoolVal(isinstance(eid, str) and eid not in seen_be_ids))
        if isinstance(eid, str):
            seen_be_ids.add(eid)
        edate = _pd(e.get("date"))
        if edate is None:
            date_terms.append(z3.BoolVal(False))
        elif is_new:
            date_terms.append(_ord(edate) <= _ord(as_of))
        items = e.get("items")
        if not isinstance(items, list):
            cat_terms.append(z3.BoolVal(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                cat_terms.append(z3.BoolVal(False))
                continue
            cat = it.get("category")
            # Fixed-fee contract: only milestone billing is provided for.
            cat_terms.append(z3.BoolVal(cat == "Milestone"))
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if amt is None or not _milestone_active(m, edate):
                amt_terms.append(z3.BoolVal(False))
                accept_terms.append(z3.BoolVal(False))
                continue
            amt_terms.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]["amount"]))
            all_billed.append(z3.IntVal(amt))
            billed_by_ms[m].append(z3.IntVal(amt))
            billed_count[m].append(z3.IntVal(1))
            acc = acceptance.get(m)
            if acc is None:
                accept_terms.append(z3.BoolVal(False))
            else:
                accept_terms.append(z3.And(_ord(acc) <= _ord(edate), _ord(acc) <= _ord(as_of)))

    inv.append(("billing items are milestone items only", _all(cat_terms)))
    inv.append(("milestone billed at contract amount", _all(amt_terms)))
    inv.append(("milestone billed only after written acceptance", _all(accept_terms)))
    inv.append(("billing event dated validly and not after as_of", _all(date_terms)))
    inv.append(("billing event ids unique", _all(id_terms)))

    dup_terms = []
    for m in MILESTONES:
        if billed_count[m]:
            dup_terms.append(z3.Sum(billed_count[m]) <= z3.IntVal(1))
    inv.append(("milestone billed at most once", _all(dup_terms)))

    total_billed = z3.Sum(all_billed) if all_billed else z3.IntVal(0)
    inv.append(("cumulative billing within fixed fee", total_billed <= z3.IntVal(total_fee)))

    omit_bill = []
    for m, acc in acceptance.items():
        b = z3.Sum(billed_by_ms[m]) if billed_by_ms[m] else z3.IntVal(0)
        omit_bill.append(b == z3.IntVal(MILESTONES[m]["amount"]))
    inv.append(("accepted milestones are billed", _all(omit_bill)))

    # ---------------- recognition ----------------
    lines = []
    for r in _lst(ledger, "recognition"):
        lines.append((r, False))
    for r in _lst(post, "recognition"):
        lines.append((r, True))

    by_id = {}
    for r, _n in lines:
        if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    type_terms = []
    ramt_terms = []
    raccept_terms = []
    rperiod_terms = []
    rid_terms = []
    rev_terms = []
    rec_by_ms = {m: [] for m in MILESTONES}
    all_rec = []
    reversed_totals = {}

    seen_rt_ids = set()
    for r, is_new in lines:
        if not isinstance(r, dict):
            type_terms.append(z3.BoolVal(False))
            continue
        rid = r.get("id")
        if is_new:
            rid_terms.append(z3.BoolVal(isinstance(rid, str) and rid not in seen_rt_ids))
        if isinstance(rid, str):
            seen_rt_ids.add(rid)
        period = r.get("period")
        pend = _period_end(period)
        if pend is None:
            rperiod_terms.append(z3.BoolVal(False))
        elif is_new:
            rperiod_terms.append(z3.BoolVal(period == as_of_period))
        src = r.get("source")
        stype = src.get("type") if isinstance(src, dict) else None
        type_terms.append(z3.BoolVal(stype in ("milestone", "reversal")))
        amt = _int(r.get("amount"))
        if amt is None:
            ramt_terms.append(z3.BoolVal(False))
            continue
        if stype == "milestone":
            m = src.get("milestone")
            if not _milestone_active(m, pend):
                ramt_terms.append(z3.BoolVal(False))
                raccept_terms.append(z3.BoolVal(False))
                continue
            ramt_terms.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]["amount"]))
            rec_by_ms[m].append(z3.IntVal(amt))
            all_rec.append(z3.IntVal(amt))
            acc = acceptance.get(m)
            if acc is None or pend is None:
                raccept_terms.append(z3.BoolVal(False))
            else:
                raccept_terms.append(_ord(acc) <= _ord(pend))
        elif stype == "reversal":
            target_id = src.get("reverses")
            reason = src.get("reason")
            target = by_id.get(target_id) if isinstance(target_id, str) else None
            tsrc = target.get("source") if isinstance(target, dict) else None
            tamt = _int(target.get("amount")) if isinstance(target, dict) else None
            ok_ref = (target is not None and isinstance(tsrc, dict)
                      and tsrc.get("type") == "milestone" and tamt is not None
                      and target_id != rid
                      and isinstance(reason, str) and reason.strip() != "")
            if not ok_ref:
                rev_terms.append(z3.BoolVal(False))
                all_rec.append(z3.IntVal(amt))
                continue
            rev_terms.append(z3.And(z3.IntVal(amt) < z3.IntVal(0),
                                    z3.IntVal(-amt) <= z3.IntVal(tamt)))
            reversed_totals.setdefault(target_id, [tamt, []])[1].append(z3.IntVal(-amt))
            all_rec.append(z3.IntVal(amt))
            m = tsrc.get("milestone")
            if m in rec_by_ms:
                rec_by_ms[m].append(z3.IntVal(amt))
        else:
            all_rec.append(z3.IntVal(amt))

    for tid, (tamt, parts) in reversed_totals.items():
        rev_terms.append(z3.Sum(parts) <= z3.IntVal(tamt))

    inv.append(("recognition source types allowed", _all(type_terms)))
    inv.append(("milestone revenue at contract amount", _all(ramt_terms)))
    inv.append(("milestone revenue only after written acceptance", _all(raccept_terms)))
    inv.append(("recognition period valid and new lines in current month", _all(rperiod_terms)))
    inv.append(("recognition ids unique", _all(rid_terms)))
    inv.append(("reversals explicit, supported and not excessive", _all(rev_terms)))

    net_terms = []
    for m in MILESTONES:
        if rec_by_ms[m]:
            s = z3.Sum(rec_by_ms[m])
            net_terms.append(z3.And(s >= z3.IntVal(0), s <= z3.IntVal(MILESTONES[m]["amount"])))
    inv.append(("milestone revenue not duplicated", _all(net_terms)))

    total_rec = z3.Sum(all_rec) if all_rec else z3.IntVal(0)
    inv.append(("cumulative revenue within transaction price", total_rec <= z3.IntVal(total_fee)))

    omit_rec = []
    for m, acc in acceptance.items():
        s = z3.Sum(rec_by_ms[m]) if rec_by_ms[m] else z3.IntVal(0)
        omit_rec.append(s == z3.IntVal(MILESTONES[m]["amount"]))
    inv.append(("accepted milestones are recognised", _all(omit_rec)))

    return {"invariants": inv, "unknown": unknown}
