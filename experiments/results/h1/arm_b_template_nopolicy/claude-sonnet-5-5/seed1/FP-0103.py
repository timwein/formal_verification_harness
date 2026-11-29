import z3

CO1 = "2026-05-01"
CO2 = "2026-06-26"
MS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]


def _amt(m, d):
    if m == "M1":
        return 56500 if d < CO1 else 39000
    if m == "M2":
        return 112500
    if m == "M3":
        return 112500 if d < CO1 else (130000 if d < CO2 else 107000)
    if m == "M4":
        return 84500
    if m == "M5":
        return 112500 if d < CO2 else 135500
    if m == "M6":
        return 84900
    if m == "M7":
        return 108900 if d >= CO1 else None
    return None


def _z(n):
    return z3.IntVal(int(n)) == z3.IntVal(0)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # approvals
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of and _amt(m, d) is not None:
            if m not in appr or d < appr[m]:
                appr[m] = d
    mset = MS if as_of >= CO1 else MS[:6]
    fa = None
    if all(m in appr for m in mset):
        fa = max(appr[m] for m in mset)
    hb = 74700 if as_of >= CO1 else 62600
    tp = 747000 if as_of >= CO1 else 626000

    # billing
    b_struct = 0
    b_ms = 0
    b_hb = 0
    ms_count = {}
    hb_count = 0
    for e in bes:
        ed = str((e or {}).get("date", ""))
        if not ed or ed > as_of:
            b_struct += 1
        for it in (e or {}).get("items") or []:
            cat = it.get("category")
            amt = it.get("amount")
            if cat == "Milestone":
                m = it.get("milestone")
                ms_count[m] = ms_count.get(m, 0) + 1
                if m not in appr or amt != _amt(m, appr[m]) or ed < appr[m]:
                    b_ms += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_count += 1
                if fa is None or amt != hb or ed < fa:
                    b_hb += 1
            else:
                b_struct += 1
    b_dup = sum(1 for m, c in ms_count.items() if c > 1) + (1 if hb_count > 1 else 0)
    b_miss = sum(1 for m in appr if ms_count.get(m, 0) == 0)
    if fa is not None and hb_count == 0:
        b_miss += 1

    # recognition
    r_struct = 0
    r_line = 0
    r_rev = 0
    ids = {}
    for r in recs:
        if r.get("id") is not None:
            ids[r.get("id")] = r
    net = {}
    revtot = {}
    total = 0
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        amt = r.get("amount")
        per = str(r.get("period", ""))
        if not isinstance(amt, int) or not per:
            r_struct += 1
            continue
        total += amt
        if per[:7] > as_of[:7]:
            r_line += 1
        if t == "milestone":
            m = s.get("milestone")
            net[m] = net.get(m, 0) + amt
            if m not in appr or amt != _amt(m, appr[m]) or per[:7] != appr[m][:7]:
                r_line += 1
        elif t == "holdback":
            net["HB"] = net.get("HB", 0) + amt
            if fa is None or amt != hb or per[:7] != fa[:7]:
                r_line += 1
        elif t == "reversal":
            tg = ids.get(s.get("reverses"))
            if tg is None or amt >= 0 or not s.get("reason") \
                    or (tg.get("source") or {}).get("type") == "reversal":
                r_rev += 1
                continue
            tid = tg.get("id")
            revtot[tid] = revtot.get(tid, 0) + amt
            if revtot[tid] < -tg.get("amount", 0):
                r_rev += 1
            ts = tg.get("source") or {}
            if ts.get("type") == "milestone":
                net[ts.get("milestone")] = net.get(ts.get("milestone"), 0) + amt
            elif ts.get("type") == "holdback":
                net["HB"] = net.get("HB", 0) + amt
            total_adj = 0
        else:
            r_struct += 1
    r_net = 0
    for m in MS:
        exp = _amt(m, appr[m]) if m in appr else 0
        if net.get(m, 0) != exp:
            r_net += 1
    if net.get("HB", 0) != (hb if fa is not None else 0):
        r_net += 1
    for k in net:
        if k not in MS and k != "HB":
            r_net += 1

    return {
        "invariants": [
            ("billing entries allowed and dated", _z(b_struct)),
            ("milestone billed only when accepted at correct amount", _z(b_ms)),
            ("holdback billed only at final acceptance", _z(b_hb)),
            ("no duplicate billing", _z(b_dup)),
            ("accepted items billed", _z(b_miss)),
            ("recognition entries allowed", _z(r_struct)),
            ("recognition amount and period correct", _z(r_line)),
            ("reversals explicit and supported", _z(r_rev)),
            ("net recognition equals earned, no duplicates or omissions", _z(r_net)),
            ("cumulative revenue within transaction price",
             z3.IntVal(int(total)) <= z3.IntVal(tp)),
        ],
        "unknown": [],
    }
