import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants (amounts in integer cents)
# Original SOW dated May 19, 2026; Change Order No. 1 signed Aug 19, 2026,
# effective Aug 26, 2026, adds milestone M4 and increases the fixed fee.
# ---------------------------------------------------------------------------
BASE_FEE_CENTS = 25900000          # $259,000 fixed fee under the SOW
CO1_EFFECTIVE = "2026-08-26"       # Change Order No. 1 effective date

# milestone -> (amount in cents, earliest date the milestone may be earned)
MILESTONES = {
    "M1": (4000000, "2026-01-01"),   # Solution Design Approval, $40,000
    "M2": (9950000, "2026-01-01"),   # Configuration Complete, $99,500
    "M3": (11950000, "2026-01-01"),  # Data Migration Dry Run Complete, $119,500
    "M4": (4900000, CO1_EFFECTIVE),  # Additional Integration: Payment Gateway, $49,000 (CO1)
}

# The contract is a fixed fee paid and earned only on written milestone acceptance.
# No timecard, retainer, true-up, holdback, deposit, minimum top-up or descoping
# mechanisms exist in this contract.
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


# ---------------------------------------------------------------------------
# Helpers (defensive: never raise on malformed input)
# ---------------------------------------------------------------------------
def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _str(x):
    return x if isinstance(x, str) else None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(x):
    if not isinstance(x, str):
        return None
    try:
        return datetime.date.fromisoformat(x).isoformat()
    except Exception:
        return None


def _period(x):
    if not isinstance(x, str) or len(x) != 7 or x[4] != "-":
        return None
    yy, mm = x[:4], x[5:]
    if not (yy.isdigit() and mm.isdigit() and len(mm) == 2):
        return None
    if not 1 <= int(mm) <= 12:
        return None
    return x


def _B(x):
    return z3.BoolVal(bool(x))


def _AND(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _eq(a, b):
    """Z3 equality of an observed amount (None if absent/invalid) with a constant."""
    if a is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}

    post = _dict(action.get("post"))
    as_of_month = as_of[:7]
    fee_at = BASE_FEE_CENTS + (MILESTONES["M4"][0] if as_of >= CO1_EFFECTIVE else 0)

    # ----- Written acceptances known at as_of (earliest per milestone) -----
    approvals = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = _str(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if m is None or d is None or d > as_of:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    def accepted_and_effective(m):
        if m is None or m not in MILESTONES or m not in approvals:
            return False
        return MILESTONES[m][1] <= approvals[m]

    # ----- Billing events -----
    well_formed = True
    ev_dates_ok = True
    billing_cats_ok = True
    milestone_known = True
    amount_checks = []
    accept_checks = []
    billed_terms = []
    billed_count = {}
    event_ids = []

    for ev in _list(ledger.get("billing_events")) + _list(post.get("billing_events")):
        if not isinstance(ev, dict):
            well_formed = False
            continue
        eid = _str(ev.get("id"))
        event_ids.append(eid)
        d = _date(ev.get("date"))
        if d is None or d > as_of:
            ev_dates_ok = False
        for it in _list(ev.get("items")):
            if not isinstance(it, dict):
                well_formed = False
                continue
            cat = it.get("category")
            if not (isinstance(cat, str) and cat in ALLOWED_BILLING_CATEGORIES):
                billing_cats_ok = False
                continue
            m = _str(it.get("milestone"))
            amt = _int(it.get("amount"))
            if m is None or m not in MILESTONES:
                milestone_known = False
                continue
            ma, _eff = MILESTONES[m]
            billed_count[m] = billed_count.get(m, 0) + 1
            amount_checks.append(_eq(amt, ma))
            billed_terms.append(z3.IntVal(amt if amt is not None else 0))
            approved = approvals.get(m)
            accept_checks.append(
                d is not None and accepted_and_effective(m)
                and approved is not None and approved <= d
            )

    ids_unique = True
    seen_ev = {}
    for e in event_ids:
        if e is None:
            ids_unique = False
        else:
            seen_ev[e] = seen_ev.get(e, 0) + 1
    if any(c > 1 for c in seen_ev.values()):
        ids_unique = False

    # ----- Recognition lines -----
    rec_lines = []
    for rl in _list(ledger.get("recognition")) + _list(post.get("recognition")):
        if not isinstance(rl, dict):
            well_formed = False
            continue
        src = _dict(rl.get("source"))
        rec_lines.append({
            "id": _str(rl.get("id")),
            "period": _period(rl.get("period")),
            "amount": _int(rl.get("amount")),
            "stype": _str(src.get("type")),
            "m": _str(src.get("milestone")),
            "target": _str(src.get("reverses")),
            "reason": _str(src.get("reason")),
        })

    line_ids = {}
    for l in rec_lines:
        if l["id"] is None:
            ids_unique = False
        else:
            line_ids[l["id"]] = line_ids.get(l["id"], 0) + 1
    if any(c > 1 for c in line_ids.values()):
        ids_unique = False
    by_id = {l["id"]: l for l in rec_lines if l["id"] is not None and line_ids.get(l["id"]) == 1}

    rev_count = {}
    for l in rec_lines:
        if l["stype"] == "reversal" and l["target"] is not None:
            rev_count[l["target"]] = rev_count.get(l["target"], 0) + 1

    sources_ok = True
    periods_ok = True
    rec_amount_checks = []
    milestone_line_ok = []
    reversal_ok = []
    total_terms = []

    for l in rec_lines:
        stype = l["stype"]
        if stype not in ALLOWED_RECOGNITION_SOURCES:
            sources_ok = False
        if l["period"] is None or l["period"] > as_of_month:
            periods_ok = False
        total_terms.append(z3.IntVal(l["amount"] if l["amount"] is not None else 0))

        if stype == "milestone":
            m = l["m"]
            if m is None or m not in MILESTONES:
                rec_amount_checks.append(z3.BoolVal(False))
                milestone_line_ok.append(False)
                continue
            ma, _eff = MILESTONES[m]
            rec_amount_checks.append(_eq(l["amount"], ma))
            approved = approvals.get(m)
            milestone_line_ok.append(
                accepted_and_effective(m)
                and l["period"] is not None
                and approved is not None
                and l["period"] == approved[:7]
            )

        elif stype == "reversal":
            tgt = l["target"]
            tgt_line = by_id.get(tgt) if tgt is not None else None
            ok = (
                tgt is not None
                and tgt != l["id"]
                and tgt_line is not None
                and tgt_line["stype"] == "milestone"
                and tgt_line["amount"] is not None
                and l["amount"] is not None
                and l["amount"] == -tgt_line["amount"]
                and l["reason"] is not None and l["reason"].strip() != ""
                and rev_count.get(tgt, 0) == 1
            )
            reversal_ok.append(ok)

    # Per-milestone net recognition: exactly zero, or the contract amount once
    # the milestone is accepted (reversals subtract, and must be explicit).
    per_milestone_inv = []
    for m, (ma, _eff) in MILESTONES.items():
        terms = []
        for l in rec_lines:
            if l["stype"] == "milestone" and l["m"] == m:
                terms.append(z3.IntVal(l["amount"] if l["amount"] is not None else 0))
            elif l["stype"] == "reversal" and l["target"] is not None:
                tgt_line = by_id.get(l["target"])
                if tgt_line is not None and tgt_line["stype"] == "milestone" and tgt_line["m"] == m:
                    terms.append(z3.IntVal(l["amount"] if l["amount"] is not None else 0))
        net = sum(terms, z3.IntVal(0))
        approved_ok = accepted_and_effective(m)
        per_milestone_inv.append(
            (f"{m} recognised at most once, in full, only once accepted",
             z3.Or(net == 0, z3.And(net == z3.IntVal(ma), _B(approved_ok))))
        )

    total = sum(total_terms, z3.IntVal(0))
    billed_total = sum(billed_terms, z3.IntVal(0))

    invariants = [
        ("records are well formed", _B(well_formed)),
        ("billing event and line ids are unique", _B(ids_unique)),
        ("billing events dated on or before as_of", _B(ev_dates_ok)),
        ("billing items are milestone billings only", _B(billing_cats_ok)),
        ("billed milestones exist in the contract", _B(milestone_known)),
        ("billed amounts equal contract milestone amounts", _AND(amount_checks)),
        ("milestone billed only after written acceptance and effective date",
         _AND([_B(x) for x in accept_checks])),
        ("each milestone billed at most once",
         _B(all(c <= 1 for c in billed_count.values()))),
        ("billed milestones within fee in effect",
         billed_total <= z3.IntVal(fee_at)),
        ("recognition sources are milestone or reversal only", _B(sources_ok)),
        ("recognition periods valid and not after as_of month", _B(periods_ok)),
        ("recognised milestone amounts equal contract amounts",
         _AND(rec_amount_checks)),
        ("milestone revenue only after acceptance, in acceptance month",
         _B(all(milestone_line_ok))),
        ("reversals explicit, supported, exact and single",
         _B(all(reversal_ok))),
    ]
    invariants.extend(per_milestone_inv)
    invariants.append(
        ("cumulative recognition non-negative and within fee in effect",
         z3.And(total >= z3.IntVal(0), total <= z3.IntVal(fee_at)))
    )

    return {"invariants": invariants, "unknown": []}
