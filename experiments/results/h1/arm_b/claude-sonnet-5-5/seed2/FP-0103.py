import z3

EFF1 = "2026-05-01"
EFF2 = "2026-06-26"
BASE = {"M1": 56500_00, "M2": 112500_00, "M3": 112500_00, "M4": 84500_00,
        "M5": 112500_00, "M6": 84900_00}
CO1 = {"M1": 39000_00, "M3": 130000_00, "M7": 108900_00}
CO2 = {"M3": 107000_00, "M5": 135500_00}
ALL = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
HOLD_BASE = 62600_00
HOLD_CO1 = 74700_00


def _amt(m, d):
    """Milestone amount in effect on date d; None if milestone doesn't exist yet."""
    if m == "M7":
        if d < EFF1:
            return None
        return CO1["M7"]
    a = BASE.get(m)
    if a is None:
        return None
    if d >= EFF1 and m in CO1:
        a = CO1[m]
    if d >= EFF2 and m in CO2:
        a = CO2[m]
    return a


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _s(x):
    return x if isinstance(x, str) else ""


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # earned facts
    earned = {}
    bad_accept = False
    for a in history.get("approvals") or []:
        m = _s(a.get("milestone"))
        d = _s(a.get("actual_date"))
        if m not in ALL or not d or d > as_of:
            continue
        if m not in earned or d < earned[m]:
            earned[m] = d
    exp = {}
    for m, d in earned.items():
        a = _amt(m, d)
        if a is None:
            bad_accept = True
            a = 0
        exp[m] = a
    final = None
    if all(m in earned for m in ALL):
        final = max(earned.values())
    hold_exp = HOLD_CO1 if final else 0
    price = HOLD_CO1 + sum(CO1.get("M7", 0) if False else 0 for _ in [0])
    price = 747000_00 if as_of >= EFF1 else 626000_00

    bill = {}
    bill_ok = True
    date_ok = True
    seen_be = set()
    dup_be = False
    for e in bes:
        if not isinstance(e, dict):
            bill_ok = False
            continue
        eid = e.get("id")
        if eid in seen_be:
            dup_be = True
        seen_be.add(eid)
        ed = _s(e.get("date"))
        if not ed or ed > as_of:
            date_ok = False
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Milestone" and _s(it.get("milestone")) in ALL:
                k = it.get("milestone")
                bill.setdefault(k, []).append(amt)
                if k not in earned or ed < earned[k]:
                    date_ok = False
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                bill.setdefault("HB", []).append(amt)
                if not final or ed < final:
                    date_ok = False
            else:
                bill_ok = False

    rec = {}
    rec_ok = True
    per_ok = True
    rev_ok = True
    seen_r = set()
    dup_r = False
    byid = {}
    for r in recs:
        if isinstance(r, dict):
            byid[r.get("id")] = r

    def keyof(r):
        s = r.get("source") or {}
        t = s.get("type")
        if t == "milestone" and _s(s.get("milestone")) in ALL:
            return s.get("milestone")
        if t == "holdback":
            return "HB"
        return None

    for r in recs:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        rid = r.get("id")
        if rid in seen_r:
            dup_r = True
        seen_r.add(rid)
        s = r.get("source") or {}
        t = s.get("type")
        amt = _i(r.get("amount"))
        per = _s(r.get("period"))
        if len(per) != 7 or per > as_of[:7]:
            per_ok = False
        if t == "reversal":
            tg = byid.get(s.get("reverses"))
            if (tg is None or not _s(s.get("reason")).strip() or amt >= 0
                    or tg is r or (tg.get("source") or {}).get("type") == "reversal"):
                rev_ok = False
                continue
            k = keyof(tg)
            if k is None:
                rev_ok = False
                continue
            if per < _s(tg.get("period")):
                per_ok = False
            rec.setdefault(k, []).append(amt)
        else:
            k = keyof(r)
            if k is None:
                rec_ok = False
                continue
            rec.setdefault(k, []).append(amt)
            if k == "HB":
                if not final or per < final[:7]:
                    per_ok = False
            else:
                if k not in earned or per < earned[k][:7]:
                    per_ok = False

    def tot(d, k):
        return z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in d.get(k, [])])

    inv = []
    for m in ALL:
        inv.append(("billing " + m + " equals earned amount",
                    tot(bill, m) == z3.IntVal(exp.get(m, 0))))
        inv.append(("recognition " + m + " equals earned amount",
                    tot(rec, m) == z3.IntVal(exp.get(m, 0))))
    inv.append(("billing holdback equals earned holdback", tot(bill, "HB") == z3.IntVal(hold_exp)))
    inv.append(("recognition holdback equals earned holdback", tot(rec, "HB") == z3.IntVal(hold_exp)))
    inv.append(("only milestone and holdback billing items", z3.BoolVal(bill_ok)))
    inv.append(("only milestone, holdback, reversal recognition", z3.BoolVal(rec_ok)))
    inv.append(("billing dates valid", z3.BoolVal(date_ok)))
    inv.append(("recognition periods valid", z3.BoolVal(per_ok)))
    inv.append(("reversals explicit and supported", z3.BoolVal(rev_ok)))
    inv.append(("no duplicate ids", z3.BoolVal(not dup_be and not dup_r)))
    inv.append(("acceptance of existing milestones", z3.BoolVal(not bad_accept)))
    allrec = z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for v in rec.values() for x in v])
    inv.append(("cumulative revenue within transaction price", allrec <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": []}
