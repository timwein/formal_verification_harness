import z3

# ---- Contract figures (integer cents) ----
TERM_START = "2026-07-06"
TERM_END = "2027-03-12"
FEE = 19400000                 # $194,000 total fixed fee
DEPOSIT = 4800000              # $48,000 deposit
DEPOSIT_DATE = "2026-06-19"    # Agreement Date; deposit invoiced on this date
MILESTONES = {
    "M1": 3700000,   # $37,000
    "M2": 5550000,   # $55,500
    "M3": 2750000,   # $27,500
    "M4": 1850000,   # $18,500
    "M5": 1850000,   # $18,500
    "M6": 3700000,   # $37,000
}
# Milestone amounts sum to the fixed fee.
ALLOWED_REVENUE_SOURCES = {"milestone", "reversal"}
ALLOWED_BILLING_CATEGORIES = {"Milestone", "Miscellaneous Adjustment"}
ALLOWED_COMPONENTS = {"deposit"}


def _int(x):
    if isinstance(x, bool):
        return None
    try:
        return int(x)
    except Exception:
        return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "") or "")
    as_of_month = as_of[:7]
    post = action.get("post") or {}

    # Milestones accepted in writing on or before as_of (earliest acceptance date).
    approvals = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", "") or "")
        if m in MILESTONES and d and d <= as_of:
            if m not in approvals or d < approvals[m]:
                approvals[m] = d
    approved_total = sum(MILESTONES[m] for m in approvals)

    all_bes = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    all_recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    rec_by_id = {}
    for r in all_recs:
        rid = r.get("id")
        if rid is not None and rid not in rec_by_id:
            rec_by_id[rid] = r

    # ---- Recognition analysis ----
    bad_sources = 0
    bad_lines = 0
    bad_periods = 0
    bad_reversals = 0
    milestone_net = {m: 0 for m in MILESTONES}
    reversal_count = {}
    net_total = 0

    for r in all_recs:
        amt = _int(r.get("amount"))
        if amt is None:
            bad_lines += 1
            continue
        net_total += amt
        period = str(r.get("period", "") or "")
        if not period or period > as_of_month:
            bad_periods += 1
        src = r.get("source") or {}
        st = src.get("type")
        if st not in ALLOWED_REVENUE_SOURCES:
            bad_sources += 1
            continue
        if st == "milestone":
            m = src.get("milestone")
            if (m not in MILESTONES or m not in approvals
                    or amt != MILESTONES[m]
                    or period < approvals[m][:7]):
                bad_lines += 1
            else:
                milestone_net[m] += amt
        elif st == "reversal":
            tgt = rec_by_id.get(src.get("reverses"))
            reason = src.get("reason") or r.get("reason")
            if tgt is None or not reason:
                bad_reversals += 1
                continue
            tsrc = tgt.get("source") or {}
            tamt = _int(tgt.get("amount"))
            if (tsrc.get("type") != "milestone" or tamt is None
                    or amt != -tamt or tsrc.get("milestone") not in MILESTONES):
                bad_reversals += 1
                continue
            tid = tgt.get("id")
            reversal_count[tid] = reversal_count.get(tid, 0) + 1
            milestone_net[tsrc.get("milestone")] += amt

    double_reversals = sum(1 for k, v in reversal_count.items() if v > 1)

    # Completeness: each accepted milestone recognised exactly once in full; nothing for others.
    recognition_mismatch = 0
    for m, amt in MILESTONES.items():
        expected = amt if m in approvals else 0
        if milestone_net[m] != expected:
            recognition_mismatch += 1

    # ---- Billing analysis ----
    bill_bad = 0
    bill_total = 0
    ms_billed_total = 0
    ms_count = {m: 0 for m in MILESTONES}
    dep_invoices = 0
    dep_credit = 0

    for be in all_bes:
        ed = str(be.get("date", "") or "")
        if not ed or ed > as_of:
            bill_bad += 1
        for it in be.get("items", []) or []:
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                bill_bad += 1
                continue
            bill_total += amt
            if cat not in ALLOWED_BILLING_CATEGORIES:
                bill_bad += 1
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                ms_billed_total += amt
                if (m in MILESTONES and m in approvals and amt == MILESTONES[m]
                        and ed >= approvals[m]):
                    ms_count[m] += 1
                else:
                    bill_bad += 1
            else:
                comp = it.get("component")
                if comp not in ALLOWED_COMPONENTS:
                    bill_bad += 1
                    continue
                if amt == DEPOSIT and ed == DEPOSIT_DATE:
                    dep_invoices += 1
                elif amt < 0:
                    dep_credit += -amt
                else:
                    bill_bad += 1

    milestone_double_billed = sum(1 for m in MILESTONES if ms_count[m] > 1)
    expected_dep_invoices = 1 if as_of >= DEPOSIT_DATE else 0
    deposit_cap = min(DEPOSIT * min(dep_invoices, 1), ms_billed_total)

    invariants = [
        ("recognition_dated_not_future",
         z3.IntVal(bad_periods) == z3.IntVal(0)),
        ("recognition_lines_well_formed",
         z3.IntVal(bad_lines) == z3.IntVal(0)),
        ("revenue_sources_limited_to_milestones",
         z3.IntVal(bad_sources) == z3.IntVal(0)),
        ("reversals_explicit_and_supported",
         z3.And(z3.IntVal(bad_reversals) == z3.IntVal(0),
                z3.IntVal(double_reversals) == z3.IntVal(0))),
        ("milestone_recognition_complete_once_accepted",
         z3.IntVal(recognition_mismatch) == z3.IntVal(0)),
        ("recognition_within_accepted_milestones",
         z3.IntVal(net_total) <= z3.IntVal(approved_total)),
        ("recognition_within_fee",
         z3.IntVal(net_total) <= z3.IntVal(FEE)),
        ("billing_items_allowed_and_timed",
         z3.IntVal(bill_bad) == z3.IntVal(0)),
        ("milestone_invoiced_once",
         z3.IntVal(milestone_double_billed) == z3.IntVal(0)),
        ("deposit_invoiced_once_on_agreement_date",
         z3.IntVal(dep_invoices) == z3.IntVal(expected_dep_invoices)),
        ("deposit_credits_within_deposit_and_milestone_billing",
         z3.IntVal(dep_credit) <= z3.IntVal(deposit_cap)),
        ("billing_within_fee",
         z3.IntVal(bill_total) <= z3.IntVal(FEE)),
    ]

    unknown = []
    return {"invariants": invariants, "unknown": unknown}
