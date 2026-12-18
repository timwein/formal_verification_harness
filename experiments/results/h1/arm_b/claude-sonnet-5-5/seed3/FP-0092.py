import z3

AGREEMENT = "2026-02-26"
DEPOSIT = 12600000
MS = {
    "M1": (11200000, "2026-03-09"),
    "M2": (16800000, "2026-03-09"),
    "M3": (14000000, "2026-03-09"),
    "M4": (8400000, "2026-03-09"),
    "M5": (6000000, "2026-04-10"),
    "M6": (9900000, "2026-05-06"),
}


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    post = action.get("post") or {}
    L_be = list(ledger.get("billing_events") or [])
    L_rc = list(ledger.get("recognition") or [])
    P_be = list(post.get("billing_events") or [])
    P_rc = list(post.get("recognition") or [])
    all_be = L_be + P_be
    all_rc = L_rc + P_rc
    month = as_of[:7]

    # eligible approvals
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of and d >= MS[m][1]:
            if m not in appr or d < appr[m]:
                appr[m] = d
    order = sorted(appr.items(), key=lambda kv: (kv[1], kv[0]))
    remaining = DEPOSIT
    net = {}
    for m, d in order:
        c = min(MS[m][0], remaining)
        remaining -= c
        net[m] = MS[m][0] - c

    def bool_(b):
        return z3.BoolVal(bool(b))

    # billing scan
    bad_items = False
    dep_count = 0
    dep_ok = True
    ms_bill = {m: [] for m in MS}
    date_ok = True
    for be in all_be:
        bd = str(be.get("date", ""))
        is_post = be in P_be
        for it in be.get("items") or []:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                bad_items = True
                continue
            if cat == "Milestone" and it.get("milestone") in MS:
                m = it["milestone"]
                ms_bill[m].append(amt)
                if m not in appr or bd < appr[m] or bd > as_of:
                    date_ok = False
                if is_post and bd[:7] != month:
                    date_ok = False
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                dep_count += 1
                if amt != DEPOSIT or bd != AGREEMENT:
                    dep_ok = False
            else:
                bad_items = True
    ms_ok = []
    for m in MS:
        if m in appr:
            ms_ok.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in ms_bill[m]]) == z3.IntVal(net[m]))
            ms_ok.append(bool_(len(ms_bill[m]) == 1))
        else:
            ms_ok.append(bool_(len(ms_bill[m]) == 0))

    # recognition scan
    ids = {}
    for r in all_rc:
        ids[r.get("id")] = r
    rec = {m: [] for m in MS}
    rc_bad = False
    period_ok = True
    for r in all_rc:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            rc_bad = True
            continue
        if t == "milestone" and src.get("milestone") in MS:
            m = src["milestone"]
            rec[m].append(amt)
            if m not in appr or r.get("period") != appr[m][:7]:
                period_ok = False
        elif t == "reversal":
            tgt = ids.get(src.get("reverses"))
            tsrc = (tgt or {}).get("source") or {}
            if (tgt is None or not src.get("reason") or tsrc.get("type") != "milestone"
                    or tsrc.get("milestone") not in MS or amt >= 0):
                rc_bad = True
            else:
                rec[tsrc["milestone"]].append(amt)
        else:
            rc_bad = True
    rec_ok = []
    for m in MS:
        tgt = MS[m][0] if m in appr else 0
        rec_ok.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in rec[m]]) == z3.IntVal(tgt))

    be_ids = [b.get("id") for b in all_be]
    rc_ids = [r.get("id") for r in all_rc]
    uniq = len(set(map(str, be_ids))) == len(be_ids) and len(set(map(str, rc_ids))) == len(rc_ids)

    total_net = sum(net.values())
    return {
        "invariants": [
            ("only allowed billing items", bool_(not bad_items)),
            ("deposit invoiced once at agreed amount and date", bool_(dep_count == 1 and dep_ok)),
            ("milestone billed once, net of deposit, only after acceptance", z3.And(*ms_ok)),
            ("billing dates valid", bool_(date_ok)),
            ("only supported recognition lines", bool_(not rc_bad)),
            ("milestone revenue equals accepted milestones", z3.And(*rec_ok)),
            ("revenue in acceptance period", bool_(period_ok)),
            ("unique ids", bool_(uniq)),
            ("cumulative revenue within fee", z3.IntVal(sum(MS[m][0] for m in appr)) <= z3.IntVal(66300000)),
        ],
        "unknown": [],
    }
