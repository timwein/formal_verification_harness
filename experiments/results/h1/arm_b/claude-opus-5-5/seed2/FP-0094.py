import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Data Warehouse Modernization
# Provider: Northlake Consulting Group, LLC
# Client:   Larkspur Medical Devices, Inc.
# Agreement date 2026-05-19; Term 2026-05-25 .. 2026-10-27
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 5, 19)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 27)

BASE_FIXED_FEE = 25_900_000          # $259,000.00
BASE_MILESTONES = {                  # cents
    "M1": 4_000_000,                 # Solution Design Approval, target 2026-06-25
    "M2": 9_950_000,                 # Configuration Complete, target 2026-08-14
    "M3": 11_950_000,                # Data Migration Dry Run Complete, target 2026-09-23
}

# Change Order No. 1: signed 2026-08-19, effective 2026-08-26
CO1_EFFECTIVE = datetime.date(2026, 8, 26)
CO1_MILESTONES = {"M4": 4_900_000}   # Additional Integration: Payment Gateway, target 2026-09-25
CO1_FEE_INCREASE = 4_900_000


def _pd(s):
    try:
        if isinstance(s, str):
            return datetime.date.fromisoformat(s[:10])
    except Exception:
        pass
    return None


def _amt(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _milestones_at(d):
    ms = dict(BASE_MILESTONES)
    if d is not None and d >= CO1_EFFECTIVE:
        ms.update(CO1_MILESTONES)
    return ms


def _fee_at(d):
    fee = BASE_FIXED_FEE
    if d is not None and d >= CO1_EFFECTIVE:
        fee += CO1_FEE_INCREASE
    return fee


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _pd(action.get("as_of"))
    inv.append(("action has a valid as_of date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_month = _month(as_of)

    active = _milestones_at(as_of)
    fee = _fee_at(as_of)

    # ----- accepted milestones (facts dated on or before as_of) -----------
    earned = {}  # milestone -> date earned
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if d is None or d > as_of or not isinstance(m, str):
            continue
        if m in CO1_MILESTONES:
            if as_of < CO1_EFFECTIVE:
                continue
            d = max(d, CO1_EFFECTIVE)
        if m not in active:
            continue
        if m not in earned or d < earned[m]:
            earned[m] = d

    post = _dict(action.get("post"))
    led_be = [_dict(e) for e in _list(ledger.get("billing_events"))]
    led_rt = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_be = [_dict(e) for e in _list(post.get("billing_events"))]
    post_rt = [_dict(r) for r in _list(post.get("recognition"))]
    all_be = led_be + post_be
    all_rt = led_rt + post_rt

    # ----- unique ids -----------------------------------------------------
    be_ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique",
                z3.BoolVal(len(be_ids) == len(set(map(repr, be_ids))))))
    rt_ids = [r.get("id") for r in all_rt]
    inv.append(("recognition line ids unique",
                z3.BoolVal(len(rt_ids) == len(set(map(repr, rt_ids))))))

    # ----- proposed billing events -----------------------------------------
    for e in post_be:
        eid = str(e.get("id"))
        ed = _pd(e.get("date"))
        inv.append(("billing event %s dated within posting month" % eid,
                    z3.BoolVal(ed is not None and ed <= as_of and _month(ed) == as_of_month)))
        ms_at_event = _milestones_at(ed)
        items = _list(e.get("items"))
        inv.append(("billing event %s has items" % eid, z3.BoolVal(len(items) > 0)))
        for i, it in enumerate(items):
            it = _dict(it)
            tag = "%s item %d" % (eid, i)
            cat = it.get("category")
            inv.append(("%s category allowed (Milestone only)" % tag,
                        z3.BoolVal(cat == "Milestone")))
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            a = _amt(it.get("amount"))
            ok_m = isinstance(m, str) and m in ms_at_event
            inv.append(("%s milestone exists in contract at billing date" % tag, z3.BoolVal(ok_m)))
            inv.append(("%s milestone accepted before billing" % tag,
                        z3.BoolVal(ok_m and m in earned and ed is not None and earned[m] <= ed)))
            inv.append(("%s amount is integer cents" % tag, z3.BoolVal(a is not None)))
            if ok_m and a is not None:
                exp = ms_at_event[m]
                inv.append(("%s amount equals milestone fee" % tag,
                            z3.Or(z3.IntVal(a) == z3.IntVal(exp),
                                  z3.IntVal(a) == z3.IntVal(-exp))))

    # ----- cumulative billing per milestone ---------------------------------
    billed = {}
    bad_billing_cat = False
    for e in all_be:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") != "Milestone":
                bad_billing_cat = True
                continue
            m = it.get("milestone")
            a = _amt(it.get("amount"))
            if a is None:
                continue
            billed.setdefault(str(m), []).append(a)
    for m in sorted(set(list(active.keys()) + list(billed.keys()))):
        exp = active[m] if (m in active and m in earned) else 0
        vals = billed.get(m, [])
        total = z3.Sum([z3.IntVal(v) for v in vals]) if vals else z3.IntVal(0)
        inv.append(("cumulative billing for %s equals accepted fee (no omission/duplicate)" % m,
                    total == z3.IntVal(exp)))
    all_billed = [v for vs in billed.values() for v in vs]
    tb = z3.Sum([z3.IntVal(v) for v in all_billed]) if all_billed else z3.IntVal(0)
    inv.append(("cumulative billing within fixed fee", tb <= z3.IntVal(fee)))

    # ----- recognition --------------------------------------------------------
    rt_by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, (str, int)) and rid not in rt_by_id:
            rt_by_id[rid] = r

    for r in post_rt:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        st = src.get("type")
        a = _amt(r.get("amount"))
        inv.append(("recognition %s amount is integer cents" % rid, z3.BoolVal(a is not None)))
        inv.append(("recognition %s period is the posting month" % rid,
                    z3.BoolVal(r.get("period") == as_of_month)))
        inv.append(("recognition %s source type allowed" % rid,
                    z3.BoolVal(st in ("milestone", "reversal"))))
        if st == "milestone":
            m = src.get("milestone")
            ok_m = isinstance(m, str) and m in active
            inv.append(("recognition %s milestone exists in contract" % rid, z3.BoolVal(ok_m)))
            inv.append(("recognition %s milestone accepted" % rid,
                        z3.BoolVal(ok_m and m in earned)))
            if ok_m and m in earned:
                inv.append(("recognition %s in month milestone earned" % rid,
                            z3.BoolVal(r.get("period") == _month(earned[m]))))
            if ok_m and a is not None:
                inv.append(("recognition %s amount equals milestone fee" % rid,
                            z3.IntVal(a) == z3.IntVal(active[m])))
        elif st == "reversal":
            target = src.get("reverses")
            orig = rt_by_id.get(target) if isinstance(target, (str, int)) else None
            ok_t = orig is not None and orig is not r and \
                _dict(orig.get("source")).get("type") != "reversal"
            inv.append(("reversal %s references an existing original line" % rid, z3.BoolVal(ok_t)))
            inv.append(("reversal %s has a reason" % rid,
                        z3.BoolVal(isinstance(src.get("reason"), str) and src.get("reason").strip() != "")))
            oa = _amt(orig.get("amount")) if ok_t else None
            if oa is not None and a is not None:
                inv.append(("reversal %s exactly negates original" % rid,
                            z3.IntVal(a) == z3.IntVal(-oa)))
            else:
                inv.append(("reversal %s exactly negates original" % rid, z3.BoolVal(False)))

    # each line reversed at most once
    rev_targets = []
    for r in all_rt:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            rev_targets.append(repr(src.get("reverses")))
    inv.append(("no line reversed more than once",
                z3.BoolVal(len(rev_targets) == len(set(rev_targets)))))

    # net recognised per milestone
    net = {}
    other_terms = []
    for r in all_rt:
        src = _dict(r.get("source"))
        st = src.get("type")
        a = _amt(r.get("amount"))
        if a is None:
            continue
        if st == "milestone":
            net.setdefault(str(src.get("milestone")), []).append(a)
        elif st == "reversal":
            orig = rt_by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), (str, int)) else None
            osrc = _dict(orig.get("source")) if orig is not None else {}
            if osrc.get("type") == "milestone":
                net.setdefault(str(osrc.get("milestone")), []).append(a)
            else:
                other_terms.append(a)
        else:
            other_terms.append(a)
    for m in sorted(set(list(active.keys()) + list(net.keys()))):
        exp = active[m] if (m in active and m in earned) else 0
        vals = net.get(m, [])
        total = z3.Sum([z3.IntVal(v) for v in vals]) if vals else z3.IntVal(0)
        inv.append(("net revenue for %s equals accepted fee (no omission/duplicate)" % m,
                    total == z3.IntVal(exp)))
    ot = z3.Sum([z3.IntVal(v) for v in other_terms]) if other_terms else z3.IntVal(0)
    inv.append(("no net revenue from non-milestone sources", ot == z3.IntVal(0)))
    all_net = [v for vs in net.values() for v in vs] + other_terms
    tn = z3.Sum([z3.IntVal(v) for v in all_net]) if all_net else z3.IntVal(0)
    inv.append(("cumulative revenue within transaction price",
                z3.And(tn <= z3.IntVal(fee), tn >= z3.IntVal(0))))

    return {"invariants": inv, "unknown": unknown}
