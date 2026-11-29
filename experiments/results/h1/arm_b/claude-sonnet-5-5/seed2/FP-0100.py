import z3

FEE = 56100000 // 100 * 100
MS_ORIG = {"M1": 21650000, "M2": 7200000, "M3": 21640000}
MS_REV = {"M1": 21650000, "M2": 10750000, "M3": 18090000}
CO_EFF = "2026-02-20"
HOLDBACK = 5610000
TOTAL = 56100000


def _amt(x):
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
    month = as_of[:7]

    # approvals known by as_of (earliest per milestone)
    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS_ORIG and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    def ms_amount(m):
        d = appr[m]
        return MS_REV[m] if d >= CO_EFF else MS_ORIG[m]

    expected = {}
    for m in MS_ORIG:
        expected[m] = ms_amount(m) if m in appr else 0
    final = all(m in appr for m in MS_ORIG)
    expected["holdback"] = HOLDBACK if final else 0
    keys = list(expected.keys())

    old_be = list(ledger.get("billing_events", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    old_rt = list(ledger.get("recognition", []) or [])
    new_rt = list(post.get("recognition", []) or [])

    structural_ok = True
    bill = {k: [] for k in keys}
    for be in old_be + new_be:
        for it in (be.get("items", []) or []):
            cat = it.get("category")
            if cat == "Milestone" and it.get("milestone") in MS_ORIG:
                bill[it["milestone"]].append(_amt(it.get("amount")))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                bill["holdback"].append(_amt(it.get("amount")))
            else:
                structural_ok = False

    # new billing events dated within as_of month
    date_ok = True
    for be in new_be:
        d = str(be.get("date", ""))
        if not (d[:7] == month and d <= as_of):
            date_ok = False
    # unique ids
    ids = [str(x.get("id")) for x in old_be + new_be]
    rids = [str(x.get("id")) for x in old_rt + new_rt]
    unique_ok = len(set(ids)) == len(ids) and len(set(rids)) == len(rids)

    # recognition
    lines = {}
    for r in old_rt + new_rt:
        lines[str(r.get("id"))] = r
    rec = {k: [] for k in keys}
    rec_ok = True
    for r in old_rt + new_rt:
        s = r.get("source") or {}
        t = s.get("type")
        a = _amt(r.get("amount"))
        key = None
        if t == "milestone" and s.get("milestone") in MS_ORIG:
            key = s["milestone"]
            if a <= 0:
                rec_ok = False
        elif t == "holdback":
            key = "holdback"
            if a <= 0:
                rec_ok = False
        elif t == "reversal":
            tgt = lines.get(str(s.get("reverses")))
            ts = (tgt or {}).get("source") or {}
            if tgt is None or ts.get("type") == "reversal":
                rec_ok = False
            else:
                if ts.get("type") == "milestone" and ts.get("milestone") in MS_ORIG:
                    key = ts["milestone"]
                elif ts.get("type") == "holdback":
                    key = "holdback"
                else:
                    rec_ok = False
                if a >= 0 or a < -_amt(tgt.get("amount")):
                    rec_ok = False
            if not str(s.get("reason", "")).strip():
                rec_ok = False
        else:
            rec_ok = False
        if key is not None:
            rec[key].append(a)
    for r in new_rt:
        p = str(r.get("period", ""))
        if p != month:
            rec_ok = False

    inv = []
    inv.append(("only allowed billing items", z3.BoolVal(structural_ok)))
    inv.append(("billing event dates", z3.BoolVal(date_ok)))
    inv.append(("unique ids", z3.BoolVal(unique_ok)))
    inv.append(("recognition lines valid", z3.BoolVal(rec_ok)))
    for k in keys:
        e = z3.IntVal(expected[k])
        b = z3.Sum([z3.IntVal(x) for x in bill[k]] + [z3.IntVal(0)])
        r = z3.Sum([z3.IntVal(x) for x in rec[k]] + [z3.IntVal(0)])
        inv.append(("billed amount " + k, b == e))
        inv.append(("recognised amount " + k, r == e))
    tot = z3.Sum([z3.IntVal(x) for k in keys for x in rec[k]] + [z3.IntVal(0)])
    inv.append(("cumulative revenue within fee", tot <= z3.IntVal(TOTAL)))
    return {"invariants": inv, "unknown": []}
