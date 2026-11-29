import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) "ERP Financials Migration"
# Provider: Quorum Peak Technologies, Inc.   Client: City of Easton Falls
# Agreement Date 2025-07-21. Term 2025-07-28 .. 2026-04-27.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)

BASE_FEE = 53200000              # $532,000.00
BASE_EFFECTIVE = AGREEMENT_DATE

# milestone -> (amount in cents, effective date from which the milestone exists)
MILESTONES = {
    "M1": (8400000, BASE_EFFECTIVE),
    "M2": (8400000, BASE_EFFECTIVE),
    "M3": (8400000, BASE_EFFECTIVE),
    "M4": (8400000, BASE_EFFECTIVE),
    "M5": (5600000, BASE_EFFECTIVE),
    "M6": (14000000, BASE_EFFECTIVE),
}

# Change Order No. 1 (signed and effective 2025-09-26): adds M7 $52,000, fee +$52,000
CO1_EFFECTIVE = datetime.date(2025, 9, 26)
MILESTONES["M7"] = (5200000, CO1_EFFECTIVE)
CO1_FEE_INCREASE = 5200000

# Change Order No. 2 (effective 2025-12-29): only target dates move (M3, M5, M6).
# Target dates do not affect billing or recognition, which follow written acceptance.
CO2_EFFECTIVE = datetime.date(2025, 12, 29)

ALLOWED_ITEM_CATEGORIES = {"Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _period(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:7])
        if not (1 <= m <= 12):
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _pidx(d):
    return d.year * 12 + (d.month - 1)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    invariants.append(("action has a valid as_of date", T if as_of is not None else F))
    if as_of is None:
        return {"invariants": invariants, "unknown": unknown}
    as_of_p = _pidx(as_of)

    # Active milestones and fee at as_of
    active = {m: v for m, v in MILESTONES.items() if v[1] <= as_of}
    fee = BASE_FEE + (CO1_FEE_INCREASE if as_of >= CO1_EFFECTIVE else 0)

    # Earned dates: written acceptance on or before as_of (not before the milestone exists)
    earned = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        ad = _d(a.get("actual_date"))
        if not isinstance(m, str) or m not in active or ad is None or ad > as_of:
            continue
        ed = max(ad, active[m][1])
        if m not in earned or ed < earned[m]:
            earned[m] = ed

    old_be = [_dict(b) for b in _list(ledger.get("billing_events"))]
    new_be = [_dict(b) for b in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]

    bad_amount = [False]

    def amt(x):
        if _isint(x):
            return x
        bad_amount[0] = True
        return 0

    # ---------------- uniqueness ----------------
    be_ids = [b.get("id") for b in old_be + new_be]
    ok = all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids)
    invariants.append(("billing event ids present and unique", T if ok else F))
    rec_ids = [r.get("id") for r in old_rec + new_rec]
    ok = all(isinstance(i, str) and i for i in rec_ids) and len(set(rec_ids)) == len(rec_ids)
    invariants.append(("recognition line ids present and unique", T if ok else F))

    # ---------------- billing ----------------
    date_conds = []
    cat_conds = []
    before_accept = []
    item_pos = []
    for b in new_be:
        bd = _d(b.get("date"))
        if bd is None:
            date_conds.append(F)
        else:
            date_conds.append(z3.And(z3.IntVal(_pidx(bd)) == z3.IntVal(as_of_p),
                                     z3.IntVal(bd.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = b.get("items")
        if not isinstance(items, list) or len(items) == 0:
            cat_conds.append(F)
            continue
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            m = it.get("milestone")
            if cat not in ALLOWED_ITEM_CATEGORIES or not isinstance(m, str) or m not in active:
                cat_conds.append(F)
                continue
            a = amt(it.get("amount"))
            item_pos.append(z3.IntVal(a) > 0)
            if m not in earned or bd is None:
                before_accept.append(F)
            else:
                before_accept.append(z3.IntVal(bd.toordinal()) >= z3.IntVal(earned[m].toordinal()))

    invariants.append(("new invoices dated within the as_of month", z3.And(*date_conds) if date_conds else T))
    invariants.append(("invoice items are milestones of this contract", z3.And(*cat_conds) if cat_conds else T))
    invariants.append(("milestone invoiced only on or after written acceptance",
                       z3.And(*before_accept) if before_accept else T))
    invariants.append(("milestone invoice amounts positive", z3.And(*item_pos) if item_pos else T))

    billed = {m: [] for m in active}
    total_billed = []
    stray_billing = False
    for b in old_be + new_be:
        for it in _list(b.get("items")):
            it = _dict(it)
            a = amt(it.get("amount")) if "amount" in it else 0
            total_billed.append(z3.IntVal(a))
            m = it.get("milestone")
            if it.get("category") == "Milestone" and isinstance(m, str) and m in billed:
                billed[m].append(z3.IntVal(a))
            else:
                stray_billing = True
    for m in sorted(active):
        exp = active[m][0] if m in earned else 0
        s = z3.Sum(*billed[m]) if billed[m] else z3.IntVal(0)
        invariants.append(("cumulative billing for %s equals amount earned by acceptance" % m,
                           s == z3.IntVal(exp)))
    invariants.append(("no billing outside contract milestones", F if stray_billing else T))
    tb = z3.Sum(*total_billed) if total_billed else z3.IntVal(0)
    invariants.append(("cumulative billing within fixed fee", tb <= z3.IntVal(fee)))

    # ---------------- recognition ----------------
    rec_by_id = {}
    for r in old_rec + new_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    period_conds = []
    src_conds = []
    for r in new_rec:
        p = _period(r.get("period"))
        period_conds.append(F if p is None else (z3.IntVal(p) == z3.IntVal(as_of_p)))
        src = _dict(r.get("source"))
        st = src.get("type")
        if st not in ALLOWED_REC_SOURCES:
            src_conds.append(F)
        elif st == "milestone":
            m = src.get("milestone")
            if not isinstance(m, str) or m not in active:
                src_conds.append(F)
            else:
                a = amt(r.get("amount"))
                src_conds.append(z3.IntVal(a) > 0)
                if m in earned and p is not None:
                    src_conds.append(z3.IntVal(p) >= z3.IntVal(_pidx(earned[m])))
                else:
                    src_conds.append(F)
    invariants.append(("new recognition lines in the as_of month", z3.And(*period_conds) if period_conds else T))
    invariants.append(("recognition only for accepted milestones of this contract, not before acceptance",
                       z3.And(*src_conds) if src_conds else T))

    # Reversals
    rev_conds = []
    rev_count = {}
    for r in old_rec + new_rec:
        src = _dict(r.get("source"))
        if src.get("type") != "reversal":
            continue
        tgt = src.get("reverses")
        reason = src.get("reason")
        if not isinstance(tgt, str) or tgt not in rec_by_id or tgt == r.get("id"):
            rev_conds.append(F)
            continue
        if not isinstance(reason, str) or not reason.strip():
            rev_conds.append(F)
        orig = rec_by_id[tgt]
        if _dict(orig.get("source")).get("type") == "reversal":
            rev_conds.append(F)
            continue
        rev_count[tgt] = rev_count.get(tgt, 0) + 1
        rev_conds.append(z3.IntVal(amt(r.get("amount"))) == -z3.IntVal(amt(orig.get("amount"))))
    for tgt, c in rev_count.items():
        if c > 1:
            rev_conds.append(F)
    invariants.append(("reversals explicit, supported, exact and not duplicated",
                       z3.And(*rev_conds) if rev_conds else T))

    # Cumulative per milestone
    recog = {m: [] for m in active}
    total_rec = []
    stray_rec = False
    for r in old_rec + new_rec:
        a = amt(r.get("amount")) if "amount" in r else 0
        total_rec.append(z3.IntVal(a))
        src = _dict(r.get("source"))
        st = src.get("type")
        if st == "reversal":
            tgt = src.get("reverses")
            src = _dict(_dict(rec_by_id.get(tgt)).get("source")) if isinstance(tgt, str) else {}
            st = src.get("type")
        m = src.get("milestone")
        if st == "milestone" and isinstance(m, str) and m in recog:
            recog[m].append(z3.IntVal(a))
        else:
            stray_rec = True
    for m in sorted(active):
        exp = active[m][0] if m in earned else 0
        s = z3.Sum(*recog[m]) if recog[m] else z3.IntVal(0)
        invariants.append(("cumulative revenue for %s equals amount earned by acceptance" % m,
                           s == z3.IntVal(exp)))
    invariants.append(("no revenue outside contract milestones", F if stray_rec else T))
    tr = z3.Sum(*total_rec) if total_rec else z3.IntVal(0)
    invariants.append(("cumulative revenue within transaction price",
                       z3.And(tr <= z3.IntVal(fee), tr >= z3.IntVal(0))))

    invariants.append(("all amounts are integer cents", F if bad_amount[0] else T))

    return {"invariants": invariants, "unknown": unknown}
