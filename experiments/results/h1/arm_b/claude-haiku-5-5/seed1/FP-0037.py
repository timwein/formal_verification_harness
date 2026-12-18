import z3
import datetime

# ---- Contract constants (Statement of Work, as amended by Change Order No. 1) ----
FEE_CENTS = 61000000                      # total fixed fee, $610,000
MILESTONE_AMOUNTS = {                     # cents
    "M1": 23200000,                       # $232,000
    "M2": 17400000,                       # $174,000
    "M3": 17350000,                       # $173,500
}
HOLDBACK_CENTS = 3050000                  # 5% of fee, $30,500; earned on Final Acceptance only
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"   # deemed accepted once substantially complete, as Client determines

# Term and dates. Change Order No. 1 (effective 2025-12-05) changes M3's target date to
# 2026-01-30 and extends the Term end to 2026-03-05. Neither changes any amount or
# acceptance trigger, so they do not alter the postings checked here.
TERM_START = "2025-09-29"
TERM_END_ORIGINAL = "2026-01-19"
CO1_EFFECTIVE = "2025-12-05"
TERM_END_CO1 = "2026-03-05"

# Only fixed-fee milestone billing and the holdback release are permitted on this contract.
ALLOWED_BILLING_CATEGORIES = ("Milestone", "Miscellaneous Adjustment")
ALLOWED_MISC_COMPONENTS = ("holdback_release",)
ALLOWED_RECOGNITION_TYPES = ("milestone", "holdback", "reversal")


# ---- helpers ----
def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _valid_date(s):
    if not isinstance(s, str):
        return False
    try:
        datetime.datetime.strptime(s, "%Y-%m-%d")
        return True
    except Exception:
        return False


def _valid_period(s):
    if not isinstance(s, str):
        return False
    try:
        datetime.datetime.strptime(s, "%Y-%m")
        return True
    except Exception:
        return False


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _conj(parts):
    if not parts:
        return z3.BoolVal(True)
    return z3.And(parts)


def _zsum(values):
    e = z3.IntVal(0)
    for v in values:
        e = e + z3.IntVal(v)
    return e


def _eq_const(a, c):
    if a is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(c)


def _is_allowed_billing_item(it):
    if not isinstance(it, dict):
        return False
    cat = it.get("category")
    if cat == "Milestone":
        return it.get("milestone") in MILESTONE_AMOUNTS
    if cat == "Miscellaneous Adjustment":
        return it.get("component") in ALLOWED_MISC_COMPONENTS
    return False


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))
    as_of = action.get("as_of") if isinstance(action.get("as_of"), str) else ""
    as_of_month = as_of[:7]
    unknown = []
    inv = []

    # ---- acceptance evidence: only written approvals dated on or before as_of ----
    approvals = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = a.get("actual_date")
        if m in MILESTONE_AMOUNTS and _valid_date(d) and d <= as_of:
            if m not in approvals or d < approvals[m]:
                approvals[m] = d

    # Final Acceptance: every milestone accepted (holdback earned then).
    final_date = None
    if all(m in approvals for m in MILESTONE_AMOUNTS):
        final_date = max(approvals[m] for m in MILESTONE_AMOUNTS)

    # ---- collect billing items (ledger + proposed) ----
    events = []        # (event_date, item_raw, is_new)
    event_dates = []   # (event_date, is_new)
    for is_new, src in ((False, ledger), (True, post)):
        for ev in _lst(src.get("billing_events")):
            ev = _dct(ev)
            date = ev.get("date")
            event_dates.append((date, is_new))
            for it in _lst(ev.get("items")):
                events.append((date, it, is_new))

    # ---- collect recognition lines (ledger + proposed) ----
    raw_lines = []     # (line_raw, is_new)
    for is_new, src in ((False, ledger), (True, post)):
        for ln in _lst(src.get("recognition")):
            raw_lines.append((ln, is_new))
    lines = [(_dct(ln), n) for ln, n in raw_lines]
    line_by_id = {}
    for ln, _ in lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid and lid not in line_by_id:
            line_by_id[lid] = ln

    def src_of(ln):
        return _dct(ln.get("source"))

    reversal_lines = [(ln, n) for ln, n in lines if src_of(ln).get("type") == "reversal"]
    reversed_targets = {}
    for ln, _ in reversal_lines:
        tgt = src_of(ln).get("reverses")
        if isinstance(tgt, str):
            reversed_targets[tgt] = reversed_targets.get(tgt, 0) + 1
    # live (not reversed) non-reversal lines
    live_lines = []
    for ln, n in lines:
        if src_of(ln).get("type") == "reversal":
            continue
        lid = ln.get("id")
        if isinstance(lid, str) and reversed_targets.get(lid, 0) > 0:
            continue
        live_lines.append((ln, n))

    # ---- unknown: Client's substantial-completion judgment for M2 with no record ----
    new_refs_m2 = False
    for _, it, is_new in events:
        if is_new and isinstance(it, dict) and it.get("milestone") == SUBSTANTIAL_COMPLETION_MILESTONE:
            new_refs_m2 = True
    for ln, is_new in lines:
        if is_new and src_of(ln).get("milestone") == SUBSTANTIAL_COMPLETION_MILESTONE:
            new_refs_m2 = True
    if SUBSTANTIAL_COMPLETION_MILESTONE not in approvals and new_refs_m2:
        unknown.append("M2 deemed acceptance depends on Client's substantial-completion determination; "
                       "no written approval or recorded determination on file")

    # ================= Invariants =================

    # 1. Billing items are only the fixed-fee milestones or the holdback release.
    inv.append(("billing_items_allowed_on_this_contract",
                _conj([z3.BoolVal(_is_allowed_billing_item(it)) for _, it, _ in events])))

    # 2. Billing event dates are valid and not after as_of.
    inv.append(("billing_event_dates_valid_not_future",
                _conj([z3.BoolVal(_valid_date(d) and d <= as_of) for d, _ in event_dates])))

    # 3. Each milestone billing equals its contract amount.
    ms_items = [(d, it) for d, it, _ in events if isinstance(it, dict) and it.get("category") == "Milestone"]
    parts = []
    for d, it in ms_items:
        m = it.get("milestone")
        if m in MILESTONE_AMOUNTS:
            parts.append(_eq_const(_int(it.get("amount")), MILESTONE_AMOUNTS[m]))
        else:
            parts.append(z3.BoolVal(False))
    inv.append(("milestone_billing_exact_contract_amount", _conj(parts)))

    # 4. Each milestone is billed at most once.
    counts = {m: 0 for m in MILESTONE_AMOUNTS}
    for _, it in ms_items:
        m = it.get("milestone")
        if m in counts:
            counts[m] += 1
    inv.append(("milestone_billed_at_most_once",
                _conj([z3.BoolVal(counts[m] <= 1) for m in MILESTONE_AMOUNTS])))

    # 5. Milestone billed only on or after its written acceptance.
    parts = []
    for d, it in ms_items:
        m = it.get("milestone")
        parts.append(z3.BoolVal(m in approvals and _valid_date(d) and approvals[m] <= d))
    inv.append(("milestone_billed_only_after_acceptance", _conj(parts)))

    # 6. Holdback release billed at most once, at the holdback amount.
    hb_items = [(d, it) for d, it, _ in events
                if isinstance(it, dict) and it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") == "holdback_release"]
    inv.append(("holdback_billed_once_at_contract_amount",
                _conj([z3.BoolVal(len(hb_items) <= 1)] +
                      [_eq_const(_int(it.get("amount")), HOLDBACK_CENTS) for _, it in hb_items])))

    # 7. Holdback billed only on or after Final Acceptance.
    parts = []
    for d, it in hb_items:
        parts.append(z3.BoolVal(final_date is not None and _valid_date(d) and d >= final_date))
    inv.append(("holdback_billed_only_after_final_acceptance", _conj(parts)))

    # 8. Total billed does not exceed the fixed fee.
    bill_amounts = []
    all_int = True
    for _, it, _ in events:
        a = _int(it.get("amount")) if isinstance(it, dict) else None
        if a is None:
            all_int = False
            a = 0
        bill_amounts.append(a)
    inv.append(("total_billing_within_fixed_fee",
                z3.And(z3.BoolVal(all_int), _zsum(bill_amounts) <= z3.IntVal(FEE_CENTS))))

    # 9. Recognition lines are well formed and use allowed sources, valid periods, not future.
    parts = []
    for raw, is_new in raw_lines:
        ln = _dct(raw)
        s = src_of(ln)
        ok = isinstance(raw, dict)
        ok = ok and isinstance(ln.get("id"), str) and ln.get("id") != ""
        ok = ok and s.get("type") in ALLOWED_RECOGNITION_TYPES
        ok = ok and _int(ln.get("amount")) is not None
        ok = ok and _valid_period(ln.get("period")) and ln.get("period") <= as_of_month
        parts.append(z3.BoolVal(bool(ok)))
    inv.append(("recognition_lines_wellformed_allowed_sources", _conj(parts)))

    # 10. Live milestone revenue equals the contract amount for that milestone.
    ms_live = [(ln, n) for ln, n in live_lines if src_of(ln).get("type") == "milestone"]
    parts = []
    for ln, _ in ms_live:
        m = src_of(ln).get("milestone")
        if m in MILESTONE_AMOUNTS:
            parts.append(_eq_const(_int(ln.get("amount")), MILESTONE_AMOUNTS[m]))
        else:
            parts.append(z3.BoolVal(False))
    inv.append(("milestone_revenue_exact_contract_amount", _conj(parts)))

    # 11. At most one live revenue line per milestone.
    live_ms_counts = {m: 0 for m in MILESTONE_AMOUNTS}
    for ln, _ in ms_live:
        m = src_of(ln).get("milestone")
        if m in live_ms_counts:
            live_ms_counts[m] += 1
    inv.append(("milestone_revenue_recognised_at_most_once",
                _conj([z3.BoolVal(live_ms_counts[m] <= 1) for m in MILESTONE_AMOUNTS])))

    # 12. Milestone revenue recognised in the month of written acceptance.
    parts = []
    for ln, _ in ms_live:
        m = src_of(ln).get("milestone")
        parts.append(z3.BoolVal(m in approvals and ln.get("period") == approvals[m][:7]))
    inv.append(("milestone_revenue_in_acceptance_month", _conj(parts)))

    # 13. Holdback revenue at most once, at the holdback amount.
    hb_live = [(ln, n) for ln, n in live_lines if src_of(ln).get("type") == "holdback"]
    inv.append(("holdback_revenue_once_at_contract_amount",
                _conj([z3.BoolVal(len(hb_live) <= 1)] +
                      [_eq_const(_int(ln.get("amount")), HOLDBACK_CENTS) for ln, _ in hb_live])))

    # 14. Holdback revenue only in the month of Final Acceptance.
    parts = []
    for ln, _ in hb_live:
        parts.append(z3.BoolVal(final_date is not None and ln.get("period") == final_date[:7]))
    inv.append(("holdback_revenue_only_at_final_acceptance", _conj(parts)))

    # 15. Reversals are explicit, reference an existing non-reversal line, undo it exactly,
    #     carry a reason, and undo each line at most once.
    parts = []
    for ln, _ in reversal_lines:
        s = src_of(ln)
        tgt_id = s.get("reverses")
        tgt = line_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
        ok = tgt is not None and src_of(tgt).get("type") != "reversal"
        if ok:
            ta = _int(tgt.get("amount"))
            ra = _int(ln.get("amount"))
            ok = ta is not None and ra is not None and ra == -ta
        ok = ok and isinstance(s.get("reason"), str) and s.get("reason").strip() != ""
        ok = ok and isinstance(tgt_id, str) and reversed_targets.get(tgt_id, 0) <= 1
        parts.append(z3.BoolVal(bool(ok)))
    inv.append(("reversals_explicit_and_exact", _conj(parts)))

    # 16. Cumulative recognised revenue stays between zero and the transaction price.
    rec_amounts = []
    rec_int = True
    for ln, _ in lines:
        a = _int(ln.get("amount"))
        if a is None:
            rec_int = False
            a = 0
        rec_amounts.append(a)
    total = _zsum(rec_amounts)
    inv.append(("cumulative_recognition_within_fixed_fee",
                z3.And(z3.BoolVal(rec_int),
                       total >= z3.IntVal(0),
                       total <= z3.IntVal(FEE_CENTS))))

    return {"invariants": inv, "unknown": unknown}
