import z3

EFFECTIVE_M4 = "2026-07-01"
MS = {
    "M1": (15000000, "0000-00-00"),
    "M2": (10000000, "0000-00-00"),
    "M3": (7500000, "0000-00-00"),
    "M4": (5400000, EFFECTIVE_M4),
}


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # effective approval dates (only facts on or before as_of, and milestone in force)
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in MS and d and d <= as_of:
            d = max(d, MS[m][1]) if MS[m][1] > "1" else d
            if m not in appr or d < appr[m]:
                appr[m] = d
    inforce = {m: as_of >= MS[m][1] for m in MS}
    for m in list(appr):
        if not inforce[m]:
            del appr[m]

    bad_bill = []   # python-evaluated structural violations
    bad_rec = []
    billed = {m: [] for m in MS}
    rec = {m: [] for m in MS}
    for be in bes:
        bdate = _s(be.get("date"))
        for it in be.get("items") or []:
            m = it.get("milestone")
            if it.get("category") != "Milestone" or m not in MS:
                bad_bill.append("item not allowed")
                continue
            amt = _i(it.get("amount"))
            billed[m].append(amt)
            if amt != MS[m][0]:
                bad_bill.append("amount")
            if m not in appr or not inforce[m]:
                bad_bill.append("not accepted")
            elif bdate < appr[m] or bdate > as_of or bdate < MS[m][1]:
                bad_bill.append("date")
    for r in recs:
        src = r.get("source") or {}
        m = src.get("milestone")
        if src.get("type") != "milestone" or m not in MS:
            bad_rec.append("source not allowed")
            continue
        amt = _i(r.get("amount"))
        rec[m].append(amt)
        if amt != MS[m][0]:
            bad_rec.append("amount")
        if m not in appr:
            bad_rec.append("not accepted")
        else:
            p = _s(r.get("period"))
            if p != appr[m][:7] or p > as_of[:7]:
                bad_rec.append("period")

    inv = []
    inv.append(("billing items valid", z3.BoolVal(len(bad_bill) == 0)))
    inv.append(("recognition lines valid", z3.BoolVal(len(bad_rec) == 0)))
    for m in sorted(MS):
        amt = MS[m][0]
        target = amt if m in appr else 0
        bsum = z3.Sum([z3.IntVal(x) for x in billed[m]]) if billed[m] else z3.IntVal(0)
        rsum = z3.Sum([z3.IntVal(x) for x in rec[m]]) if rec[m] else z3.IntVal(0)
        inv.append((m + " billed exactly once when accepted", bsum == z3.IntVal(target)))
        inv.append((m + " revenue exactly once when accepted", rsum == z3.IntVal(target)))
    price = sum(MS[m][0] for m in MS if inforce[m])
    allrec = [x for m in MS for x in rec[m]]
    allbill = [x for m in MS for x in billed[m]]
    inv.append(("revenue within transaction price",
                (z3.Sum([z3.IntVal(x) for x in allrec]) if allrec else z3.IntVal(0)) <= z3.IntVal(price)))
    inv.append(("billing within transaction price",
                (z3.Sum([z3.IntVal(x) for x in allbill]) if allbill else z3.IntVal(0)) <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
