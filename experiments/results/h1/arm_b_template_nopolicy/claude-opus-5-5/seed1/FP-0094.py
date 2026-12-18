import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) Data Warehouse Modernization
# Northlake Consulting Group, LLC -> Larkspur Medical Devices, Inc.
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Larkspur Medical Devices, Inc."
AGREEMENT_DATE = "2026-05-19"
TERM_START = "2026-05-25"
TERM_END = "2026-10-27"

BASE_FIXED_FEE = 25900000  # $259,000 in cents

BASE_MILESTONES = {
    "M1": 4000000,    # Solution Design Approval, target 2026-06-25
    "M2": 9950000,    # Configuration Complete, target 2026-08-14
    "M3": 11950000,   # Data Migration Dry Run Complete, target 2026-09-23
}

# Change Order No. 1: signed 2026-08-19, effective 2026-08-26
CO1_EFFECTIVE = "2026-08-26"
CO1_MILESTONES = {
    "M4": 4900000,    # Additional Integration: Payment Gateway, target 2026-09-25
}
CO1_FEE_INCREASE = 4900000  # $49,000

ALL_MILESTONES = dict(BASE_MILESTONES)
ALL_MILESTONES.update(CO1_MILESTONES)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _date_ord(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s).toordinal()
    except Exception:
        return None


def _period_idx(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y = int(s[:4])
        m = int(s[5:7])
        if not (1 <= m <= 12):
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _date_period_idx(s):
    try:
        d = datetime.date.fromisoformat(s)
        return d.year * 12 + (d.month - 1)
    except Exception:
        return None


def _to_int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _lst(v):
    return v if isinstance(v, list) else []


def _dct(v):
    return v if isinstance(v, dict) else {}


def _zsum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    eff_ord = _date_ord(CO1_EFFECTIVE)
    as_of = action.get("as_of")
    asof_ord = _date_ord(as_of)
    asof_period = _date_period_idx(as_of) if asof_ord is not None else None

    invariants.append(("valid as_of date", T if asof_ord is not None else F))
    if asof_ord is None:
        asof_ord = -1
        asof_period = -1

    co1_active = asof_ord >= eff_ord
    tp = BASE_FIXED_FEE + (CO1_FEE_INCREASE if co1_active else 0)

    def milestone_active_on(m, d_ord):
        if m in BASE_MILESTONES:
            return True
        if m in CO1_MILESTONES:
            return d_ord is not None and d_ord >= eff_ord
        return False

    # Acceptance (written approval) dated on/before as_of; earliest one counts.
    acc = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = _date_ord(a.get("actual_date"))
        if not isinstance(m, str) or m not in ALL_MILESTONES or d is None:
            continue
        if d > asof_ord:
            continue
        if m in CO1_MILESTONES:
            d = max(d, eff_ord)  # milestone exists only from CO effective date
            if d > asof_ord:
                continue
        if m not in acc or d < acc[m]:
            acc[m] = d

    def acc_period(m):
        if m not in acc:
            return None
        dd = datetime.date.fromordinal(acc[m])
        return dd.year * 12 + (dd.month - 1)

    post = _dct(action.get("post"))
    old_bes = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    new_bes = [_dct(b) for b in _lst(post.get("billing_events"))]
    old_rls = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rls = [_dct(r) for r in _lst(post.get("recognition"))]
    all_bes = old_bes + new_bes
    all_rls = old_rls + new_rls

    # ---------------- uniqueness ----------------
    be_ids = [b.get("id") for b in all_bes]
    ok = all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids)
    invariants.append(("billing event ids unique", T if ok else F))
    rl_ids = [r.get("id") for r in all_rls]
    ok = all(isinstance(i, str) and i for i in rl_ids) and len(set(rl_ids)) == len(rl_ids)
    invariants.append(("recognition line ids unique", T if ok else F))

    # ---------------- new billing events ----------------
    for b in new_bes:
        bid = str(b.get("id"))
        bd = _date_ord(b.get("date"))
        bp = _date_period_idx(b.get("date")) if bd is not None else None
        if bd is None:
            invariants.append((f"{bid}: valid date", F))
            bd = -1
        else:
            invariants.append((f"{bid}: dated on/before as_of",
                               z3.IntVal(bd) <= z3.IntVal(asof_ord)))
            invariants.append((f"{bid}: dated in action month",
                               z3.IntVal(bp) == z3.IntVal(asof_period)))
        items = b.get("items")
        if not isinstance(items, list) or len(items) == 0:
            invariants.append((f"{bid}: has items", F))
            continue
        for k, it in enumerate(items):
            it = _dct(it)
            tag = f"{bid} item {k}"
            cat = it.get("category")
            if cat != "Milestone":
                invariants.append((f"{tag}: only milestone billing allowed (got {cat})", F))
                continue
            m = it.get("milestone")
            if not isinstance(m, str) or m not in ALL_MILESTONES:
                invariants.append((f"{tag}: unknown milestone {m}", F))
                continue
            if not milestone_active_on(m, bd):
                invariants.append((f"{tag}: {m} not in contract before CO1 effective date",
                                   z3.IntVal(bd) >= z3.IntVal(eff_ord)))
                continue
            amt = _to_int(it.get("amount"))
            if amt is None:
                invariants.append((f"{tag}: amount must be integer cents", F))
            else:
                invariants.append((f"{tag}: {m} billed at contract amount",
                                   z3.IntVal(amt) == z3.IntVal(ALL_MILESTONES[m])))
            if m not in acc:
                invariants.append((f"{tag}: {m} billed only after written acceptance", F))
            else:
                invariants.append((f"{tag}: {m} billed on/after acceptance",
                                   z3.IntVal(acc[m]) <= z3.IntVal(bd)))

    # ---------------- billing aggregates ----------------
    billed_count = {m: 0 for m in ALL_MILESTONES}
    billed_amounts = []
    for b in all_bes:
        for it in _lst(b.get("items")):
            it = _dct(it)
            a = _to_int(it.get("amount"))
            if a is not None:
                billed_amounts.append(a)
            if it.get("category") == "Milestone" and it.get("milestone") in billed_count:
                billed_count[it.get("milestone")] += 1
    for m in ALL_MILESTONES:
        invariants.append((f"{m} billed at most once",
                           z3.IntVal(billed_count[m]) <= z3.IntVal(1)))
    invariants.append(("total billed within fixed fee",
                       _zsum(billed_amounts) <= z3.IntVal(tp)))

    # ---------------- recognition lines ----------------
    rl_by_id = {}
    for r in all_rls:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rl_by_id:
            rl_by_id[rid] = r
    new_ids = set(r.get("id") for r in new_rls if isinstance(r.get("id"), str))

    for r in new_rls:
        rid = str(r.get("id"))
        src = _dct(r.get("source"))
        st = src.get("type")
        rp = _period_idx(r.get("period"))
        amt = _to_int(r.get("amount"))
        if rp is None:
            invariants.append((f"{rid}: valid period", F))
            rp = -1
        else:
            invariants.append((f"{rid}: period is action month",
                               z3.IntVal(rp) == z3.IntVal(asof_period)))
        if amt is None:
            invariants.append((f"{rid}: amount must be integer cents", F))
            continue
        if st == "milestone":
            m = src.get("milestone")
            if not isinstance(m, str) or m not in ALL_MILESTONES:
                invariants.append((f"{rid}: unknown milestone {m}", F))
                continue
            if not milestone_active_on(m, asof_ord):
                invariants.append((f"{rid}: {m} not in contract before CO1 effective date", F))
                continue
            invariants.append((f"{rid}: {m} recognised at contract amount",
                               z3.IntVal(amt) == z3.IntVal(ALL_MILESTONES[m])))
            if m not in acc:
                invariants.append((f"{rid}: {m} recognised only after written acceptance", F))
            else:
                invariants.append((f"{rid}: {m} recognised in or after acceptance month",
                                   z3.IntVal(acc_period(m)) <= z3.IntVal(rp)))
        elif st == "reversal":
            tgt = src.get("reverses")
            reason = src.get("reason")
            invariants.append((f"{rid}: reversal has a reason",
                               T if isinstance(reason, str) and reason.strip() else F))
            if not isinstance(tgt, str) or tgt not in rl_by_id or tgt == r.get("id"):
                invariants.append((f"{rid}: reversal references an existing line", F))
                continue
            t = rl_by_id[tgt]
            tsrc = _dct(t.get("source"))
            if tsrc.get("type") != "milestone":
                invariants.append((f"{rid}: reversal must target a milestone line", F))
                continue
            tamt = _to_int(t.get("amount"))
            if tamt is None:
                invariants.append((f"{rid}: reversed line has integer amount", F))
                continue
            invariants.append((f"{rid}: reversal amount negates reversed line",
                               z3.IntVal(amt) == z3.IntVal(-tamt)))
            invariants.append((f"{rid}: reversal is negative",
                               z3.IntVal(amt) < z3.IntVal(0)))
        else:
            invariants.append((f"{rid}: source type {st} not allowed on this contract", F))

    # each line reversed at most once
    rev_count = {}
    for r in all_rls:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                rev_count[t] = rev_count.get(t, 0) + 1
    for t, c in rev_count.items():
        if c > 1:
            invariants.append((f"line {t} reversed at most once", z3.IntVal(c) <= z3.IntVal(1)))

    # ---------------- net recognition per milestone ----------------
    net = {m: [] for m in ALL_MILESTONES}
    all_amounts = []
    for r in all_rls:
        a = _to_int(r.get("amount"))
        if a is None:
            continue
        all_amounts.append(a)
        src = _dct(r.get("source"))
        st = src.get("type")
        if st == "milestone" and src.get("milestone") in net:
            net[src.get("milestone")].append(a)
        elif st == "reversal":
            t = rl_by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if t is not None:
                tsrc = _dct(t.get("source"))
                if tsrc.get("type") == "milestone" and tsrc.get("milestone") in net:
                    net[tsrc.get("milestone")].append(a)

    for m, cap in ALL_MILESTONES.items():
        s = _zsum(net[m])
        invariants.append((f"{m} net revenue within milestone amount",
                           z3.And(s >= z3.IntVal(0), s <= z3.IntVal(cap))))
    invariants.append(("cumulative revenue within transaction price",
                       _zsum(all_amounts) <= z3.IntVal(tp)))

    # ---------------- completeness (omissions) ----------------
    for m in ALL_MILESTONES:
        if m in acc and milestone_active_on(m, asof_ord):
            invariants.append((f"{m} accepted: revenue recognised by period end",
                               _zsum(net[m]) == z3.IntVal(ALL_MILESTONES[m])))
            invariants.append((f"{m} accepted: invoiced by period end",
                               z3.IntVal(billed_count[m]) == z3.IntVal(1)))

    return {"invariants": invariants, "unknown": unknown}
