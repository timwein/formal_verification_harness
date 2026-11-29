import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) "Billing System Replacement"
# Provider: Sablewood Analytics, Inc.   Client: Larkspur Medical Devices, Inc.
# Agreement date 2025-08-22. Term 2025-09-01 .. 2026-02-03. No change orders.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Larkspur Medical Devices, Inc."
AGREEMENT_DATE = "2025-08-22"
TERM_START = "2025-09-01"
TERM_END = "2026-02-03"

TOTAL_FIXED_FEE = 39600000  # $396,000 in cents

MILESTONES = {
    "M1": {"desc": "Solution Design Approval", "target": "2025-10-06", "amount": 10800000},
    "M2": {"desc": "Configuration Complete", "target": "2025-10-29", "amount": 9000000},
    "M3": {"desc": "System Integration Testing Complete", "target": "2025-11-26", "amount": 9000000},
    "M4": {"desc": "Production Go-Live", "target": "2026-01-16", "amount": 10800000},
}

CHANGE_ORDERS = []  # none


# ---------------------------------------------------------------------------
# Helpers (never raise)
# ---------------------------------------------------------------------------
def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _period_ok(p):
    try:
        if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
            return False
        y, m = int(p[:4]), int(p[5:])
        return 1 <= m <= 12 and y > 0
    except Exception:
        return False


def _iv(x):
    return z3.IntVal(x if _is_int(x) else 0)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of_s = action.get("as_of")
    as_of = _d(as_of_s)
    inv.append(("action as_of is a valid date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_period = as_of.isoformat()[:7]
    as_of_ord = as_of.toordinal()

    # ---------------- approvals on or before as_of (earliest per milestone)
    approval = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        ad = _d(a.get("actual_date"))
        if m in MILESTONES and ad is not None and ad <= as_of:
            if m not in approval or ad < approval[m]:
                approval[m] = ad

    old_be = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_be = [_dct(e) for e in _lst(post.get("billing_events"))]
    old_rt = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rt = [_dct(r) for r in _lst(post.get("recognition"))]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # ---------------- unique ids
    be_ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids present and unique",
                z3.BoolVal(all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids))))
    rt_ids = [r.get("id") for r in all_rt]
    inv.append(("recognition ids present and unique",
                z3.BoolVal(all(isinstance(i, str) and i for i in rt_ids) and len(set(rt_ids)) == len(rt_ids))))

    # ---------------- new billing events
    for e in new_be:
        eid = str(e.get("id"))
        ed = _d(e.get("date"))
        inv.append((f"{eid}: valid date not after as_of {as_of_s}",
                    z3.BoolVal(ed is not None) if ed is None else
                    z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of_ord)))
        items = e.get("items")
        inv.append((f"{eid}: has items", z3.BoolVal(isinstance(items, list) and len(items) > 0)))
        for k, it in enumerate(_lst(items)):
            it = _dct(it)
            cat = it.get("category")
            tag = f"{eid} item {k}"
            if cat != "Milestone":
                inv.append((f"{tag}: only Milestone billing allowed under fixed-fee SOW (got {cat})", F))
                continue
            m = it.get("milestone")
            if m not in MILESTONES:
                inv.append((f"{tag}: unknown milestone {m}", F))
                continue
            amt = it.get("amount")
            inv.append((f"{tag}: {m} amount equals contract amount {MILESTONES[m]['amount']}",
                        z3.And(z3.BoolVal(_is_int(amt)), _iv(amt) == z3.IntVal(MILESTONES[m]["amount"]))))
            if m in approval and ed is not None:
                inv.append((f"{tag}: {m} billed on/after written acceptance",
                            z3.IntVal(approval[m].toordinal()) <= z3.IntVal(ed.toordinal())))
            else:
                inv.append((f"{tag}: {m} billed without written acceptance by billing date", F))

    # ---------------- per-milestone billing totals (whole ledger)
    billed = {m: [] for m in MILESTONES}
    total_billed = []
    for e in all_be:
        for it in _lst(e.get("items")):
            it = _dct(it)
            amt = it.get("amount")
            total_billed.append(_iv(amt))
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                billed[it["milestone"]].append(_iv(amt))
    for m, info in MILESTONES.items():
        cnt = len(billed[m])
        inv.append((f"{m} billed at most once", z3.IntVal(cnt) <= z3.IntVal(1)))
        s = z3.Sum(billed[m]) if billed[m] else z3.IntVal(0)
        inv.append((f"{m} cumulative billing <= {info['amount']}", s <= z3.IntVal(info["amount"])))
        if m in approval:
            inv.append((f"{m} accepted {approval[m].isoformat()} must be billed",
                        s == z3.IntVal(info["amount"])))
    tb = z3.Sum(total_billed) if total_billed else z3.IntVal(0)
    inv.append(("cumulative billing <= fixed fee 39600000", tb <= z3.IntVal(TOTAL_FIXED_FEE)))

    # ---------------- recognition lines
    by_id = {}
    for r in all_rt:
        if isinstance(r.get("id"), str):
            by_id.setdefault(r["id"], r)

    for r in new_rt:
        rid = str(r.get("id"))
        src = _dct(r.get("source"))
        st = src.get("type")
        amt = r.get("amount")
        per = r.get("period")
        inv.append((f"{rid}: period is action month {as_of_period}",
                    z3.BoolVal(_period_ok(per) and per == as_of_period)))
        inv.append((f"{rid}: integer amount", z3.BoolVal(_is_int(amt))))
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                inv.append((f"{rid}: unknown milestone {m}", F))
                continue
            inv.append((f"{rid}: {m} revenue equals {MILESTONES[m]['amount']}",
                        _iv(amt) == z3.IntVal(MILESTONES[m]["amount"])))
            if m in approval:
                inv.append((f"{rid}: {m} recognised on/after written acceptance",
                            z3.IntVal(approval[m].toordinal()) <= z3.IntVal(as_of_ord)))
            else:
                inv.append((f"{rid}: {m} recognised without written acceptance", F))
        elif st == "reversal":
            tgt_id = src.get("reverses")
            reason = src.get("reason")
            inv.append((f"{rid}: reversal has reason",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is None or tgt is r or _dct(tgt.get("source")).get("type") == "reversal":
                inv.append((f"{rid}: reverses an existing non-reversal line", F))
                continue
            tamt = tgt.get("amount")
            inv.append((f"{rid}: reversal negates {tgt_id} exactly",
                        z3.And(_iv(amt) < z3.IntVal(0), _iv(amt) + _iv(tamt) == z3.IntVal(0))))
        else:
            inv.append((f"{rid}: recognition source type {st} not allowed under this contract", F))

    # each line reversed at most once
    rev_targets = [(_dct(r.get("source")).get("reverses")) for r in all_rt
                   if _dct(r.get("source")).get("type") == "reversal"]
    rt_hashable = [t for t in rev_targets if isinstance(t, str)]
    inv.append(("no line reversed more than once",
                z3.BoolVal(len(rt_hashable) == len(rev_targets) and len(set(rt_hashable)) == len(rt_hashable))))

    # net recognition per milestone
    net = {m: [] for m in MILESTONES}
    total_rev = []
    for r in all_rt:
        src = _dct(r.get("source"))
        amt = _iv(r.get("amount"))
        total_rev.append(amt)
        st = src.get("type")
        if st == "milestone" and src.get("milestone") in MILESTONES:
            net[src["milestone"]].append(amt)
        elif st == "reversal":
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if tgt is not None:
                ts = _dct(tgt.get("source"))
                if ts.get("type") == "milestone" and ts.get("milestone") in MILESTONES:
                    net[ts["milestone"]].append(amt)
    for m, info in MILESTONES.items():
        s = z3.Sum(net[m]) if net[m] else z3.IntVal(0)
        A = z3.IntVal(info["amount"])
        if m in approval:
            inv.append((f"{m} accepted {approval[m].isoformat()}: net revenue equals {info['amount']}", s == A))
        else:
            inv.append((f"{m} not accepted by as_of: net revenue is zero", s == z3.IntVal(0)))
    tr = z3.Sum(total_rev) if total_rev else z3.IntVal(0)
    inv.append(("cumulative revenue <= fixed fee 39600000", tr <= z3.IntVal(TOTAL_FIXED_FEE)))
    inv.append(("cumulative revenue >= 0", tr >= z3.IntVal(0)))

    return {"invariants": inv, "unknown": unknown}
