import z3

FEE = 61000000
MS = {"M1": 23200000, "M2": 17400000, "M3": 17350000}
HOLD = 3050000
M2_ID = "M2"


def _s(x):
    return x if isinstance(x, str) else ""


def _acceptance(history, as_of):
    acc = {}
    unknown = []
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in MS and d and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d
    dets = history.get("determinations", []) or []
    for c in history.get("claims", []) or []:
        if c.get("milestone") != M2_ID:
            continue
        cd = _s(c.get("claimed_date"))
        if not cd or cd > as_of:
            continue
        j = c.get("judgment")
        found = False
        for d in dets:
            dd = _s(d.get("date"))
            if d.get("judgment") == j and dd and dd <= as_of:
                found = True
                if d.get("granted") is True:
                    if M2_ID not in acc or dd < acc[M2_ID]:
                        acc[M2_ID] = dd
        if not found and M2_ID not in acc:
            unknown.append("M2 substantial completion claimed; no recorded Client determination")
    return acc, unknown


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    as_m = as_of[:7]
    post = action.get("post") or {}
    acc, unknown = _acceptance(history, as_of)
    unknown = list(dict.fromkeys(unknown))
    final = None
    if all(m in acc for m in MS):
        final = max(acc.values())

    bes = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    bad_cat = 0
    bad_amt = 0
    bad_time = 0
    mcount = {m: 0 for m in MS}
    hcount = 0
    for be in bes:
        bd = _s(be.get("date"))
        if bd > as_of:
            bad_time += 1
        for it in be.get("items", []) or []:
            cat = it.get("category")
            amt = it.get("amount")
            if cat == "Milestone":
                m = it.get("milestone")
                if m in MS:
                    mcount[m] += 1
                    if amt != MS[m]:
                        bad_amt += 1
                    if m not in acc or bd < acc[m]:
                        bad_time += 1
                else:
                    bad_cat += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hcount += 1
                if amt != HOLD:
                    bad_amt += 1
                if final is None or bd < final:
                    bad_time += 1
            else:
                bad_cat += 1

    byid = {}
    for r in recs:
        byid[r.get("id")] = r
    reversed_ids = set()
    bad_rev = 0
    bad_src = 0
    rcount = {m: 0 for m in MS}
    rhold = 0
    bad_ramt = 0
    bad_rtime = 0
    total = 0
    dup_ids = len(recs) - len(set(str(r.get("id")) for r in recs))
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        per = _s(r.get("period"))
        if not isinstance(amt, int):
            bad_ramt += 1
            continue
        total += amt
        if per > as_m or not per:
            bad_rtime += 1
        if t == "reversal":
            o = byid.get(src.get("reverses"))
            if o is None or amt != -(o.get("amount") if isinstance(o.get("amount"), int) else 0) \
                    or not _s(src.get("reason")).strip() or amt >= 0:
                bad_rev += 1
            else:
                reversed_ids.add(src.get("reverses"))
        elif t not in ("milestone", "holdback"):
            bad_src += 1
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        per = _s(r.get("period"))
        if r.get("id") in reversed_ids or not isinstance(amt, int):
            continue
        if t == "milestone":
            m = src.get("milestone")
            if m in MS:
                rcount[m] += 1
                if amt != MS[m]:
                    bad_ramt += 1
                if m not in acc or per < acc[m][:7]:
                    bad_rtime += 1
            else:
                bad_src += 1
        elif t == "holdback":
            rhold += 1
            if amt != HOLD:
                bad_ramt += 1
            if final is None or per < final[:7]:
                bad_rtime += 1

    I = z3.IntVal
    inv = []
    inv.append(("only milestone and holdback billing", I(bad_cat) == 0))
    inv.append(("billing amounts match contract", I(bad_amt) == 0))
    inv.append(("billing timing after acceptance", I(bad_time) == 0))
    for m in MS:
        inv.append(("billing count " + m, I(mcount[m]) == I(1 if m in acc else 0)))
    hdue = 1 if final is not None else 0
    inv.append(("holdback billing count", I(hcount) == I(hdue)))
    inv.append(("recognition source allowed", I(bad_src) == 0))
    inv.append(("reversals supported", I(bad_rev) == 0))
    inv.append(("recognition amounts match contract", I(bad_ramt) == 0))
    inv.append(("recognition timing", I(bad_rtime) == 0))
    for m in MS:
        inv.append(("recognition count " + m, I(rcount[m]) == I(1 if m in acc else 0)))
    inv.append(("holdback recognition count", I(rhold) == I(hdue)))
    inv.append(("no duplicate line ids", I(dup_ids) == 0))
    inv.append(("cumulative revenue within fee", z3.And(I(total) >= 0, I(total) <= I(FEE))))
    return {"invariants": inv, "unknown": unknown}
