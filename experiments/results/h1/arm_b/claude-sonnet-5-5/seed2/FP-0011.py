import z3

AGREEMENT = "2026-06-19"
TERM_START = "2026-07-06"
TERM_END = "2027-03-12"
FEE = 19400000
DEPOSIT = 4800000
MS = {"M1": 3700000, "M2": 5550000, "M3": 2750000,
      "M4": 1850000, "M5": 1850000, "M6": 3700000}


def check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    month = as_of[:7]
    post = action.get("post", {}) or {}
    old_be = list((ledger or {}).get("billing_events", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    old_rec = list((ledger or {}).get("recognition", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    def I(x):
        try:
            return int(x)
        except Exception:
            return 0

    # approvals known by as_of
    appr = {}
    for a in (history or {}).get("approvals", []) or []:
        d = str(a.get("actual_date", ""))
        m = a.get("milestone")
        if d and d <= as_of and m in MS:
            if m not in appr or d < appr[m]:
                appr[m] = d

    bad = []  # structural problems
    billed = {m: 0 for m in MS}
    dep_pos = 0
    dep_neg = 0
    for be in all_be:
        for it in be.get("items", []) or []:
            cat = it.get("category")
            amt = I(it.get("amount", 0))
            if cat == "Milestone" and it.get("milestone") in MS:
                billed[it["milestone"]] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                if amt >= 0:
                    dep_pos += amt
                else:
                    dep_neg += amt
            else:
                bad.append("disallowed billing item")
    # new-event date checks
    for be in new_be:
        d = str(be.get("date", ""))
        is_dep = all((it.get("component") == "deposit") for it in be.get("items", []) or []) and len(be.get("items", []) or []) > 0
        if is_dep:
            if d != AGREEMENT:
                bad.append("deposit date")
        elif d[:7] != month or d > as_of:
            bad.append("billing date")

    recd = {m: 0 for m in MS}
    total_rec = 0
    for r in all_rec:
        src = r.get("source", {}) or {}
        amt = I(r.get("amount", 0))
        total_rec += amt
        if src.get("type") == "milestone" and src.get("milestone") in MS:
            m = src["milestone"]
            recd[m] += amt
            p = str(r.get("period", ""))
            if m not in appr or p < appr[m][:7] or p > month:
                bad.append("recognition timing")
        else:
            bad.append("disallowed recognition")
    for r in new_rec:
        if str(r.get("period", "")) != month:
            bad.append("recognition period")

    inv = []
    inv.append(("only allowed entry kinds, dates and periods",
                z3.BoolVal(len(bad) == 0)))
    for m, amt in MS.items():
        want_b = amt if m in appr else 0
        inv.append(("billing " + m,
                    z3.IntVal(billed[m]) == z3.IntVal(want_b)))
        inv.append(("recognition " + m,
                    z3.IntVal(recd[m]) == z3.IntVal(want_b)))
    want_dep = DEPOSIT if as_of >= AGREEMENT else 0
    inv.append(("deposit invoiced once at full amount",
                z3.IntVal(dep_pos) == z3.IntVal(want_dep)))
    inv.append(("deposit credits within deposit",
                z3.And(z3.IntVal(dep_pos + dep_neg) >= 0,
                       z3.IntVal(dep_neg) <= 0)))
    inv.append(("cumulative revenue within fee",
                z3.And(z3.IntVal(total_rec) <= FEE, z3.IntVal(total_rec) >= 0)))
    inv.append(("within term",
                z3.BoolVal(as_of >= AGREEMENT)))
    return {"invariants": inv, "unknown": []}
