import datetime
import z3

# ---- Contract figures (integer cents) ----
CONTRACT_MILESTONES = {
    "M1": 4000000,   # $40,000  Solution Design Approval
    "M2": 9950000,   # $99,500  Configuration Complete
    "M3": 11950000,  # $119,500 Data Migration Dry Run Complete
    "M4": 4900000,   # $49,000  Additional Integration: Payment Gateway (Change Order No. 1)
}
BASE_FIXED_FEE = 25900000          # $259,000 original fixed fee
CO1_EFFECTIVE = datetime.date(2026, 8, 26)
CO1_ADDED_FEE = 4900000            # $49,000 added by Change Order No. 1
MILESTONE_EARLIEST_ACCEPTANCE = {
    "M1": None,
    "M2": None,
    "M3": None,
    "M4": CO1_EFFECTIVE,           # M4 exists only from the Change Order effective date
}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _ym(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.datetime.strptime(s, "%Y-%m")
    except ValueError:
        return None
    if d.strftime("%Y-%m") != s:
        return None
    return (d.year, d.month)


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _dl(x):
    return x if isinstance(x, list) else []


def _src(line):
    s = line.get("source") if isinstance(line, dict) else None
    return s if isinstance(s, dict) else {}


def _price(as_of):
    fee = BASE_FIXED_FEE
    if as_of >= CO1_EFFECTIVE:
        fee += CO1_ADDED_FEE
    return fee


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    A = _date(action.get("as_of"))
    if A is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    A_ym = (A.year, A.month)
    P = _price(A)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    old_be = _dl(ledger.get("billing_events"))
    new_be = _dl(post.get("billing_events"))
    old_rec = _dl(ledger.get("recognition"))
    new_rec = _dl(post.get("recognition"))

    # ---- Acceptances (written client acceptance dated on or before as_of) ----
    acc = {}
    for ap in _dl(history.get("approvals")):
        if not isinstance(ap, dict):
            continue
        m = ap.get("milestone")
        d = _date(ap.get("actual_date"))
        if not isinstance(m, str) or d is None or d > A:
            continue
        if m not in CONTRACT_MILESTONES:
            continue
        earliest = MILESTONE_EARLIEST_ACCEPTANCE.get(m)
        if earliest is not None and d < earliest:
            continue
        acc[m] = min(acc.get(m, d), d)

    # ---- Billing ----
    bill_count = {m: 0 for m in CONTRACT_MILESTONES}
    total_billed = 0
    for ev in old_be + new_be:
        if not isinstance(ev, dict):
            continue
        for it in _dl(ev.get("items")):
            if not isinstance(it, dict):
                continue
            m = it.get("milestone")
            if it.get("category") == "Milestone" and isinstance(m, str) and m in CONTRACT_MILESTONES:
                bill_count[m] += 1
            amt = it.get("amount")
            if _is_int(amt):
                total_billed += amt

    bad_bill_kind = 0
    bad_bill_items = 0
    bad_bill_dates = 0
    for ev in new_be:
        if not isinstance(ev, dict):
            bad_bill_kind += 1
            continue
        d = _date(ev.get("date"))
        if d is None or d > A:
            bad_bill_dates += 1
        items = ev.get("items")
        if not isinstance(items, list):
            bad_bill_kind += 1
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_bill_kind += 1
                continue
            if it.get("category") != "Milestone":
                bad_bill_kind += 1
                continue
            m = it.get("milestone")
            amt = it.get("amount")
            ok = (
                isinstance(m, str)
                and m in CONTRACT_MILESTONES
                and _is_int(amt)
                and amt == CONTRACT_MILESTONES[m]
                and m in acc
                and d is not None
                and acc[m] <= d
                and bill_count.get(m, 0) == 1
            )
            if not ok:
                bad_bill_items += 1

    # ---- Recognition ----
    all_rec = old_rec + new_rec
    by_id = {}
    id_count = {}
    old_ids = set()
    for line in old_rec:
        if isinstance(line, dict) and isinstance(line.get("id"), str):
            old_ids.add(line["id"])
    for line in all_rec:
        if not isinstance(line, dict):
            continue
        lid = line.get("id")
        if isinstance(lid, str):
            id_count[lid] = id_count.get(lid, 0) + 1
            by_id.setdefault(lid, line)

    rev_count = {}
    for line in all_rec:
        s = _src(line)
        if s.get("type") == "reversal":
            ref = s.get("reverses")
            if isinstance(ref, str):
                rev_count[ref] = rev_count.get(ref, 0) + 1

    total_rec = 0
    net = {m: 0 for m in CONTRACT_MILESTONES}
    for line in all_rec:
        if not isinstance(line, dict):
            continue
        amt = line.get("amount")
        if _is_int(amt):
            total_rec += amt
        s = _src(line)
        if s.get("type") == "milestone":
            m = s.get("milestone")
            if isinstance(m, str) and m in CONTRACT_MILESTONES and _is_int(amt):
                net[m] += amt
        elif s.get("type") == "reversal":
            ref = s.get("reverses")
            tgt = by_id.get(ref) if isinstance(ref, str) else None
            if tgt is not None and _src(tgt).get("type") == "milestone" and _is_int(amt):
                m = _src(tgt).get("milestone")
                if isinstance(m, str) and m in CONTRACT_MILESTONES:
                    net[m] += amt

    bad_net = 0
    for m, c in CONTRACT_MILESTONES.items():
        n = net[m]
        if not (n == 0 or (n == c and m in acc)):
            bad_net += 1

    bad_src = 0
    bad_id = 0
    bad_period = 0
    bad_ms = 0
    bad_rev = 0
    for line in new_rec:
        if not isinstance(line, dict):
            bad_src += 1
            continue
        lid = line.get("id")
        if not isinstance(lid, str) or id_count.get(lid, 0) > 1 or lid in old_ids:
            bad_id += 1
        amt = line.get("amount")
        per = _ym(line.get("period"))
        if per is None or per > A_ym:
            bad_period += 1
        s = _src(line)
        st = s.get("type")
        if st == "milestone":
            m = s.get("milestone")
            ok = (
                isinstance(m, str)
                and m in CONTRACT_MILESTONES
                and _is_int(amt)
                and amt == CONTRACT_MILESTONES[m]
                and m in acc
                and per is not None
                and per >= (acc[m].year, acc[m].month)
                and per <= A_ym
            )
            if not ok:
                bad_ms += 1
        elif st == "reversal":
            ref = s.get("reverses")
            tgt = by_id.get(ref) if isinstance(ref, str) else None
            reason = s.get("reason")
            ok = (
                _is_int(amt)
                and amt < 0
                and tgt is not None
                and tgt is not line
                and _src(tgt).get("type") == "milestone"
                and _is_int(tgt.get("amount"))
                and amt == -tgt.get("amount")
                and isinstance(reason, str)
                and reason.strip() != ""
                and rev_count.get(ref, 0) == 1
            )
            if not ok:
                bad_rev += 1
        else:
            bad_src += 1

    invariants = [
        ("billing uses only contract-permitted categories",
         z3.BoolVal(bad_bill_kind == 0)),
        ("billing events dated on or before as_of",
         z3.BoolVal(bad_bill_dates == 0)),
        ("milestone billing: contract amount, accepted on or before event date, billed once",
         z3.BoolVal(bad_bill_items == 0)),
        ("billed total within transaction price",
         z3.IntVal(total_billed) <= z3.IntVal(P)),
        ("recognition uses only contract-permitted sources",
         z3.BoolVal(bad_src == 0)),
        ("recognition line ids present and unique",
         z3.BoolVal(bad_id == 0)),
        ("recognition period valid and not after as_of month",
         z3.BoolVal(bad_period == 0)),
        ("milestone recognition: contract amount, accepted, period from acceptance month",
         z3.BoolVal(bad_ms == 0)),
        ("reversals: explicit, full, supported by reason, reverse a milestone line once",
         z3.BoolVal(bad_rev == 0)),
        ("net recognition per milestone is nil or the full contract amount",
         z3.BoolVal(bad_net == 0)),
        ("cumulative recognition within transaction price",
         z3.IntVal(total_rec) <= z3.IntVal(P)),
        ("cumulative recognition not negative",
         z3.IntVal(total_rec) >= z3.IntVal(0)),
    ]

    return {"invariants": invariants, "unknown": []}
