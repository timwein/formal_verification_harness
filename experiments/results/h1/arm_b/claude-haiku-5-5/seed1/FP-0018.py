import z3
import datetime

# ---- Contract figures (cents) -------------------------------------------
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)
CO1_EFFECTIVE = datetime.date(2026, 7, 1)

# milestone: (contract amount in cents, date from which it is part of the contract)
MILESTONES = {
    "M1": (15000000, TERM_START),   # $150,000 System Integration Testing Complete
    "M2": (10000000, TERM_START),   # $100,000 Production Go-Live
    "M3": (7500000, TERM_START),    # $75,000 Hypercare Complete
    "M4": (5400000, CO1_EFFECTIVE), # $54,000 Mobile Access Enablement (Change Order No. 1)
}

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.date.fromisoformat(s + "-01")
        return (d.year, d.month)
    except Exception:
        return None


def _amt(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _and(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    A = action if isinstance(action, dict) else {}
    P = A.get("post") if isinstance(A.get("post"), dict) else {}
    as_of = _date(A.get("as_of"))
    if as_of is None:
        return {"invariants": [("action date is valid", z3.BoolVal(False))],
                "unknown": []}
    as_of_m = (as_of.year, as_of.month)
    well = []

    # ---- approvals known at as_of ---------------------------------------
    approvals = {}  # milestone -> sorted list of dates <= as_of
    for a in (H.get("approvals") or []):
        if not isinstance(a, dict):
            well.append(False)
            continue
        d = _date(a.get("actual_date"))
        m = a.get("milestone")
        if d is not None and d <= as_of:
            approvals.setdefault(m, []).append(d)
    for m in approvals:
        approvals[m].sort()

    def approved_by(m, d):
        return any(x <= d for x in approvals.get(m, []))

    def first_approval(m):
        lst = approvals.get(m, [])
        return lst[0] if lst else None

    def approved_in_contract(m):
        c = MILESTONES.get(m)
        f = first_approval(m)
        return c is not None and f is not None and f >= c[1]

    # ---- flatten billing items and recognition lines --------------------
    def items_of(events, is_post):
        out = []
        if events is None:
            return out
        if not isinstance(events, list):
            well.append(False)
            return out
        for ev in events:
            if not isinstance(ev, dict):
                well.append(False)
                continue
            d = _date(ev.get("date"))
            its = ev.get("items")
            if not isinstance(its, list):
                well.append(False)
                continue
            for it in its:
                if not isinstance(it, dict):
                    well.append(False)
                    continue
                out.append({"date": d, "it": it, "post": is_post})
        return out

    def lines_of(recs, is_post):
        out = []
        if recs is None:
            return out
        if not isinstance(recs, list):
            well.append(False)
            return out
        for ln in recs:
            if not isinstance(ln, dict):
                well.append(False)
                continue
            src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
            out.append({"id": ln.get("id"), "period": _period(ln.get("period")),
                        "amount": _amt(ln.get("amount")), "src": src,
                        "post": is_post, "raw_amount": ln.get("amount")})
            if not isinstance(ln.get("source"), dict):
                well.append(False)
        return out

    bill_all = items_of(L.get("billing_events"), False) + items_of(P.get("billing_events"), True)
    bill_post = [x for x in bill_all if x["post"]]
    rec_all = lines_of(L.get("recognition"), False) + lines_of(P.get("recognition"), True)
    rec_post = [x for x in rec_all if x["post"]]
    ledger_rec_by_id = {}
    for x in lines_of(L.get("recognition"), False):
        if x["id"] is not None:
            ledger_rec_by_id[x["id"]] = x

    def bill_amt(x):
        return _amt(x["it"].get("amount"))

    price = 0
    for m, (amt, start) in MILESTONES.items():
        if start <= as_of:
            price += amt
    price_expr = z3.IntVal(price)

    inv = []

    # 0. well-formed input
    inv.append(("entries are well-formed records with integer amounts",
                z3.BoolVal(all(well)
                           and all(bill_amt(x) is not None or x["it"].get("amount") is None
                                   for x in bill_post)
                           and all(x["amount"] is not None for x in rec_post))))

    # 1. dated on or before as_of
    conds = []
    for x in bill_post:
        conds.append(z3.BoolVal(x["date"] is not None and x["date"] <= as_of))
    for x in rec_post:
        conds.append(z3.BoolVal(x["period"] is not None and x["period"] <= as_of_m))
    inv.append(("postings dated on or before as_of", _and(conds)))

    # 2. billing categories allowed by this contract
    conds = [z3.BoolVal(x["it"].get("category") in ALLOWED_BILLING_CATEGORIES)
             for x in bill_post]
    inv.append(("billing limited to fixed milestone fees", _and(conds)))

    # 3. milestone billing: contract milestone, contract amount, accepted, not before milestone start
    conds = []
    for x in bill_post:
        if x["it"].get("category") != "Milestone":
            continue
        m = x["it"].get("milestone")
        c = MILESTONES.get(m)
        d = x["date"]
        if c is None or d is None:
            conds.append(z3.BoolVal(False))
            continue
        conds.append(z3.And(
            _eq(bill_amt(x), c[0]),
            z3.BoolVal(d >= c[1]),
            z3.BoolVal(approved_by(m, d)),
        ))
    inv.append(("milestone billed at contract amount after written acceptance", _and(conds)))

    # 4. each milestone billed at most once
    conds = []
    for m in MILESTONES:
        cnt = sum(1 for x in bill_all
                  if x["it"].get("category") == "Milestone" and x["it"].get("milestone") == m)
        conds.append(z3.IntVal(cnt) <= z3.IntVal(1))
    inv.append(("each milestone billed at most once", _and(conds)))

    # 5. recognition sources allowed
    conds = [z3.BoolVal(x["src"].get("type") in ALLOWED_RECOGNITION_SOURCES) for x in rec_post]
    inv.append(("recognition limited to milestone revenue and reversals", _and(conds)))

    # 6. milestone revenue at contract amount, in the month of acceptance, after acceptance
    conds = []
    for x in rec_post:
        if x["src"].get("type") != "milestone":
            continue
        m = x["src"].get("milestone")
        c = MILESTONES.get(m)
        f = first_approval(m)
        if c is None or f is None or f < c[1]:
            conds.append(z3.BoolVal(False))
            continue
        conds.append(z3.And(
            _eq(x["amount"], c[0]),
            z3.BoolVal(x["period"] == (f.year, f.month)),
        ))
    inv.append(("milestone revenue at contract amount in month of acceptance", _and(conds)))

    # 7. each milestone recognised at most once (positive lines)
    conds = []
    for m in MILESTONES:
        cnt = sum(1 for x in rec_all
                  if x["src"].get("type") == "milestone" and x["src"].get("milestone") == m
                  and x["amount"] is not None and x["amount"] > 0)
        conds.append(z3.IntVal(cnt) <= z3.IntVal(1))
    inv.append(("each milestone recognised at most once", _and(conds)))

    # 8. reversals: explicit, reverse a posted ledger line exactly, once, with a reason
    conds = []
    for x in rec_post:
        if x["src"].get("type") != "reversal":
            continue
        tgt = ledger_rec_by_id.get(x["src"].get("reverses"))
        reason = x["src"].get("reason")
        n_rev = sum(1 for y in rec_all
                    if y["src"].get("type") == "reversal"
                    and y["src"].get("reverses") == x["src"].get("reverses"))
        if tgt is None or tgt["amount"] is None or x["amount"] is None:
            conds.append(z3.BoolVal(False))
            continue
        conds.append(z3.And(
            _eq(x["amount"], -tgt["amount"]),
            z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
            z3.IntVal(n_rev) <= z3.IntVal(1),
        ))
    inv.append(("reversals undo a posted line exactly, once, with a reason", _and(conds)))

    # 9. completeness: approved milestones fully recognised, unapproved ones not at all
    conds = []
    for m, (amt, start) in MILESTONES.items():
        net = 0
        for y in rec_all:
            if y["amount"] is None:
                continue
            if y["src"].get("type") == "milestone" and y["src"].get("milestone") == m:
                net += y["amount"]
        milestone_ids = {y["id"]: y for y in rec_all
                         if y["src"].get("type") == "milestone"
                         and y["src"].get("milestone") == m and y["id"] is not None}
        for y in rec_all:
            if y["src"].get("type") == "reversal" and y["amount"] is not None \
                    and y["src"].get("reverses") in milestone_ids:
                net += y["amount"]
        expected = amt if approved_in_contract(m) else 0
        conds.append(z3.IntVal(net) == z3.IntVal(expected))
    inv.append(("approved milestones fully recognised; unapproved not recognised", _and(conds)))

    # 10. cumulative recognition within transaction price
    total_rec = sum(y["amount"] for y in rec_all if y["amount"] is not None)
    inv.append(("cumulative recognition within transaction price",
                z3.IntVal(total_rec) <= price_expr))

    # 11. cumulative billing within transaction price
    total_bill = sum(bill_amt(x) for x in bill_all if bill_amt(x) is not None)
    inv.append(("cumulative billing within transaction price",
                z3.IntVal(total_bill) <= price_expr))

    return {"invariants": inv, "unknown": []}
