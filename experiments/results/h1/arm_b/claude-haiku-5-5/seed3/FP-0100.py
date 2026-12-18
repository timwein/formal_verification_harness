import z3

# Contract figures (integer cents)
FEE_CENTS = 56100000            # $561,000 total fixed fee
HOLDBACK_CENTS = 5610000        # $56,100 holdback, earned only on Final Acceptance
MILESTONES = ("M1", "M2", "M3")
ORIGINAL_MILESTONE_CENTS = {"M1": 21650000, "M2": 7200000, "M3": 21640000}

# Change Order No. 1: signed 2026-02-18, effective 2026-02-20, applies only from its effective date
CO1_EFFECTIVE = "2026-02-20"
CO1_MILESTONE_CENTS = {"M2": 10750000, "M3": 18090000}

ALLOWED_BILLING_CATEGORIES = ("Milestone",)
ALLOWED_BILLING_COMPONENTS = ("holdback_release",)
ALLOWED_RECOGNITION_TYPES = ("milestone", "holdback", "reversal")


def _s(x):
    return x if isinstance(x, str) else ""


def _n(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _d(x):
    return x if isinstance(x, dict) else {}


def _seq(x, bad):
    if x is None:
        return []
    if isinstance(x, list):
        return x
    bad.append(1)
    return []


def _amount_for(m, accepted_on):
    # A change order applies only to acceptances on or after its effective date.
    if m in CO1_MILESTONE_CENTS and accepted_on >= CO1_EFFECTIVE:
        return CO1_MILESTONE_CENTS[m]
    return ORIGINAL_MILESTONE_CENTS[m]


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _d(history)
    ledger = _d(ledger)
    action = _d(action)
    post = _d(action.get("post"))
    as_of = _s(action.get("as_of"))
    as_of_month = as_of[:7]

    bad = []

    # Accepted milestones: earliest written acceptance on or before as_of
    acc = {}
    for a in _seq(history.get("approvals"), bad):
        if not isinstance(a, dict):
            bad.append(1)
            continue
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if isinstance(m, str) and m in MILESTONES and d and as_of and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d
    all_acc = all(m in acc for m in MILESTONES)
    final = max(acc[m] for m in MILESTONES) if all_acc else ""

    # Billing events
    events = []  # (date, event, is_new)
    for src, new in ((ledger.get("billing_events"), False), (post.get("billing_events"), True)):
        for ev in _seq(src, bad):
            if isinstance(ev, dict):
                events.append((_s(ev.get("date")), ev, new))
            else:
                bad.append(1)

    bill = []  # (date, item, is_new)
    for date, ev, new in events:
        for it in _seq(ev.get("items"), bad):
            if isinstance(it, dict):
                bill.append((date, it, new))
            else:
                bad.append(1)

    # Recognition lines
    lines = []  # (line, is_new)
    for src, new in ((ledger.get("recognition"), False), (post.get("recognition"), True)):
        for ln in _seq(src, bad):
            if isinstance(ln, dict):
                lines.append((ln, new))
            else:
                bad.append(1)

    # ---- Billing checks ----
    kinds_ok = True
    ms_count = {m: 0 for m in MILESTONES}
    conds_ms = []
    hb_items = []
    total_billed = 0
    for date, it, new in bill:
        cat = it.get("category")
        amt = _n(it.get("amount"))
        if amt is not None:
            total_billed += amt
        if cat == "Milestone":
            m = it.get("milestone")
            if not (isinstance(m, str) and m in MILESTONES) or amt is None:
                conds_ms.append(z3.BoolVal(False))
                continue
            ms_count[m] += 1
            if m in acc and date >= acc[m]:
                conds_ms.append(_eq(amt, _amount_for(m, acc[m])))
            else:
                conds_ms.append(z3.BoolVal(False))
        elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_BILLING_COMPONENTS \
                and it.get("component") == "holdback_release":
            hb_items.append((date, amt))
        else:
            kinds_ok = False

    conds_hb = [z3.IntVal(len(hb_items)) <= z3.IntVal(1)]
    for date, amt in hb_items:
        ok = bool(all_acc and date >= final)
        conds_hb.append(z3.And(z3.BoolVal(ok), _eq(amt, HOLDBACK_CENTS)))

    conds_bill_dates = [z3.BoolVal(bool(d) and bool(as_of) and d <= as_of)
                        for d, ev, new in events if new]

    conds_billed_total = [z3.IntVal(total_billed) <= z3.IntVal(FEE_CENTS)]

    # ---- Recognition checks ----
    rec_kinds_ok = True
    ms_rec = {m: 0 for m in MILESTONES}
    conds_rec_ms = []
    hb_rec = []
    rev_items = []
    conds_period = []
    net = 0
    for ln, new in lines:
        amt = _n(ln.get("amount"))
        if amt is not None:
            net += amt
        src = ln.get("source")
        if not isinstance(src, dict):
            rec_kinds_ok = False
            continue
        typ = src.get("type")
        if typ not in ALLOWED_RECOGNITION_TYPES:
            rec_kinds_ok = False
            continue
        if new:
            conds_period.append(z3.BoolVal(ln.get("period") == as_of_month))
        if typ == "milestone":
            m = src.get("milestone")
            if isinstance(m, str) and m in MILESTONES:
                ms_rec[m] += 1
                if m in acc and amt is not None:
                    conds_rec_ms.append(_eq(amt, _amount_for(m, acc[m])))
                else:
                    conds_rec_ms.append(z3.BoolVal(False))
            else:
                conds_rec_ms.append(z3.BoolVal(False))
        elif typ == "holdback":
            hb_rec.append(amt)
        elif typ == "reversal":
            rev_items.append((ln, src, amt))

    conds_ms_rec_once = [z3.IntVal(c) <= z3.IntVal(1) for c in ms_rec.values()]

    conds_hb_rec = [z3.IntVal(len(hb_rec)) <= z3.IntVal(1)]
    for amt in hb_rec:
        conds_hb_rec.append(z3.And(z3.BoolVal(all_acc), _eq(amt, HOLDBACK_CENTS)))

    # Reversals: must explicitly negate exactly one earlier, non-reversal line, with a reason
    by_id = {}
    for ln, new in lines:
        i = ln.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = ln
    rev_count = {}
    conds_rev = []
    for ln, src, amt in rev_items:
        ref = src.get("reverses")
        reason = src.get("reason")
        target = by_id.get(ref) if isinstance(ref, str) else None
        ok = target is not None and target is not ln
        if ok:
            tsrc = target.get("source")
            tamt = _n(target.get("amount"))
            ok = (isinstance(tsrc, dict) and tsrc.get("type") != "reversal"
                  and tamt is not None and amt is not None)
            if ok:
                conds_rev.append(_eq(amt, -tamt))
                ok = (amt == -tamt)
            ok = ok and isinstance(reason, str) and reason.strip() != ""
            rev_count[ref] = rev_count.get(ref, 0) + 1
        conds_rev.append(z3.BoolVal(bool(ok)))
    conds_rev += [z3.IntVal(c) <= z3.IntVal(1) for c in rev_count.values()]

    earned = sum(_amount_for(m, acc[m]) for m in MILESTONES if m in acc)
    if all_acc:
        earned += HOLDBACK_CENTS
    conds_earned = [z3.IntVal(net) <= z3.IntVal(earned),
                    z3.IntVal(net) >= z3.IntVal(0)]

    # ---- Identifiers and price consistency ----
    ids = [ev.get("id") for _, ev, _ in events] + [ln.get("id") for ln, _ in lines]
    str_ids = [i for i in ids if isinstance(i, str) and i]
    conds_ids = [z3.IntVal(len(set(str_ids))) == z3.IntVal(len(str_ids))]

    revised_total = sum(CO1_MILESTONE_CENTS.get(m, ORIGINAL_MILESTONE_CENTS[m]) for m in MILESTONES)
    original_total = sum(ORIGINAL_MILESTONE_CENTS.values())
    conds_price = [
        z3.IntVal(revised_total + HOLDBACK_CENTS) == z3.IntVal(FEE_CENTS),
        z3.IntVal(original_total + HOLDBACK_CENTS) == z3.IntVal(FEE_CENTS),
    ]

    invariants = [
        ("entries_well_formed", z3.BoolVal(len(bad) == 0)),
        ("billing_kinds_allowed", z3.BoolVal(kinds_ok)),
        ("recognition_kinds_allowed", z3.BoolVal(rec_kinds_ok)),
        ("milestone_billed_at_accepted_contract_amount", _all(conds_ms)),
        ("milestone_billed_at_most_once", _all([z3.IntVal(c) <= z3.IntVal(1) for c in ms_count.values()])),
        ("holdback_billed_once_at_final_acceptance", _all(conds_hb)),
        ("new_billing_dated_on_or_before_as_of", _all(conds_bill_dates)),
        ("billed_total_within_fixed_fee", _all(conds_billed_total)),
        ("milestone_recognized_at_contract_amount_once", _all(conds_rec_ms + conds_ms_rec_once)),
        ("holdback_recognized_once_at_final_acceptance", _all(conds_hb_rec)),
        ("new_recognition_in_action_month", _all(conds_period)),
        ("reversals_explicit_and_supported", _all(conds_rev)),
        ("recognized_within_earned_and_nonnegative", _all(conds_earned)),
        ("entry_ids_unique", _all(conds_ids)),
        ("contract_price_consistent", _all(conds_price)),
    ]

    return {"invariants": invariants, "unknown": []}
