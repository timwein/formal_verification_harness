import z3
import datetime
from collections import Counter

# ---- Contract figures (SOW, fixed fee, no change orders on file) ----
AGREEMENT_DATE = datetime.date(2026, 6, 19)
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 3, 12)
FEE_C = 19400000          # $194,000.00
DEPOSIT_C = 4800000       # $48,000.00, invoiced on the Agreement Date
MILESTONES = [
    ("M1", 3700000),      # Solution Design Approval, $37,000
    ("M2", 5550000),      # Data Migration Dry Run Complete, $55,500
    ("M3", 2750000),      # System Integration Testing Complete, $27,500
    ("M4", 1850000),      # UAT Sign-off, $18,500
    ("M5", 1850000),      # Production Go-Live, $18,500
    ("M6", 3700000),      # Hypercare Complete, $37,000
]
MS_AMT = dict(MILESTONES)
MS_ORDER = [m for m, _ in MILESTONES]
ALLOWED_BILL_CATEGORIES = {"Milestone"}
ALLOWED_DEPOSIT_COMPONENT = "deposit"
ALLOWED_REC_TYPES = {"milestone", "reversal"}


def _d(v):
    if isinstance(v, str):
        try:
            return datetime.date.fromisoformat(v)
        except ValueError:
            return None
    return None


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _period_ok(p):
    if not isinstance(p, str):
        return False
    try:
        datetime.datetime.strptime(p, "%Y-%m")
        return len(p) == 7
    except ValueError:
        return False


def _int(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    return None


def _dicts(v):
    """Return (list_of_dicts, well_formed_flag)."""
    if v is None:
        return [], True
    if not isinstance(v, list):
        return [], False
    ok = all(isinstance(x, dict) for x in v)
    return [x for x in v if isinstance(x, dict)], ok


def _isum(vals):
    e = z3.IntVal(0)
    for v in vals:
        e = e + z3.IntVal(v)
    return e


def _and(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def _B(x):
    return z3.BoolVal(bool(x))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    as_of_valid = as_of is not None
    eff_as_of = as_of if as_of is not None else datetime.date(1900, 1, 1)
    unknown = []
    inv = []

    def add(name, cond):
        inv.append((name, cond))

    wf = True
    ev_l, ok = _dicts(ledger.get("billing_events")); wf = wf and ok
    ev_p, ok = _dicts(post.get("billing_events")); wf = wf and ok
    rec_l, ok = _dicts(ledger.get("recognition")); wf = wf and ok
    rec_p, ok = _dicts(post.get("recognition")); wf = wf and ok
    if not (isinstance(ledger.get("billing_events") or [], list) and isinstance(post.get("billing_events") or [], list)):
        wf = False
    if not (isinstance(ledger.get("recognition") or [], list) and isinstance(post.get("recognition") or [], list)):
        wf = False
    all_events = ev_l + ev_p
    all_lines = rec_l + rec_p

    # ---- acceptances (history), only those dated on or before as_of ----
    acc_all = {}
    approvals = history.get("approvals") or []
    if not isinstance(approvals, list):
        approvals = []
    for a in approvals:
        if not isinstance(a, dict):
            continue
        d = _d(a.get("actual_date"))
        ms = a.get("milestone")
        if d is not None and ms in MS_AMT and as_of is not None and d <= as_of:
            acc_all.setdefault(ms, []).append(d)
    accepted = {}
    for ms, ds in acc_all.items():
        if len(set(ds)) > 1:
            unknown.append("conflicting acceptance dates recorded for %s" % ms)
        accepted[ms] = min(ds)

    order = sorted(accepted, key=lambda m: (accepted[m], MS_ORDER.index(m)))
    date_counts = Counter(accepted[m] for m in order)
    for dt, n in date_counts.items():
        if n > 1:
            tied = [m for m in order if accepted[m] == dt]
            unknown.append("same-day acceptance of %s; deposit credit order not set" % ", ".join(tied))

    # ---- deposit credit allocation in acceptance order ----
    credit = {}
    remaining = DEPOSIT_C
    for m in order:
        c = min(remaining, MS_AMT[m])
        credit[m] = c
        remaining -= c

    # ---- flatten billing items ----
    bill_items = []
    event_ids = []
    for e in all_events:
        d = _d(e.get("date"))
        event_ids.append(e.get("id"))
        its = e.get("items")
        if not isinstance(its, list):
            wf = False
            continue
        for it in its:
            if isinstance(it, dict):
                bill_items.append((d, it))
            else:
                wf = False

    add("well_formed_records", _B(wf))
    add("as_of_valid", _B(as_of_valid))

    # event dates valid and not after as_of
    add("billing_dates_valid_not_after_as_of",
        _and([_B(d is not None and d <= eff_as_of) for d, _ in bill_items] +
             [_B(_d(e.get("date")) is not None and _d(e.get("date")) <= eff_as_of) for e in all_events]))

    ids_e = [i for i in event_ids if isinstance(i, str)]
    add("billing_event_ids_unique", _B(len(ids_e) == len(set(ids_e)) and len(ids_e) == len(event_ids)))

    # ---- billing categories ----
    def cat_ok(it):
        cat = it.get("category")
        if cat in ALLOWED_BILL_CATEGORIES:
            return True
        return cat == "Miscellaneous Adjustment" and it.get("component") == ALLOWED_DEPOSIT_COMPONENT

    add("billing_categories_allowed", _and([_B(cat_ok(it)) for _, it in bill_items]))
    add("billing_amounts_integer", _and([_B(_int(it.get("amount")) is not None) for _, it in bill_items]))

    # ---- deposit invoice ----
    dep = [(d, it) for d, it in bill_items
           if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == ALLOWED_DEPOSIT_COMPONENT]
    dep_conds = [_B(len(dep) <= 1)]
    for d, it in dep:
        dep_conds.append(_B(d == AGREEMENT_DATE))
        dep_conds.append(z3.IntVal(_int(it.get("amount")) or 0) == z3.IntVal(DEPOSIT_C))
    if eff_as_of >= AGREEMENT_DATE:
        dep_conds.append(_B(len(dep) == 1))
    add("deposit_invoiced_once_on_agreement_date", _and(dep_conds))

    # ---- milestone billing ----
    mb = [(d, it) for d, it in bill_items if it.get("category") == "Milestone"]
    mb_counts = Counter(it.get("milestone") for _, it in mb)

    add("milestone_billed_only_after_acceptance", _and([
        _B(it.get("milestone") in accepted and d is not None and accepted[it.get("milestone")] <= d)
        for d, it in mb]))
    add("milestone_billed_once", _and([_B(mb_counts[m] <= 1) for m in mb_counts]))

    net_conds = []
    for d, it in mb:
        m = it.get("milestone")
        amt = _int(it.get("amount"))
        if m in MS_AMT and m in credit and amt is not None:
            net_conds.append(z3.IntVal(amt) == z3.IntVal(MS_AMT[m] - credit[m]))
        else:
            net_conds.append(z3.BoolVal(False))
    add("milestone_billed_net_of_deposit_credit", _and(net_conds))

    all_amounts = [_int(it.get("amount")) for _, it in bill_items]
    if all(a is not None for a in all_amounts):
        add("billing_total_within_fee", _isum(all_amounts) <= z3.IntVal(FEE_C))
    else:
        add("billing_total_within_fee", z3.BoolVal(False))

    # ---- recognition ----
    line_ids = [l.get("id") for l in all_lines]
    str_ids = [i for i in line_ids if isinstance(i, str)]
    add("recognition_ids_unique", _B(len(str_ids) == len(set(str_ids)) and len(str_ids) == len(line_ids)))

    id_map = {l.get("id"): l for l in all_lines if isinstance(l.get("id"), str)}

    src_ok = []
    for l in all_lines:
        src = l.get("source")
        src_ok.append(_B(isinstance(src, dict) and src.get("type") in ALLOWED_REC_TYPES))
    add("recognition_sources_allowed", _and(src_ok))

    add("recognition_periods_valid_not_after_as_of", _and([
        _B(_period_ok(l.get("period")) and l.get("period") <= _ym(eff_as_of)) for l in all_lines]))

    ms_lines = []
    rev_lines = []
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") == "milestone":
            ms_lines.append((l, src.get("milestone")))
        elif src.get("type") == "reversal":
            rev_lines.append((l, src))

    add("milestone_recognised_only_after_acceptance", _and([
        _B(ms in accepted) for _, ms in ms_lines]))

    add("milestone_recognised_gross_amount", _and([
        z3.IntVal(_int(l.get("amount")) or 0) == z3.IntVal(MS_AMT[ms]) if (ms in MS_AMT and _int(l.get("amount")) is not None)
        else z3.BoolVal(False)
        for l, ms in ms_lines]))

    add("milestone_recognised_in_acceptance_month", _and([
        _B(ms in accepted and l.get("period") == _ym(accepted[ms])) for l, ms in ms_lines]))

    ms_counts = Counter(ms for _, ms in ms_lines)
    add("milestone_recognised_once", _and([_B(ms_counts[m] <= 1) for m in ms_counts]))

    add("all_accepted_milestones_recognised", _and([
        _B(ms_counts[m] >= 1) for m in accepted]))

    rev_conds = []
    for l, src in rev_lines:
        ref_id = src.get("reverses")
        ref = id_map.get(ref_id)
        amt = _int(l.get("amount"))
        ref_amt = _int(ref.get("amount")) if ref is not None else None
        reason = src.get("reason")
        good = (ref is not None and ref is not l and ref_amt is not None and amt is not None
                and amt == -ref_amt and isinstance(reason, str) and reason.strip() != "")
        rev_conds.append(_B(good))
    add("reversal_reverses_existing_line_exactly", _and(rev_conds))

    rec_amounts = [_int(l.get("amount")) for l in all_lines]
    if all(a is not None for a in rec_amounts):
        total_rec = _isum(rec_amounts)
        add("recognition_total_within_fee", total_rec <= z3.IntVal(FEE_C))
        add("recognition_cumulative_nonnegative", total_rec >= z3.IntVal(0))
    else:
        add("recognition_total_within_fee", z3.BoolVal(False))
        add("recognition_cumulative_nonnegative", z3.BoolVal(False))

    return {"invariants": inv, "unknown": unknown}
