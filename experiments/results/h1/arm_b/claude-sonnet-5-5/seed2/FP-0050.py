import z3
import datetime

MS = {"M1": 10800000, "M2": 9000000, "M3": 9000000, "M4": 10800000}
TOTAL = 39600000


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    month = as_of[:7]
    post = action.get("post") or {}

    appr = {}
    for a in history.get("approvals") or []:
        d = _s(a.get("actual_date"))
        m = a.get("milestone")
        if d and d <= as_of and m in MS:
            if m not in appr or d < appr[m]:
                appr[m] = d

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rec = list(ledger.get("recognition") or [])
    new_rec = list(post.get("recognition") or [])

    bad_bill = []      # python bools: True means violation
    bill_amts = []
    bill_count = {m: 0 for m in MS}
    for be in old_be + new_be:
        for it in be.get("items") or []:
            amt = _i(it.get("amount"))
            bill_amts.append(amt)
    for be in old_be + new_be:
        for it in be.get("items") or []:
            if it.get("category") == "Milestone" and it.get("milestone") in MS:
                bill_count[it["milestone"]] += 1
    for be in new_be:
        d = _s(be.get("date"))
        if not (d <= as_of and d[:7] == month):
            bad_bill.append("date")
        for it in be.get("items") or []:
            if it.get("category") != "Milestone":
                bad_bill.append("category")
                continue
            m = it.get("milestone")
            if m not in MS:
                bad_bill.append("unknown")
                continue
            if m not in appr:
                bad_bill.append("unapproved")
            if _i(it.get("amount")) != MS[m]:
                bad_bill.append("amount")

    # recognition
    lines = {}
    for r in old_rec + new_rec:
        lines[r.get("id")] = r
    net = {m: 0 for m in MS}
    poscount = {m: 0 for m in MS}
    rec_amts = []
    for r in old_rec + new_rec:
        amt = _i(r.get("amount"))
        rec_amts.append(amt)
        src = r.get("source") or {}
        t = src.get("type")
        if t == "milestone" and src.get("milestone") in MS:
            net[src["milestone"]] += amt
            poscount[src["milestone"]] += 1
        elif t == "reversal":
            tgt = lines.get(src.get("reverses"))
            if tgt:
                ts = tgt.get("source") or {}
                if ts.get("type") == "milestone" and ts.get("milestone") in MS:
                    net[ts["milestone"]] += amt
    bad_rec = []
    for r in new_rec:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"))
        if _s(r.get("period")) != month:
            bad_rec.append("period")
        if t == "milestone":
            m = src.get("milestone")
            if m not in MS:
                bad_rec.append("unknown")
                continue
            if m not in appr:
                bad_rec.append("unapproved")
            if amt != MS[m]:
                bad_rec.append("amount")
        elif t == "reversal":
            tgt = lines.get(src.get("reverses"))
            if not tgt or tgt is r:
                bad_rec.append("noref")
            else:
                if not (amt < 0 and amt >= -_i(tgt.get("amount")) and _i(tgt.get("amount")) > 0):
                    bad_rec.append("revamt")
            if not _s(src.get("reason")).strip():
                bad_rec.append("noreason")
        else:
            bad_rec.append("kind")

    inv = []
    inv.append(("billing entries valid", z3.BoolVal(len(bad_bill) == 0)))
    inv.append(("recognition entries valid", z3.BoolVal(len(bad_rec) == 0)))
    inv.append(("milestone billed at most once",
                z3.And([z3.IntVal(bill_count[m]) <= 1 for m in MS])))
    inv.append(("milestone recognised at most once",
                z3.And([z3.IntVal(poscount[m]) <= 1 for m in MS])))
    inv.append(("milestone net revenue within amount",
                z3.And([z3.And(z3.IntVal(net[m]) <= MS[m], z3.IntVal(net[m]) >= 0) for m in MS])))
    inv.append(("accepted milestones recognised",
                z3.And([z3.IntVal(net[m]) == MS[m] for m in MS if m in appr] + [z3.BoolVal(True)])))
    inv.append(("unaccepted milestones not recognised",
                z3.And([z3.IntVal(net[m]) == 0 for m in MS if m not in appr] + [z3.BoolVal(True)])))
    inv.append(("cumulative billing within fee",
                z3.Sum([z3.IntVal(a) for a in bill_amts] + [z3.IntVal(0)]) <= TOTAL))
    inv.append(("cumulative revenue within fee",
                z3.Sum([z3.IntVal(a) for a in rec_amts] + [z3.IntVal(0)]) <= TOTAL))
    return {"invariants": inv, "unknown": []}
