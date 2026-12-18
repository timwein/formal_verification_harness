import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Quorum Peak Technologies, Inc. -> City of Easton Falls
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)

BASE_FIXED_FEE = 53200000  # $532,000 in cents

# Original milestones. Each is earned and payable on the Client's written acceptance.
BASE_MILESTONES = {
    "M1": 8400000,
    "M2": 8400000,
    "M3": 8400000,
    "M4": 8400000,
    "M5": 5600000,
    "M6": 14000000,
}

# Change Order No. 1 adds M7 ($52,000) and raises the fixed fee by $52,000.
CO1_EFFECTIVE = datetime.date(2025, 9, 26)
CO1_MILESTONES = {"M7": 5200000}
CO1_FEE_INCREASE = 5200000

# Change Order No. 2, effective 2025-12-29, revises target dates only.
# Revenue is earned on acceptance, so target dates do not affect billing or
# revenue, and the fee is unchanged.
CO2_EFFECTIVE = datetime.date(2025, 12, 29)

MILESTONE_EFFECTIVE = {
    "M1": AGREEMENT_DATE, "M2": AGREEMENT_DATE, "M3": AGREEMENT_DATE,
    "M4": AGREEMENT_DATE, "M5": AGREEMENT_DATE, "M6": AGREEMENT_DATE,
    "M7": CO1_EFFECTIVE,
}


def _pdate(s):
    try:
        if not isinstance(s, str) or len(s) != 10:
            return None
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _list(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    if not isinstance(v, list):
        return []
    return [x for x in v]


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    action = _dict(action)
    history = _dict(history)
    ledger = _dict(ledger)

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action as_of is a valid date", F)], "unknown": []}
    month = "%04d-%02d" % (as_of.year, as_of.month)

    # Contract terms in force at as_of.
    milestones = dict(BASE_MILESTONES)
    price = BASE_FIXED_FEE
    if as_of >= CO1_EFFECTIVE:
        milestones.update(CO1_MILESTONES)
        price += CO1_FEE_INCREASE

    # Approvals known on or before as_of. A milestone added by a change order
    # can only be accepted on or after the change order's effective date.
    approved = {}
    for a in _list(history, "approvals"):
        a = _dict(a)
        m = a.get("milestone")
        d = _pdate(a.get("actual_date"))
        if not isinstance(m, str) or m not in milestones or d is None:
            continue
        if d > as_of or d < MILESTONE_EFFECTIVE[m]:
            continue
        if m not in approved or d < approved[m]:
            approved[m] = d

    post = _dict(action.get("post"))
    old_be = [_dict(x) for x in _list(ledger, "billing_events")]
    new_be = [_dict(x) for x in _list(post, "billing_events")]
    old_rt = [_dict(x) for x in _list(ledger, "recognition")]
    new_rt = [_dict(x) for x in _list(post, "recognition")]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # ---------------- Billing ----------------
    be_ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique and present",
                z3.BoolVal(all(isinstance(i, str) and i for i in be_ids)
                           and len(set(be_ids)) == len(be_ids))))

    for e in new_be:
        eid = str(e.get("id"))
        d = _pdate(e.get("date"))
        ok_date = d is not None and d <= as_of and (d.year, d.month) == (as_of.year, as_of.month)
        inv.append(("billing %s dated within the action month" % eid, z3.BoolVal(ok_date)))
        items = e.get("items")
        if not isinstance(items, list) or not items:
            inv.append(("billing %s has items" % eid, F))
            continue
        for idx, it in enumerate(items):
            it = _dict(it)
            tag = "billing %s item %d" % (eid, idx)
            if it.get("category") != "Milestone":
                inv.append((tag + " category allowed (Milestone only)", F))
                continue
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if not isinstance(m, str) or m not in milestones:
                inv.append((tag + " milestone exists in contract", F))
                continue
            if amt is None:
                inv.append((tag + " amount is integer", F))
                continue
            inv.append((tag + " amount equals milestone fee",
                        z3.IntVal(amt) == z3.IntVal(milestones[m])))
            accepted_by_bill = m in approved and d is not None and approved[m] <= d
            inv.append((tag + " milestone accepted before billing", z3.BoolVal(accepted_by_bill)))

    billed = {m: [] for m in milestones}
    total_billed = []
    for e in all_be:
        items = e.get("items")
        if not isinstance(items, list):
            continue
        for it in items:
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            total_billed.append(amt)
            if it.get("category") == "Milestone" and it.get("milestone") in billed:
                billed[it.get("milestone")].append(amt)

    for m, amt in milestones.items():
        inv.append(("milestone %s billed at most once" % m, z3.BoolVal(len(billed[m]) <= 1)))
        expected = amt if m in approved else 0
        inv.append(("milestone %s cumulative billing matches acceptance" % m,
                    _zsum(billed[m]) == z3.IntVal(expected)))
    inv.append(("cumulative billing within fixed fee",
                _zsum(total_billed) <= z3.IntVal(price)))

    # ---------------- Recognition ----------------
    rt_ids = [r.get("id") for r in all_rt]
    inv.append(("recognition ids unique and present",
                z3.BoolVal(all(isinstance(i, str) and i for i in rt_ids)
                           and len(set(rt_ids)) == len(rt_ids))))
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    for r in new_rt:
        rid = str(r.get("id"))
        tag = "recognition %s" % rid
        inv.append((tag + " period is the action month", z3.BoolVal(r.get("period") == month)))
        amt = _int(r.get("amount"))
        src = _dict(r.get("source"))
        st = src.get("type")
        if amt is None:
            inv.append((tag + " amount is integer", F))
            continue
        if st == "milestone":
            m = src.get("milestone")
            if not isinstance(m, str) or m not in milestones:
                inv.append((tag + " milestone exists in contract", F))
                continue
            inv.append((tag + " milestone accepted on or before as_of", z3.BoolVal(m in approved)))
            inv.append((tag + " amount equals milestone fee",
                        z3.IntVal(amt) == z3.IntVal(milestones[m])))
        elif st == "reversal":
            target = src.get("reverses")
            reason = src.get("reason")
            inv.append((tag + " reversal has a reason",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            t = by_id.get(target) if isinstance(target, str) else None
            if t is None or t is r:
                inv.append((tag + " reversal references an existing line", F))
                continue
            tsrc = _dict(t.get("source"))
            tamt = _int(t.get("amount"))
            inv.append((tag + " reversal target is not itself a reversal",
                        z3.BoolVal(tsrc.get("type") != "reversal")))
            if tamt is None:
                inv.append((tag + " reversal target amount valid", F))
                continue
            inv.append((tag + " reversal amount negates target",
                        z3.And(z3.IntVal(amt) < 0, z3.IntVal(amt) == z3.IntVal(-tamt))))
        else:
            inv.append((tag + " source type allowed (milestone or reversal)", F))

    # each line reversed at most once
    rev_counts = {}
    for r in all_rt:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            rev_counts[src["reverses"]] = rev_counts.get(src["reverses"], 0) + 1
    for k, c in rev_counts.items():
        inv.append(("line %s reversed at most once" % k, z3.BoolVal(c <= 1)))

    # Net recognised per milestone
    net = {m: [] for m in milestones}
    total_rec = []
    for r in all_rt:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        total_rec.append(amt)
        src = _dict(r.get("source"))
        st = src.get("type")
        if st == "milestone" and src.get("milestone") in net:
            net[src["milestone"]].append(amt)
        elif st == "reversal":
            t = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if t is not None:
                tsrc = _dict(t.get("source"))
                if tsrc.get("type") == "milestone" and tsrc.get("milestone") in net:
                    net[tsrc["milestone"]].append(amt)

    for m, amt in milestones.items():
        expected = amt if m in approved else 0
        inv.append(("milestone %s net revenue equals fee if accepted else zero" % m,
                    _zsum(net[m]) == z3.IntVal(expected)))

    tot = _zsum(total_rec)
    inv.append(("cumulative revenue within transaction price",
                z3.And(tot >= z3.IntVal(0), tot <= z3.IntVal(price))))

    return {"invariants": inv, "unknown": unknown}
