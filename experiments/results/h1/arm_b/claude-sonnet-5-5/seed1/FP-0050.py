import z3

FEE = 39600000
MS = {"M1": 10800000, "M2": 9000000, "M3": 9000000, "M4": 10800000}


def check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    post = action.get("post", {}) or {}
    l_be = list(ledger.get("billing_events", []) or [])
    l_rc = list(ledger.get("recognition", []) or [])
    p_be = list(post.get("billing_events", []) or [])
    p_rc = list(post.get("recognition", []) or [])

    appr = {}
    for a in history.get("approvals", []) or []:
        d = str(a.get("actual_date", ""))
        m = a.get("milestone")
        if d and d <= as_of and m in MS:
            if m not in appr or d < appr[m]:
                appr[m] = d

    def num(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else 0

    bad_bill = []
    bad_rec = []
    bad_amt = []
    bad_time = []
    bad_period = []
    bad_rev = []

    billed = {m: 0 for m in MS}
    recd = {m: 0 for m in MS}

    def scan_bill(events, new):
        for e in events:
            d = str(e.get("date", ""))
            for it in e.get("items", []) or []:
                if it.get("category") != "Milestone" or it.get("milestone") not in MS:
                    bad_bill.append(1)
                    continue
                m = it["milestone"]
                amt = num(it.get("amount"))
                billed[m] += amt
                if amt != MS[m]:
                    bad_amt.append(1)
                if new:
                    if m not in appr or d < appr[m] or d > as_of:
                        bad_time.append(1)

    scan_bill(l_be, False)
    scan_bill(p_be, True)

    lines = {}
    for r in l_rc + p_rc:
        lines[r.get("id")] = r
    ids = [r.get("id") for r in l_rc + p_rc] + [e.get("id") for e in l_be + p_be]
    dup = len(ids) != len(set(map(str, ids)))

    def scan_rec(recs, new):
        for r in recs:
            s = r.get("source", {}) or {}
            t = s.get("type")
            amt = num(r.get("amount"))
            per = str(r.get("period", ""))
            if t == "milestone" and s.get("milestone") in MS:
                m = s["milestone"]
                recd[m] += amt
                if new and (m not in appr or per != appr[m][:7]):
                    bad_period.append(1)
            elif t == "reversal":
                tgt = lines.get(s.get("reverses"))
                if (not s.get("reason") or tgt is None or amt >= 0
                        or (tgt.get("source", {}) or {}).get("type") != "milestone"
                        or (tgt.get("source", {}) or {}).get("milestone") not in MS):
                    bad_rev.append(1)
                else:
                    recd[tgt["source"]["milestone"]] += amt
            else:
                bad_rec.append(1)

    scan_rec(l_rc, False)
    scan_rec(p_rc, True)

    inv = []
    inv.append(("only milestone billing items", z3.BoolVal(not bad_bill)))
    inv.append(("only milestone recognition lines", z3.BoolVal(not bad_rec)))
    inv.append(("valid reversals", z3.BoolVal(not bad_rev)))
    inv.append(("billing item amount matches milestone", z3.BoolVal(not bad_amt)))
    inv.append(("billing only after written acceptance", z3.BoolVal(not bad_time)))
    inv.append(("recognition in acceptance month", z3.BoolVal(not bad_period)))
    inv.append(("unique ids", z3.BoolVal(not dup)))
    for m, amt in MS.items():
        exp = amt if m in appr else 0
        inv.append(("billed " + m + " equals earned",
                    z3.Sum([z3.IntVal(billed[m])]) == z3.IntVal(exp)))
        inv.append(("recognised " + m + " equals earned",
                    z3.Sum([z3.IntVal(recd[m])]) == z3.IntVal(exp)))
    inv.append(("cumulative revenue within fixed fee",
                z3.Sum([z3.IntVal(v) for v in recd.values()]) <= z3.IntVal(FEE)))
    inv.append(("cumulative billing within fixed fee",
                z3.Sum([z3.IntVal(v) for v in billed.values()]) <= z3.IntVal(FEE)))
    return {"invariants": inv, "unknown": []}
