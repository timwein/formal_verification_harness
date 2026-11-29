import z3

FEE = 56100000
HOLDBACK = 5610000
CO1_EFFECTIVE = "2026-02-20"
ORIG = {"M1": 21650000, "M2": 7200000, "M3": 21640000}
REVISED = {"M1": 21650000, "M2": 10750000, "M3": 18090000}
MILESTONES = ["M1", "M2", "M3"]


def _amt(m, d):
    return ORIG[m] if d < CO1_EFFECTIVE else REVISED[m]


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    as_m = as_of[:7]
    post = action.get("post") or {}

    # acceptance dates known as of as_of
    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in ORIG and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    all_acc = all(m in appr for m in MILESTONES)
    final_date = max(appr.values()) if all_acc else None

    bes = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    inv = []

    # ---- billing ----
    bad_items = 0
    bill_cnt = {m: 0 for m in MILESTONES}
    bill_sum = {m: 0 for m in MILESTONES}
    hb_cnt = 0
    hb_sum = 0
    late_events = 0
    for be in bes:
        if str(be.get("date", "")) > as_of:
            late_events += 1
        for it in be.get("items", []) or []:
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                bad_items += 1
                continue
            if cat == "Milestone" and it.get("milestone") in ORIG:
                bill_cnt[it["milestone"]] += 1
                bill_sum[it["milestone"]] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_cnt += 1
                hb_sum += amt
            else:
                bad_items += 1
    inv.append(("only milestone and holdback billing allowed", z3.IntVal(bad_items) == 0))
    inv.append(("no billing dated after as_of", z3.IntVal(late_events) == 0))
    for m in MILESTONES:
        exp_c = 1 if m in appr else 0
        exp_s = _amt(m, appr[m]) if m in appr else 0
        inv.append(("milestone %s billed once, when accepted, at correct amount" % m,
                    z3.And(z3.IntVal(bill_cnt[m]) == exp_c, z3.IntVal(bill_sum[m]) == exp_s)))
    inv.append(("holdback billed once, only after final acceptance, correct amount",
                z3.And(z3.IntVal(hb_cnt) == (1 if all_acc else 0),
                       z3.IntVal(hb_sum) == (HOLDBACK if all_acc else 0))))

    ids = [be.get("id") for be in bes] 
    inv.append(("billing event ids unique", z3.BoolVal(len(ids) == len(set(map(str, ids))))))

    # ---- recognition ----
    rids = [r.get("id") for r in recs]
    inv.append(("recognition ids unique", z3.BoolVal(len(rids) == len(set(map(str, rids))))))
    byid = {}
    for r in recs:
        byid[r.get("id")] = r

    bad = 0
    net = {m: 0 for m in MILESTONES}
    net_hb = 0
    timing_bad = 0
    rev_bad = 0
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _int(r.get("amount"))
        per = str(r.get("period", ""))
        if amt is None:
            bad += 1
            continue
        if per > as_m or len(per) != 7:
            timing_bad += 1
        if t == "milestone" and src.get("milestone") in ORIG:
            m = src["milestone"]
            net[m] += amt
            if amt <= 0 or m not in appr or per < appr[m][:7]:
                timing_bad += 1
        elif t == "holdback":
            net_hb += amt
            if amt <= 0 or not all_acc or per < final_date[:7]:
                timing_bad += 1
        elif t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or amt >= 0 or not reason or not isinstance(reason, str) or not reason.strip():
                rev_bad += 1
                continue
            tamt = _int(tgt.get("amount"))
            ts = tgt.get("source") or {}
            if tamt is None or tamt <= 0 or -amt > tamt or ts.get("type") not in ("milestone", "holdback"):
                rev_bad += 1
                continue
            if ts["type"] == "milestone" and ts.get("milestone") in ORIG:
                net[ts["milestone"]] += amt
            elif ts["type"] == "holdback":
                net_hb += amt
        else:
            bad += 1
    inv.append(("only milestone, holdback and supported reversal recognition allowed", z3.IntVal(bad) == 0))
    inv.append(("recognition not before acceptance or after as_of", z3.IntVal(timing_bad) == 0))
    inv.append(("reversals explicit, reasoned and within original", z3.IntVal(rev_bad) == 0))
    for m in MILESTONES:
        exp = _amt(m, appr[m]) if m in appr else 0
        inv.append(("milestone %s net revenue equals earned amount" % m, z3.IntVal(net[m]) == exp))
    inv.append(("holdback net revenue equals earned amount",
                z3.IntVal(net_hb) == (HOLDBACK if all_acc else 0)))
    total = sum(net.values()) + net_hb
    inv.append(("cumulative revenue within fixed fee", z3.IntVal(total) <= FEE))

    return {"invariants": inv, "unknown": []}
