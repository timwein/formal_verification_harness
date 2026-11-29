import z3

MS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
HOLDBACK_PCT_TOTAL_PRE = 626000
TOTAL_PRE = 626000       # before CO1 effective 2026-05-01
TOTAL_POST = 747000      # from CO1
HOLDBACK_FINAL = 74700   # 10% of 747,000


def _amt(m, d):
    if m == "M1":
        return 56500 if d < "2026-05-01" else 39000
    if m == "M2":
        return 112500
    if m == "M3":
        if d < "2026-05-01":
            return 112500
        return 130000 if d < "2026-06-26" else 107000
    if m == "M4":
        return 84500
    if m == "M5":
        return 112500 if d < "2026-06-26" else 135500
    if m == "M6":
        return 84900
    if m == "M7":
        return 108900
    return 0


def _int(x):
    try:
        return int(x)
    except Exception:
        return 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    am = as_of[:7]
    post = action.get("post") or {}
    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # acceptance dates (earliest on/before as_of)
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    exp = {m: (_amt(m, appr[m]) if m in appr else None) for m in MS}
    final = all(m in appr for m in MS)
    final_date = max(appr.values()) if final else None
    total = TOTAL_PRE if as_of < "2026-05-01" else TOTAL_POST

    inv = []

    # ---- billing ----
    bad = 0
    bill_ms = {m: [] for m in MS}
    bill_hb = []
    timing_bad = 0
    for e in events:
        ed = str(e.get("date", ""))
        if ed > as_of:
            timing_bad += 1
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if cat == "Milestone" and it.get("milestone") in MS:
                m = it["milestone"]
                bill_ms[m].append(amt)
                if m not in appr or ed < appr[m]:
                    timing_bad += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                bill_hb.append(amt)
                if not final or ed < final_date:
                    timing_bad += 1
            else:
                bad += 1
    inv.append(("only milestone and holdback billing items", z3.BoolVal(bad == 0)))
    inv.append(("billing not before acceptance or after as_of", z3.BoolVal(timing_bad == 0)))
    for m in MS:
        e_amt = exp[m] if exp[m] is not None else 0
        s = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in bill_ms[m]])
        inv.append(("billed " + m + " equals amount earned", s == z3.IntVal(e_amt)))
    s = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in bill_hb])
    inv.append(("billed holdback equals amount on final acceptance",
                s == z3.IntVal(HOLDBACK_FINAL if final else 0)))

    # ---- recognition ----
    byid = {}
    for r in recs:
        rid = r.get("id")
        if rid not in byid:
            byid[rid] = r
    src_bad = 0
    rev_bad = 0
    per_bad = 0
    net_ms = {m: [] for m in MS}
    net_hb = []
    allamts = []
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        a = _int(r.get("amount"))
        p = str(r.get("period", ""))
        allamts.append(a)
        if p[:7] > am or p == "":
            per_bad += 1
        if t == "milestone" and s.get("milestone") in MS:
            m = s["milestone"]
            net_ms[m].append(a)
            if a <= 0:
                rev_bad += 1
            if m not in appr or p < appr[m][:7]:
                per_bad += 1
        elif t == "holdback":
            net_hb.append(a)
            if a <= 0:
                rev_bad += 1
            if not final or p < final_date[:7]:
                per_bad += 1
        elif t == "reversal":
            tgt = byid.get(s.get("reverses"))
            if tgt is None or not str(s.get("reason", "")).strip():
                rev_bad += 1
                continue
            ts = tgt.get("source") or {}
            tt = ts.get("type")
            ta = _int(tgt.get("amount"))
            if a >= 0 or tt not in ("milestone", "holdback") or a < -ta:
                rev_bad += 1
                continue
            if tt == "milestone" and ts.get("milestone") in MS:
                net_ms[ts["milestone"]].append(a)
            elif tt == "holdback":
                net_hb.append(a)
        else:
            src_bad += 1
    inv.append(("only milestone, holdback or reversal recognition", z3.BoolVal(src_bad == 0)))
    inv.append(("recognition lines well formed and supported", z3.BoolVal(rev_bad == 0)))
    inv.append(("recognition period not before earning or after as_of", z3.BoolVal(per_bad == 0)))
    for m in MS:
        e_amt = exp[m] if exp[m] is not None else 0
        s = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in net_ms[m]])
        inv.append(("recognized " + m + " equals amount earned", s == z3.IntVal(e_amt)))
    s = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in net_hb])
    inv.append(("recognized holdback equals amount on final acceptance",
                s == z3.IntVal(HOLDBACK_FINAL if final else 0)))
    tot = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in allamts])
    inv.append(("cumulative revenue within transaction price", tot <= z3.IntVal(total)))

    return {"invariants": inv, "unknown": []}
