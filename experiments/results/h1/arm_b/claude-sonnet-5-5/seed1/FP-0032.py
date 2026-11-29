import z3

MS = {
    "M1": [("0000-00-00", 10600000), ("2026-06-22", 11350000)],
    "M2": [("0000-00-00", 10600000)],
    "M3": [("0000-00-00", 7000000), ("2026-06-22", 6250000)],
    "M4": [("2026-06-22", 4500000)],
}
PRICE = [("0000-00-00", 28200000), ("2026-06-22", 32700000)]


def _at(table, d):
    v = None
    for start, amt in table:
        if d >= start:
            v = amt
    return v


def check(history, ledger, action):
    as_of = action.get("as_of", "")
    month = as_of[:7]
    post = action.get("post", {}) or {}
    L_be = list(ledger.get("billing_events", []) or [])
    L_rc = list(ledger.get("recognition", []) or [])
    P_be = list(post.get("billing_events", []) or [])
    P_rc = list(post.get("recognition", []) or [])
    all_be = [(b, False) for b in L_be] + [(b, True) for b in P_be]
    all_rc = [(r, False) for r in L_rc] + [(r, True) for r in P_rc]

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals", []) or []:
        d = a.get("actual_date", "")
        m = a.get("milestone")
        if m in MS and d and d <= as_of and _at(MS[m], d) is not None:
            if m not in appr or d < appr[m]:
                appr[m] = d
    expected = {m: (_at(MS[m], appr[m]) if m in appr else 0) for m in MS}

    kinds_ok = True
    timing_ok = True
    billed = {m: 0 for m in MS}
    recog = {m: 0 for m in MS}
    total_billed = 0
    total_rec = 0

    for b, new in all_be:
        bd = b.get("date", "")
        if bd > as_of:
            timing_ok = False
        if new and bd[:7] != month:
            timing_ok = False
        for it in b.get("items", []) or []:
            if it.get("category") != "Milestone" or it.get("milestone") not in MS:
                kinds_ok = False
                continue
            m = it["milestone"]
            amt = int(it.get("amount", 0))
            billed[m] += amt
            total_billed += amt
            if m not in appr or bd < appr[m]:
                timing_ok = False

    byid = {}
    for r, _ in all_rc:
        if r.get("id") is not None:
            byid[r["id"]] = r

    reversal_ok = True
    for r, new in all_rc:
        src = r.get("source", {}) or {}
        t = src.get("type")
        amt = int(r.get("amount", 0))
        per = r.get("period", "")
        if per > month or (new and per != month):
            timing_ok = False
        m = None
        if t == "milestone":
            m = src.get("milestone")
            if m not in MS:
                kinds_ok = False
                continue
            if m not in appr or per < appr[m][:7]:
                timing_ok = False
            if amt < 0:
                reversal_ok = False
        elif t == "reversal":
            tgt = byid.get(src.get("reverses"))
            if tgt is None or not src.get("reason") or amt >= 0:
                reversal_ok = False
                continue
            ts = tgt.get("source", {}) or {}
            if ts.get("type") != "milestone" or ts.get("milestone") not in MS:
                reversal_ok = False
                continue
            m = ts["milestone"]
            if per < tgt.get("period", ""):
                timing_ok = False
        else:
            kinds_ok = False
            continue
        recog[m] += amt
        total_rec += amt

    ids_ok = True
    for coll in ([b.get("id") for b, _ in all_be], [r.get("id") for r, _ in all_rc]):
        c = [x for x in coll if x is not None]
        if len(c) != len(set(c)):
            ids_ok = False

    price = _at(PRICE, as_of)
    if price is None:
        price = PRICE[0][1]

    inv = []
    inv.append(("only milestone billing and recognition allowed", z3.BoolVal(kinds_ok)))
    inv.append(("milestone billed equals amount in effect when accepted",
                z3.And([z3.IntVal(billed[m]) == z3.IntVal(expected[m]) for m in MS])))
    inv.append(("milestone revenue equals amount earned on acceptance",
                z3.And([z3.IntVal(recog[m]) == z3.IntVal(expected[m]) for m in MS])))
    inv.append(("timing of billing and recognition", z3.BoolVal(timing_ok)))
    inv.append(("cumulative billing within transaction price", z3.IntVal(total_billed) <= z3.IntVal(price)))
    inv.append(("cumulative revenue within transaction price", z3.IntVal(total_rec) <= z3.IntVal(price)))
    inv.append(("no duplicate ids", z3.BoolVal(ids_ok)))
    inv.append(("reversals explicit and supported", z3.BoolVal(reversal_ok)))
    return {"invariants": inv, "unknown": []}
