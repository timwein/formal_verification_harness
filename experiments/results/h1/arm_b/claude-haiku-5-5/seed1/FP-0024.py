import z3

# ---- Contract constants (amounts in integer cents) ----
FEE_TOTAL = 65300000  # $653,000 total fixed fee

BASE_MILESTONES = {
    "M1": 10050000,  # $100,500
    "M2": 10050000,  # $100,500
    "M3": 15050000,  # $150,500
    "M4": 15050000,  # $150,500
    "M5": 15100000,  # $151,000
}

# Change Order No. 1, effective 2026-12-18: revised amounts from that date
CO1_EFFECTIVE = "2026-12-18"
CO1_AMOUNTS = {
    "M4": 12750000,  # $127,500
    "M5": 17400000,  # $174,000
}

TERM_START = "2026-07-13"
TERM_END_ORIGINAL = "2027-02-01"
TERM_END_CO1 = "2027-03-17"

ALLOWED_BILLING_CATEGORY = "Milestone"
ALLOWED_RECOGNITION_SOURCES = ("milestone", "reversal")


def _amount_for(milestone, accepted_date):
    if milestone in CO1_AMOUNTS and accepted_date >= CO1_EFFECTIVE:
        return CO1_AMOUNTS[milestone]
    return BASE_MILESTONES[milestone]


def _int(v):
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except Exception:
        return None


def _and(exprs):
    return z3.And([z3.BoolVal(True)] + list(exprs))


def _sum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(int(v)) for v in vals])


def _check(history, ledger, action):
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}

    new_be = post.get("billing_events") or []
    new_rec = post.get("recognition") or []
    old_be = ledger.get("billing_events") or []
    old_rec = ledger.get("recognition") or []

    well_formed = True
    for coll in (new_be, new_rec, old_be, old_rec):
        for x in coll:
            if not isinstance(x, dict):
                well_formed = False

    all_be = [b for b in (old_be + new_be) if isinstance(b, dict)]
    all_rec = [r for r in (old_rec + new_rec) if isinstance(r, dict)]

    # Earliest written acceptance of each milestone on or before as_of
    approved = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in BASE_MILESTONES and d and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    inv = []
    inv.append(("well_formed_entries", z3.BoolVal(well_formed)))

    # ---------- Billing ----------
    milestone_items = []  # (event_date, milestone, amount)
    kinds_ok = True
    for be in all_be:
        be_date = str(be.get("date", ""))
        for item in be.get("items") or []:
            if not isinstance(item, dict):
                kinds_ok = False
                continue
            if item.get("category") != ALLOWED_BILLING_CATEGORY:
                kinds_ok = False
                continue
            m = item.get("milestone")
            amt = _int(item.get("amount"))
            if m not in BASE_MILESTONES or amt is None:
                kinds_ok = False
                continue
            milestone_items.append((be_date, m, amt))
    inv.append(("billing_kinds_allowed", z3.BoolVal(kinds_ok)))

    inv.append(("billing_dated_by_as_of",
                z3.BoolVal(all(str(be.get("date", "")) <= as_of for be in new_be if isinstance(be, dict)))))

    earned = []
    amounts_ok = []
    for be_date, m, amt in milestone_items:
        earned.append(z3.BoolVal(m in approved and be_date >= approved[m]))
        exp = _amount_for(m, approved.get(m, as_of if False else "0000-00-00"))
        amounts_ok.append(z3.IntVal(amt) == z3.IntVal(exp) if m in approved else z3.BoolVal(False))
    inv.append(("billing_milestone_accepted_first", _and(earned)))
    inv.append(("billing_milestone_amount", _and(amounts_ok)))

    counts = {}
    for _, m, _ in milestone_items:
        counts[m] = counts.get(m, 0) + 1
    inv.append(("billing_milestone_once",
                z3.BoolVal(all(c <= 1 for c in counts.values()))))

    inv.append(("billing_within_fee",
                _sum([a for _, _, a in milestone_items]) <= z3.IntVal(FEE_TOTAL)))

    # ---------- Recognition ----------
    rec_ok_parse = True
    id_map = {}
    for r in all_rec:
        rid = r.get("id")
        if rid is not None:
            id_map[rid] = r
        if _int(r.get("amount")) is None:
            rec_ok_parse = False
    inv.append(("recognition_well_formed", z3.BoolVal(rec_ok_parse)))

    src_ok = True
    for r in all_rec:
        src = r.get("source") or {}
        if not isinstance(src, dict) or src.get("type") not in ALLOWED_RECOGNITION_SOURCES:
            src_ok = False
    inv.append(("recognition_kinds_allowed", z3.BoolVal(src_ok)))

    # Milestone lines: must be for an accepted milestone and in acceptance month
    ms_lines = []
    for r in all_rec:
        src = r.get("source") or {}
        if isinstance(src, dict) and src.get("type") == "milestone":
            ms_lines.append((r, src.get("milestone")))
    period_ok = []
    for r, m in ms_lines:
        period_ok.append(z3.BoolVal(
            m in approved and str(r.get("period", "")) == approved[m][:7]))
    inv.append(("recognition_milestone_period", _and(period_ok)))

    # Reversals: exact negation of a milestone line, reason given, reversed once
    rev_ok = []
    rev_targets = {}
    for r in all_rec:
        src = r.get("source") or {}
        if not isinstance(src, dict) or src.get("type") != "reversal":
            continue
        tid = src.get("reverses")
        tgt = id_map.get(tid)
        tgt_src = (tgt or {}).get("source") or {}
        valid_target = (tgt is not None and isinstance(tgt_src, dict)
                        and tgt_src.get("type") == "milestone"
                        and tgt_src.get("milestone") in BASE_MILESTONES)
        rev_targets[tid] = rev_targets.get(tid, 0) + 1
        if not valid_target:
            rev_ok.append(z3.BoolVal(False))
            continue
        amt = _int(r.get("amount"))
        tamt = _int(tgt.get("amount"))
        reason_ok = bool(str(src.get("reason", "")).strip())
        rev_ok.append(z3.BoolVal(
            amt is not None and tamt is not None and amt == -tamt and reason_ok))
    inv.append(("reversal_explicit_and_exact", _and(rev_ok)))
    inv.append(("reversal_at_most_once",
                z3.BoolVal(all(c <= 1 for c in rev_targets.values()))))

    # Net recognised per milestone equals its earned amount (or zero if not accepted)
    net_ok = []
    for m in BASE_MILESTONES:
        parts = []
        for r, mm in ms_lines:
            if mm == m:
                parts.append(_int(r.get("amount")) or 0)
        for r in all_rec:
            src = r.get("source") or {}
            if not isinstance(src, dict) or src.get("type") != "reversal":
                continue
            tgt = id_map.get(src.get("reverses"))
            if tgt is None:
                continue
            tsrc = tgt.get("source") or {}
            if isinstance(tsrc, dict) and tsrc.get("type") == "milestone" and tsrc.get("milestone") == m:
                parts.append(_int(r.get("amount")) or 0)
        net = _sum(parts)
        if m in approved:
            expected = _amount_for(m, approved[m])
        else:
            expected = 0
        net_ok.append(net == z3.IntVal(expected))
    inv.append(("recognition_milestone_net_amount", _and(net_ok)))

    inv.append(("recognition_within_fee",
                _sum([(_int(r.get("amount")) or 0) for r in all_rec]) <= z3.IntVal(FEE_TOTAL)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_entries", z3.BoolVal(False))], "unknown": []}
