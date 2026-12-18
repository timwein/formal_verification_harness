import z3

MS = {"M1": 4000000, "M2": 9950000, "M3": 11950000, "M4": 4900000}
EFF = {"M1": "0000-00-00", "M2": "0000-00-00", "M3": "0000-00-00", "M4": "2026-08-26"}
TERM_START = "2026-05-25"


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    asof_month = as_of[:7]

    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    active = {}
    for m in MS:
        active[m] = (m in appr) and as_of >= EFF[m] and appr[m] >= TERM_START
    expected = {m: (MS[m] if active[m] else 0) for m in MS}

    bad_bill = []   # structural violations in billing
    billed = {m: [] for m in MS}
    for be in bes:
        bd = str(be.get("date", ""))
        for it in be.get("items") or []:
            if it.get("category") != "Milestone" or it.get("milestone") not in MS:
                bad_bill.append(1)
                continue
            m = it["milestone"]
            amt = it.get("amount", 0)
            if not isinstance(amt, int):
                bad_bill.append(1)
                continue
            billed[m].append(amt)
            if amt != MS[m]:
                bad_bill.append(1)
            if m in appr and (bd < appr[m] or bd > as_of):
                bad_bill.append(1)
            if m not in appr:
                bad_bill.append(1)

    line_src = {}
    for r in recs:
        line_src[r.get("id")] = r.get("source") or {}

    bad_rec = []
    recog = {m: [] for m in MS}
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        amt = r.get("amount", 0)
        per = str(r.get("period", ""))
        if not isinstance(amt, int):
            bad_rec.append(1)
            continue
        if per > asof_month:
            bad_rec.append(1)
        if t == "milestone" and s.get("milestone") in MS:
            m = s["milestone"]
            recog[m].append(amt)
            if amt <= 0:
                bad_rec.append(1)
            if m not in appr or per < appr[m][:7]:
                bad_rec.append(1)
        elif t == "reversal":
            tgt = line_src.get(s.get("reverses"))
            reason = s.get("reason")
            if (tgt is None or tgt.get("type") != "milestone"
                    or tgt.get("milestone") not in MS
                    or not isinstance(reason, str) or not reason.strip()
                    or amt >= 0):
                bad_rec.append(1)
            else:
                recog[tgt["milestone"]].append(amt)
        else:
            bad_rec.append(1)

    def S(xs):
        return z3.Sum([z3.IntVal(x) for x in xs]) if xs else z3.IntVal(0)

    inv = []
    inv.append(("billing entries valid", z3.BoolVal(len(bad_bill) == 0)))
    inv.append(("recognition entries valid", z3.BoolVal(len(bad_rec) == 0)))
    for m in sorted(MS):
        inv.append(("billed " + m + " matches acceptance", S(billed[m]) == z3.IntVal(expected[m])))
        inv.append(("recognized " + m + " matches acceptance", S(recog[m]) == z3.IntVal(expected[m])))
    price = sum(MS[m] for m in MS if as_of >= EFF[m])
    allrec = [x for m in MS for x in recog[m]]
    allbill = [x for m in MS for x in billed[m]]
    inv.append(("cumulative revenue within price", S(allrec) <= z3.IntVal(price)))
    inv.append(("cumulative billing within price", S(allbill) <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
