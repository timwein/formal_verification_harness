import datetime
import collections
import z3

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Fixed Fee), ERP Financials Migration
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)
BASE_FIXED_FEE = 532000

# Milestone amounts (cents), effective dates, and target dates.
# Target dates are documentation only: a milestone is earned when accepted in writing.
# CO1 (effective 2025-09-26) adds M7. CO2 (effective 2025-12-29) revises target dates
# of M3, M5 and M6 only; the fixed fee is unchanged.
MILESTONES = {
    "M1": {"amount": 84000, "effective": AGREEMENT_DATE, "target": datetime.date(2025, 9, 4)},
    "M2": {"amount": 84000, "effective": AGREEMENT_DATE, "target": datetime.date(2025, 10, 15)},
    "M3": {"amount": 84000, "effective": AGREEMENT_DATE, "target": datetime.date(2026, 1, 16)},
    "M4": {"amount": 84000, "effective": AGREEMENT_DATE, "target": datetime.date(2026, 1, 1)},
    "M5": {"amount": 56000, "effective": AGREEMENT_DATE, "target": datetime.date(2026, 3, 3)},
    "M6": {"amount": 140000, "effective": AGREEMENT_DATE, "target": datetime.date(2026, 4, 10)},
    "M7": {"amount": 52000, "effective": datetime.date(2025, 9, 26), "target": datetime.date(2025, 11, 10)},
}

# Billing categories and recognition source types permitted by this contract.
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _mk(d):
    return d.year * 12 + d.month - 1


def _pk(s):
    try:
        y, m = str(s).split("-")
        y, m = int(y), int(m)
        if not (1 <= m <= 12):
            return None
        return y * 12 + m - 1
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _sum_expr(values):
    total = z3.IntVal(0)
    for v in values:
        total = total + z3.IntVal(v)
    return total


def _b(x):
    return z3.BoolVal(bool(x))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", _b(False))], "unknown": []}
    as_key = _mk(as_of)
    term_start_key = _mk(TERM_START)

    # Fee in force at as_of: milestones whose effective date has arrived.
    fee_cap = sum(v["amount"] for v in MILESTONES.values() if v["effective"] <= as_of)

    # Earliest written acceptance per milestone, using only facts dated on or before as_of.
    appr = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        d = _d(a.get("actual_date"))
        ms = a.get("milestone")
        if d is None or d > as_of:
            continue
        if ms not in appr or d < appr[ms]:
            appr[ms] = d

    # Flatten billing items (ledger + proposed).
    all_items = []
    for ev in list(ledger.get("billing_events") or []) + list(post.get("billing_events") or []):
        if not isinstance(ev, dict):
            continue
        d = _d(ev.get("date"))
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                it = {}
            all_items.append((d, it))

    # Flatten recognition lines (ledger + proposed).
    all_lines = []
    for ln in list(ledger.get("recognition") or []) + list(post.get("recognition") or []):
        if not isinstance(ln, dict):
            ln = {}
        all_lines.append(ln)
    lines_by_id = {}
    for ln in all_lines:
        if ln.get("id") is not None and ln.get("id") not in lines_by_id:
            lines_by_id[ln.get("id")] = ln

    def _src_type(ln):
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        return src.get("type")

    def _src(ln):
        return ln.get("source") if isinstance(ln.get("source"), dict) else {}

    invariants = []

    # 1. Only milestone billing is permitted (no timecard, retainer, true-up, holdback, etc.).
    bill_cat_ok = all(it.get("category") in ALLOWED_BILLING_CATEGORIES for _, it in all_items)
    invariants.append(("billing_only_milestones", _b(bill_cat_ok)))

    # 2. Each milestone billing item: known milestone, contract amount, billed on/after
    #    written acceptance, not after as_of, and within the milestone's effective period.
    def _bill_item_ok(d, it):
        if it.get("category") != "Milestone":
            return False
        ms = it.get("milestone")
        amt = _int(it.get("amount"))
        if ms not in MILESTONES or amt is None:
            return False
        info = MILESTONES[ms]
        if amt != info["amount"]:
            return False
        if d is None or d > as_of:
            return False
        if ms not in appr:
            return False
        if d < appr[ms]:
            return False
        if appr[ms] < info["effective"]:
            return False
        return True

    bill_item_ok = all(_bill_item_ok(d, it) for d, it in all_items)
    invariants.append(("billing_milestone_valid", _b(bill_item_ok)))

    # 3. Each milestone is billed at most once.
    bill_counts = collections.Counter(
        it.get("milestone") for _, it in all_items if it.get("category") == "Milestone"
    )
    bill_once = all(v <= 1 for v in bill_counts.values())
    invariants.append(("billing_once_per_milestone", _b(bill_once)))

    # 4. Total billing does not exceed the fixed fee in force at as_of.
    bill_amounts = [_int(it.get("amount")) or 0 for _, it in all_items]
    bill_total = _sum_expr(bill_amounts)
    invariants.append(("billing_within_fixed_fee", bill_total <= z3.IntVal(fee_cap)))

    # 5. Only permitted recognition sources.
    src_ok = all(_src_type(ln) in ALLOWED_RECOGNITION_SOURCES for ln in all_lines)
    invariants.append(("recognition_source_allowed", _b(src_ok)))

    # 6. Milestone recognition: contract milestone, contract amount, accepted in writing,
    #    accepted on/after its effective date, and recognised in a month from acceptance
    #    through as_of.
    def _rec_milestone_ok(ln):
        ms = _src(ln).get("milestone")
        amt = _int(ln.get("amount"))
        if ms not in MILESTONES or amt is None:
            return False
        info = MILESTONES[ms]
        if amt != info["amount"]:
            return False
        if ms not in appr:
            return False
        if appr[ms] < info["effective"]:
            return False
        pk = _pk(ln.get("period"))
        if pk is None:
            return False
        if pk < _mk(appr[ms]) or pk > as_key:
            return False
        return True

    rec_ms_ok = all(_rec_milestone_ok(ln) for ln in all_lines if _src_type(ln) == "milestone")
    invariants.append(("recognition_milestone_valid", _b(rec_ms_ok)))

    # 7. Each milestone is recognised at most once (a reversal does not permit re-recognition).
    rec_counts = collections.Counter(
        _src(ln).get("milestone") for ln in all_lines if _src_type(ln) == "milestone"
    )
    rec_once = all(v <= 1 for v in rec_counts.values())
    invariants.append(("recognition_once_per_milestone", _b(rec_once)))

    # 8. Every recognition line has a period between the term start and as_of.
    def _period_ok(ln):
        pk = _pk(ln.get("period"))
        return pk is not None and term_start_key <= pk <= as_key

    period_ok = all(_period_ok(ln) for ln in all_lines)
    invariants.append(("recognition_period_in_range", _b(period_ok)))

    # 9. Reversals: explicit, reference an existing milestone line, equal and opposite,
    #    reasoned, reversed at most once, and not before the original period.
    reverse_counts = collections.Counter()
    for ln in all_lines:
        if _src_type(ln) == "reversal":
            reverse_counts[_src(ln).get("reverses")] += 1

    def _reversal_ok(ln):
        src = _src(ln)
        orig_id = src.get("reverses")
        if orig_id is None or orig_id not in lines_by_id:
            return False
        orig = lines_by_id[orig_id]
        if orig is ln or _src_type(orig) != "milestone":
            return False
        amt = _int(ln.get("amount"))
        oamt = _int(orig.get("amount"))
        if amt is None or oamt is None or amt != -oamt:
            return False
        reason = src.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return False
        if reverse_counts[orig_id] > 1:
            return False
        pk = _pk(ln.get("period"))
        opk = _pk(orig.get("period"))
        if pk is None or opk is None or pk < opk:
            return False
        return True

    rev_ok = all(_reversal_ok(ln) for ln in all_lines if _src_type(ln) == "reversal")
    invariants.append(("reversal_explicit_and_supported", _b(rev_ok)))

    # 10. Amounts are integers.
    amounts_int = all(_int(it.get("amount")) is not None for _, it in all_items) and \
        all(_int(ln.get("amount")) is not None for ln in all_lines)
    invariants.append(("amounts_are_integer_cents", _b(amounts_int)))

    # 11. Cumulative recognised revenue is non-negative and does not exceed the fee in force.
    rec_amounts = [_int(ln.get("amount")) or 0 for ln in all_lines]
    rec_total = _sum_expr(rec_amounts)
    invariants.append(("recognition_within_fixed_fee", rec_total <= z3.IntVal(fee_cap)))
    invariants.append(("recognition_non_negative", rec_total >= z3.IntVal(0)))

    return {"invariants": invariants, "unknown": []}
