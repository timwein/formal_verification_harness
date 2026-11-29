import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) - Data Warehouse Modernization
# Provider: Northlake Consulting Group, LLC ; Client: Larkspur Medical Devices, Inc.
# Agreement date 2026-05-19 ; Term 2026-05-25 .. 2026-10-27
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 5, 19)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 27)

BASE_FIXED_FEE = 25900000          # $259,000
BASE_MILESTONES = {
    "M1": 4000000,                 # Solution Design Approval, target 2026-06-25
    "M2": 9950000,                 # Configuration Complete, target 2026-08-14
    "M3": 11950000,                # Data Migration Dry Run Complete, target 2026-09-23
}

# Change Order No. 1: signed 2026-08-19, effective 2026-08-26
CO1_SIGNED = datetime.date(2026, 8, 19)
CO1_EFFECTIVE = datetime.date(2026, 8, 26)
CO1_MILESTONES = {"M4": 4900000}   # Additional Integration: Payment Gateway, target 2026-09-25
CO1_FEE_INCREASE = 4900000         # total becomes $308,000

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_TYPES = {"milestone", "reversal"}


def _parse_date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _parse_period(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:7])
        if not (1 <= m <= 12):
            return None
        return (y, m)
    except Exception:
        return None


def _period_end(p):
    y, m = p
    if m == 12:
        return datetime.date(y, 12, 31)
    return datetime.date(y, m + 1, 1) - datetime.timedelta(days=1)


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _milestones_at(d):
    ms = dict(BASE_MILESTONES)
    if d is not None and d >= CO1_EFFECTIVE:
        ms.update(CO1_MILESTONES)
    return ms


def _price_at(d):
    p = BASE_FIXED_FEE
    if d is not None and d >= CO1_EFFECTIVE:
        p += CO1_FEE_INCREASE
    return p


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    inv = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _parse_date(action.get("as_of"))
    inv.append(("action as_of is a valid date", T if as_of is not None else F))
    if as_of is None:
        return {"invariants": inv, "unknown": []}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    all_ms = dict(BASE_MILESTONES)
    all_ms.update(CO1_MILESTONES)
    ms_now = _milestones_at(as_of)
    price_now = _price_at(as_of)

    # ---- acceptance dates (only facts on or before as_of; M4 only from CO1 effective date)
    accepted = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _parse_date(a.get("actual_date"))
        if not isinstance(m, str) or d is None or d > as_of:
            continue
        if m not in _milestones_at(d):
            continue
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    old_be = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_be = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rt = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rt = [_dict(r) for r in _list(post.get("recognition"))]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # ---- unique ids
    be_ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique",
                z3.BoolVal(len(be_ids) == len(set(map(repr, be_ids))))))
    rt_ids = [r.get("id") for r in all_rt]
    inv.append(("recognition line ids unique",
                z3.BoolVal(len(rt_ids) == len(set(map(repr, rt_ids))))))

    # ---- new billing events
    for e in new_be:
        eid = str(e.get("id"))
        d = _parse_date(e.get("date"))
        if d is None:
            inv.append(("billing %s: valid date" % eid, F))
            continue
        inv.append(("billing %s: dated in action month, not after as_of" % eid,
                    z3.BoolVal(d <= as_of and d.year == as_of.year and d.month == as_of.month)))
        items = e.get("items")
        inv.append(("billing %s: has items" % eid,
                    z3.BoolVal(isinstance(items, list) and len(items) > 0)))
        ms_d = _milestones_at(d)
        for i, it in enumerate(_list(items)):
            it = _dict(it)
            cat = it.get("category")
            tag = "billing %s item %d" % (eid, i)
            if cat not in ALLOWED_BILLING_CATEGORIES:
                inv.append(("%s: category %r not allowed on fixed-fee milestone contract" % (tag, cat), F))
                continue
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if not isinstance(m, str) or m not in ms_d:
                inv.append(("%s: milestone %r in contract at invoice date" % (tag, m), F))
                continue
            if amt is None:
                inv.append(("%s: integer amount" % tag, F))
                continue
            inv.append(("%s: %s amount equals contract amount" % (tag, m),
                        z3.IntVal(amt) == z3.IntVal(ms_d[m])))
            acc = accepted.get(m)
            if acc is None:
                inv.append(("%s: %s accepted in writing before billing" % (tag, m), F))
            else:
                inv.append(("%s: %s accepted in writing before billing" % (tag, m),
                            z3.IntVal(acc.toordinal()) <= z3.IntVal(d.toordinal())))

    # ---- billing totals / duplicates (all events)
    billed_by_ms = {}
    billed_total = []
    for e in all_be:
        for it in _list(e.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            billed_total.append(amt)
            if it.get("category") == "Milestone" and isinstance(it.get("milestone"), str):
                billed_by_ms.setdefault(it.get("milestone"), []).append(amt)
    for m, amts in billed_by_ms.items():
        inv.append(("milestone %s billed at most once" % m, z3.BoolVal(len(amts) <= 1)))
    inv.append(("cumulative billing within fixed fee",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in billed_total]) <= z3.IntVal(price_now)))

    # ---- recognition lines
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    for r in new_rt:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        inv.append(("recognition %s: period is the action month" % rid,
                    z3.BoolVal(r.get("period") == as_of_period)))
        if amt is None:
            inv.append(("recognition %s: integer amount" % rid, F))
            continue
        if st not in ALLOWED_RECOGNITION_TYPES:
            inv.append(("recognition %s: source type %r not allowed on this contract" % (rid, st), F))
            continue
        if st == "milestone":
            m = src.get("milestone")
            if not isinstance(m, str) or m not in ms_now:
                inv.append(("recognition %s: milestone %r in contract" % (rid, m), F))
                continue
            inv.append(("recognition %s: %s amount equals contract amount" % (rid, m),
                        z3.IntVal(amt) == z3.IntVal(ms_now[m])))
            acc = accepted.get(m)
            p = _parse_period(r.get("period"))
            if acc is None or p is None:
                inv.append(("recognition %s: %s accepted by period end" % (rid, m), F))
            else:
                inv.append(("recognition %s: %s accepted by period end" % (rid, m),
                            z3.IntVal(acc.toordinal()) <= z3.IntVal(_period_end(p).toordinal())))
        else:  # reversal
            tgt_id = src.get("reverses")
            reason = src.get("reason")
            inv.append(("recognition %s: reversal has a reason" % rid,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is None or tgt is r:
                inv.append(("recognition %s: reverses an existing line" % rid, F))
                continue
            tsrc = _dict(tgt.get("source"))
            inv.append(("recognition %s: reverses a milestone line" % rid,
                        z3.BoolVal(tsrc.get("type") == "milestone")))
            tamt = _int(tgt.get("amount"))
            if tamt is None:
                inv.append(("recognition %s: reversal amount negates original" % rid, F))
            else:
                inv.append(("recognition %s: reversal amount negates original" % rid,
                            z3.IntVal(amt) == z3.IntVal(-tamt)))

    # each line reversed at most once
    rev_counts = {}
    for r in all_rt:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            rev_counts[src["reverses"]] = rev_counts.get(src["reverses"], 0) + 1
    for t, c in rev_counts.items():
        inv.append(("line %s reversed at most once" % t, z3.BoolVal(c <= 1)))

    # ---- net recognized per milestone: exactly the amount if accepted, else zero
    net = {m: [] for m in all_ms}
    other_ms = {}
    total_terms = []
    for r in all_rt:
        src = _dict(r.get("source"))
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        total_terms.append(amt)
        st = src.get("type")
        m = None
        if st == "milestone":
            m = src.get("milestone")
        elif st == "reversal":
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if tgt is not None:
                ts = _dict(tgt.get("source"))
                if ts.get("type") == "milestone":
                    m = ts.get("milestone")
        if isinstance(m, str):
            if m in net:
                net[m].append(amt)
            else:
                other_ms.setdefault(m, []).append(amt)
    for m in sorted(all_ms):
        expected = ms_now[m] if (m in ms_now and m in accepted) else 0
        inv.append(("milestone %s net revenue equals amount if accepted by as_of, else zero" % m,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in net[m]]) == z3.IntVal(expected)))
    for m, amts in other_ms.items():
        inv.append(("unknown milestone %s has no net revenue" % m,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in amts]) == z3.IntVal(0)))

    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in total_terms]) <= z3.IntVal(price_now)))
    inv.append(("cumulative revenue not negative",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in total_terms]) >= z3.IntVal(0)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
