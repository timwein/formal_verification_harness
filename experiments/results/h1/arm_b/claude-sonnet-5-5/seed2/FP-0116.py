import z3

CO_DATE = "2026-10-02"
BASE_MS = {"M1": 2300000, "M2": 6900000, "M3": 4600000, "M4": 2300000, "M5": 6850000}
CO_MS = {"M6": 5015000}
BASE_HOLD = 4050000
CO_HOLD = 4935000
BASE_PRICE = 27000000
CO_PRICE = 32900000


def check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    post = action.get("post", {}) or {}
    month = as_of[:7]
    co_active = as_of >= CO_DATE
    ms = dict(BASE_MS)
    if co_active:
        ms.update(CO_MS)
    cap = CO_HOLD if co_active else BASE_HOLD
    price = CO_PRICE if co_active else BASE_PRICE

    # accepted milestones
    accepted = set()
    for a in (history.get("approvals") or []):
        m = a.get("milestone")
        d = str(a.get("actual_date", "9999"))
        if m in ms and d <= as_of:
            if m in CO_MS and d < CO_DATE:
                continue
            accepted.add(m)
    final = all(m in accepted for m in ms)

    inv = []
    ok_struct = True

    # billing
    events = list(ledger.get("billing_events") or [])
    new_events = list(post.get("billing_events") or [])
    billed = {m: 0 for m in ms}
    hold_billed = 0
    for e in events + new_events:
        for it in (e.get("items") or []):
            cat = it.get("category")
            amt = int(it.get("amount", 0) or 0)
            if cat == "Milestone" and it.get("milestone") in ms:
                billed[it["milestone"]] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hold_billed += amt
            else:
                ok_struct = False
    inv.append(("only milestone and holdback billing items allowed", z3.BoolVal(ok_struct)))
    for m, a in ms.items():
        inv.append(("billing " + m + " exact once and only when accepted",
                    z3.IntVal(billed[m]) == z3.IntVal(a if m in accepted else 0)))
    inv.append(("holdback billed in full only on final acceptance",
                z3.IntVal(hold_billed) == z3.IntVal(cap if final else 0)))
    dates_ok = all(str(e.get("date", ""))[:7] == month and str(e.get("date", "")) <= as_of
                   for e in new_events)
    inv.append(("billing event dated in posting month", z3.BoolVal(dates_ok)))

    # recognition
    lines = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    by_id = {}
    for l in lines:
        by_id[l.get("id")] = l
    rec = {m: 0 for m in ms}
    hold_rec = 0
    total = 0
    src_ok = True
    for l in lines:
        s = l.get("source") or {}
        t = s.get("type")
        amt = int(l.get("amount", 0) or 0)
        total += amt
        target = None
        if t == "reversal":
            tl = by_id.get(s.get("reverses"))
            if tl is None or (tl.get("source") or {}).get("type") == "reversal":
                src_ok = False
                continue
            if not s.get("reason") or amt >= 0 or -amt > int(tl.get("amount", 0) or 0):
                src_ok = False
            target = tl.get("source") or {}
        else:
            if amt <= 0:
                src_ok = False
            target = s
        tt = target.get("type")
        if tt == "milestone" and target.get("milestone") in ms:
            rec[target["milestone"]] += amt
        elif tt == "holdback":
            hold_rec += amt
        else:
            src_ok = False
    inv.append(("recognition sources valid and reversals supported", z3.BoolVal(src_ok)))
    for m, a in ms.items():
        inv.append(("recognition " + m + " equals fee when accepted",
                    z3.IntVal(rec[m]) == z3.IntVal(a if m in accepted else 0)))
    inv.append(("holdback recognised in full only on final acceptance",
                z3.IntVal(hold_rec) == z3.IntVal(cap if final else 0)))
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(total) <= z3.IntVal(price)))
    per_ok = all(str(l.get("period", "")) == month for l in (post.get("recognition") or []))
    inv.append(("recognition period is posting month", z3.BoolVal(per_ok)))

    return {"invariants": inv, "unknown": []}
