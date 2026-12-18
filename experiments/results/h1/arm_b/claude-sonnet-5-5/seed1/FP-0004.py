import z3
import datetime

MS = {
    "M1": (datetime.date(2026, 2, 20), 21100000),
    "M2": (datetime.date(2026, 3, 27), 12650000),
    "M3": (datetime.date(2026, 4, 27), 21100000),
    "M4": (datetime.date(2026, 6, 8), 25235000),
}
HOLDBACK = 4215000
GRACE_DAYS = 10
BPS_PER_WEEK = 50
MAX_BPS = 1000


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _num(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        as_of = datetime.date(2026, 12, 31)
    post = action.get("post") or {}
    ym = "%04d-%02d" % (as_of.year, as_of.month)

    # approvals on or before as_of (earliest)
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m in MS and dt is not None and dt <= as_of:
            if m not in appr or dt < appr[m]:
                appr[m] = dt

    def expected(m):
        if m not in appr:
            return 0
        tgt, base = MS[m]
        days = (appr[m] - tgt).days
        bps = 0
        if days > GRACE_DAYS:
            bps = min(BPS_PER_WEEK * ((days - GRACE_DAYS) // 7), MAX_BPS)
        return base - (base * bps) // 10000

    final = all(m in appr for m in MS)
    exp = {m: expected(m) for m in MS}
    exp["H"] = HOLDBACK if final else 0

    billed = {k: 0 for k in exp}
    rec = {k: 0 for k in exp}
    bad_items = 0
    bad_rec = 0
    bad_timing = 0
    reversals_posted = 0

    def bill_items(events, is_post):
        nonlocal bad_items, bad_timing
        for ev in events or []:
            if is_post:
                dt = _d(ev.get("date"))
                if dt is None or "%04d-%02d" % (dt.year, dt.month) != ym or dt > as_of:
                    bad_timing += 1
            for it in ev.get("items") or []:
                cat = it.get("category")
                amt = _num(it.get("amount"))
                if cat == "Milestone" and it.get("milestone") in MS:
                    billed[it["milestone"]] += amt
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                    billed["H"] += amt
                else:
                    bad_items += 1

    bill_items(ledger.get("billing_events"), False)
    bill_items(post.get("billing_events"), True)

    lines = {}
    for ln in ledger.get("recognition") or []:
        lines[ln.get("id")] = ln

    def key_of(src):
        t = src.get("type")
        if t == "milestone" and src.get("milestone") in MS:
            return src["milestone"]
        if t == "holdback":
            return "H"
        return None

    for ln in ledger.get("recognition") or []:
        src = ln.get("source") or {}
        amt = _num(ln.get("amount"))
        if src.get("type") == "reversal":
            tgt = lines.get(src.get("reverses"))
            k = key_of((tgt or {}).get("source") or {})
        else:
            k = key_of(src)
        if k is not None:
            rec[k] += amt

    for ln in post.get("recognition") or []:
        src = ln.get("source") or {}
        amt = _num(ln.get("amount"))
        if ln.get("period") != ym:
            bad_timing += 1
        if src.get("type") == "reversal":
            reversals_posted += 1
            continue
        k = key_of(src)
        if k is None:
            bad_rec += 1
        else:
            rec[k] += amt

    inv = []
    for k in exp:
        e = z3.IntVal(exp[k])
        inv.append(("billed equals earned " + k, z3.IntVal(billed[k]) == e))
        inv.append(("revenue equals earned " + k, z3.IntVal(rec[k]) == e))
    inv.append(("only allowed billing items", z3.IntVal(bad_items) == 0))
    inv.append(("only allowed recognition sources", z3.IntVal(bad_rec) == 0))
    inv.append(("no unsupported reversals", z3.IntVal(reversals_posted) == 0))
    inv.append(("posting dates in period", z3.IntVal(bad_timing) == 0))
    total = sum(rec.values())
    inv.append(("revenue within fixed fee", z3.IntVal(total) <= z3.IntVal(84300000)))
    return {"invariants": inv, "unknown": []}
