import z3

AGREEMENT = "2026-06-19"
TOTAL = 19400000
DEPOSIT = 4800000
MS = {"M1": 3700000, "M2": 5550000, "M3": 2750000,
      "M4": 1850000, "M5": 1850000, "M6": 3700000}


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _s(x):
    return x if isinstance(x, str) else ""


def _sum(l):
    r = z3.IntVal(0)
    for x in l:
        r = r + z3.IntVal(x)
    return r


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _s(action.get("as_of"))
    aperiod = as_of[:7]

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # acceptance facts
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    order = sorted(appr.keys(), key=lambda m: (appr[m], m))
    rem = DEPOSIT
    expbill = {m: 0 for m in MS}
    for m in order:
        c = min(rem, MS[m])
        rem -= c
        expbill[m] = MS[m] - c

    bad_items = 0
    ms_net = {m: [] for m in MS}
    ms_cnt = {m: 0 for m in MS}
    dep_amts = []
    timing_bad = 0
    ids = []
    for e in events:
        ids.append(_s(e.get("id")))
        ed = _s(e.get("date"))
        if not ed or ed > as_of:
            timing_bad += 1
        for it in e.get("items") or []:
            cat = it.get("category")
            if cat == "Milestone" and it.get("milestone") in MS:
                m = it["milestone"]
                ms_net[m].append(_i(it.get("amount")))
                ms_cnt[m] += 1
                if m not in appr or ed < appr[m]:
                    timing_bad += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                dep_amts.append(_i(it.get("amount")))
                if ed != AGREEMENT:
                    timing_bad += 1
            else:
                bad_items += 1

    byid = {}
    for r in recs:
        byid[_s(r.get("id"))] = r
    rids = [_s(r.get("id")) for r in recs]
    rec_net = {m: [] for m in MS}
    rec_bad = 0
    rec_timing = 0
    all_rec = []
    for r in recs:
        amt = _i(r.get("amount"))
        all_rec.append(amt)
        src = r.get("source") or {}
        t = src.get("type")
        per = _s(r.get("period"))
        if not per or per > aperiod:
            rec_timing += 1
        if t == "milestone" and src.get("milestone") in MS:
            m = src["milestone"]
            rec_net[m].append(amt)
            if m not in appr or per != appr[m][:7] or amt < 0:
                rec_timing += 1
        elif t == "reversal":
            tgt = byid.get(_s(src.get("reverses")))
            tsrc = (tgt or {}).get("source") or {}
            if (tgt is None or tsrc.get("type") != "milestone" or tsrc.get("milestone") not in MS
                    or amt >= 0 or not _s(src.get("reason")).strip()):
                rec_bad += 1
            else:
                rec_net[tsrc["milestone"]].append(amt)
        else:
            rec_bad += 1

    inv = []
    for m in sorted(MS):
        inv.append(("billing " + m + " net of deposit credit",
                    _sum(ms_net[m]) == z3.IntVal(expbill[m])))
        inv.append(("billing " + m + " once", z3.IntVal(ms_cnt[m]) <= 1))
        inv.append(("revenue " + m + " on acceptance",
                    _sum(rec_net[m]) == z3.IntVal(MS[m] if m in appr else 0)))
    inv.append(("deposit invoiced once on agreement date",
                _sum(dep_amts) == z3.IntVal(DEPOSIT if as_of >= AGREEMENT else 0)))
    inv.append(("deposit single item", z3.IntVal(len(dep_amts)) <= 1))
    inv.append(("only allowed billing items", z3.IntVal(bad_items) == 0))
    inv.append(("billing timing", z3.IntVal(timing_bad) == 0))
    inv.append(("recognition sources valid", z3.IntVal(rec_bad) == 0))
    inv.append(("recognition timing", z3.IntVal(rec_timing) == 0))
    inv.append(("unique billing ids", z3.IntVal(len(ids)) == z3.IntVal(len(set(ids)))))
    inv.append(("unique recognition ids", z3.IntVal(len(rids)) == z3.IntVal(len(set(rids)))))
    inv.append(("cumulative revenue within fee", _sum(all_rec) <= z3.IntVal(TOTAL)))
    inv.append(("cumulative billing within fee",
                _sum([x for m in MS for x in ms_net[m]] + dep_amts) <= z3.IntVal(TOTAL)))
    return {"invariants": inv, "unknown": []}
