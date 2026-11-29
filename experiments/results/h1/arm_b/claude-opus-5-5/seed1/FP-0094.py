import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Data Warehouse Modernization
# Provider: Northlake Consulting Group, LLC; Client: Larkspur Medical Devices, Inc.
# Agreement date 2026-05-19; Term 2026-05-25 .. 2026-10-27
# Change Order No. 1: signed 2026-08-19, effective 2026-08-26, adds M4 ($49,000)
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 5, 19)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 27)

CO1_EFFECTIVE = datetime.date(2026, 8, 26)

# milestone -> (amount in cents, date from which it exists in the contract)
MILESTONES = {
    "M1": (4000000, None),       # Solution Design Approval, $40,000
    "M2": (9950000, None),       # Configuration Complete, $99,500
    "M3": (11950000, None),      # Data Migration Dry Run Complete, $119,500
    "M4": (4900000, CO1_EFFECTIVE),  # Additional Integration: Payment Gateway, $49,000 (CO1)
}

BASE_FIXED_FEE = 25900000        # $259,000
CO1_FEE_INCREASE = 4900000       # $49,000


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) >= 10 else None
    except Exception:
        return None


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    if isinstance(v, list):
        return [e for e in v]
    return []


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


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
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # Milestones that exist in the contract as of the action date
    active = {m for m, (_, eff) in MILESTONES.items() if eff is None or eff <= as_of}
    fee_cap = BASE_FIXED_FEE + (CO1_FEE_INCREASE if as_of >= CO1_EFFECTIVE else 0)

    # Written acceptance dates (only facts on or before as_of; a milestone
    # added by change order cannot be earned before that change order's effective date)
    accepted = {}
    for a in _lst(history, "approvals"):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m not in MILESTONES or d is None or d > as_of:
            continue
        eff = MILESTONES[m][1]
        earn = max(d, eff) if eff is not None else d
        if earn > as_of:
            continue
        if m not in accepted or earn < accepted[m]:
            accepted[m] = earn

    old_be = [e for e in _lst(ledger, "billing_events")]
    new_be = [e for e in _lst(post, "billing_events")]
    old_rt = [e for e in _lst(ledger, "recognition")]
    new_rt = [e for e in _lst(post, "recognition")]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # ---------------- structure / unique ids ----------------
    be_ids = [e.get("id") if isinstance(e, dict) else None for e in all_be]
    inv.append(("billing event ids unique and present",
                z3.BoolVal(all(isinstance(i, str) and i for i in be_ids)
                           and len(set(be_ids)) == len(be_ids))))
    rt_ids = [e.get("id") if isinstance(e, dict) else None for e in all_rt]
    inv.append(("recognition line ids unique and present",
                z3.BoolVal(all(isinstance(i, str) and i for i in rt_ids)
                           and len(set(rt_ids)) == len(rt_ids))))

    # ---------------- new billing events ----------------
    for idx, e in enumerate(new_be):
        name = (e.get("id") if isinstance(e, dict) else None) or ("#%d" % idx)
        if not isinstance(e, dict):
            inv.append(("billing event %s well formed" % name, z3.BoolVal(False)))
            continue
        d = _pd(e.get("date"))
        inv.append(("billing event %s dated in the action month, not after as_of" % name,
                    z3.BoolVal(d is not None and d <= as_of
                               and d.year == as_of.year and d.month == as_of.month)))
        items = e.get("items")
        if not isinstance(items, list):
            inv.append(("billing event %s has item list" % name, z3.BoolVal(False)))
            continue
        for j, it in enumerate(items):
            label = "billing event %s item %d" % (name, j)
            if not isinstance(it, dict):
                inv.append((label + " well formed", z3.BoolVal(False)))
                continue
            cat = it.get("category")
            inv.append((label + " category allowed (Milestone only)",
                        z3.BoolVal(cat == "Milestone")))
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            inv.append((label + " milestone exists in contract as of date",
                        z3.BoolVal(m in active)))
            amt = _num(it.get("amount"))
            if m in MILESTONES:
                inv.append((label + " amount equals milestone fee",
                            z3.BoolVal(False) if amt is None else
                            z3.IntVal(amt) == z3.IntVal(MILESTONES[m][0])))
                acc = accepted.get(m)
                inv.append((label + " billed only after written acceptance",
                            z3.BoolVal(acc is not None and d is not None and acc <= d)))
            else:
                inv.append((label + " amount valid", z3.BoolVal(False)))

    # ---------------- billed totals per milestone (all events) ----------------
    billed = {m: [] for m in MILESTONES}
    other_billed = []
    for e in all_be:
        if not isinstance(e, dict) or not isinstance(e.get("items"), list):
            continue
        for it in e["items"]:
            if not isinstance(it, dict):
                continue
            amt = _num(it.get("amount"))
            amt = 0 if amt is None else amt
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                billed[it.get("milestone")].append(amt)
            else:
                other_billed.append(amt)
    for m, (fee, _) in MILESTONES.items():
        exp = fee if m in accepted else 0
        inv.append(("billed amount for %s matches acceptance status" % m,
                    _sum(billed[m]) == z3.IntVal(exp)))
    inv.append(("no billing outside milestone items",
                _sum(other_billed) == z3.IntVal(0)))
    all_billed = [a for m in MILESTONES for a in billed[m]] + other_billed
    inv.append(("cumulative billing within fixed fee",
                _sum(all_billed) <= z3.IntVal(fee_cap)))

    # ---------------- recognition ----------------
    by_id = {}
    for r in all_rt:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            by_id.setdefault(r["id"], r)

    def _src(r):
        s = r.get("source") if isinstance(r, dict) else None
        return s if isinstance(s, dict) else {}

    old_ids = [r.get("id") for r in old_rt if isinstance(r, dict)]
    seen_ids = list(old_ids)

    for idx, r in enumerate(new_rt):
        name = (r.get("id") if isinstance(r, dict) else None) or ("#%d" % idx)
        if not isinstance(r, dict):
            inv.append(("recognition %s well formed" % name, z3.BoolVal(False)))
            continue
        amt = _num(r.get("amount"))
        inv.append(("recognition %s in action period %s" % (name, as_of_period),
                    z3.BoolVal(r.get("period") == as_of_period)))
        s = _src(r)
        st = s.get("type")
        inv.append(("recognition %s source type allowed" % name,
                    z3.BoolVal(st in ("milestone", "reversal"))))
        if st == "milestone":
            m = s.get("milestone")
            inv.append(("recognition %s milestone exists as of date" % name,
                        z3.BoolVal(m in active)))
            inv.append(("recognition %s only after written acceptance" % name,
                        z3.BoolVal(m in accepted)))
            if m in MILESTONES:
                inv.append(("recognition %s amount equals milestone fee" % name,
                            z3.BoolVal(False) if amt is None else
                            z3.IntVal(amt) == z3.IntVal(MILESTONES[m][0])))
        elif st == "reversal":
            tgt_id = s.get("reverses")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            ok_target = (tgt is not None and tgt_id in seen_ids
                         and _src(tgt).get("type") != "reversal")
            inv.append(("reversal %s references an earlier non-reversal line" % name,
                        z3.BoolVal(ok_target)))
            reason = s.get("reason")
            inv.append(("reversal %s has a stated reason" % name,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            tamt = _num(tgt.get("amount")) if isinstance(tgt, dict) else None
            inv.append(("reversal %s exactly negates reversed line" % name,
                        z3.BoolVal(False) if (amt is None or tamt is None) else
                        z3.IntVal(amt) == -z3.IntVal(tamt)))
        if isinstance(r.get("id"), str):
            seen_ids.append(r["id"])

    # each line reversed at most once
    rev_counts = {}
    for r in all_rt:
        s = _src(r)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_counts[s["reverses"]] = rev_counts.get(s["reverses"], 0) + 1
    inv.append(("no line reversed more than once",
                z3.BoolVal(all(c <= 1 for c in rev_counts.values()))))

    # net recognised per milestone
    rec = {m: [] for m in MILESTONES}
    other_rec = []

    def _milestone_of(r, depth=0):
        s = _src(r)
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            return m if m in MILESTONES else None
        if t == "reversal" and depth < 5:
            tgt = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if isinstance(tgt, dict):
                return _milestone_of(tgt, depth + 1)
        return None

    for r in all_rt:
        if not isinstance(r, dict):
            continue
        amt = _num(r.get("amount"))
        amt = 0 if amt is None else amt
        m = _milestone_of(r)
        if m is not None:
            rec[m].append(amt)
        else:
            other_rec.append(amt)

    for m, (fee, _) in MILESTONES.items():
        exp = fee if m in accepted else 0
        inv.append(("net revenue for %s matches acceptance status" % m,
                    _sum(rec[m]) == z3.IntVal(exp)))
    inv.append(("no net revenue outside milestones",
                _sum(other_rec) == z3.IntVal(0)))
    all_rec = [a for m in MILESTONES for a in rec[m]] + other_rec
    inv.append(("cumulative revenue within fixed fee",
                _sum(all_rec) <= z3.IntVal(fee_cap)))

    return {"invariants": inv, "unknown": unknown}
