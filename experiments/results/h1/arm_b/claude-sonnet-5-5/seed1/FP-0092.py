import z3

AGREEMENT = "2026-02-26"
DEPOSIT = 12600000
MS = {
    "M1": (11200000, "2026-02-26"),
    "M2": (16800000, "2026-02-26"),
    "M3": (14000000, "2026-02-26"),
    "M4": (8400000, "2026-02-26"),
    "M5": (6000000, "2026-04-10"),
    "M6": (9900000, "2026-05-06"),
}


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
    month = as_of[:7]
    post = action.get("post") or {}
    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])
    all_be = old_be + new_be
    all_rc = old_rc + new_rc

    # valid approvals
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d <= as_of and d >= MS[m][1]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    bad = {"bill_item": 0, "bill_date": 0, "dep": 0, "rec_line": 0, "rec_period": 0, "rev_bad": 0}
    inv = {m: 0 for m in MS}
    dep_count = 0
    dep_total = 0
    for e in all_be:
        ed = str(e.get("date", ""))
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    bad["bill_item"] += 1
                    continue
                inv[m] += amt
                if m not in appr or ed < appr[m] or ed > as_of:
                    bad["bill_date"] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                dep_count += 1
                dep_total += amt
                if amt != DEPOSIT or ed != AGREEMENT:
                    bad["dep"] += 1
            else:
                bad["bill_item"] += 1

    ids = {}
    for r in all_rc:
        ids[r.get("id")] = r
    rec = {m: 0 for m in MS}
    total_rev = 0
    for r in all_rc:
        s = r.get("source") or {}
        t = s.get("type")
        amt = _i(r.get("amount"))
        total_rev += amt
        if t == "milestone":
            m = s.get("milestone")
            if m not in MS:
                bad["rec_line"] += 1
            else:
                rec[m] += amt
        elif t == "reversal":
            tgt = ids.get(s.get("reverses"))
            if (tgt is None or amt != -_i(tgt.get("amount")) or amt >= 0
                    or not str(s.get("reason", "")).strip()):
                bad["rev_bad"] += 1
            elif (tgt.get("source") or {}).get("type") == "milestone":
                m = (tgt.get("source") or {}).get("milestone")
                if m in MS:
                    rec[m] += amt
        else:
            bad["rec_line"] += 1
    for r in new_rc:
        if str(r.get("period", "")) != month:
            bad["rec_period"] += 1

    invs = []
    invs.append(("only allowed billing items", z3.IntVal(bad["bill_item"]) == 0))
    invs.append(("milestone billed only after acceptance, on/after date",
                 z3.IntVal(bad["bill_date"]) == 0))
    for m in sorted(MS):
        amt = MS[m][0]
        want = amt if m in appr else 0
        invs.append(("billed " + m, z3.IntVal(inv[m]) == z3.IntVal(want)))
        invs.append(("recognised " + m, z3.IntVal(rec[m]) == z3.IntVal(want)))
    invs.append(("deposit item correct", z3.IntVal(bad["dep"]) == 0))
    want_dep = 1 if as_of >= AGREEMENT else 0
    invs.append(("deposit billed once", z3.IntVal(dep_count) == z3.IntVal(want_dep)))
    invs.append(("only allowed recognition", z3.IntVal(bad["rec_line"]) == 0))
    invs.append(("reversals supported", z3.IntVal(bad["rev_bad"]) == 0))
    invs.append(("recognition period", z3.IntVal(bad["rec_period"]) == 0))
    cap = sum(v[0] for k, v in MS.items() if k in appr)
    invs.append(("revenue within earned price", z3.IntVal(total_rev) <= z3.IntVal(cap)))
    return {"invariants": invs, "unknown": []}
