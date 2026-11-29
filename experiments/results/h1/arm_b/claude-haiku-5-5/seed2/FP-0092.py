import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract figures (integer cents) ----
AGREEMENT_DATE = "2026-02-26"
TERM_START = "2026-03-09"
TERM_END = "2026-08-07"
DEPOSIT_AMOUNT = 12600000          # $126,000 deposit, invoiced on Agreement Date
DEPOSIT_COMPONENT = "deposit"

# milestone -> (amount in cents, earliest date it is in force)
# M1-M4: Statement of Work (in force from Agreement Date)
# M5: Change Order No. 1, effective April 10, 2026
# M6: Change Order No. 2, effective May 6, 2026
MILESTONES = {
    "M1": (11200000, AGREEMENT_DATE),
    "M2": (16800000, AGREEMENT_DATE),
    "M3": (14000000, AGREEMENT_DATE),
    "M4": (8400000, AGREEMENT_DATE),
    "M5": (6000000, "2026-04-10"),
    "M6": (9900000, "2026-05-06"),
}

ALLOWED_BILLING_CATEGORIES = ("Milestone", "Miscellaneous Adjustment")
ALLOWED_RECOGNITION_SOURCES = ("milestone", "reversal")


def _is_date(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except Exception:
        return False


def _is_period(s):
    if not isinstance(s, str) or len(s) != 7:
        return False
    try:
        datetime.datetime.strptime(s + "-01", "%Y-%m-%d")
        return True
    except Exception:
        return False


def _int(x):
    return x if (isinstance(x, int) and not isinstance(x, bool)) else None


def _str(x):
    return x if isinstance(x, str) else None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _total_in_force(as_of):
    return sum(amt for (amt, eff) in MILESTONES.values() if eff <= as_of)


def check(history: dict, ledger: dict, action: dict) -> dict:
    H = _dict(history)
    L = _dict(ledger)
    A = _dict(action)
    as_of = _str(A.get("as_of")) or ""
    as_month = as_of[:7]
    post = _dict(A.get("post"))
    unknown = []

    # ---- acceptances (earliest date per milestone) ----
    appr = {}
    for a in _list(H.get("approvals")):
        a = _dict(a)
        m = _str(a.get("milestone"))
        d = _str(a.get("actual_date"))
        if m is None or d is None:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    # ---- billing items across ledger and proposed posting ----
    bill = []      # (event_id, event_date, item)
    eids = []
    for sec in (L, post):
        for ev in _list(sec.get("billing_events")):
            if not isinstance(ev, dict):
                bill.append((None, None, None))
                eids.append(None)
                continue
            eid = _str(ev.get("id"))
            d = _str(ev.get("date"))
            eids.append(eid)
            items = ev.get("items")
            if not isinstance(items, list):
                bill.append((eid, d, None))
                continue
            for it in items:
                bill.append((eid, d, it))

    # ---- recognition lines across ledger and proposed posting ----
    rec = []       # (line, is_new)
    for sec in (L, post):
        is_new = sec is post
        for ln in _list(sec.get("recognition")):
            rec.append((ln if isinstance(ln, dict) else None, is_new))

    invariants = []

    # 1. Event ids unique and present
    ids_ok = all(e is not None for e in eids) and len(set(eids)) == len(eids)
    invariants.append(("billing_event_ids_unique",
                       z3.BoolVal(ids_ok)))

    # 2. Billing item kinds allowed for this fixed-fee contract
    kind_ok = True
    for eid, d, it in bill:
        if not isinstance(it, dict):
            kind_ok = False
            continue
        cat = it.get("category")
        if cat == "Milestone":
            continue
        if cat == "Miscellaneous Adjustment" and it.get("component") == DEPOSIT_COMPONENT:
            continue
        kind_ok = False
    invariants.append(("billing_item_kind_allowed", z3.BoolVal(kind_ok)))

    # 3. Billing amounts are integers and billing dates are valid and not after as_of
    amt_ok = True
    date_ok = True
    for eid, d, it in bill:
        if not isinstance(it, dict):
            amt_ok = False
            continue
        if _int(it.get("amount")) is None:
            amt_ok = False
        if not _is_date(d) or d > as_of:
            date_ok = False
    invariants.append(("billing_amounts_integer", z3.BoolVal(amt_ok)))
    invariants.append(("billing_dated_on_or_before_as_of", z3.BoolVal(date_ok)))

    # 4. Deposit invoiced exactly once on the Agreement Date, for the full deposit
    dep = [(eid, d, it) for eid, d, it in bill
           if isinstance(it, dict) and it.get("category") == "Miscellaneous Adjustment"
           and it.get("component") == DEPOSIT_COMPONENT]
    expected_dep_count = 1 if as_of >= AGREEMENT_DATE else 0
    dep_ok = (len(dep) == expected_dep_count and
              all(d == AGREEMENT_DATE for _, d, _ in dep))
    dep_sum = z3.Sum([z3.IntVal(0)] + [z3.IntVal(_int(it.get("amount")) or 0)
                                       for _, _, it in dep])
    want_dep = DEPOSIT_AMOUNT if expected_dep_count == 1 else 0
    invariants.append(("deposit_invoiced_once_for_full_amount",
                       z3.And(z3.BoolVal(dep_ok), dep_sum == z3.IntVal(want_dep))))

    # 5. Milestone billing: valid milestone, exact amount, after acceptance and in force
    mb = [(eid, d, it) for eid, d, it in bill
          if isinstance(it, dict) and it.get("category") == "Milestone"]
    mb_exprs = []
    mb_count = collections.Counter()
    for eid, d, it in mb:
        m = _str(it.get("milestone"))
        amt = _int(it.get("amount"))
        mb_count[m] += 1
        if m not in MILESTONES or not _is_date(d):
            mb_exprs.append(z3.BoolVal(False))
            continue
        const, eff = MILESTONES[m]
        ok = (m in appr and _is_date(appr[m]) and d >= appr[m]
              and d >= eff and d <= as_of)
        a_expr = z3.IntVal(amt if amt is not None else -1) == z3.IntVal(const)
        mb_exprs.append(z3.And(z3.BoolVal(ok), a_expr))
    mb_exprs.append(z3.BoolVal(all(c <= 1 for m, c in mb_count.items() if m is not None)))
    mb_exprs.append(z3.BoolVal(all(m is not None for m in mb_count)))
    invariants.append(("milestone_billing_matches_contract_and_acceptance",
                       z3.And(mb_exprs)))

    # 6. Recognition source types allowed
    rec_kind_ok = True
    rec_period_ok = True
    for ln, new in rec:
        if ln is None:
            rec_kind_ok = False
            rec_period_ok = False
            continue
        src = _dict(ln.get("source"))
        if src.get("type") not in ALLOWED_RECOGNITION_SOURCES:
            rec_kind_ok = False
        p = ln.get("period")
        if not _is_period(p) or p > as_month:
            rec_period_ok = False
    invariants.append(("recognition_source_allowed", z3.BoolVal(rec_kind_ok)))
    invariants.append(("recognition_period_valid_and_not_future", z3.BoolVal(rec_period_ok)))

    # Recognition line ids unique
    rids = [_str(ln.get("id")) if ln is not None else None for ln, _ in rec]
    rid_ok = all(r is not None for r in rids) and len(set(rids)) == len(rids)
    invariants.append(("recognition_ids_unique", z3.BoolVal(rid_ok)))

    # 7. Milestone recognition: exact amount, in approval month, after acceptance and in force
    ms_exprs = []
    ms_count = collections.Counter()
    for ln, new in rec:
        if ln is None:
            continue
        src = _dict(ln.get("source"))
        if src.get("type") != "milestone":
            continue
        m = _str(src.get("milestone"))
        amt = _int(ln.get("amount"))
        p = ln.get("period")
        ms_count[m] += 1
        if m not in MILESTONES:
            ms_exprs.append(z3.BoolVal(False))
            continue
        const, eff = MILESTONES[m]
        ok = (m in appr and _is_date(appr[m]) and appr[m] <= as_of
              and p == appr[m][:7] and appr[m] >= eff)
        a_expr = z3.IntVal(amt if amt is not None else -1) == z3.IntVal(const)
        ms_exprs.append(z3.And(z3.BoolVal(ok), a_expr))
    ms_exprs.append(z3.BoolVal(all(c <= 1 for c in ms_count.values())))
    ms_exprs.append(z3.BoolVal(all(m is not None for m in ms_count)))
    invariants.append(("milestone_recognition_matches_acceptance",
                       z3.And(ms_exprs)))

    # 8. Completeness: every acceptance on or before as_of is recognised
    complete_ok = True
    for m, d in appr.items():
        if m in MILESTONES and _is_date(d) and d <= as_of:
            if ms_count.get(m, 0) < 1:
                complete_ok = False
    invariants.append(("every_acceptance_recognised", z3.BoolVal(complete_ok)))

    # 9. Reversals: explicit, reason given, target is a milestone line, exact negative,
    #    each target reversed at most once
    byid = {}
    for ln, new in rec:
        if ln is not None:
            rid = _str(ln.get("id"))
            if rid is not None:
                byid[rid] = ln
    rev_exprs = []
    rev_target_count = collections.Counter()
    for ln, new in rec:
        if ln is None:
            continue
        src = _dict(ln.get("source"))
        if src.get("type") != "reversal":
            continue
        tid = _str(src.get("reverses"))
        reason = _str(src.get("reason"))
        rev_target_count[tid] += 1
        tgt = byid.get(tid) if tid is not None else None
        tgt_src = _dict(tgt.get("source")) if tgt is not None else {}
        tgt_ok = (tgt is not None and tgt is not ln and
                  tgt_src.get("type") == "milestone")
        tgt_amt = _int(tgt.get("amount")) if tgt is not None else None
        amt = _int(ln.get("amount"))
        reason_ok = reason is not None and reason.strip() != ""
        ok = tgt_ok and reason_ok
        if tgt_amt is None:
            tgt_amt = 0
        a_expr = z3.IntVal(amt if amt is not None else 0) == z3.IntVal(-tgt_amt)
        rev_exprs.append(z3.And(z3.BoolVal(ok), a_expr))
    rev_exprs.append(z3.BoolVal(all(c <= 1 for k, c in rev_target_count.items() if k is not None)))
    rev_exprs.append(z3.BoolVal(all(k is not None for k in rev_target_count)))
    invariants.append(("reversals_explicit_and_exact", z3.And(rev_exprs)))

    if any(ln is not None and new and _dict(ln.get("source")).get("type") == "reversal"
           for ln, new in rec):
        unknown.append("proposed reversal of recognised revenue: whether it is supported "
                       "is a judgment for a person")

    # 10. Cumulative recognition within the transaction price in force, and not negative
    rec_sum = z3.Sum([z3.IntVal(0)] + [z3.IntVal(_int(ln.get("amount")) or 0)
                                       for ln, _ in rec if ln is not None])
    invariants.append(("cumulative_revenue_within_price",
                       z3.And(rec_sum <= z3.IntVal(_total_in_force(as_of)),
                              rec_sum >= z3.IntVal(0))))

    # 11. Milestone recognition never exceeds the milestone amount in total
    per_m_ok = True
    per_m_sum = collections.defaultdict(int)
    for ln, new in rec:
        if ln is None:
            continue
        src = _dict(ln.get("source"))
        amt = _int(ln.get("amount"))
        if src.get("type") == "milestone":
            m = _str(src.get("milestone"))
            per_m_sum[m] += amt if amt is not None else 0
    for m, s in per_m_sum.items():
        if m not in MILESTONES or s > MILESTONES[m][0]:
            per_m_ok = False
    invariants.append(("milestone_revenue_within_amount", z3.BoolVal(per_m_ok)))

    return {"invariants": invariants, "unknown": unknown}
