import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Customer Portal Redesign (Alder & Finch / Coppermine)
# All money is in integer cents.
# ---------------------------------------------------------------------------
PROVIDER = "Alder & Finch Consulting, LLP"
CLIENT = "Coppermine Logistics, Inc."
AGREEMENT_DATE = datetime.date(2025, 12, 5)
TERM_START = datetime.date(2025, 12, 22)
TERM_END = datetime.date(2026, 5, 28)

TOTAL_FIXED_FEE = 56_100_000          # $561,000
HOLDBACK_AMOUNT = 5_610_000           # $56,100 (10% of total fixed fee)

MILESTONES = ("M1", "M2", "M3")

# Original SOW milestone amounts
ORIGINAL_MILESTONE_AMOUNTS = {
    "M1": 21_650_000,   # $216,500
    "M2": 7_200_000,    # $72,000
    "M3": 21_640_000,   # $216,400
}

# Change Order No. 1: signed 2026-02-18, effective 2026-02-20
CO1_SIGNED = datetime.date(2026, 2, 18)
CO1_EFFECTIVE = datetime.date(2026, 2, 20)
CO1_MILESTONE_AMOUNTS = {
    "M1": 21_650_000,   # unchanged
    "M2": 10_750_000,   # $107,500
    "M3": 18_090_000,   # $180,900
}

ALLOWED_RECOGNITION_TYPES = ("milestone", "holdback", "reversal")
HOLDBACK_COMPONENT = "holdback_release"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s.strip()[:10])
    except Exception:
        return None


def _period(s):
    try:
        if not isinstance(s, str):
            return None
        parts = s.strip().split("-")
        if len(parts) != 2:
            return None
        y, m = int(parts[0]), int(parts[1])
        if m < 1 or m > 12:
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _month_index(d):
    return d.year * 12 + (d.month - 1)


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _scheduled_amount(m, accept_date):
    if accept_date >= CO1_EFFECTIVE:
        return CO1_MILESTONE_AMOUNTS[m]
    return ORIGINAL_MILESTONE_AMOUNTS[m]


def _all_true(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_m = _month_index(as_of)

    # ---------------- History: acceptances dated on/before as_of ----------
    accept = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in accept or d < accept[m]:
                accept[m] = d
    final_date = None
    if all(m in accept for m in MILESTONES):
        final_date = max(accept[m] for m in MILESTONES)

    # ---------------- Combine ledger + post -------------------------------
    old_events = _list(ledger.get("billing_events"))
    new_events = _list(post.get("billing_events"))
    old_rec = _list(ledger.get("recognition"))
    new_rec = _list(post.get("recognition"))

    all_events = [(e, False) for e in old_events] + [(e, True) for e in new_events]
    all_rec = [(r, False) for r in old_rec] + [(r, True) for r in new_rec]

    # ---------------- Billing structural checks ---------------------------
    ev_ids = []
    ev_ok = []
    new_ev_date_ok = []
    item_ok = []
    ms_items = {m: [] for m in MILESTONES}   # (amount, event_date)
    hb_items = []                            # (amount, event_date)
    for ev, is_new in all_events:
        if not isinstance(ev, dict):
            ev_ok.append(F)
            continue
        ev_ids.append(ev.get("id"))
        ed = _date(ev.get("date"))
        if ed is None:
            ev_ok.append(F)
            continue
        ev_ok.append(z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()))
        if is_new:
            new_ev_date_ok.append(z3.IntVal(_month_index(ed)) == z3.IntVal(as_of_m))
        items = ev.get("items")
        if not isinstance(items, list):
            item_ok.append(F)
            continue
        for it in items:
            if not isinstance(it, dict):
                item_ok.append(F)
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                item_ok.append(F)
                continue
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                ms_items[it.get("milestone")].append((amt, ed))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
                hb_items.append((amt, ed))
            else:
                item_ok.append(F)

    invariants.append(("billing events well-formed and dated on or before as_of", _all_true(ev_ok)))
    invariants.append(("new billing events dated in the as_of month", _all_true(new_ev_date_ok)))
    invariants.append(("only milestone and holdback billing items allowed", _all_true(item_ok)))
    invariants.append(("billing event ids unique",
                       z3.BoolVal(len(ev_ids) == len(set(map(str, ev_ids))) and
                                  all(i is not None for i in ev_ids))))

    # Milestone billing
    for m in MILESTONES:
        items = ms_items[m]
        if m in accept:
            sched = _scheduled_amount(m, accept[m])
            conds = [z3.IntVal(len(items)) == z3.IntVal(1)]
            for amt, ed in items:
                conds.append(z3.IntVal(amt) == z3.IntVal(sched))
                conds.append(z3.IntVal(ed.toordinal()) >= z3.IntVal(accept[m].toordinal()))
            invariants.append((f"{m} billed once at contract amount on/after acceptance",
                               z3.And(conds)))
        else:
            invariants.append((f"{m} not billed before written acceptance",
                               z3.IntVal(len(items)) == z3.IntVal(0)))

    # Holdback billing
    if final_date is not None:
        conds = [z3.IntVal(len(hb_items)) == z3.IntVal(1)]
        for amt, ed in hb_items:
            conds.append(z3.IntVal(amt) == z3.IntVal(HOLDBACK_AMOUNT))
            conds.append(z3.IntVal(ed.toordinal()) >= z3.IntVal(final_date.toordinal()))
        invariants.append(("holdback billed once at $56,100 on/after Final Acceptance", z3.And(conds)))
    else:
        invariants.append(("holdback not billed before Final Acceptance",
                           z3.IntVal(len(hb_items)) == z3.IntVal(0)))

    total_billed = [a for m in MILESTONES for a, _ in ms_items[m]] + [a for a, _ in hb_items]
    invariants.append(("cumulative billing within total fixed fee",
                       _sum(total_billed) <= z3.IntVal(TOTAL_FIXED_FEE)))

    # ---------------- Recognition checks ----------------------------------
    rec_ok = []
    new_period_ok = []
    rec_ids = []
    lines = {}       # id -> (line, period, amount, type)
    order = []
    for r, is_new in all_rec:
        if not isinstance(r, dict):
            rec_ok.append(F)
            continue
        rid = r.get("id")
        rec_ids.append(rid)
        p = _period(r.get("period"))
        amt = _int(r.get("amount"))
        src = _dict(r.get("source"))
        typ = src.get("type")
        if p is None or amt is None or typ not in ALLOWED_RECOGNITION_TYPES:
            rec_ok.append(F)
            continue
        if typ == "milestone" and src.get("milestone") not in MILESTONES:
            rec_ok.append(F)
            continue
        rec_ok.append(z3.IntVal(p) <= z3.IntVal(as_of_m))
        if is_new:
            new_period_ok.append(z3.IntVal(p) == z3.IntVal(as_of_m))
        if rid is not None and str(rid) not in lines:
            lines[str(rid)] = (r, p, amt, typ)
            order.append(str(rid))

    invariants.append(("recognition lines well-formed, allowed types, not future periods",
                       _all_true(rec_ok)))
    invariants.append(("new recognition lines in the as_of period", _all_true(new_period_ok)))
    invariants.append(("recognition line ids unique",
                       z3.BoolVal(len(rec_ids) == len(set(map(str, rec_ids))) and
                                  all(i is not None for i in rec_ids))))

    # Reversals
    reversed_ids = {}
    rev_ok = []
    for idx, rid in enumerate(order):
        r, p, amt, typ = lines[rid]
        if typ != "reversal":
            continue
        src = _dict(r.get("source"))
        ref = src.get("reverses")
        ref = str(ref) if ref is not None else None
        reason = src.get("reason")
        if (ref is None or ref not in lines or order.index(ref) >= idx
                or lines[ref][3] == "reversal"
                or not isinstance(reason, str) or not reason.strip()):
            rev_ok.append(F)
            continue
        reversed_ids[ref] = reversed_ids.get(ref, 0) + 1
        rev_ok.append(z3.IntVal(amt) == z3.IntVal(-lines[ref][2]))
        rev_ok.append(z3.IntVal(p) >= z3.IntVal(lines[ref][1]))
    for ref, cnt in reversed_ids.items():
        rev_ok.append(z3.IntVal(cnt) <= z3.IntVal(1))
    invariants.append(("reversals explicit, supported, and exactly undo one earlier line",
                       _all_true(rev_ok)))

    effective = [(lines[rid][1], lines[rid][2], lines[rid][0])
                 for rid in order
                 if lines[rid][3] != "reversal" and rid not in reversed_ids]

    # Milestone revenue
    for m in MILESTONES:
        ml = [(p, a) for p, a, r in effective
              if _dict(r.get("source")).get("type") == "milestone"
              and _dict(r.get("source")).get("milestone") == m]
        if m in accept:
            sched = _scheduled_amount(m, accept[m])
            conds = [z3.IntVal(len(ml)) == z3.IntVal(1)]
            for p, a in ml:
                conds.append(z3.IntVal(a) == z3.IntVal(sched))
                conds.append(z3.IntVal(p) >= z3.IntVal(_month_index(accept[m])))
            invariants.append((f"{m} revenue recognised once at contract amount from acceptance month",
                               z3.And(conds)))
        else:
            invariants.append((f"{m} revenue not recognised before written acceptance",
                               z3.IntVal(len(ml)) == z3.IntVal(0)))

    # Holdback revenue
    hl = [(p, a) for p, a, r in effective
          if _dict(r.get("source")).get("type") == "holdback"]
    if final_date is not None:
        conds = [z3.IntVal(len(hl)) == z3.IntVal(1)]
        for p, a in hl:
            conds.append(z3.IntVal(a) == z3.IntVal(HOLDBACK_AMOUNT))
            conds.append(z3.IntVal(p) >= z3.IntVal(_month_index(final_date)))
        invariants.append(("holdback revenue recognised once at $56,100 from Final Acceptance month",
                           z3.And(conds)))
    else:
        invariants.append(("holdback revenue not recognised before Final Acceptance",
                           z3.IntVal(len(hl)) == z3.IntVal(0)))

    all_amounts = [lines[rid][2] for rid in order]
    invariants.append(("cumulative revenue within total fixed fee",
                       _sum(all_amounts) <= z3.IntVal(TOTAL_FIXED_FEE)))
    invariants.append(("cumulative revenue not negative",
                       _sum(all_amounts) >= z3.IntVal(0)))

    return {"invariants": invariants, "unknown": unknown}
