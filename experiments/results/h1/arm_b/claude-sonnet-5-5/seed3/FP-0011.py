import z3

AGREEMENT = "2026-06-19"
DEPOSIT = 4800000
MS = {"M1": 3700000, "M2": 5550000, "M3": 2750000,
      "M4": 1850000, "M5": 1850000, "M6": 3700000}
ORDER = ["M1", "M2", "M3", "M4", "M5", "M6"]
TOTAL = 19400000


def _l(x):
    return x if isinstance(x, list) else []


def _d(x):
    return x if isinstance(x, dict) else {}


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history, ledger, action = _d(history), _d(ledger), _d(action)
    post = _d(action.get("post"))
    as_of = str(action.get("as_of", ""))
    V = z3.IntVal
    inv = []

    events = _l(ledger.get("billing_events")) + _l(post.get("billing_events"))
    recs = _l(ledger.get("recognition")) + _l(post.get("recognition"))

    # approvals known by as_of (earliest per milestone)
    appr = {}
    for a in _l(history.get("approvals")):
        a = _d(a)
        m, dt = a.get("milestone"), str(a.get("actual_date", ""))
        if m in MS and dt and dt <= as_of:
            if m not in appr or dt < appr[m]:
                appr[m] = dt
    seq = sorted(appr, key=lambda m: (appr[m], ORDER.index(m)))
    credit = {}
    used = 0
    for m in seq:
        c = min(MS[m], max(0, DEPOSIT - used))
        credit[m] = c
        used += c
    net_bill = {m: MS[m] - credit[m] for m in seq}

    # billing scan
    bad = 0
    dep_cnt = 0
    dep_amt = 0
    dep_bad_date = 0
    mil = {m: [] for m in MS}
    ids = set()
    dup = 0
    future = 0
    for e in events:
        e = _d(e)
        eid = e.get("id")
        if eid in ids:
            dup += 1
        ids.add(eid)
        edate = str(e.get("date", ""))
        if edate > as_of or not edate:
            future += 1
        for it in _l(e.get("items")):
            it = _d(it)
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Milestone" and it.get("milestone") in MS:
                mil[it["milestone"]].append((amt, edate))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                dep_cnt += 1
                dep_amt += amt
                if edate != AGREEMENT:
                    dep_bad_date += 1
            else:
                bad += 1
    inv.append(("only allowed billing items", V(bad) == 0))
    inv.append(("unique billing event ids", V(dup) == 0))
    inv.append(("billing not dated after as_of", V(future) == 0))
    inv.append(("deposit invoiced once for 48000",
                z3.And(V(dep_cnt) == 1, V(dep_amt) == V(DEPOSIT))))
    inv.append(("deposit invoiced on agreement date", V(dep_bad_date) == 0))

    for m in ORDER:
        items = mil[m]
        cnt = len(items)
        tot = sum(a for a, _ in items)
        if m in appr:
            exp = net_bill[m]
            ok_cnt = (V(cnt) == 1) if exp > 0 else (V(cnt) <= 1)
            inv.append(("billing of " + m + " net of deposit",
                        z3.And(ok_cnt, V(tot) == V(exp))))
            late = sum(1 for _, d in items if d < appr[m])
            inv.append(("billing date of " + m + " not before acceptance", V(late) == 0))
        else:
            inv.append(("no billing of unaccepted " + m, V(cnt) == 0))

    # recognition scan
    byid = {}
    for r in recs:
        r = _d(r)
        byid[r.get("id")] = r
    rbad = 0
    net = {m: 0 for m in MS}
    rids = set()
    rdup = 0
    pbad = 0
    for r in recs:
        r = _d(r)
        if r.get("id") in rids:
            rdup += 1
        rids.add(r.get("id"))
        src = _d(r.get("source"))
        t = src.get("type")
        amt = _i(r.get("amount"))
        per = str(r.get("period", ""))
        if per[:7] > as_of[:7] or not per:
            pbad += 1
        if t == "milestone" and src.get("milestone") in MS:
            m = src["milestone"]
            net[m] += amt
            if amt <= 0:
                rbad += 1
            if m not in appr or per != appr[m][:7]:
                pbad += 1
        elif t == "reversal":
            tg = _d(byid.get(src.get("reverses")))
            tsrc = _d(tg.get("source"))
            if (tsrc.get("type") == "milestone" and tsrc.get("milestone") in MS
                    and amt < 0 and str(src.get("reason", "")).strip()):
                net[tsrc["milestone"]] += amt
            else:
                rbad += 1
        else:
            rbad += 1
    inv.append(("only supported recognition lines", V(rbad) == 0))
    inv.append(("unique recognition ids", V(rdup) == 0))
    inv.append(("milestone revenue in acceptance month", V(pbad) == 0))
    for m in ORDER:
        exp = MS[m] if m in appr else 0
        inv.append(("revenue of " + m + " equals amount once accepted",
                    V(net[m]) == V(exp)))
    inv.append(("cumulative revenue within fee",
                V(sum(net.values())) <= V(TOTAL)))
    return {"invariants": inv, "unknown": []}
