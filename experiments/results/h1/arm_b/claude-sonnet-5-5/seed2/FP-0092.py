import z3
from datetime import date

AGREEMENT = "2026-02-26"
DEPOSIT = 12600000
MS = {  # milestone: (amount cents, effective date)
    "M1": (11200000, "2026-02-26"),
    "M2": (16800000, "2026-02-26"),
    "M3": (14000000, "2026-02-26"),
    "M4": (8400000, "2026-02-26"),
    "M5": (6000000, "2026-04-10"),
    "M6": (9900000, "2026-05-06"),
}


def _price(as_of):
    return sum(a for a, e in MS.values() if e <= as_of)


def check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    month = as_of[:7]
    post = action.get("post", {}) or {}
    new_be = list(post.get("billing_events", []) or [])
    new_rt = list(post.get("recognition", []) or [])
    old_be = list((ledger or {}).get("billing_events", []) or [])
    old_rt = list((ledger or {}).get("recognition", []) or [])
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # approvals effective by as_of
    appr = {}
    for a in (history or {}).get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d <= as_of and d >= MS[m][1]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    inv = []

    def cnt(name, n):
        inv.append((name, z3.IntVal(n) == 0))

    # ---- billing ----
    bad_cat = 0
    bad_ms = 0
    bad_dep = 0
    ms_billed = {m: 0 for m in MS}
    dep_pos = 0
    dep_neg = 0
    for e in all_be:
        ed = str(e.get("date", ""))
        for it in e.get("items", []) or []:
            cat = it.get("category")
            amt = it.get("amount", 0)
            if not isinstance(amt, int):
                bad_cat += 1
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    bad_ms += 1
                    continue
                ms_billed[m] += amt
                if amt != MS[m][0] or m not in appr or ed < appr[m] or ed > as_of:
                    bad_ms += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                if amt > 0:
                    dep_pos += amt
                    if ed != AGREEMENT:
                        bad_dep += 1
                else:
                    dep_neg += -amt
            else:
                bad_cat += 1
    new_bad_date = 0
    for e in new_be:
        d = str(e.get("date", ""))
        if d[:7] != month or d > as_of:
            new_bad_date += 1
    cnt("only milestone and deposit billing allowed", bad_cat)
    cnt("milestone billing valid, accepted, effective, exact amount", bad_ms)
    cnt("deposit invoiced on agreement date", bad_dep)
    cnt("new billing dated in posting month", new_bad_date)
    inv.append(("deposit invoiced exactly once in full",
                z3.IntVal(dep_pos) == z3.IntVal(DEPOSIT if as_of >= AGREEMENT else 0)))
    msum = sum(ms_billed.values())
    inv.append(("deposit credits within deposit and accepted milestones",
                z3.IntVal(dep_neg) <= z3.IntVal(min(DEPOSIT, msum))))
    inv.append(("each milestone billed once",
                z3.And([z3.IntVal(ms_billed[m]) == z3.IntVal(MS[m][0] if m in appr else 0) for m in MS])))
    inv.append(("billing within transaction price",
                z3.IntVal(msum) <= z3.IntVal(_price(as_of))))
    ids = [e.get("id") for e in all_be]
    cnt("billing ids unique", len(ids) - len(set(map(str, ids))))

    # ---- recognition ----
    by_id = {l.get("id"): l for l in all_rt}
    net = {m: 0 for m in MS}
    bad_src = 0
    bad_rev = 0
    total = 0
    for l in all_rt:
        s = l.get("source", {}) or {}
        t = s.get("type")
        amt = l.get("amount", 0)
        if not isinstance(amt, int):
            bad_src += 1
            continue
        total += amt
        if t == "milestone":
            m = s.get("milestone")
            if m not in MS:
                bad_src += 1
                continue
            net[m] += amt
            if amt <= 0 or m not in appr or str(l.get("period", "")) < appr[m][:7] \
                    or str(l.get("period", "")) > month:
                bad_src += 1
        elif t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            if tgt is None or amt >= 0 or not s.get("reason"):
                bad_rev += 1
                continue
            ts = tgt.get("source", {}) or {}
            if ts.get("type") == "milestone" and ts.get("milestone") in MS:
                net[ts["milestone"]] += amt
            else:
                bad_rev += 1
        else:
            bad_src += 1
    cnt("recognition sources valid (milestone, accepted, effective)", bad_src)
    cnt("reversals explicit and supported", bad_rev)
    bad_per = sum(1 for l in new_rt if str(l.get("period", "")) != month)
    cnt("new recognition in posting month", bad_per)
    inv.append(("milestone revenue equals amount once accepted, none before",
                z3.And([z3.IntVal(net[m]) == z3.IntVal(MS[m][0] if m in appr else 0) for m in MS])))
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(total) <= z3.IntVal(_price(as_of))))
    rids = [l.get("id") for l in all_rt]
    cnt("recognition ids unique", len(rids) - len(set(map(str, rids))))

    return {"invariants": inv, "unknown": []}
