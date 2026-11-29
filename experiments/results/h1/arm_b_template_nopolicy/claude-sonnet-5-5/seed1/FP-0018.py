import z3

BASE = {"M1": 15000000, "M2": 10000000, "M3": 7500000}
CO1 = {"M4": (5400000, "2026-07-01")}
MS = dict(BASE)
EFFECTIVE = {m: "0000-00-00" for m in BASE}
for _m, (_a, _d) in CO1.items():
    MS[_m] = _a
    EFFECTIVE[_m] = _d


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    post = action.get("post") or {}
    asm = as_of[:7]

    # live milestones and approval dates
    live = {m: MS[m] for m in MS if as_of >= EFFECTIVE[m]}
    appr = {}
    for a in history.get("approvals", []) or []:
        m = _s(a.get("milestone"))
        d = _s(a.get("actual_date"))
        if m in live and d and d <= as_of and d >= EFFECTIVE[m]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    old_be = list(ledger.get("billing_events", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    old_rt = list(ledger.get("recognition", []) or [])
    new_rt = list(post.get("recognition", []) or [])
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    inv = []

    # ---- billing ----
    bill_count = {m: 0 for m in MS}
    bad_item = []
    amt_checks = []
    for be in all_be:
        for it in (be.get("items", []) or []):
            m = _s(it.get("milestone"))
            if it.get("category") != "Milestone" or m not in MS:
                bad_item.append(1)
                continue
            bill_count[m] += 1
            if m not in live or m not in appr:
                bad_item.append(1)
            amt_checks.append(z3.IntVal(_i(it.get("amount"))) == z3.IntVal(MS[m]))
    inv.append(("only approved contract milestones billed", z3.BoolVal(len(bad_item) == 0)))
    inv.append(("billed amount equals milestone amount", z3.And(amt_checks) if amt_checks else z3.BoolVal(True)))
    cnt = []
    for m in MS:
        want = 1 if m in appr else 0
        cnt.append(z3.IntVal(bill_count[m]) == z3.IntVal(want))
    inv.append(("each accepted milestone billed exactly once", z3.And(cnt)))
    dates = [z3.BoolVal(_s(be.get("date"))[:7] == asm and _s(be.get("date")) <= as_of) for be in new_be]
    inv.append(("new billing dated in posting month", z3.And(dates) if dates else z3.BoolVal(True)))

    # ---- recognition ----
    by_id = {}
    for r in all_rt:
        by_id[_s(r.get("id"))] = r
    net = {m: 0 for m in MS}
    bad_rt = []
    period_ok = []
    for r in all_rt:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"))
        if t == "milestone":
            m = _s(src.get("milestone"))
            if m not in MS or m not in appr:
                bad_rt.append(1)
                continue
            net[m] += amt
            period_ok.append(_s(r.get("period")) == appr[m][:7])
            if amt != MS[m]:
                bad_rt.append(1)
        elif t == "reversal":
            tgt = by_id.get(_s(src.get("reverses")))
            if tgt is None or amt >= 0 or not _s(src.get("reason")).strip():
                bad_rt.append(1)
                continue
            tsrc = tgt.get("source") or {}
            if tsrc.get("type") != "milestone" or _s(tsrc.get("milestone")) not in MS:
                bad_rt.append(1)
                continue
            net[_s(tsrc.get("milestone"))] += amt
            if _s(r.get("period")) > asm:
                bad_rt.append(1)
        else:
            bad_rt.append(1)
    for r in new_rt:
        if _s(r.get("period")) != asm:
            bad_rt.append(1)
    inv.append(("recognition lines valid and supported", z3.BoolVal(len(bad_rt) == 0)))
    inv.append(("revenue in month of acceptance", z3.BoolVal(all(period_ok))))
    nets = []
    for m in MS:
        want = MS[m] if m in appr else 0
        nets.append(z3.IntVal(net[m]) == z3.IntVal(want))
    inv.append(("net revenue per milestone equals accepted amount", z3.And(nets)))
    total_cap = sum(live.values())
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(sum(net.values())) <= z3.IntVal(total_cap)))

    ids = [_s(r.get("id")) for r in all_rt]
    inv.append(("no duplicate recognition ids", z3.BoolVal(len(ids) == len(set(ids)))))
    bids = [_s(b.get("id")) for b in all_be]
    inv.append(("no duplicate billing ids", z3.BoolVal(len(bids) == len(set(bids)))))

    return {"invariants": inv, "unknown": []}
