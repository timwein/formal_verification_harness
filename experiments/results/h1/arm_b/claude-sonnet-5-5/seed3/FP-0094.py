import z3

EFFECTIVE = {"M1": "0000-00-00", "M2": "0000-00-00", "M3": "0000-00-00", "M4": "2026-08-26"}
AMOUNT = {"M1": 4000000, "M2": 9950000, "M3": 11950000, "M4": 4900000}
BASE_PRICE = 25900000
CO1_DATE = "2026-08-26"
CO1_ADD = 4900000


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # approvals known by as_of (earliest date)
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in AMOUNT and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    def eligible(m):
        return m in AMOUNT and m in appr and as_of >= EFFECTIVE[m]

    price = BASE_PRICE + (CO1_ADD if as_of >= CO1_DATE else 0)
    inv = []

    # Billing
    bad_bill = 0
    billed = {m: [] for m in AMOUNT}
    for be in bes:
        bdate = str((be or {}).get("date", ""))
        if bdate > as_of or not bdate:
            bad_bill += 1
        for it in (be or {}).get("items") or []:
            if it.get("category") != "Milestone":
                bad_bill += 1
                continue
            m = it.get("milestone")
            if m not in AMOUNT or not eligible(m):
                bad_bill += 1
                continue
            if bdate < appr[m]:
                bad_bill += 1
            if _i(it.get("amount")) != AMOUNT[m]:
                bad_bill += 1
            billed[m].append(_i(it.get("amount")))
    inv.append(("billing items valid (milestone accepted, effective, amount, date, category)",
                z3.IntVal(bad_bill) == 0))
    for m in AMOUNT:
        exp = AMOUNT[m] if eligible(m) else 0
        inv.append(("milestone %s billed exactly once when accepted" % m,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in billed[m]]) == exp))

    # Recognition
    byid = {}
    for r in recs:
        if isinstance(r, dict) and r.get("id") is not None:
            byid[r.get("id")] = r
    bad_rec = 0
    net = {m: [] for m in AMOUNT}
    allamts = []
    for r in recs:
        r = r if isinstance(r, dict) else {}
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"))
        allamts.append(amt)
        period = str(r.get("period", ""))
        if period > as_of[:7] or not period:
            bad_rec += 1
        if t == "milestone":
            m = src.get("milestone")
            if m not in AMOUNT or not eligible(m):
                bad_rec += 1
                continue
            if amt != AMOUNT[m] or period != appr[m][:7]:
                bad_rec += 1
            net[m].append(amt)
        elif t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or not reason or not str(reason).strip():
                bad_rec += 1
                continue
            tsrc = tgt.get("source") or {}
            if tsrc.get("type") != "milestone" or tsrc.get("milestone") not in AMOUNT:
                bad_rec += 1
                continue
            if amt != -_i(tgt.get("amount")):
                bad_rec += 1
            net[tsrc.get("milestone")].append(amt)
        else:
            bad_rec += 1
    inv.append(("recognition lines valid (type, milestone accepted, amount, period, reversal support)",
                z3.IntVal(bad_rec) == 0))
    for m in AMOUNT:
        exp = AMOUNT[m] if eligible(m) else 0
        inv.append(("milestone %s revenue net equals amount if accepted else zero" % m,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in net[m]]) == exp))
    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in allamts]) <= price))

    return {"invariants": inv, "unknown": []}
