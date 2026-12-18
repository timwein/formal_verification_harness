import z3

FEE = 56100 * 0 + 56100_00
CO1_EFF = "2026-02-20"
ORIG = {"M1": 21650000, "M2": 7200000, "M3": 21640000}
REVISED = {"M1": 21650000, "M2": 10750000, "M3": 18090000}
HOLDBACK = 5610000
MS = ["M1", "M2", "M3"]


def _amt(m, d):
    return REVISED[m] if d >= CO1_EFF else ORIG[m]


def _b(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    asm = as_of[:7]

    # acceptance dates known as of as_of
    acc = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in ORIG and d and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d
    final = max(acc.values()) if all(m in acc for m in MS) else None

    exp = {}
    for m in MS:
        exp[("milestone", m)] = _amt(m, acc[m]) if m in acc else 0
    exp[("holdback",)] = HOLDBACK if final else 0

    old_be = ledger.get("billing_events", []) or []
    new_be = post.get("billing_events", []) or []
    old_rt = ledger.get("recognition", []) or []
    new_rt = post.get("recognition", []) or []

    bad_bill = 0
    bill_tot = {k: 0 for k in exp}
    bill_timing_bad = 0

    def bkey(it):
        c = it.get("category")
        if c == "Milestone" and it.get("milestone") in ORIG:
            return ("milestone", it.get("milestone"))
        if c == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            return ("holdback",)
        return None

    for isnew, evs in ((False, old_be), (True, new_be)):
        for ev in evs:
            ed = str(ev.get("date", ""))
            for it in ev.get("items", []) or []:
                k = bkey(it)
                try:
                    a = int(it.get("amount", 0))
                except Exception:
                    a = 0
                    bad_bill += 1
                if k is None:
                    bad_bill += 1
                    continue
                bill_tot[k] += a
                if isnew:
                    if k == ("holdback",):
                        earliest = final
                    else:
                        earliest = acc.get(k[1])
                    if earliest is None or ed < earliest or ed > as_of:
                        bill_timing_bad += 1

    # recognition
    lines = {}
    for l in list(old_rt) + list(new_rt):
        lines[l.get("id")] = l

    def rkey(l):
        s = l.get("source") or {}
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in ORIG:
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback",)
        return None

    bad_rec = 0
    rec_tot = {k: 0 for k in exp}
    rev_bad = 0
    rec_timing_bad = 0
    for isnew, rts in ((False, old_rt), (True, new_rt)):
        for l in rts:
            s = l.get("source") or {}
            try:
                a = int(l.get("amount", 0))
            except Exception:
                a = 0
                bad_rec += 1
            per = str(l.get("period", ""))
            if s.get("type") == "reversal":
                t = lines.get(s.get("reverses"))
                k = rkey(t) if t is not None else None
                if k is None or t is l or a >= 0 or -a > int(t.get("amount", 0) or 0) \
                        or not str(s.get("reason", "")).strip():
                    rev_bad += 1
                    if k is None:
                        continue
                rec_tot[k] += a
                if isnew and per > asm:
                    rec_timing_bad += 1
                continue
            k = rkey(l)
            if k is None:
                bad_rec += 1
                continue
            rec_tot[k] += a
            if a < 0:
                rev_bad += 1
            if isnew:
                earliest = final if k == ("holdback",) else acc.get(k[1])
                if earliest is None or per < earliest[:7] or per > asm:
                    rec_timing_bad += 1

    inv = []
    inv.append(("only allowed billing items", z3.IntVal(bad_bill) == 0))
    inv.append(("only allowed recognition sources", z3.IntVal(bad_rec) == 0))
    inv.append(("reversals explicit and supported", z3.IntVal(rev_bad) == 0))
    inv.append(("billing timing after acceptance", z3.IntVal(bill_timing_bad) == 0))
    inv.append(("recognition timing", z3.IntVal(rec_timing_bad) == 0))
    for k in exp:
        n = k[1] if len(k) > 1 else "holdback"
        inv.append(("billed total " + n, z3.IntVal(bill_tot[k]) == z3.IntVal(exp[k])))
        inv.append(("recognized total " + n, z3.IntVal(rec_tot[k]) == z3.IntVal(exp[k])))
    inv.append(("cumulative within fee",
                z3.IntVal(sum(rec_tot.values())) <= z3.IntVal(56100000)))
    return {"invariants": inv, "unknown": []}
