import z3

MS = {"M1": 15000000, "M2": 10000000, "M3": 7500000, "M4": 5400000}
EFF = {"M1": "2026-05-25", "M2": "2026-05-25", "M3": "2026-05-25", "M4": "2026-07-01"}
BASE_PRICE = 32500000
CO_PRICE = 37900000
CO_DATE = "2026-07-01"


def _i(v):
    try:
        return int(v)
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

    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d <= as_of and as_of >= EFF[m]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    bad_kind = False
    bad_date = False
    bad_item_amt = False
    billed = {m: 0 for m in MS}
    recog = {m: 0 for m in MS}
    for be in bes:
        bd = str(be.get("date", ""))
        for it in be.get("items") or []:
            if it.get("category") != "Milestone" or it.get("milestone") not in MS:
                bad_kind = True
                continue
            m = it["milestone"]
            billed[m] += _i(it.get("amount"))
            if _i(it.get("amount")) != MS[m]:
                bad_item_amt = True
            if m not in appr or bd < appr[m] or bd > as_of:
                bad_date = True
    for r in recs:
        src = r.get("source") or {}
        if src.get("type") != "milestone" or src.get("milestone") not in MS:
            bad_kind = True
            continue
        m = src["milestone"]
        recog[m] += _i(r.get("amount"))
        if _i(r.get("amount")) != MS[m]:
            bad_item_amt = True
        per = str(r.get("period", ""))
        if m not in appr or per < appr[m][:7] or per > as_of[:7]:
            bad_date = True

    inv = []
    inv.append(("only milestone postings allowed", z3.BoolVal(not bad_kind)))
    inv.append(("each posting equals contract milestone amount", z3.BoolVal(not bad_item_amt)))
    inv.append(("posting only after written acceptance and in valid period", z3.BoolVal(not bad_date)))
    for m in MS:
        exp = MS[m] if m in appr else 0
        inv.append(("billed total " + m + " matches accepted amount",
                    z3.IntVal(billed[m]) == z3.IntVal(exp)))
        inv.append(("recognized total " + m + " matches accepted amount",
                    z3.IntVal(recog[m]) == z3.IntVal(exp)))
    price = CO_PRICE if as_of >= CO_DATE else BASE_PRICE
    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(v) for v in recog.values()] + [z3.IntVal(0)]) <= z3.IntVal(price)))
    inv.append(("cumulative billing within transaction price",
                z3.Sum([z3.IntVal(v) for v in billed.values()] + [z3.IntVal(0)]) <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
