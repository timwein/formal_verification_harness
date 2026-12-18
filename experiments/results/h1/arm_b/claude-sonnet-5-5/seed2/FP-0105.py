import z3
import datetime

MS = {"M1": 8400000, "M2": 8400000, "M3": 8400000, "M4": 8400000,
      "M5": 5600000, "M6": 14000000, "M7": 5200000}
MS_EFFECTIVE = {"M7": "2025-09-26"}
BASE_PRICE = 53200000
CO1_DATE = "2025-09-26"
CO1_ADD = 5200000


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    as_of_month = as_of[:7]
    post = action.get("post") or {}
    L_be = list(ledger.get("billing_events") or [])
    P_be = list(post.get("billing_events") or [])
    L_rc = list(ledger.get("recognition") or [])
    P_rc = list(post.get("recognition") or [])
    all_be = L_be + P_be
    all_rc = L_rc + P_rc

    # approvals known by as_of (earliest)
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    price = BASE_PRICE + (CO1_ADD if as_of >= CO1_DATE else 0)

    bad_bill = 0   # count of structural violations
    bad_rec = 0
    bad_date = 0
    bad_period = 0
    bad_rev = 0
    bill_net = {m: 0 for m in MS}
    bill_total = 0

    for be in all_be:
        items = be.get("items") or []
        for it in items:
            amt = _int(it.get("amount"))
            if it.get("category") != "Milestone" or it.get("milestone") not in MS or amt is None:
                bad_bill += 1
                continue
            bill_net[it["milestone"]] += amt
            bill_total += amt
    for be in P_be:
        d = str(be.get("date", ""))
        for it in be.get("items") or []:
            m = it.get("milestone")
            if m in MS:
                if m not in appr or d < appr[m] or d > as_of:
                    bad_date += 1
                if m in MS_EFFECTIVE and d < MS_EFFECTIVE[m]:
                    bad_date += 1
        if not d or d > as_of:
            bad_date += 1

    # ids
    ids = [str(x.get("id")) for x in all_rc] 
    bids = [str(x.get("id")) for x in all_be]
    dup_ids = (len(set(ids)) != len(ids)) or (len(set(bids)) != len(bids))

    lines = {str(x.get("id")): x for x in all_rc}
    rec_net = {m: 0 for m in MS}
    rec_total = 0
    for r in all_rc:
        amt = _int(r.get("amount"))
        src = r.get("source") or {}
        t = src.get("type")
        if amt is None:
            bad_rec += 1
            continue
        if t == "milestone" and src.get("milestone") in MS:
            rec_net[src["milestone"]] += amt
            rec_total += amt
            if amt <= 0:
                bad_rec += 1
        elif t == "reversal":
            tgt = lines.get(str(src.get("reverses")))
            reason = src.get("reason")
            tsrc = (tgt or {}).get("source") or {}
            if (tgt is None or not isinstance(reason, str) or not reason.strip()
                    or amt >= 0 or tsrc.get("type") != "milestone"
                    or tsrc.get("milestone") not in MS):
                bad_rec += 1
            else:
                rec_net[tsrc["milestone"]] += amt
                rec_total += amt
        else:
            bad_rec += 1
            
    for r in P_rc:
        src = r.get("source") or {}
        per = str(r.get("period", ""))
        if per != as_of_month:
            bad_period += 1
        if src.get("type") == "milestone":
            m = src.get("milestone")
            if m in MS and (m not in appr or per < appr[m][:7]):
                bad_period += 1

    inv = []
    inv.append(("billing items are valid milestone items", z3.IntVal(bad_bill) == 0))
    inv.append(("recognition lines valid and reversals supported", z3.IntVal(bad_rec) == 0))
    inv.append(("unique ids", z3.BoolVal(not dup_ids)))
    inv.append(("billing dated on/after acceptance and by as_of", z3.IntVal(bad_date) == 0))
    inv.append(("recognition period timing", z3.IntVal(bad_period) == 0))

    exp_terms = []
    for m, amt in MS.items():
        exp = amt if m in appr else 0
        inv.append(("billed " + m + " exactly once when accepted",
                    z3.IntVal(bill_net[m]) == z3.IntVal(exp)))
        inv.append(("recognized " + m + " exactly once when accepted",
                    z3.IntVal(rec_net[m]) == z3.IntVal(exp)))
    inv.append(("cumulative billing within transaction price",
                z3.IntVal(bill_total) <= z3.IntVal(price)))
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(rec_total) <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
