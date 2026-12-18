import z3

SOW = {
    "M1": [("0000-00-00", 10050000 // 100)],
}
TOTAL = 65300000
CO_EFF = "2026-12-18"
OLD = {"M1": 10050000, "M2": 10050000, "M3": 15050000, "M4": 15050000, "M5": 15100000}
NEW = {"M1": 10050000, "M2": 10050000, "M3": 15050000, "M4": 12750000, "M5": 17400000}


def _amt(m, d):
    return (NEW if d >= CO_EFF else OLD)[m]


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    cur_period = as_of[:7]
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in OLD and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    billed = {m: 0 for m in OLD}
    rec = {m: 0 for m in OLD}
    bad_items = 0
    bad_dates = 0
    bad_rec = 0
    bad_period = 0
    total_billed = 0
    total_rec = 0

    for be in bes:
        bdate = str(be.get("date", ""))
        for it in be.get("items") or []:
            m = it.get("milestone")
            amt = it.get("amount", 0)
            if not isinstance(amt, int):
                amt = 0
                bad_items += 1
            if it.get("category") != "Milestone" or m not in OLD:
                bad_items += 1
                continue
            billed[m] += amt
            total_billed += amt
            if m not in appr or bdate < appr[m] or bdate > as_of:
                bad_dates += 1

    for r in recs:
        src = r.get("source") or {}
        amt = r.get("amount", 0)
        if not isinstance(amt, int):
            amt = 0
            bad_rec += 1
        m = src.get("milestone")
        if src.get("type") != "milestone" or m not in OLD:
            bad_rec += 1
            continue
        rec[m] += amt
        total_rec += amt
        p = str(r.get("period", ""))
        if m not in appr or p != appr[m][:7] or p > cur_period:
            bad_period += 1

    inv = []
    for m in sorted(OLD):
        exp = _amt(m, appr[m]) if m in appr else 0
        inv.append(("billing " + m + " equals accepted amount once",
                    z3.IntVal(billed[m]) == z3.IntVal(exp)))
        inv.append(("revenue " + m + " equals accepted amount once",
                    z3.IntVal(rec[m]) == z3.IntVal(exp)))
    inv.append(("only milestone billing items", z3.IntVal(bad_items) == 0))
    inv.append(("only milestone recognition", z3.IntVal(bad_rec) == 0))
    inv.append(("billing dated after acceptance and not future", z3.IntVal(bad_dates) == 0))
    inv.append(("revenue in acceptance period", z3.IntVal(bad_period) == 0))
    inv.append(("billing within fixed fee", z3.IntVal(total_billed) <= z3.IntVal(TOTAL)))
    inv.append(("revenue within fixed fee", z3.IntVal(total_rec) <= z3.IntVal(TOTAL)))
    return {"invariants": inv, "unknown": []}
