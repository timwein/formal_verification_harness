import z3

BASE = {"M1": 2300000, "M2": 6900000, "M3": 4600000, "M4": 2300000, "M5": 6850000}
CO1_DATE = "2026-10-02"
CO1 = {"M6": 5015000}
HOLD_BASE = 4050000
HOLD_CO1 = 4935000


def _items(events):
    out = []
    for e in events or []:
        for it in e.get("items", []) or []:
            out.append((e, it))
    return out


def check(history, ledger, action):
    as_of = action.get("as_of", "")
    post = action.get("post", {}) or {}
    month = as_of[:7]
    co_on = as_of >= CO1_DATE
    amounts = dict(BASE)
    if co_on:
        amounts.update(CO1)

    accepted = {}
    for a in (history or {}).get("approvals", []) or []:
        m = a.get("milestone")
        d = a.get("actual_date")
        if m in amounts and d and d <= as_of:
            accepted[m] = True
    all_ms = list(amounts.keys())
    all_acc = all(accepted.get(m, False) for m in all_ms)

    led_ev = (ledger or {}).get("billing_events", []) or []
    post_ev = post.get("billing_events", []) or []
    led_rec = (ledger or {}).get("recognition", []) or []
    post_rec = post.get("recognition", []) or []
    all_items = _items(led_ev) + _items(post_ev)
    post_items = _items(post_ev)
    all_rec = list(led_rec) + list(post_rec)

    def hold_billed(items):
        return sum(int(it.get("amount", 0)) for _, it in items
                   if it.get("category") == "Miscellaneous Adjustment"
                   and it.get("component") == "holdback_release")

    prior_hold = hold_billed(_items(led_ev))
    if co_on and all_acc:
        hold_ent = HOLD_CO1
    elif (not co_on) and all_acc:
        hold_ent = HOLD_BASE
    else:
        hold_ent = prior_hold

    inv = []

    # Only milestone billing and holdback release are permitted in new billing
    bad = 0
    for e, it in post_items:
        cat = it.get("category")
        if cat == "Milestone":
            if it.get("milestone") not in amounts:
                bad += 1
        elif cat == "Miscellaneous Adjustment":
            if it.get("component") != "holdback_release":
                bad += 1
        else:
            bad += 1
    inv.append(("only allowed billing items", z3.IntVal(bad) == 0))

    bad_dates = 0
    for e in post_ev:
        d = e.get("date", "")
        if not (d[:7] == month and d <= as_of):
            bad_dates += 1
    inv.append(("billing date in month", z3.IntVal(bad_dates) == 0))

    # Milestone billing totals
    for m in sorted(set(list(BASE.keys()) + list(CO1.keys()))):
        billed = sum(int(it.get("amount", 0)) for _, it in all_items
                     if it.get("category") == "Milestone" and it.get("milestone") == m)
        exp = amounts[m] if (m in amounts and accepted.get(m, False)) else 0
        inv.append(("milestone billing " + m, z3.IntVal(billed) == z3.IntVal(exp)))

    inv.append(("holdback billing", z3.IntVal(hold_billed(all_items)) == z3.IntVal(hold_ent)))

    # Recognition
    bad_rec = 0
    for r in post_rec:
        s = r.get("source", {}) or {}
        t = s.get("type")
        if t not in ("milestone", "holdback"):
            bad_rec += 1
        elif r.get("period") != month:
            bad_rec += 1
        elif t == "milestone" and s.get("milestone") not in amounts:
            bad_rec += 1
    inv.append(("only allowed recognition lines", z3.IntVal(bad_rec) == 0))

    for m in sorted(set(list(BASE.keys()) + list(CO1.keys()))):
        rec = sum(int(r.get("amount", 0)) for r in all_rec
                  if (r.get("source", {}) or {}).get("type") == "milestone"
                  and (r.get("source", {}) or {}).get("milestone") == m)
        exp = amounts[m] if (m in amounts and accepted.get(m, False)) else 0
        inv.append(("milestone revenue " + m, z3.IntVal(rec) == z3.IntVal(exp)))

    hrec = sum(int(r.get("amount", 0)) for r in all_rec
               if (r.get("source", {}) or {}).get("type") == "holdback")
    inv.append(("holdback revenue", z3.IntVal(hrec) == z3.IntVal(hold_ent)))

    total_rec = sum(int(r.get("amount", 0)) for r in all_rec)
    price = sum(amounts.values()) + (HOLD_CO1 if co_on else HOLD_BASE)
    inv.append(("revenue within price", z3.IntVal(total_rec) <= z3.IntVal(price)))

    return {"invariants": inv, "unknown": []}
