import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Meridian Ridge Solutions, LLC ->
# Granite Basin Water District, "Professional Services Automation Rollout"
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Granite Basin Water District"
AGREEMENT_DATE = "2026-02-26"
TERM_START = "2026-03-09"
TERM_END = "2026-08-07"

BASE_FIXED_FEE = 50400000            # $504,000

CO1_EFFECTIVE = "2026-04-10"         # adds M5 ($60,000)
CO2_EFFECTIVE = "2026-05-06"         # revises target dates, adds M6 ($99,000)

# milestone -> (amount in cents, date from which it exists in the contract)
MILESTONES = {
    "M1": (11200000, AGREEMENT_DATE),   # Solution Design Approval
    "M2": (16800000, AGREEMENT_DATE),   # Data Migration Dry Run Complete
    "M3": (14000000, AGREEMENT_DATE),   # User Acceptance Testing Sign-off
    "M4": (8400000, AGREEMENT_DATE),    # Production Go-Live
    "M5": (6000000, CO1_EFFECTIVE),     # Mobile Access Enablement (CO1)
    "M6": (9900000, CO2_EFFECTIVE),     # Historical Data Load (CO2)
}

# Fixed fee in effect from each date
FEE_STEPS = [
    (AGREEMENT_DATE, 50400000),
    (CO1_EFFECTIVE, 56400000),
    (CO2_EFFECTIVE, 66300000),
]

DEPOSIT_AMOUNT = 12600000            # $126,000, invoiced on Agreement Date
DEPOSIT_INVOICE_DATE = AGREEMENT_DATE
DEPOSIT_INVOICE_MONTH = "2026-02"

ALLOWED_REC_SOURCES = ("milestone", "reversal")


def _I(v):
    return z3.IntVal(v)


def _S(lst):
    return z3.Sum([z3.IntVal(0)] + list(lst))


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        datetime.date.fromisoformat(s)
        return s
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7:
        return None
    try:
        datetime.date.fromisoformat(s + "-01")
        return s
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _fee_at(d):
    fee = 0
    for eff, amt in FEE_STEPS:
        if d >= eff:
            fee = amt
    return fee


def _check(history, ledger, action):
    inv = []
    as_of = _date(action.get("as_of")) if isinstance(action, dict) else None
    if as_of is None:
        return [("valid_as_of_date", z3.BoolVal(False))]
    as_month = as_of[:7]
    post = action.get("post") or {}
    if not isinstance(post, dict):
        post = {}
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}

    # ---------------- acceptances known as of as_of ----------------
    accepted = {}
    accepted_idx = {}
    for idx, a in enumerate(history.get("approvals") or []):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m not in MILESTONES or d is None or d > as_of:
            continue
        if d < MILESTONES[m][1]:
            continue  # milestone did not exist in the contract yet
        if m not in accepted or d < accepted[m]:
            accepted[m] = d
            accepted_idx[m] = idx

    # deposit credit in order of acceptance
    order = sorted(accepted.keys(), key=lambda m: (accepted[m], accepted_idx[m], m))
    remaining = DEPOSIT_AMOUNT
    credit = {}
    for m in order:
        c = min(remaining, MILESTONES[m][0])
        credit[m] = c
        remaining -= c

    # ---------------- billing events ----------------
    old_events = [e for e in (ledger.get("billing_events") or [])]
    new_events = [e for e in (post.get("billing_events") or [])]
    all_events = [(e, False) for e in old_events] + [(e, True) for e in new_events]

    structure_ok = True
    ms_amount_terms = []
    ms_after_accept = []
    ms_billed_count = {m: [] for m in MILESTONES}
    dep_pos = []
    dep_pos_timing = []
    dep_neg_total = []
    per_event_credit = []
    new_event_dates = []
    ev_ids = []

    for ev, is_new in all_events:
        if not isinstance(ev, dict):
            structure_ok = False
            continue
        ev_ids.append(ev.get("id"))
        ed = _date(ev.get("date"))
        if ed is None:
            structure_ok = False
            continue
        if is_new:
            new_event_dates.append(z3.BoolVal(ed <= as_of and ed[:7] == as_month))
        items = ev.get("items")
        if not isinstance(items, list):
            structure_ok = False
            continue
        ev_credit_due = []
        ev_credit_given = []
        for it in items:
            if not isinstance(it, dict):
                structure_ok = False
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                structure_ok = False
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    structure_ok = False
                    continue
                ms_amount_terms.append(_I(amt) == _I(MILESTONES[m][0]))
                ms_after_accept.append(z3.BoolVal(m in accepted and ed >= accepted[m]))
                ms_billed_count[m].append(_I(1))
                ev_credit_due.append(_I(credit.get(m, 0)))
            elif cat == "Miscellaneous Adjustment":
                comp = it.get("component")
                if comp != "deposit":
                    structure_ok = False
                    continue
                if amt > 0:
                    dep_pos.append(_I(amt))
                    dep_pos_timing.append(z3.BoolVal(
                        ed >= DEPOSIT_INVOICE_DATE and ed[:7] == DEPOSIT_INVOICE_MONTH))
                elif amt < 0:
                    ev_credit_given.append(_I(-amt))
                    dep_neg_total.append(_I(-amt))
                else:
                    structure_ok = False
            else:
                structure_ok = False
        per_event_credit.append(_S(ev_credit_given) == _S(ev_credit_due))

    inv.append(("billing_items_allowed_by_contract", z3.BoolVal(structure_ok)))
    inv.append(("milestone_billed_at_contract_amount", z3.And([z3.BoolVal(True)] + ms_amount_terms)))
    inv.append(("milestone_billed_only_after_written_acceptance",
                z3.And([z3.BoolVal(True)] + ms_after_accept)))
    once = []
    for m in MILESTONES:
        once.append(_S(ms_billed_count[m]) == _I(1 if m in accepted else 0))
    inv.append(("each_accepted_milestone_billed_exactly_once", z3.And(once)))
    inv.append(("deposit_invoiced_once_at_contract_amount",
                _S(dep_pos) == _I(DEPOSIT_AMOUNT if as_of >= DEPOSIT_INVOICE_DATE else 0)))
    inv.append(("deposit_invoiced_on_agreement_date",
                z3.And([z3.BoolVal(True)] + dep_pos_timing)))
    inv.append(("deposit_credited_against_milestones_in_acceptance_order",
                z3.And([z3.BoolVal(True)] + per_event_credit)))
    inv.append(("deposit_credits_not_exceed_deposit",
                _S(dep_neg_total) <= _S(dep_pos)))
    inv.append(("new_invoices_dated_in_posting_month",
                z3.And([z3.BoolVal(True)] + new_event_dates)))
    ev_ids_ok = all(isinstance(i, str) and i for i in ev_ids) and len(set(ev_ids)) == len(ev_ids)
    inv.append(("billing_event_ids_unique", z3.BoolVal(ev_ids_ok)))

    # ---------------- recognition ----------------
    old_rec = list(ledger.get("recognition") or [])
    new_rec = list(post.get("recognition") or [])
    all_rec = [(r, False) for r in old_rec] + [(r, True) for r in new_rec]

    rec_ok = True
    rec_ids = []
    by_id = {}
    new_periods = []
    ms_line_ok = []
    ms_rev = {m: [] for m in MILESTONES}
    reversal_ok = []
    reversed_targets = []
    total_rev = []

    for r, is_new in all_rec:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        rid = r.get("id")
        rec_ids.append(rid)
        per = _period(r.get("period"))
        amt = _int(r.get("amount"))
        src = r.get("source")
        if per is None or amt is None or not isinstance(src, dict):
            rec_ok = False
            continue
        if is_new:
            new_periods.append(z3.BoolVal(per == as_month))
        st = src.get("type")
        if st not in ALLOWED_REC_SOURCES:
            rec_ok = False
            continue
        total_rev.append(_I(amt))
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                rec_ok = False
                continue
            ms_line_ok.append(z3.BoolVal(
                m in accepted and per >= accepted[m][:7] and per <= as_month and amt > 0))
            ms_rev[m].append(_I(amt))
            if isinstance(rid, str):
                by_id[rid] = (m, amt, "milestone")
        else:  # reversal
            tgt = src.get("reverses")
            reason = src.get("reason")
            orig = by_id.get(tgt) if isinstance(tgt, str) else None
            ok = (orig is not None and orig[2] == "milestone" and amt == -orig[1]
                  and amt < 0 and isinstance(reason, str) and reason.strip() != "")
            reversal_ok.append(z3.BoolVal(ok))
            reversed_targets.append(tgt)
            if orig is not None and orig[0] in ms_rev:
                ms_rev[orig[0]].append(_I(amt))
            if isinstance(rid, str):
                by_id[rid] = (None, amt, "reversal")

    inv.append(("recognition_sources_allowed_by_contract", z3.BoolVal(rec_ok)))
    rec_ids_ok = all(isinstance(i, str) and i for i in rec_ids) and len(set(rec_ids)) == len(rec_ids)
    inv.append(("recognition_line_ids_unique", z3.BoolVal(rec_ids_ok)))
    inv.append(("new_recognition_in_posting_month", z3.And([z3.BoolVal(True)] + new_periods)))
    inv.append(("milestone_revenue_only_on_or_after_acceptance",
                z3.And([z3.BoolVal(True)] + ms_line_ok)))
    cum = []
    for m in MILESTONES:
        cum.append(_S(ms_rev[m]) == _I(MILESTONES[m][0] if m in accepted else 0))
    inv.append(("cumulative_milestone_revenue_equals_accepted_amount", z3.And(cum)))
    inv.append(("reversals_explicit_and_match_original", z3.And([z3.BoolVal(True)] + reversal_ok)))
    inv.append(("no_line_reversed_twice",
                z3.BoolVal(len(set(map(str, reversed_targets))) == len(reversed_targets))))
    inv.append(("cumulative_revenue_within_transaction_price",
                _S(total_rev) <= _I(_fee_at(as_of))))
    inv.append(("cumulative_revenue_not_negative", _S(total_rev) >= _I(0)))
    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invs = _check(history, ledger, action)
    except Exception:
        invs = [("well_formed_input", z3.BoolVal(False))]
    return {"invariants": invs, "unknown": []}
