import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract figures (integer cents) ----
AGREEMENT_D = datetime.date(2026, 4, 1)
CO1_D = datetime.date(2026, 10, 2)          # Change Order No. 1 effective date
CO1_EFF = "2026-10-02"

FEE_BASE = 27000000        # $270,000 total fixed fee
HOLDBACK_BASE = 4050000    # $40,500 holdback (15%)
FEE_CO1 = 32900000         # $329,000 after Change Order No. 1
HOLDBACK_CO1 = 4935000     # $49,350 holdback (15%) after Change Order No. 1

MILESTONES_BASE = {
    "M1": 2300000,   # $23,000
    "M2": 6900000,   # $69,000
    "M3": 4600000,   # $46,000
    "M4": 2300000,   # $23,000
    "M5": 6850000,   # $68,500
}
MILESTONES_CO1 = {
    "M6": 5015000,   # $50,150, added by Change Order No. 1
}

# Revenue may only be recognised in months of the contract term
TERM_FIRST_PERIOD = "2026-04"
TERM_LAST_PERIOD = "2026-12"   # term ends 2026-12-14 after Change Order No. 1

ALLOWED_REC_SOURCES = ("milestone", "holdback", "reversal")
HOLDBACK_COMPONENT = "holdback_release"


# ---- Helpers ----
def _dicts(x):
    if not isinstance(x, list):
        return []
    return [e for e in x if isinstance(e, dict)]


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    y, m = s[:4], s[5:]
    if not (y.isdigit() and m.isdigit()):
        return None
    if not 1 <= int(m) <= 12:
        return None
    return s


def _in_term(pm):
    return pm is not None and TERM_FIRST_PERIOD <= pm <= TERM_LAST_PERIOD


def _zb(v):
    return z3.BoolVal(bool(v))


def _and(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    if len(exprs) == 1:
        return exprs[0]
    return z3.And(*exprs)


def _or(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(False)
    if len(exprs) == 1:
        return exprs[0]
    return z3.Or(*exprs)


def _zsum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + z3.IntVal(v)
    return total


def _eq_amt(actual, expected):
    if not _is_int(actual) or not _is_int(expected):
        return z3.BoolVal(False)
    return z3.IntVal(actual) == z3.IntVal(expected)


def check(history: dict, ledger: dict, action: dict) -> dict:
    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    A = action if isinstance(action, dict) else {}

    as_of = A.get("as_of")
    as_of_d = _pdate(as_of)
    as_of_m = as_of[:7] if as_of_d is not None else None
    post = A.get("post") if isinstance(A.get("post"), dict) else {}

    old_be = _dicts(L.get("billing_events"))
    old_rec = _dicts(L.get("recognition"))
    new_be_raw = post.get("billing_events", [])
    new_rec_raw = post.get("recognition", [])
    new_be = _dicts(new_be_raw)
    new_rec = _dicts(new_rec_raw)

    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    def items_with_dates(bes):
        out = []
        for be in bes:
            d = be.get("date")
            for it in _dicts(be.get("items")):
                out.append((d, it))
        return out

    new_items = items_with_dates(new_be)
    all_items = items_with_dates(old_be) + new_items

    def src_of(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def is_hold_bill(it):
        return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT

    def is_ms_bill(it, m=None):
        return it.get("category") == "Milestone" and (m is None or it.get("milestone") == m)

    def is_ms_rec(r, m=None):
        s = src_of(r)
        return s.get("type") == "milestone" and (m is None or s.get("milestone") == m)

    def is_hold_rec(r):
        return src_of(r).get("type") == "holdback"

    # ---- well-formedness of the proposed posting ----
    wf = (as_of_d is not None
          and isinstance(new_be_raw, list) and isinstance(new_rec_raw, list)
          and len(new_be) == len(new_be_raw) and len(new_rec) == len(new_rec_raw))
    for be in new_be:
        its = be.get("items")
        if not isinstance(its, list) or len(_dicts(its)) != len(its):
            wf = False
        if _pdate(be.get("date")) is None or not isinstance(be.get("id"), str):
            wf = False
        for it in _dicts(its):
            if it.get("category") in ("Milestone", "Miscellaneous Adjustment") and not _is_int(it.get("amount")):
                wf = False
    for r in new_rec:
        if (not _is_int(r.get("amount")) or _pmonth(r.get("period")) is None
                or not isinstance(r.get("id"), str) or not isinstance(r.get("source"), dict)):
            wf = False

    # ---- approvals up to as_of (earliest per milestone) ----
    appr = {}
    for a in _dicts(H.get("approvals")):
        m = a.get("milestone")
        d = a.get("actual_date")
        dd = _pdate(d)
        if isinstance(m, str) and dd is not None and as_of_d is not None and dd <= as_of_d:
            if m not in appr or d < appr[m]:
                appr[m] = d

    # ---- what is in force at as_of ----
    co = as_of_d is not None and as_of_d >= CO1_D
    in_force = dict(MILESTONES_BASE)
    if co:
        in_force.update(MILESTONES_CO1)
    fee = FEE_CO1 if co else FEE_BASE

    # ---- final acceptance and holdback amount ----
    base_names = list(MILESTONES_BASE)
    fa = None
    fa_amb = False
    if all(m in appr for m in base_names):
        d5 = max(appr[m] for m in base_names)
        if d5 < CO1_EFF:
            fa = d5
            fa_amb = co
        elif co and "M6" in appr:
            fa = max(d5, appr["M6"])

    if fa is None:
        hold_allowed = []
    elif fa_amb:
        hold_allowed = [HOLDBACK_BASE, HOLDBACK_CO1]
    elif fa < CO1_EFF:
        hold_allowed = [HOLDBACK_BASE]
    else:
        hold_allowed = [HOLDBACK_CO1]
    fa_d = _pdate(fa) if fa is not None else None
    fa_m = fa[:7] if fa is not None else None

    def hold_amount_expr(amt):
        if not _is_int(amt):
            return z3.BoolVal(False)
        return _or([z3.IntVal(amt) == z3.IntVal(a) for a in hold_allowed])

    unknown = []
    new_hold_posted = any(is_hold_bill(it) for _, it in new_items) or any(is_hold_rec(r) for r in new_rec)
    if fa_amb and new_hold_posted:
        unknown.append(
            "Holdback amount is undetermined: Final Acceptance of M1-M5 was reached before Change Order No. 1 "
            "took effect, and no recorded decision says whether the holdback is $40,500 or $49,350 "
            "once Change Order No. 1 applies.")

    invariants = []

    # 1. well-formed posting
    invariants.append(("well_formed", _zb(wf)))

    # 2. only billing kinds this contract allows
    billing_kinds_ok = all(
        it.get("category") == "Milestone" or is_hold_bill(it) for _, it in new_items)
    invariants.append(("billing_kind_allowed", _zb(billing_kinds_ok)))

    # 3. only recognition kinds this contract allows
    rec_kinds_ok = all(src_of(r).get("type") in ALLOWED_REC_SOURCES for r in new_rec)
    invariants.append(("recognition_kind_allowed", _zb(rec_kinds_ok)))

    # 4. billing event dated on or before as_of and after agreement date
    be_dates_ok = True
    for be in new_be:
        bd = _pdate(be.get("date"))
        if bd is None or as_of_d is None or not (AGREEMENT_D <= bd <= as_of_d):
            be_dates_ok = False
    invariants.append(("billing_event_date_valid", _zb(be_dates_ok)))

    # 5. milestone billing only for an accepted, in-force milestone, exact amount, not before acceptance
    ms_bill_exprs = []
    for d, it in new_items:
        if it.get("category") != "Milestone":
            continue
        m = it.get("milestone")
        exp = in_force.get(m) if isinstance(m, str) else None
        bd = _pdate(d)
        ap = _pdate(appr[m]) if isinstance(m, str) and m in appr else None
        ok = (exp is not None and ap is not None and bd is not None and as_of_d is not None
              and ap <= bd <= as_of_d)
        count = sum(1 for _, x in all_items if is_ms_bill(x, m))
        ms_bill_exprs.append(_and([
            _zb(ok),
            _eq_amt(it.get("amount"), exp) if exp is not None else z3.BoolVal(False),
            _zb(count <= 1),
        ]))
    invariants.append(("milestone_billing_on_acceptance_exact_once", _and(ms_bill_exprs)))

    # 6. milestone recognition only for accepted in-force milestone, exact amount, in term, not before acceptance month
    ms_rec_exprs = []
    for r in new_rec:
        if not is_ms_rec(r):
            continue
        m = src_of(r).get("milestone")
        exp = in_force.get(m) if isinstance(m, str) else None
        pm = _pmonth(r.get("period"))
        ap = appr.get(m) if isinstance(m, str) else None
        ok = (exp is not None and ap is not None and pm is not None and as_of_m is not None
              and ap[:7] <= pm <= as_of_m)
        count = sum(1 for x in all_rec if is_ms_rec(x, m))
        ms_rec_exprs.append(_and([
            _zb(ok),
            _eq_amt(r.get("amount"), exp) if exp is not None else z3.BoolVal(False),
            _zb(count <= 1),
        ]))
    invariants.append(("milestone_recognition_on_acceptance_exact_once", _and(ms_rec_exprs)))

    # 7. holdback billing only on Final Acceptance, exact amount, once
    hold_bill_exprs = []
    for d, it in new_items:
        if not is_hold_bill(it):
            continue
        bd = _pdate(d)
        ok = (fa_d is not None and bd is not None and as_of_d is not None
              and fa_d <= bd <= as_of_d)
        count = sum(1 for _, x in all_items if is_hold_bill(x))
        hold_bill_exprs.append(_and([_zb(ok), hold_amount_expr(it.get("amount")), _zb(count <= 1)]))
    invariants.append(("holdback_billing_on_final_acceptance_exact_once", _and(hold_bill_exprs)))

    # 8. holdback recognition only on Final Acceptance, exact amount, in term, once
    hold_rec_exprs = []
    for r in new_rec:
        if not is_hold_rec(r):
            continue
        pm = _pmonth(r.get("period"))
        ok = (fa_m is not None and pm is not None and as_of_m is not None
              and fa_m <= pm <= as_of_m)
        count = sum(1 for x in all_rec if is_hold_rec(x))
        hold_rec_exprs.append(_and([_zb(ok), hold_amount_expr(r.get("amount")), _zb(count <= 1)]))
    invariants.append(("holdback_recognition_on_final_acceptance_exact_once", _and(hold_rec_exprs)))

    # 9. reversals must undo an existing, not-yet-reversed line, exactly, with a reason
    orig_by_id = {}
    for r in old_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in orig_by_id:
            orig_by_id[rid] = r
    rev_exprs = []
    for r in new_rec:
        s = src_of(r)
        if s.get("type") != "reversal":
            continue
        rid = s.get("reverses")
        orig = orig_by_id.get(rid) if isinstance(rid, str) else None
        reason = s.get("reason")
        pm = _pmonth(r.get("period"))
        ok = (orig is not None and src_of(orig).get("type") != "reversal"
              and isinstance(reason, str) and reason.strip() != ""
              and pm is not None and _in_term(pm) and as_of_m is not None and pm <= as_of_m)
        if orig is not None and _is_int(orig.get("amount")):
            amt_expr = _eq_amt(r.get("amount"), -orig["amount"])
        else:
            amt_expr = z3.BoolVal(False)
        count = sum(1 for x in all_rec
                    if src_of(x).get("type") == "reversal" and src_of(x).get("reverses") == rid)
        rev_exprs.append(_and([_zb(ok), amt_expr, _zb(count <= 1)]))
    invariants.append(("reversal_explicit_and_exact", _and(rev_exprs)))

    # 10. every new recognition line falls within a term month and not after as_of
    period_ok = True
    for r in new_rec:
        pm = _pmonth(r.get("period"))
        if pm is None or not _in_term(pm) or as_of_m is None or pm > as_of_m:
            period_ok = False
    invariants.append(("recognition_period_in_term_and_not_future", _zb(period_ok)))

    # 11. cumulative billing within the fixed fee in force
    bill_vals = [it.get("amount") for _, it in all_items
                 if it.get("category") in ("Milestone", "Miscellaneous Adjustment") and _is_int(it.get("amount"))]
    invariants.append(("billing_within_fixed_fee", _zsum(bill_vals) <= z3.IntVal(fee)))

    # 12. cumulative recognition within the fixed fee and not negative
    rec_vals = [r.get("amount") for r in all_rec if _is_int(r.get("amount"))]
    rec_total = _zsum(rec_vals)
    invariants.append(("recognition_within_fixed_fee_nonnegative",
                       z3.And(rec_total <= z3.IntVal(fee), rec_total >= z3.IntVal(0))))

    # 13. no duplicate billing event or recognition ids
    bids = [b.get("id") for b in all_be]
    rids = [r.get("id") for r in all_rec]
    ids_ok = True
    for b in new_be:
        if sum(1 for x in bids if x == b.get("id")) != 1:
            ids_ok = False
    for r in new_rec:
        if sum(1 for x in rids if x == r.get("id")) != 1:
            ids_ok = False
    invariants.append(("no_duplicate_ids", _zb(ids_ok)))

    return {"invariants": invariants, "unknown": unknown}
