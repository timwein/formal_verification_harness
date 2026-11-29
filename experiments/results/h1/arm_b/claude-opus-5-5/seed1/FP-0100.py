import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Customer Portal Redesign
# Alder & Finch Consulting, LLP  ->  Coppermine Logistics, Inc.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 12, 5)
TERM_START = datetime.date(2025, 12, 22)
TERM_END = datetime.date(2026, 5, 28)

TOTAL_FIXED_FEE = 56100000          # $561,000.00 in cents (unchanged by CO1)
HOLDBACK_AMOUNT = 5610000           # 10% of total fixed fee, $56,100.00

MILESTONES = ("M1", "M2", "M3")

# Original milestone amounts, in cents
BASE_MILESTONE_AMOUNTS = {
    "M1": 21650000,   # $216,500
    "M2": 7200000,    # $72,000
    "M3": 21640000,   # $216,400
}

# Change Order No. 1: signed 2026-02-18, effective 2026-02-20
CO1_EFFECTIVE = datetime.date(2026, 2, 20)
CO1_MILESTONE_AMOUNTS = {
    "M2": 10750000,   # $107,500
    "M3": 18090000,   # $180,900
}

ALLOWED_RECOGNITION_SOURCES = ("milestone", "holdback", "reversal")


def _pdate(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _milestone_amount(m, accept_date):
    """Amount earned on acceptance; a change order applies only from its effective date."""
    amt = BASE_MILESTONE_AMOUNTS.get(m)
    if amt is None:
        return None
    if accept_date is not None and accept_date >= CO1_EFFECTIVE and m in CO1_MILESTONE_AMOUNTS:
        amt = CO1_MILESTONE_AMOUNTS[m]
    return amt


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    I = z3.IntVal

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        inv.append(("action has a valid as_of date", F))
        return {"invariants": inv, "unknown": unknown}
    month = as_of.strftime("%Y-%m")

    # -------------------------------------------------------------------
    # Facts known on or before as_of
    # -------------------------------------------------------------------
    approvals = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _pdate(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approvals or d < approvals[m]:
                approvals[m] = d

    final_acceptance = None
    if all(m in approvals for m in MILESTONES):
        final_acceptance = max(approvals[m] for m in MILESTONES)

    ms_amount = {m: _milestone_amount(m, approvals.get(m)) for m in MILESTONES}

    old_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
    new_bes = [_dict(b) for b in _list(post.get("billing_events"))]
    old_rls = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rls = [_dict(r) for r in _list(post.get("recognition"))]

    # -------------------------------------------------------------------
    # Unique ids
    # -------------------------------------------------------------------
    be_ids = [b.get("id") for b in old_bes + new_bes]
    rl_ids = [r.get("id") for r in old_rls + new_rls]
    for b in new_bes:
        bid = b.get("id")
        ok = isinstance(bid, str) and bid != "" and be_ids.count(bid) == 1
        inv.append(("billing event id %r is unique" % (bid,), z3.BoolVal(ok)))
    for r in new_rls:
        rid = r.get("id")
        ok = isinstance(rid, str) and rid != "" and rl_ids.count(rid) == 1
        inv.append(("recognition line id %r is unique" % (rid,), z3.BoolVal(ok)))

    # -------------------------------------------------------------------
    # New billing events
    # -------------------------------------------------------------------
    for b in new_bes:
        bid = b.get("id")
        bd = _pdate(b.get("date"))
        inv.append(("billing event %r dated within the posting month and not after as_of" % (bid,),
                    z3.BoolVal(bd is not None and bd.strftime("%Y-%m") == month and bd <= as_of)))
        items = _list(b.get("items"))
        inv.append(("billing event %r has items" % (bid,), z3.BoolVal(len(items) > 0)))
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    inv.append(("billing %r: milestone %r exists in contract" % (bid, m), F))
                    continue
                acc = approvals.get(m)
                inv.append(("billing %r: milestone %s accepted in writing before billing" % (bid, m),
                            z3.BoolVal(acc is not None and bd is not None and acc <= bd)))
                exp = ms_amount[m]
                inv.append(("billing %r: milestone %s amount matches contract" % (bid, m),
                            I(amt) == I(exp) if amt is not None else F))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                inv.append(("billing %r: holdback released only after Final Acceptance" % (bid,),
                            z3.BoolVal(final_acceptance is not None and bd is not None
                                       and final_acceptance <= bd)))
                inv.append(("billing %r: holdback release amount is $56,100" % (bid,),
                            I(amt) == I(HOLDBACK_AMOUNT) if amt is not None else F))
            else:
                inv.append(("billing %r: item kind %r/%r allowed by contract"
                            % (bid, cat, it.get("component")), F))

    # -------------------------------------------------------------------
    # Cumulative billing per milestone and holdback (no duplicates, no omissions)
    # -------------------------------------------------------------------
    billed = {m: [] for m in MILESTONES}
    billed_hb = []
    all_billed = []
    for b in old_bes + new_bes:
        for it in _list(b.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            all_billed.append(amt)
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                billed[it.get("milestone")].append(amt)
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                billed_hb.append(amt)

    for m in MILESTONES:
        n = len(billed[m])
        total = z3.Sum([I(x) for x in billed[m]]) if billed[m] else I(0)
        if m in approvals:
            inv.append(("milestone %s billed exactly once" % m, z3.BoolVal(n == 1)))
            inv.append(("milestone %s billed amount equals contract amount" % m,
                        total == I(ms_amount[m])))
        else:
            inv.append(("milestone %s not billed before acceptance" % m, z3.BoolVal(n == 0)))
    hb_total = z3.Sum([I(x) for x in billed_hb]) if billed_hb else I(0)
    if final_acceptance is not None:
        inv.append(("holdback billed exactly once after Final Acceptance", z3.BoolVal(len(billed_hb) == 1)))
        inv.append(("holdback billed amount is $56,100", hb_total == I(HOLDBACK_AMOUNT)))
    else:
        inv.append(("holdback not billed before Final Acceptance", z3.BoolVal(len(billed_hb) == 0)))

    total_billed = z3.Sum([I(x) for x in all_billed]) if all_billed else I(0)
    inv.append(("cumulative billing does not exceed total fixed fee", total_billed <= I(TOTAL_FIXED_FEE)))

    # -------------------------------------------------------------------
    # New recognition lines
    # -------------------------------------------------------------------
    by_id = {}
    for r in old_rls + new_rls:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    reversed_targets = []
    for r in old_rls + new_rls:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            reversed_targets.append(src.get("reverses"))

    for r in new_rls:
        rid = r.get("id")
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        inv.append(("recognition %r posted in the action month" % (rid,),
                    z3.BoolVal(r.get("period") == month)))
        if st not in ALLOWED_RECOGNITION_SOURCES:
            inv.append(("recognition %r: source type %r allowed by contract" % (rid, st), F))
            continue
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                inv.append(("recognition %r: milestone %r exists in contract" % (rid, m), F))
                continue
            inv.append(("recognition %r: milestone %s accepted on or before as_of" % (rid, m),
                        z3.BoolVal(m in approvals)))
            inv.append(("recognition %r: milestone %s amount matches contract" % (rid, m),
                        I(amt) == I(ms_amount[m]) if amt is not None else F))
        elif st == "holdback":
            inv.append(("recognition %r: holdback recognised only after Final Acceptance" % (rid,),
                        z3.BoolVal(final_acceptance is not None)))
            inv.append(("recognition %r: holdback amount is $56,100" % (rid,),
                        I(amt) == I(HOLDBACK_AMOUNT) if amt is not None else F))
        else:  # reversal
            tgt_id = src.get("reverses")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            tsrc = _dict(tgt.get("source")) if tgt is not None else {}
            ok_tgt = tgt is not None and tsrc.get("type") in ("milestone", "holdback")
            inv.append(("recognition %r: reversal references an existing revenue line" % (rid,),
                        z3.BoolVal(ok_tgt)))
            inv.append(("recognition %r: reversal states a reason" % (rid,),
                        z3.BoolVal(isinstance(src.get("reason"), str) and src.get("reason").strip() != "")))
            inv.append(("recognition %r: line reversed at most once" % (rid,),
                        z3.BoolVal(reversed_targets.count(tgt_id) == 1)))
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            inv.append(("recognition %r: reversal amount is the negative of the reversed line" % (rid,),
                        (I(amt) == -I(tamt)) if (amt is not None and tamt is not None) else F))
            inv.append(("recognition %r: reversal amount is negative" % (rid,),
                        I(amt) < I(0) if amt is not None else F))

    # -------------------------------------------------------------------
    # Cumulative recognition (net of reversals): no duplicates, no omissions
    # -------------------------------------------------------------------
    net = {m: [] for m in MILESTONES}
    net_hb = []
    all_rec = []
    for r in old_rls + new_rls:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        all_rec.append(amt)
        src = _dict(r.get("source"))
        st = src.get("type")
        if st == "reversal":
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            src = _dict(tgt.get("source")) if tgt is not None else {}
            st = src.get("type")
        if st == "milestone" and src.get("milestone") in MILESTONES:
            net[src.get("milestone")].append(amt)
        elif st == "holdback":
            net_hb.append(amt)

    for m in MILESTONES:
        total = z3.Sum([I(x) for x in net[m]]) if net[m] else I(0)
        if m in approvals:
            inv.append(("milestone %s revenue recognised in full, once" % m, total == I(ms_amount[m])))
        else:
            inv.append(("milestone %s no net revenue before acceptance" % m, total == I(0)))
    hb_net = z3.Sum([I(x) for x in net_hb]) if net_hb else I(0)
    if final_acceptance is not None:
        inv.append(("holdback revenue recognised in full, once, after Final Acceptance",
                    hb_net == I(HOLDBACK_AMOUNT)))
    else:
        inv.append(("holdback no net revenue before Final Acceptance", hb_net == I(0)))

    total_rec = z3.Sum([I(x) for x in all_rec]) if all_rec else I(0)
    inv.append(("cumulative revenue does not exceed total fixed fee", total_rec <= I(TOTAL_FIXED_FEE)))
    inv.append(("cumulative revenue is not negative", total_rec >= I(0)))

    return {"invariants": inv, "unknown": unknown}
