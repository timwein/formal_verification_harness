import z3

AMT = {"M1": 15000000, "M2": 10000000, "M3": 7500000, "M4": 5400000}
EFFECTIVE = {"M1": "0000-00-00", "M2": "0000-00-00", "M3": "0000-00-00", "M4": "2026-07-01"}
CO1_DATE = "2026-07-01"
BASE_PRICE = 32500000
CO1_ADD = 5400000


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
    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])

    # earliest valid acceptance per milestone, on or before as_of
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in AMT and d and d <= as_of and d >= EFFECTIVE[m]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    bad_bill = False
    bad_date = False
    bad_amt = False
    bad_unapproved = False
    billed = {m: 0 for m in AMT}
    for ev, is_new in [(e, False) for e in old_be] + [(e, True) for e in new_be]:
        d = str(ev.get("date", ""))
        for it in ev.get("items") or []:
            m = it.get("milestone")
            if it.get("category") != "Milestone" or m not in AMT:
                bad_bill = True
                continue
            amt = _i(it.get("amount"))
            billed[m] += amt
            if amt != AMT[m]:
                bad_amt = True
            if m not in appr:
                bad_unapproved = True
            elif is_new and d < appr[m]:
                bad_date = True
        if is_new and (d > as_of or not d):
            bad_date = True

    bad_rc = False
    bad_period = False
    recog = {m: 0 for m in AMT}
    for ln in old_rc + new_rc:
        s = ln.get("source") or {}
        m = s.get("milestone")
        if s.get("type") != "milestone" or m not in AMT:
            bad_rc = True
            continue
        recog[m] += _i(ln.get("amount"))
        if m not in appr or str(ln.get("period", "")) != appr[m][:7]:
            bad_period = True

    inv = []
    inv.append(("only milestone billing items", z3.BoolVal(not bad_bill)))
    inv.append(("only milestone recognition lines", z3.BoolVal(not bad_rc)))
    inv.append(("billing amount equals milestone amount", z3.BoolVal(not bad_amt)))
    inv.append(("no billing before written acceptance", z3.BoolVal(not bad_unapproved)))
    inv.append(("billing date not before acceptance or after as_of", z3.BoolVal(not bad_date)))
    inv.append(("recognition in acceptance period", z3.BoolVal(not bad_period)))
    for m in sorted(AMT):
        exp = z3.IntVal(AMT[m] if m in appr else 0)
        inv.append((m + " billed exactly once when accepted",
                    z3.IntVal(billed[m]) == exp))
        inv.append((m + " revenue equals amount when accepted",
                    z3.IntVal(recog[m]) == exp))
    price = BASE_PRICE + (CO1_ADD if as_of >= CO1_DATE else 0)
    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(v) for v in recog.values()]) <= z3.IntVal(price)))
    inv.append(("cumulative billing within transaction price",
                z3.Sum([z3.IntVal(v) for v in billed.values()]) <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
