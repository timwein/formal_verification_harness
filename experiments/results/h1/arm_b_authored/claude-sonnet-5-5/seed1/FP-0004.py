import z3
import datetime

FEE = 84300000
MS = {
    "M1": ("2026-02-20", 21100000),
    "M2": ("2026-03-27", 12650000),
    "M3": ("2026-04-27", 21100000),
    "M4": ("2026-06-08", 25235000),
}
HOLDBACK = 4215000 * 1  # cents: $42,150 -> 4,215,000
GRACE_DAYS = 10
RATE_PER_WEEK_PM = 5     # 0.50% = 5 per mille
CAP_PM = 100             # 10%


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _mon(p):
    try:
        y, m = p.split("-")
        return int(y) * 12 + int(m)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _net(m, acc):
    tdate, amt = MS[m]
    days = (acc - _d(tdate)).days
    red = 0
    if days > GRACE_DAYS:
        weeks = (days - GRACE_DAYS) // 7
        pm = min(weeks * RATE_PER_WEEK_PM, CAP_PM)
        red = amt * pm // 1000
    return amt - red


def check(history, ledger, action):
    inv = []
    unknown = []
    V = z3.IntVal
    as_of = _d(action.get("as_of")) if isinstance(action, dict) else None
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    as_m = as_of.year * 12 + as_of.month

    # acceptance dates
    acc = {}
    for a in (history or {}).get("approvals", []) or []:
        try:
            m = a.get("milestone")
            d = _d(a.get("actual_date"))
            if m in MS and d is not None and d <= as_of:
                if m not in acc or d < acc[m]:
                    acc[m] = d
        except Exception:
            pass
    final = len(acc) == len(MS)
    final_date = max(acc.values()) if final else None

    post = (action.get("post") or {}) if isinstance(action, dict) else {}
    bes = list((ledger or {}).get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list((ledger or {}).get("recognition", []) or []) + list(post.get("recognition", []) or [])

    # ---- billing
    bad_bill = 0
    bill = {m: [] for m in MS}
    hb_bill = []
    ids = []
    date_bad = 0
    for e in bes:
        try:
            ids.append(e.get("id"))
            ed = _d(e.get("date"))
            if ed is None or ed > as_of:
                date_bad += 1
            for it in e.get("items", []) or []:
                cat = it.get("category")
                amt = it.get("amount")
                if not _isint(amt):
                    bad_bill += 1
                    continue
                if cat == "Milestone" and it.get("milestone") in MS:
                    m = it["milestone"]
                    bill[m].append(amt)
                    if m not in acc or ed is None or ed < acc[m]:
                        date_bad += 1
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                    hb_bill.append(amt)
                    if not final or ed is None or ed < final_date:
                        date_bad += 1
                else:
                    bad_bill += 1
        except Exception:
            bad_bill += 1
    inv.append(("only allowed billing items", V(bad_bill) == 0))
    inv.append(("billing dated on/before as_of and not before acceptance", V(date_bad) == 0))
    for m in MS:
        exp = _net(m, acc[m]) if m in acc else 0
        inv.append(("billing " + m + " equals net milestone amount once accepted, once",
                    z3.Sum([V(x) for x in bill[m]] + [V(0)]) == V(exp)))
        inv.append(("billing " + m + " at most one item", V(len(bill[m])) <= (1 if m in acc else 0)))
    inv.append(("holdback billed only on final acceptance, once, full amount",
                z3.Sum([V(x) for x in hb_bill] + [V(0)]) == V(HOLDBACK if final else 0)))
    inv.append(("holdback billed at most one item", V(len(hb_bill)) <= (1 if final else 0)))

    # ---- recognition
    byid = {}
    for r in recs:
        try:
            byid[r.get("id")] = r
        except Exception:
            pass
    rev = {m: [] for m in MS}
    hb_rev = []
    bad_rec = 0
    per_bad = 0
    for r in recs:
        try:
            amt = r.get("amount")
            src = r.get("source") or {}
            t = src.get("type")
            pm = _mon(r.get("period"))
            ids.append(r.get("id"))
            if not _isint(amt) or pm is None or pm > as_m:
                per_bad += 1
                if not _isint(amt):
                    continue
            if t == "reversal":
                tgt = byid.get(src.get("reverses"))
                reason = src.get("reason")
                if amt >= 0 or not isinstance(reason, str) or not reason.strip() or tgt is None:
                    bad_rec += 1
                    continue
                ts = tgt.get("source") or {}
                tt = ts.get("type")
                if tt == "milestone" and ts.get("milestone") in MS:
                    rev[ts["milestone"]].append(amt)
                elif tt == "holdback":
                    hb_rev.append(amt)
                else:
                    bad_rec += 1
            elif t == "milestone" and src.get("milestone") in MS:
                m = src["milestone"]
                if amt < 0:
                    bad_rec += 1
                rev[m].append(amt)
                if m not in acc or pm is None or pm < acc[m].year * 12 + acc[m].month:
                    per_bad += 1
            elif t == "holdback":
                if amt < 0:
                    bad_rec += 1
                hb_rev.append(amt)
                if not final or pm is None or pm < final_date.year * 12 + final_date.month:
                    per_bad += 1
            else:
                bad_rec += 1
        except Exception:
            bad_rec += 1
    inv.append(("only allowed recognition lines", V(bad_rec) == 0))
    inv.append(("recognition period valid, not before acceptance, not after as_of", V(per_bad) == 0))
    for m in MS:
        exp = _net(m, acc[m]) if m in acc else 0
        inv.append(("net revenue " + m + " equals earned net amount",
                    z3.Sum([V(x) for x in rev[m]] + [V(0)]) == V(exp)))
    inv.append(("net holdback revenue only on final acceptance",
                z3.Sum([V(x) for x in hb_hb] + [V(0)]) == V(HOLDBACK if final else 0)
                if False else z3.Sum([V(x) for x in hb_rev] + [V(0)]) == V(HOLDBACK if final else 0)))
    total_rev = sum(sum(v) for v in rev.values()) + sum(hb_rev)
    total_bill = sum(sum(v) for v in bill.values()) + sum(hb_bill)
    inv.append(("cumulative revenue within fixed fee", V(total_rev) <= V(FEE)))
    inv.append(("cumulative billing within fixed fee", V(total_bill) <= V(FEE)))
    ids = [i for i in ids]
    dup = len(ids) - len(set(map(str, ids)))
    inv.append(("no duplicate ids", V(dup) == 0))

    return {"invariants": inv, "unknown": unknown}
