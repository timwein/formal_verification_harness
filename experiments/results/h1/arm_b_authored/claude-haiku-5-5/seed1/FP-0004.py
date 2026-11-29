import z3
import datetime

# ---- Contract constants (Statement of Work, Fixed Fee; no Change Orders in the record) ----
FIXED_FEE = 84300000            # $843,000 in cents (s.4.1)
HOLDBACK = 4215000              # $42,150 in cents (s.6.1)
MILESTONES = {                  # milestone: (Target Date, Milestone Amount in cents), Exhibit A
    "M1": (datetime.date(2026, 2, 20), 21100000),
    "M2": (datetime.date(2026, 3, 27), 12650000),
    "M3": (datetime.date(2026, 4, 27), 21100000),
    "M4": (datetime.date(2026, 6, 8), 25235000),
}
GRACE_DAYS = 10                 # s.7.1: credit only beyond ten days after Target Date
DAYS_PER_WEEK = 7
CREDIT_PER_WEEK_PM = 5          # s.7.1: 0.50% per full week, in per-mille
MAX_CREDIT_PM = 100             # s.7.2: maximum 10%, in per-mille
MAX_WEEKS = MAX_CREDIT_PM // CREDIT_PER_WEEK_PM   # 20 weeks


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _ym(d):
    return f"{d.year:04d}-{d.month:02d}"


def _accepted(milestone, history, as_of):
    """Earliest written acceptance of the milestone dated on or before as_of."""
    dates = []
    for a in (history.get("approvals") or []):
        if isinstance(a, dict) and a.get("milestone") == milestone:
            d = _d(a.get("actual_date"))
            if d is not None and d <= as_of:
                dates.append(d)
    return min(dates) if dates else None


def _net(milestone, accepted):
    """Milestone Amount after the Late Delivery Credit (s.7)."""
    target, ma = MILESTONES[milestone]
    days = (accepted - target).days
    if days <= GRACE_DAYS:
        return ma
    weeks = min((days - GRACE_DAYS) // DAYS_PER_WEEK, MAX_WEEKS)
    reduction = ma * CREDIT_PER_WEEK_PM * weeks // 1000
    return ma - reduction


def _items(x):
    return x if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    p_bills = _items(post.get("billing_events"))
    p_recs = _items(post.get("recognition"))
    l_bills = _items(ledger.get("billing_events"))
    l_recs = _items(ledger.get("recognition"))

    # Acceptance state as of the action date.
    acc = {m: _accepted(m, history, as_of) for m in MILESTONES}
    final = max(acc.values()) if all(v is not None for v in acc.values()) else None

    # Counts across ledger plus proposed postings.
    all_bill_items = []
    for ev in l_bills + p_bills:
        if isinstance(ev, dict):
            for it in _items(ev.get("items")):
                if isinstance(it, dict):
                    all_bill_items.append(it)
    all_recs = [r for r in (l_recs + p_recs) if isinstance(r, dict)]

    counts = {"ms": {}, "hb": 0, "rms": {}, "rhb": 0, "rev": {}}
    for it in all_bill_items:
        if it.get("category") == "Milestone":
            m = it.get("milestone")
            counts["ms"][m] = counts["ms"].get(m, 0) + 1
        if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            counts["hb"] += 1
    for r in all_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "milestone":
            m = src.get("milestone")
            counts["rms"][m] = counts["rms"].get(m, 0) + 1
        elif src.get("type") == "holdback":
            counts["rhb"] += 1
        elif src.get("type") == "reversal":
            rid = src.get("reverses")
            if isinstance(rid, str):
                counts["rev"][rid] = counts["rev"].get(rid, 0) + 1

    by_id = {}
    for r in l_recs:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            by_id[r["id"]] = r

    def bill_item_expr(it, evd):
        if not isinstance(it, dict):
            return z3.BoolVal(False)
        cat = it.get("category")
        amt = _int(it.get("amount"))
        if cat == "Milestone":
            m = it.get("milestone")
            if m not in MILESTONES or amt is None or evd is None:
                return z3.BoolVal(False)
            a = acc.get(m)
            exp = _net(m, a) if a is not None else 0
            timing = a is not None and a <= evd <= as_of
            dup_ok = counts["ms"].get(m, 0) <= 1
            return z3.And(z3.IntVal(amt) == z3.IntVal(exp),
                          z3.BoolVal(timing),
                          z3.BoolVal(dup_ok))
        if cat == "Miscellaneous Adjustment":
            # Only the holdback is an allowed adjustment under this SOW (s.6).
            # Retainer, true-up, deposit, minimum top-up and descope WIP have no basis here.
            if it.get("component") == "holdback_release" and amt is not None and evd is not None:
                timing = final is not None and final <= evd <= as_of
                return z3.And(z3.IntVal(amt) == z3.IntVal(HOLDBACK),
                              z3.BoolVal(timing),
                              z3.BoolVal(counts["hb"] <= 1))
            return z3.BoolVal(False)
        # Timecard billing is not provided for in this fixed-fee SOW; unknown categories are refused.
        return z3.BoolVal(False)

    # Billing invariants for the proposed events.
    for i, ev in enumerate(p_bills):
        if not isinstance(ev, dict):
            invariants.append((f"billing event {i} well-formed", z3.BoolVal(False)))
            continue
        evd = _d(ev.get("date"))
        if evd is None:
            invariants.append((f"billing event {i} dated", z3.BoolVal(False)))
            continue
        invariants.append((f"billing event {i} on or before as_of", z3.BoolVal(evd <= as_of)))
        for j, it in enumerate(_items(ev.get("items"))):
            name = it.get("category") if isinstance(it, dict) else "malformed"
            invariants.append((f"billing {i}.{j} ({name}) allowed and correct",
                               bill_item_expr(it, evd)))

    # Recognition invariants for the proposed lines.
    def rec_expr(line):
        if not isinstance(line, dict):
            return z3.BoolVal(False)
        src = line.get("source") if isinstance(line.get("source"), dict) else {}
        t = src.get("type")
        amt = _int(line.get("amount"))
        period = line.get("period")
        if t == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES or amt is None:
                return z3.BoolVal(False)
            a = acc.get(m)
            if a is None:
                return z3.BoolVal(False)
            exp = _net(m, a)
            return z3.And(z3.IntVal(amt) == z3.IntVal(exp),
                          z3.BoolVal(period == _ym(a)),
                          z3.BoolVal(counts["rms"].get(m, 0) <= 1))
        if t == "holdback":
            if final is None or amt is None:
                return z3.BoolVal(False)
            return z3.And(z3.IntVal(amt) == z3.IntVal(HOLDBACK),
                          z3.BoolVal(period == _ym(final)),
                          z3.BoolVal(counts["rhb"] <= 1))
        if t == "reversal":
            rid = src.get("reverses")
            orig = by_id.get(rid) if isinstance(rid, str) else None
            reason = src.get("reason")
            orig_amt = _int(orig.get("amount")) if orig is not None else None
            ok = (orig is not None
                  and orig_amt is not None
                  and amt is not None
                  and not (isinstance(orig.get("source"), dict)
                           and orig["source"].get("type") == "reversal")
                  and isinstance(reason, str) and reason.strip() != ""
                  and period == _ym(as_of)
                  and counts["rev"].get(rid, 0) <= 1)
            if not ok:
                return z3.BoolVal(False)
            return z3.IntVal(amt) == z3.IntVal(-orig_amt)
        # Timecard, retainer, true-up, minimum top-up and descope WIP are not allowed here.
        return z3.BoolVal(False)

    for i, line in enumerate(p_recs):
        t = line.get("source", {}).get("type") if isinstance(line, dict) and isinstance(line.get("source"), dict) else "malformed"
        invariants.append((f"recognition {i} ({t}) allowed and correct", rec_expr(line)))

    # Cumulative caps across ledger plus postings.
    total_billed = 0
    for it in all_bill_items:
        a = _int(it.get("amount"))
        if a is not None:
            total_billed += a
    total_rec = 0
    for r in all_recs:
        a = _int(r.get("amount"))
        if a is not None:
            total_rec += a
    invariants.append(("billed within fixed fee",
                       z3.IntVal(total_billed) <= z3.IntVal(FIXED_FEE)))
    invariants.append(("recognised within fixed fee",
                       z3.IntVal(total_rec) <= z3.IntVal(FIXED_FEE)))

    return {"invariants": invariants, "unknown": unknown}
