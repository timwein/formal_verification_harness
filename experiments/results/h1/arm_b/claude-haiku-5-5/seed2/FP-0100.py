import datetime
import re
from collections import Counter
from functools import reduce

import z3

# ---- Contract figures (integer cents) ----
FEE_CENTS = 56100000            # $561,000 total fixed fee
HOLDBACK_CENTS = 5610000        # $56,100 holdback, earned only on Final Acceptance
CO1_EFFECTIVE = datetime.date(2026, 2, 20)
MILESTONE_IDS = ("M1", "M2", "M3")
MILESTONE_BASE = {"M1": 21650000, "M2": 7200000, "M3": 21640000}     # original SOW
MILESTONE_CO1 = {"M1": 21650000, "M2": 10750000, "M3": 18090000}     # Change Order 1
RECOG_ALLOWED_TYPES = ("milestone", "holdback", "reversal")
BILLING_MISC_ALLOWED = ("holdback_release",)


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str):
        return None
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if not 1 <= mo <= 12:
        return None
    return y * 12 + (mo - 1)


def _ym_of_date(d):
    return d.year * 12 + (d.month - 1)


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _dicts(x):
    if isinstance(x, list):
        return [e for e in x if isinstance(e, dict)]
    return []


def _ssum(vals):
    return reduce(lambda a, b: a + b, [z3.IntVal(v) for v in vals], z3.IntVal(0))


def _and(exprs):
    return z3.And(*(list(exprs) + [z3.BoolVal(True)]))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    asof = _date(action.get("as_of"))
    invariants = []
    unknown = []
    if asof is None:
        invariants.append(("as_of is a valid date", z3.BoolVal(False)))
        return {"invariants": invariants, "unknown": unknown}
    asof_ym = _ym_of_date(asof)

    # ---- Acceptances known at as_of (earliest recorded per milestone) ----
    acc = {}
    for a in _dicts(history.get("approvals")):
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m not in MILESTONE_IDS or d is None or d > asof:
            continue
        if m not in acc or d < acc[m]:
            acc[m] = d

    def earned(m):
        if m not in acc:
            return 0
        return MILESTONE_CO1[m] if acc[m] >= CO1_EFFECTIVE else MILESTONE_BASE[m]

    final = all(m in acc for m in MILESTONE_IDS)
    final_date = max(acc.values()) if final else None
    holdback_expected = HOLDBACK_CENTS if final else 0

    # ---- Billing events and items ----
    bill_events = _dicts(ledger.get("billing_events")) + _dicts(post.get("billing_events"))
    flat_items = []  # (event_date or None, item)
    event_dates = []
    for e in bill_events:
        ed = _date(e.get("date"))
        event_dates.append(ed)
        for it in _dicts(e.get("items")):
            flat_items.append((ed, it))

    def bill_item_expr(ed, item):
        if ed is None or ed > asof:
            return z3.BoolVal(False)
        cat = item.get("category")
        amt = _int(item.get("amount"))
        if amt is None:
            return z3.BoolVal(False)
        if cat == "Milestone":
            m = item.get("milestone")
            if m not in MILESTONE_IDS or m not in acc or acc[m] > ed:
                return z3.BoolVal(False)
            return z3.IntVal(amt) == z3.IntVal(earned(m))
        if cat == "Miscellaneous Adjustment" and item.get("component") in BILLING_MISC_ALLOWED:
            if not final or final_date > ed:
                return z3.BoolVal(False)
            return z3.IntVal(amt) == z3.IntVal(HOLDBACK_CENTS)
        # Timecard, retainer, true-up, deposit, minimum top-up, descope, etc.
        # are not billable under this fixed-fee SOW.
        return z3.BoolVal(False)

    for k, (ed, it) in enumerate(flat_items):
        invariants.append((f"billing_item_allowed_and_supported_{k}", bill_item_expr(ed, it)))

    invariants.append((
        "billing_event_dates_valid_not_future",
        _and([z3.BoolVal(d is not None and d <= asof) for d in event_dates]),
    ))

    for m in MILESTONE_IDS:
        ms_items = [it for _, it in flat_items
                    if it.get("category") == "Milestone" and it.get("milestone") == m]
        billed = [_int(it.get("amount")) or 0 for it in ms_items]
        invariants.append((
            f"milestone_billed_once_not_above_earned_{m}",
            z3.And(z3.IntVal(len(ms_items)) <= z3.IntVal(1),
                   _ssum(billed) <= z3.IntVal(earned(m))),
        ))

    hold_items = [it for _, it in flat_items
                  if it.get("category") == "Miscellaneous Adjustment"
                  and it.get("component") == "holdback_release"]
    hold_billed = [_int(it.get("amount")) or 0 for it in hold_items]
    invariants.append((
        "holdback_billed_once_not_above_holdback",
        z3.And(z3.IntVal(len(hold_items)) <= z3.IntVal(1),
               _ssum(hold_billed) <= z3.IntVal(HOLDBACK_CENTS)),
    ))

    all_billed_amounts = [_int(it.get("amount")) or 0 for _, it in flat_items
                          if it.get("category") in ("Milestone", "Miscellaneous Adjustment")]
    invariants.append((
        "billing_total_within_fee",
        _ssum(all_billed_amounts) <= z3.IntVal(FEE_CENTS),
    ))

    # ---- Recognition lines ----
    lines = _dicts(ledger.get("recognition")) + _dicts(post.get("recognition"))

    ids = [l.get("id") for l in lines]
    invariants.append((
        "recognition_ids_unique",
        z3.IntVal(len(ids)) == z3.IntVal(len(set(repr(i) for i in ids))),
    ))

    by_id = {}
    for l in lines:
        lid = l.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = l

    rev_count = Counter()
    for l in lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            rev_count[src.get("reverses")] += 1

    def line_expr(line):
        src = line.get("source") if isinstance(line.get("source"), dict) else None
        if src is None:
            return z3.BoolVal(False)
        typ = src.get("type")
        if typ not in RECOG_ALLOWED_TYPES:
            return z3.BoolVal(False)
        amt = _int(line.get("amount"))
        pm = _ym(line.get("period"))
        if amt is None or pm is None or pm > asof_ym:
            return z3.BoolVal(False)
        if typ == "milestone":
            m = src.get("milestone")
            if m not in MILESTONE_IDS or m not in acc or _ym_of_date(acc[m]) > pm:
                return z3.BoolVal(False)
            return z3.IntVal(amt) == z3.IntVal(earned(m))
        if typ == "holdback":
            if not final or _ym_of_date(final_date) > pm:
                return z3.BoolVal(False)
            return z3.IntVal(amt) == z3.IntVal(HOLDBACK_CENTS)
        if typ == "reversal":
            target_id = src.get("reverses")
            target = by_id.get(target_id)
            reason = src.get("reason")
            if target is None or target is line:
                return z3.BoolVal(False)
            tsrc = target.get("source") if isinstance(target.get("source"), dict) else {}
            if tsrc.get("type") == "reversal":
                return z3.BoolVal(False)
            tamt = _int(target.get("amount"))
            if tamt is None or amt >= 0 or amt != -tamt:
                return z3.BoolVal(False)
            if not isinstance(reason, str) or not reason.strip():
                return z3.BoolVal(False)
            if rev_count[target_id] > 1:
                return z3.BoolVal(False)
            return z3.And(z3.IntVal(amt) < z3.IntVal(0),
                          z3.IntVal(amt) == -z3.IntVal(tamt))
        return z3.BoolVal(False)

    for k, l in enumerate(lines):
        invariants.append((f"recognition_line_allowed_and_supported_{k}", line_expr(l)))

    # Net recognised per milestone / holdback (reversals offset their target)
    ms_net = {m: [] for m in MILESTONE_IDS}
    hold_net = []
    all_rec_amounts = []
    for l in lines:
        amt = _int(l.get("amount"))
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if amt is not None:
            all_rec_amounts.append(amt)
        if amt is None:
            continue
        typ = src.get("type")
        if typ == "milestone" and src.get("milestone") in ms_net:
            ms_net[src.get("milestone")].append(amt)
        elif typ == "holdback":
            hold_net.append(amt)
        elif typ == "reversal":
            target = by_id.get(src.get("reverses"))
            if target is not None and target is not l:
                tsrc = target.get("source") if isinstance(target.get("source"), dict) else {}
                if tsrc.get("type") == "milestone" and tsrc.get("milestone") in ms_net:
                    ms_net[tsrc.get("milestone")].append(amt)
                elif tsrc.get("type") == "holdback":
                    hold_net.append(amt)

    for m in MILESTONE_IDS:
        invariants.append((
            f"milestone_recognised_equals_acceptance_{m}",
            _ssum(ms_net[m]) == z3.IntVal(earned(m)),
        ))

    invariants.append((
        "holdback_recognised_equals_final_acceptance",
        _ssum(hold_net) == z3.IntVal(holdback_expected),
    ))

    invariants.append((
        "recognition_total_within_fee",
        _ssum(all_rec_amounts) <= z3.IntVal(FEE_CENTS),
    ))

    return {"invariants": invariants, "unknown": unknown}
