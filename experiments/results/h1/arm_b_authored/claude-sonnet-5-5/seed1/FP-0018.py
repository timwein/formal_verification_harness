import z3
import datetime

PRICE = {"M1": 15000000, "M2": 10000000, "M3": 7500000, "M4": 5400000}
EFFECTIVE = {"M1": "2026-05-25", "M2": "2026-05-25", "M3": "2026-05-25", "M4": "2026-07-01"}


def _B(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    post = action.get("post", {}) or {}
    led_be = list((ledger or {}).get("billing_events", []) or [])
    led_rt = list((ledger or {}).get("recognition", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    new_rt = list(post.get("recognition", []) or [])
    all_be = led_be + new_be
    all_rt = led_rt + new_rt
    ms_active = {m for m in PRICE if EFFECTIVE[m] <= as_of}

    # valid approvals
    appr = {}
    for a in (history or {}).get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in ms_active and d <= as_of and d >= EFFECTIVE[m]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    inv = []

    # ---- billing ----
    bill_count = {m: 0 for m in PRICE}
    bad_item = False
    bad_amount = False
    bad_unapproved = False
    bad_date = False
    for be in all_be:
        bdate = str(be.get("date", ""))
        for it in be.get("items", []) or []:
            if it.get("category") != "Milestone":
                bad_item = True
                continue
            m = it.get("milestone")
            if m not in PRICE:
                bad_item = True
                continue
            bill_count[m] += 1
            if it.get("amount") != PRICE[m]:
                bad_amount = True
            if m not in appr:
                bad_unapproved = True
            elif bdate < appr[m] or bdate > as_of:
                bad_date = True
    for be in new_be:
        if str(be.get("date", ""))[:7] != as_of[:7]:
            bad_date = True
    inv.append(("only milestone invoice items", _B(not bad_item)))
    inv.append(("invoice amount equals milestone amount", _B(not bad_amount)))
    inv.append(("invoice only after written acceptance", _B(not bad_unapproved)))
    inv.append(("invoice dated on/after acceptance and within month", _B(not bad_date)))
    inv.append(("each milestone invoiced exactly once once accepted",
                z3.And([z3.IntVal(bill_count[m]) == (1 if m in appr else 0) for m in PRICE])))

    # ---- recognition ----
    by_id = {}
    for r in all_rt:
        by_id[r.get("id")] = r
    ids = [r.get("id") for r in all_rt] + [b.get("id") for b in all_be]
    inv.append(("unique ids", _B(len(ids) == len(set(map(str, ids))))))

    net = {m: [] for m in PRICE}
    bad_src = False
    bad_rev = False
    bad_period = False
    bad_sign = False
    for r in all_rt:
        src = r.get("source", {}) or {}
        t = src.get("type")
        amt = r.get("amount")
        per = str(r.get("period", ""))
        if not isinstance(amt, int):
            bad_src = True
            continue
        if t == "milestone":
            m = src.get("milestone")
            if m not in PRICE:
                bad_src = True
                continue
            if amt <= 0:
                bad_sign = True
            if m not in appr or per < appr[m][:7] or per > as_of[:7]:
                bad_period = True
            net[m].append(amt)
        elif t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None or not str(src.get("reason", "")).strip() or amt >= 0:
                bad_rev = True
                continue
            ts = tgt.get("source", {}) or {}
            if ts.get("type") != "milestone" or ts.get("milestone") not in PRICE:
                bad_rev = True
                continue
            net[ts["milestone"]].append(amt)
        else:
            bad_src = True
    for r in new_rt:
        if str(r.get("period", "")) != as_of[:7]:
            bad_period = True
    inv.append(("recognition source allowed", _B(not bad_src)))
    inv.append(("reversal explicit and supported", _B(not bad_rev)))
    inv.append(("milestone revenue positive", _B(not bad_sign)))
    inv.append(("revenue not before acceptance and in current period", _B(not bad_period)))
    for m in PRICE:
        total = z3.Sum([z3.IntVal(x) for x in net[m]]) if net[m] else z3.IntVal(0)
        inv.append(("recognized equals milestone amount if accepted " + m,
                    total == z3.IntVal(PRICE[m] if m in appr else 0)))
    cap = sum(PRICE[m] for m in ms_active)
    allamts = [z3.IntVal(x) for m in PRICE for x in net[m]]
    inv.append(("cumulative revenue within transaction price",
                (z3.Sum(allamts) if allamts else z3.IntVal(0)) <= z3.IntVal(cap)))

    return {"invariants": inv, "unknown": []}
