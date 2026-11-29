import datetime
from collections import Counter

import z3

# ---- Contract constants -------------------------------------------------
# SOW (Fixed Fee), Term July 28, 2025 to April 27, 2026, fixed fee $532,000.
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)
BASE_FIXED_FEE = 532000  # cents

# Change Order No. 1 (effective 2025-09-26): adds M7 at $52,000.
CO1_EFFECTIVE = datetime.date(2025, 9, 26)
# Change Order No. 2 (effective 2025-12-29) only revises target dates; no money effect.

MILESTONE_FEE = {
    "M1": 84000,
    "M2": 84000,
    "M3": 84000,
    "M4": 84000,
    "M5": 56000,
    "M6": 140000,
    "M7": 52000,
}
MILESTONE_EFFECTIVE = {m: TERM_START for m in ("M1", "M2", "M3", "M4", "M5", "M6")}
MILESTONE_EFFECTIVE["M7"] = CO1_EFFECTIVE

# Only milestone billing exists under this fixed-fee contract.
ALLOWED_BILLING_CATEGORIES = ("Milestone",)
# Only milestone revenue (earned on written acceptance) and reversals of it.
ALLOWED_RECOGNITION_SOURCES = ("milestone", "reversal")


# ---- Helpers ------------------------------------------------------------
def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _parse_ym(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    ys, ms = s[:4], s[5:]
    if not (ys.isdigit() and ms.isdigit()):
        return None
    y, m = int(ys), int(ms)
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _ym(d):
    return (d.year, d.month)


def _as_int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _as_list(x):
    return x if isinstance(x, list) else []


def _as_dict(x):
    return x if isinstance(x, dict) else {}


def _B(x):
    return z3.BoolVal(bool(x))


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(*lst)


def _zsum(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(v)
    return t


# ---- Main ---------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _as_dict(history)
    ledger = _as_dict(ledger)
    action = _as_dict(action)
    post = _as_dict(action.get("post"))

    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", z3.BoolVal(False))], "unknown": []}
    asof_ym = _ym(as_of)

    names = [
        "entry_format_valid",
        "billing_event_ids_unique",
        "billing_event_dates_not_future",
        "billing_categories_allowed",
        "milestone_billing_accepted_and_scheduled",
        "milestone_billed_once",
        "billing_within_fixed_fee",
        "recognition_line_ids_unique",
        "recognition_period_not_future",
        "recognition_sources_allowed",
        "recognition_amount_valid",
        "milestone_recognition_has_acceptance",
        "milestone_recognition_matches_fee",
        "milestone_recognition_period_is_earned_month",
        "milestone_recognized_once_net",
        "reversal_targets_milestone_line",
        "reversal_amount_matches_line",
        "reversal_reason_present",
        "reversal_once_per_line",
        "recognition_within_fixed_fee",
        "recognition_not_negative",
    ]
    groups = {n: [] for n in names}

    def add(name, cond):
        groups[name].append(cond)

    # Format checks on containers
    for key in ("billing_events", "recognition"):
        if key in ledger and not isinstance(ledger.get(key), list):
            add("entry_format_valid", _B(False))
        if key in post and not isinstance(post.get(key), list):
            add("entry_format_valid", _B(False))
    if "approvals" in history and not isinstance(history.get("approvals"), list):
        add("entry_format_valid", _B(False))

    # Transaction price at as_of
    tp = BASE_FIXED_FEE + (MILESTONE_FEE["M7"] if as_of >= CO1_EFFECTIVE else 0)
    tp_expr = z3.IntVal(tp)

    # Acceptances on or before as_of (earliest date per milestone)
    approvals = {}
    for a in _as_list(history.get("approvals")):
        a = _as_dict(a)
        m = a.get("milestone")
        d = _parse_date(a.get("actual_date"))
        if d is None or d > as_of or m not in MILESTONE_FEE:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    billing_events = _as_list(ledger.get("billing_events")) + _as_list(post.get("billing_events"))
    recognition = _as_list(ledger.get("recognition")) + _as_list(post.get("recognition"))

    # ---- Billing -----------------------------------------------------
    be_ids = [e.get("id") for e in billing_events if isinstance(e, dict) and e.get("id") is not None]
    be_counts = Counter(be_ids)

    billed_milestones = []  # (milestone, amount)
    for e in billing_events:
        if not isinstance(e, dict):
            add("entry_format_valid", _B(False))
            continue
        eid = e.get("id")
        add("billing_event_ids_unique", _B(eid is not None and be_counts[eid] == 1))
        d = _parse_date(e.get("date"))
        add("billing_event_dates_not_future", _B(d is not None and d <= as_of))
        items = e.get("items")
        if not isinstance(items, list):
            add("entry_format_valid", _B(False))
            continue
        for item in items:
            if not isinstance(item, dict):
                add("entry_format_valid", _B(False))
                continue
            cat = item.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                add("billing_categories_allowed", _B(False))
                continue
            m = item.get("milestone")
            amt = _as_int(item.get("amount"))
            if m not in MILESTONE_FEE or amt is None or d is None:
                add("milestone_billing_accepted_and_scheduled", _B(False))
                continue
            fee = MILESTONE_FEE[m]
            eff = MILESTONE_EFFECTIVE[m]
            appr = approvals.get(m)
            accepted_before = (appr is not None and appr <= d)
            in_effect = d >= eff
            cond = z3.And(
                _B(accepted_before and in_effect),
                z3.IntVal(amt) == z3.IntVal(fee),
            )
            add("milestone_billing_accepted_and_scheduled", cond)
            billed_milestones.append((m, amt))

    bm_counts = Counter(m for m, _ in billed_milestones)
    for m, c in bm_counts.items():
        add("milestone_billed_once", _B(c <= 1))
    billed_total = _zsum([amt for _, amt in billed_milestones])
    add("billing_within_fixed_fee", billed_total <= tp_expr)

    # ---- Recognition -------------------------------------------------
    rec_ids = [r.get("id") for r in recognition if isinstance(r, dict) and r.get("id") is not None]
    rec_counts = Counter(rec_ids)
    rec_by_id = {}
    for r in recognition:
        if isinstance(r, dict) and r.get("id") is not None and r.get("id") not in rec_by_id:
            rec_by_id[r.get("id")] = r

    # First pass: milestone lines (id -> milestone)
    milestone_line_m = {}
    for r in recognition:
        if not isinstance(r, dict):
            continue
        src = _as_dict(r.get("source"))
        if src.get("type") == "milestone" and src.get("milestone") in MILESTONE_FEE and r.get("id") is not None:
            milestone_line_m[r.get("id")] = src.get("milestone")

    net = {m: 0 for m in MILESTONE_FEE}
    touched = set()
    reversal_counts = Counter()
    total_amounts = []

    for r in recognition:
        if not isinstance(r, dict):
            add("entry_format_valid", _B(False))
            continue
        rid = r.get("id")
        add("recognition_line_ids_unique", _B(rid is not None and rec_counts[rid] == 1))
        per = _parse_ym(r.get("period"))
        add("recognition_period_not_future", _B(per is not None and per <= asof_ym))
        amt = _as_int(r.get("amount"))
        src = _as_dict(r.get("source"))
        typ = src.get("type")
        if amt is not None:
            total_amounts.append(amt)

        if typ not in ALLOWED_RECOGNITION_SOURCES:
            add("recognition_sources_allowed", _B(False))
            continue
        if amt is None:
            add("recognition_amount_valid", _B(False))
            continue

        if typ == "milestone":
            m = src.get("milestone")
            if m not in MILESTONE_FEE:
                add("milestone_recognition_has_acceptance", _B(False))
                add("milestone_recognition_matches_fee", _B(False))
                add("milestone_recognition_period_is_earned_month", _B(False))
                continue
            fee = MILESTONE_FEE[m]
            appr = approvals.get(m)
            has_acc = appr is not None and appr >= MILESTONE_EFFECTIVE[m]
            add("milestone_recognition_has_acceptance", _B(has_acc))
            add("milestone_recognition_matches_fee", z3.IntVal(amt) == z3.IntVal(fee))
            add(
                "milestone_recognition_period_is_earned_month",
                _B(appr is not None and per is not None and per == _ym(appr)),
            )
            net[m] += amt
            touched.add(m)

        elif typ == "reversal":
            target_id = src.get("reverses")
            tgt = rec_by_id.get(target_id)
            reason = src.get("reason")
            add(
                "reversal_reason_present",
                _B(isinstance(reason, str) and reason.strip() != ""),
            )
            tgt_src = _as_dict(tgt.get("source")) if tgt is not None else {}
            tgt_ok = (
                tgt is not None
                and target_id != rid
                and tgt_src.get("type") == "milestone"
                and target_id in milestone_line_m
            )
            add("reversal_targets_milestone_line", _B(tgt_ok))
            tgt_amt = _as_int(tgt.get("amount")) if tgt is not None else None
            if tgt_amt is not None:
                add("reversal_amount_matches_line", z3.IntVal(amt) == z3.IntVal(-tgt_amt))
            else:
                add("reversal_amount_matches_line", _B(False))
            if target_id is not None:
                reversal_counts[target_id] += 1
            if tgt_ok:
                m = milestone_line_m[target_id]
                net[m] += amt
                touched.add(m)

    for tid, c in reversal_counts.items():
        add("reversal_once_per_line", _B(c <= 1))

    for m in touched:
        fee = MILESTONE_FEE[m]
        n = net[m]
        add(
            "milestone_recognized_once_net",
            z3.Or(z3.IntVal(n) == z3.IntVal(0), z3.IntVal(n) == z3.IntVal(fee)),
        )

    rec_total = _zsum(total_amounts)
    add("recognition_within_fixed_fee", rec_total <= tp_expr)
    add("recognition_not_negative", rec_total >= z3.IntVal(0))

    invariants = [(n, _conj(groups[n])) for n in names]
    return {"invariants": invariants, "unknown": []}
