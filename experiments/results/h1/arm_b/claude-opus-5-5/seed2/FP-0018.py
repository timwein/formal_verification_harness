import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Data Warehouse Modernization
# Provider: Northlake Consulting Group, LLC
# Client:   Orchard Valley Health System
# Agreement date 2026-05-04. Term 2026-05-25 to 2026-10-16.
# CO1 signed 2026-06-26, effective 2026-07-01: adds M4 ($54,000) and raises
# the fixed fee by $54,000.
# ---------------------------------------------------------------------------
CONTRACT_PROVIDER = "Northlake Consulting Group, LLC"
CONTRACT_CLIENT = "Orchard Valley Health System"
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)

BASE_FIXED_FEE = 32500000          # $325,000.00
CO1_EFFECTIVE = datetime.date(2026, 7, 1)
CO1_FEE_INCREASE = 5400000         # $54,000.00

# milestone -> (amount in cents, effective date or None)
MILESTONES = {
    "M1": (15000000, None),            # System Integration Testing Complete
    "M2": (10000000, None),            # Production Go-Live
    "M3": (7500000, None),             # Hypercare Complete
    "M4": (5400000, CO1_EFFECTIVE),    # Mobile Access Enablement (CO1)
}


def _pd(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _active(m, asof):
    if m not in MILESTONES:
        return False
    eff = MILESTONES[m][1]
    return eff is None or asof >= eff


def _price(asof):
    p = BASE_FIXED_FEE
    if asof >= CO1_EFFECTIVE:
        p += CO1_FEE_INCREASE
    return p


def _approval_date(history, m, asof):
    if m not in MILESTONES:
        return None
    eff = MILESTONES[m][1]
    best = None
    for a in (history.get("approvals") or []):
        if not isinstance(a, dict) or a.get("milestone") != m:
            continue
        d = _pd(a.get("actual_date"))
        if d is None or d > asof:
            continue
        if eff is not None and d < eff:
            continue  # milestone did not exist before the change order
        if best is None or d < best:
            best = d
    return best


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _inner(history, ledger, action):
    inv = []
    unknown = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") or {}
    if not isinstance(post, dict):
        post = {}

    asof = _pd(action.get("as_of"))
    if asof is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    asof_month = _month(asof)
    price = _price(asof)

    old_be = [b for b in (ledger.get("billing_events") or [])]
    new_be = [b for b in (post.get("billing_events") or [])]
    old_rt = [r for r in (ledger.get("recognition") or [])]
    new_rt = [r for r in (post.get("recognition") or [])]

    approvals = {m: _approval_date(history, m, asof) for m in MILESTONES}

    def expected(m):
        if _active(m, asof) and approvals[m] is not None:
            return MILESTONES[m][0]
        return 0

    # ---------------- structure / duplicates ----------------
    all_be = old_be + new_be
    all_rt = old_rt + new_rt
    ok = all(isinstance(b, dict) for b in all_be) and all(isinstance(r, dict) for r in all_rt)
    inv.append(("well-formed records", z3.BoolVal(ok)))
    all_be = [b for b in all_be if isinstance(b, dict)]
    all_rt = [r for r in all_rt if isinstance(r, dict)]
    new_be = [b for b in new_be if isinstance(b, dict)]
    new_rt = [r for r in new_rt if isinstance(r, dict)]

    be_ids = [b.get("id") for b in all_be]
    inv.append(("unique billing event ids",
                z3.BoolVal(len(be_ids) == len(set(map(str, be_ids))) and None not in be_ids)))
    rt_ids = [r.get("id") for r in all_rt]
    inv.append(("unique recognition ids",
                z3.BoolVal(len(rt_ids) == len(set(map(str, rt_ids))) and None not in rt_ids)))

    # ---------------- new billing events ----------------
    billed = {m: [] for m in MILESTONES}
    for b in all_be:
        items = b.get("items") or []
        if not isinstance(items, list):
            items = []
        for it in items:
            if isinstance(it, dict) and it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                a = _int(it.get("amount"))
                billed[it.get("milestone")].append(a if a is not None else 0)

    for b in new_be:
        bid = str(b.get("id"))
        bd = _pd(b.get("date"))
        inv.append(("billing date in action month %s" % bid,
                    z3.BoolVal(bd is not None and bd <= asof and _month(bd) == asof_month)))
        items = b.get("items")
        if not isinstance(items, list):
            inv.append(("billing items list %s" % bid, F))
            continue
        for i, it in enumerate(items):
            tag = "%s#%d" % (bid, i)
            if not isinstance(it, dict) or it.get("category") != "Milestone":
                inv.append(("only milestone billing allowed %s" % tag, F))
                continue
            m = it.get("milestone")
            if m not in MILESTONES or not _active(m, asof):
                inv.append(("billed milestone exists in contract %s" % tag, F))
                continue
            amt = _int(it.get("amount"))
            inv.append(("billed milestone amount %s" % tag,
                        z3.IntVal(amt if amt is not None else -1) == z3.IntVal(MILESTONES[m][0])))
            ad = approvals[m]
            inv.append(("milestone billed only after written acceptance %s" % tag,
                        z3.BoolVal(ad is not None and bd is not None and ad <= bd)))

    for m in MILESTONES:
        total = z3.Sum([z3.IntVal(x) for x in billed[m]]) if billed[m] else z3.IntVal(0)
        inv.append(("milestone %s billed once at contract amount when accepted" % m,
                    z3.And(z3.IntVal(len(billed[m])) == z3.IntVal(1 if expected(m) else 0),
                           total == z3.IntVal(expected(m)))))

    all_billed = [x for m in MILESTONES for x in billed[m]]
    inv.append(("cumulative billing within fixed fee",
                (z3.Sum([z3.IntVal(x) for x in all_billed]) if all_billed else z3.IntVal(0))
                <= z3.IntVal(price)))

    # ---------------- recognition ----------------
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if rid is not None and str(rid) not in by_id:
            by_id[str(rid)] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def line_milestone(r, depth=0):
        s = src(r)
        if s.get("type") == "milestone":
            return s.get("milestone")
        if s.get("type") == "reversal" and depth < 20:
            t = by_id.get(str(s.get("reverses")))
            if t is not None:
                return line_milestone(t, depth + 1)
        return None

    reversed_count = {}
    for r in all_rt:
        s = src(r)
        if s.get("type") == "reversal":
            k = str(s.get("reverses"))
            reversed_count[k] = reversed_count.get(k, 0) + 1
    inv.append(("no line reversed more than once",
                z3.BoolVal(all(v <= 1 for v in reversed_count.values()))))

    new_ids = set(str(r.get("id")) for r in new_rt)
    for r in new_rt:
        rid = str(r.get("id"))
        s = src(r)
        t = s.get("type")
        amt = _int(r.get("amount"))
        period = r.get("period")
        if t == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES or not _active(m, asof):
                inv.append(("recognised milestone exists in contract %s" % rid, F))
                continue
            ad = approvals[m]
            inv.append(("milestone revenue only on written acceptance %s" % rid,
                        z3.BoolVal(ad is not None)))
            inv.append(("milestone revenue in acceptance month %s" % rid,
                        z3.BoolVal(ad is not None and period == _month(ad) and period <= asof_month)))
            inv.append(("milestone revenue amount %s" % rid,
                        z3.IntVal(amt if amt is not None else -1) == z3.IntVal(MILESTONES[m][0])))
        elif t == "reversal":
            tgt = by_id.get(str(s.get("reverses")))
            valid = (tgt is not None and str(tgt.get("id")) != rid
                     and src(tgt).get("type") != "reversal"
                     and _int(tgt.get("amount")) is not None and amt is not None
                     and amt == -_int(tgt.get("amount")) and amt < 0
                     and bool(s.get("reason")) and period == asof_month)
            inv.append(("reversal explicit, supported and exact %s" % rid, z3.BoolVal(valid)))
        else:
            inv.append(("recognition source allowed by contract %s" % rid, F))

    net = {m: [] for m in MILESTONES}
    total_lines = []
    for r in all_rt:
        a = _int(r.get("amount"))
        a = a if a is not None else 0
        total_lines.append(a)
        m = line_milestone(r)
        if m in net:
            net[m].append(a)
    for m in MILESTONES:
        s_ = z3.Sum([z3.IntVal(x) for x in net[m]]) if net[m] else z3.IntVal(0)
        inv.append(("milestone %s revenue recognised once in full when accepted" % m,
                    s_ == z3.IntVal(expected(m))))
    inv.append(("cumulative revenue within transaction price",
                (z3.Sum([z3.IntVal(x) for x in total_lines]) if total_lines else z3.IntVal(0))
                <= z3.IntVal(price)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _inner(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
