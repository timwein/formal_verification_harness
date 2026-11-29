import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) - ERP Financials Migration
# Provider: Sablewood Analytics, Inc.  Client: Harborview Regional Transit Authority
# ---------------------------------------------------------------------------
AGREEMENT_DATE = "2026-04-01"
TERM_START = "2026-04-06"
TERM_END_ORIG = "2026-12-04"

BASE_MILESTONES = {           # cents
    "M1": 2300000,
    "M2": 6900000,
    "M3": 4600000,
    "M4": 2300000,
    "M5": 6850000,
}
BASE_HOLDBACK = 4050000       # 15% of $270,000
BASE_TOTAL_FEE = 27000000

# Change Order No. 1
CO1_EFF = "2026-10-02"
CO1_MILESTONES = {"M6": 5015000}
CO1_HOLDBACK_ADD = 885000
CO1_TOTAL_FEE_ADD = 5900000
TERM_END_CO1 = "2026-12-14"

HOLDBACK_COMPONENT = "holdback_release"


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _valid_date(d):
    try:
        datetime.date.fromisoformat(d)
        return len(d) == 10
    except Exception:
        return False


def _valid_period(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    try:
        datetime.date.fromisoformat(p + "-01")
        return True
    except Exception:
        return False


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        return _check(history, ledger, action, inv, unknown)
    except Exception:
        inv.append(("well-formed input", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}


def _check(history, ledger, action, inv, unknown):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _s(action.get("as_of"))
    if not _valid_date(as_of):
        inv.append(("valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    as_month = as_of[:7]

    co_active = as_of >= CO1_EFF
    milestones = dict(BASE_MILESTONES)
    if co_active:
        milestones.update(CO1_MILESTONES)
    total_fee = BASE_TOTAL_FEE + (CO1_TOTAL_FEE_ADD if co_active else 0)

    # ---------------- acceptance dates (facts dated <= as_of) ----------------
    accept = {}
    for a in history.get("approvals", []) or []:
        if not isinstance(a, dict):
            continue
        m = _s(a.get("milestone"))
        d = _s(a.get("actual_date"))
        if not _valid_date(d) or d > as_of:
            continue
        if m in BASE_MILESTONES or m in CO1_MILESTONES:
            if m in CO1_MILESTONES:
                d = max(d, CO1_EFF)  # M6 exists only from CO1 effective date
                if d > as_of:
                    continue
            if m not in accept or d < accept[m]:
                accept[m] = d

    def ms_ent(m, d):
        if m in accept and accept[m] <= d:
            return milestones.get(m, 0)
        return 0

    # holdback entitlement by date
    orig_fa = None
    if all(m in accept for m in BASE_MILESTONES):
        orig_fa = max(accept[m] for m in BASE_MILESTONES)
    a6 = accept.get("M6")

    def hb_ent(d):
        if orig_fa is not None and orig_fa < CO1_EFF:
            v = BASE_HOLDBACK if d >= orig_fa else 0
            if a6 is not None and d >= a6:
                v += CO1_HOLDBACK_ADD
            return v
        if orig_fa is None:
            return 0
        if orig_fa >= CO1_EFF:
            if a6 is None:
                return 0
            fa = max(orig_fa, a6)
            return BASE_HOLDBACK + CO1_HOLDBACK_ADD if d >= fa else 0
        return 0

    def ent(key, d):
        if key == "H":
            return hb_ent(d)
        return ms_ent(key, d)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # ---------------- billing ----------------
    old_be = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    new_be = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    bad_struct_b = (len(old_be) != len(ledger.get("billing_events") or [])
                    or len(new_be) != len(post.get("billing_events") or []))

    be_ids = [_s(e.get("id")) for e in old_be + new_be]
    inv.append(("billing event ids unique and present",
                z3.BoolVal(len(set(be_ids)) == len(be_ids) and all(be_ids))))

    new_date_ok = True
    for e in new_be:
        d = _s(e.get("date"))
        if not _valid_date(d) or d[:7] != as_month or d > as_of:
            new_date_ok = False
    inv.append(("new billing events dated within action month, not after as_of",
                z3.BoolVal(new_date_ok)))

    bill = {}  # key -> list of (date, amount)
    bad_items = bad_struct_b
    nonpos = False
    for e in old_be + new_be:
        d = _s(e.get("date"))
        if not _valid_date(d):
            bad_items = True
            continue
        items = e.get("items")
        if not isinstance(items, list):
            bad_items = True
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_items = True
                continue
            amt = _i(it.get("amount"))
            if amt is None:
                bad_items = True
                continue
            if amt <= 0:
                nonpos = True
            cat = it.get("category")
            if cat == "Milestone":
                m = _s(it.get("milestone"))
                if m not in milestones:
                    bad_items = True
                    continue
                bill.setdefault(m, []).append((d, amt))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
                bill.setdefault("H", []).append((d, amt))
            else:
                bad_items = True
    inv.append(("billing items limited to milestones and holdback release",
                z3.BoolVal(not bad_items)))
    inv.append(("billing item amounts positive", z3.BoolVal(not nonpos)))

    keys = list(milestones.keys()) + ["H"]
    for k in keys:
        lst = bill.get(k, [])
        label = "holdback" if k == "H" else k
        conds = []
        for (d, _) in lst:
            cum = [a for (dd, a) in lst if dd <= d]
            conds.append(_sum(cum) <= z3.IntVal(ent(k, d)))
        inv.append(("billing of %s not before entitlement and not above amount" % label,
                    z3.And(conds) if conds else z3.BoolVal(True)))
        inv.append(("billing of %s complete for acceptances to date" % label,
                    _sum([a for (_, a) in lst]) == z3.IntVal(ent(k, as_of))))
    all_bill = [a for k in bill for (_, a) in bill[k]]
    inv.append(("total billed within fixed fee", _sum(all_bill) <= z3.IntVal(total_fee)))

    # ---------------- recognition ----------------
    old_rl = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    new_rl = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    bad_struct_r = (len(old_rl) != len(ledger.get("recognition") or [])
                    or len(new_rl) != len(post.get("recognition") or []))
    lines = old_rl + new_rl
    rl_ids = [_s(r.get("id")) for r in lines]
    inv.append(("recognition line ids unique and present",
                z3.BoolVal(len(set(rl_ids)) == len(rl_ids) and all(rl_ids))))

    new_period_ok = all(_s(r.get("period")) == as_month for r in new_rl)
    inv.append(("new recognition lines in action month", z3.BoolVal(new_period_ok)))

    by_id = {}
    for r in lines:
        rid = _s(r.get("id"))
        if rid and rid not in by_id:
            by_id[rid] = r

    def base_key(r):
        src = r.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "milestone":
            m = _s(src.get("milestone"))
            return m if m in milestones else None
        if t == "holdback":
            return "H"
        return None

    rec = {}
    bad_src = bad_struct_r
    bad_amt = False
    bad_rev = False
    reversed_targets = []
    for r in lines:
        p = r.get("period")
        amt = _i(r.get("amount"))
        if not _valid_period(p) or amt is None:
            bad_src = True
            continue
        src = r.get("source")
        if not isinstance(src, dict):
            bad_src = True
            continue
        if src.get("type") == "reversal":
            tid = _s(src.get("reverses"))
            tgt = by_id.get(tid)
            if (tgt is None or tid == _s(r.get("id"))
                    or not isinstance(tgt.get("source"), dict)
                    or tgt["source"].get("type") == "reversal"):
                bad_rev = True
                continue
            k = base_key(tgt)
            tamt = _i(tgt.get("amount"))
            tp = tgt.get("period")
            if k is None or tamt is None or amt != -tamt or not _valid_period(tp) or p < tp:
                bad_rev = True
                continue
            reversed_targets.append(tid)
            rec.setdefault(k, []).append((p, amt))
        else:
            k = base_key(r)
            if k is None:
                bad_src = True
                continue
            if amt <= 0:
                bad_amt = True
            rec.setdefault(k, []).append((p, amt))
    if len(set(reversed_targets)) != len(reversed_targets):
        bad_rev = True
    inv.append(("recognition sources limited to milestones, holdback and reversals",
                z3.BoolVal(not bad_src)))
    inv.append(("recognition amounts positive except reversals", z3.BoolVal(not bad_amt)))
    inv.append(("reversals reference a valid line, exact and once", z3.BoolVal(not bad_rev)))

    for k in keys:
        lst = rec.get(k, [])
        label = "holdback" if k == "H" else k
        conds = []
        for (p, _) in lst:
            cum = [a for (pp, a) in lst if pp <= p]
            conds.append(_sum(cum) <= z3.IntVal(ent(k, p + "-31")))
            conds.append(_sum(cum) >= z3.IntVal(0))
        inv.append(("revenue for %s not before acceptance and not above amount" % label,
                    z3.And(conds) if conds else z3.BoolVal(True)))
        inv.append(("revenue for %s complete for acceptances to date" % label,
                    _sum([a for (_, a) in lst]) == z3.IntVal(ent(k, as_of))))
    all_rec = [a for k in rec for (_, a) in rec[k]]
    inv.append(("total revenue within transaction price", _sum(all_rec) <= z3.IntVal(total_fee)))

    return {"invariants": inv, "unknown": unknown}
