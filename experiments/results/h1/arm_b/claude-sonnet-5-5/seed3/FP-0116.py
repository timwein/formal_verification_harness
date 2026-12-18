import z3

MS = {"M1": 2300000, "M2": 6900000, "M3": 4600000, "M4": 2300000,
      "M5": 6850000, "M6": 5015000}
CO_DATE = "2026-10-02"
HB_BASE = 4050000
HB_FULL = 4935000


def _lines(ledger, action):
    be = list((ledger or {}).get("billing_events", []) or [])
    rc = list((ledger or {}).get("recognition", []) or [])
    post = (action or {}).get("post", {}) or {}
    pbe = list(post.get("billing_events", []) or [])
    prc = list(post.get("recognition", []) or [])
    return be, rc, pbe, prc


def check(history, ledger, action):
    history = history or {}
    as_of = str((action or {}).get("as_of", ""))
    month = as_of[:7]
    be, rc, pbe, prc = _lines(ledger, action)

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m not in MS or not d or d > as_of:
            continue
        if m == "M6" and d < CO_DATE:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    five = all(m in appr for m in ["M1", "M2", "M3", "M4", "M5"])
    six = five and "M6" in appr and as_of >= CO_DATE
    if six:
        cap = HB_FULL
    elif five and max(appr[m] for m in ["M1", "M2", "M3", "M4", "M5"]) < CO_DATE:
        cap = HB_BASE
    else:
        cap = 0

    bad_item = 0
    bad_date = 0
    billed = {m: 0 for m in MS}
    hb_billed = 0
    for ev in be + pbe:
        d = str(ev.get("date", ""))
        isnew = ev in pbe
        if isnew and (not d or d > as_of):
            bad_date += 1
        for it in ev.get("items", []) or []:
            cat = it.get("category")
            amt = it.get("amount", 0)
            if not isinstance(amt, int):
                bad_item += 1
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    bad_item += 1
                    continue
                billed[m] += amt
                if isnew and m in appr and d < appr[m]:
                    bad_date += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_billed += amt
                if isnew and cap == 0:
                    bad_item += 1
            else:
                bad_item += 1

    # recognition
    rec = {m: 0 for m in MS}
    hb_rec = 0
    bad_rec = 0
    bad_period = 0
    allr = {}
    for l in rc + prc:
        if l.get("id") is not None:
            allr[l.get("id")] = l

    def attribute(l, depth=0):
        s = l.get("source", {}) or {}
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MS:
            return ("m", s.get("milestone"))
        if t == "holdback":
            return ("h", None)
        return None

    for l in rc + prc:
        s = l.get("source", {}) or {}
        t = s.get("type")
        amt = l.get("amount", 0)
        if not isinstance(amt, int):
            bad_rec += 1
            continue
        per = str(l.get("period", ""))
        if l in prc and per != month:
            bad_period += 1
        if l in rc and per > month:
            bad_period += 1
        if t in ("milestone", "holdback"):
            if amt < 0:
                bad_rec += 1
            k = attribute(l)
            if k is None:
                bad_rec += 1
            elif k[0] == "m":
                rec[k[1]] += amt
            else:
                hb_rec += amt
        elif t == "reversal":
            tgt = allr.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or not reason or amt >= 0:
                bad_rec += 1
                continue
            k = attribute(tgt)
            if k is None:
                bad_rec += 1
            elif k[0] == "m":
                rec[k[1]] += amt
            else:
                hb_rec += amt
        else:
            bad_rec += 1

    inv = []
    inv.append(("only allowed billing items", z3.IntVal(bad_item) == 0))
    inv.append(("billing dates valid", z3.IntVal(bad_date) == 0))
    for m, a in MS.items():
        exp = a if m in appr else 0
        inv.append(("milestone %s billed exactly when accepted" % m,
                    z3.IntVal(billed[m]) == z3.IntVal(exp)))
        inv.append(("milestone %s revenue equals earned" % m,
                    z3.IntVal(rec[m]) == z3.IntVal(exp)))
    inv.append(("holdback billed equals earned", z3.IntVal(hb_billed) == z3.IntVal(cap)))
    inv.append(("holdback revenue equals earned", z3.IntVal(hb_rec) == z3.IntVal(cap)))
    inv.append(("recognition lines valid", z3.IntVal(bad_rec) == 0))
    inv.append(("recognition periods valid", z3.IntVal(bad_period) == 0))
    total_cap = (sum(MS[m] for m in MS) + HB_FULL) if as_of >= CO_DATE else 27000000
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(sum(rec.values()) + hb_rec) <= z3.IntVal(total_cap)))
    return {"invariants": inv, "unknown": []}
