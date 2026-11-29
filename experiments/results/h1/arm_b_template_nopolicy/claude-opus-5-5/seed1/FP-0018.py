import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Data Warehouse Modernization
# Northlake Consulting Group, LLC -> Orchard Valley Health System
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Orchard Valley Health System"
AGREEMENT_DATE = datetime.date(2026, 5, 4)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)

BASE_FIXED_FEE = 32500000            # $325,000.00 in cents

# Change Order No. 1: signed 2026-06-26, effective 2026-07-01
CO1_SIGNED = datetime.date(2026, 6, 26)
CO1_EFFECTIVE = datetime.date(2026, 7, 1)
CO1_FEE_INCREASE = 5400000           # $54,000.00 in cents

# milestone -> (amount in cents, effective date or None, target date)
MILESTONES = {
    "M1": (15000000, None, datetime.date(2026, 7, 16)),
    "M2": (10000000, None, datetime.date(2026, 9, 1)),
    "M3": (7500000, None, datetime.date(2026, 9, 25)),
    "M4": (5400000, CO1_EFFECTIVE, datetime.date(2026, 9, 28)),
}

ALLOWED_ITEM_CATEGORIES = {"Milestone"}
ALLOWED_RECOG_SOURCES = {"milestone", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _p(s):
    """Parse 'YYYY-MM' into (y, m) integer index y*12+m."""
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:])
        if not 1 <= m <= 12:
            return None
        return y * 12 + m
    except Exception:
        return None


def _mi(d):
    return d.year * 12 + d.month


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _active(m, on_date):
    if m not in MILESTONES or on_date is None:
        return False
    eff = MILESTONES[m][1]
    return eff is None or on_date >= eff


def _tp(as_of):
    tp = BASE_FIXED_FEE
    if as_of is not None and as_of >= CO1_EFFECTIVE:
        tp += CO1_FEE_INCREASE
    return tp


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, conds):
        conds = [c if not isinstance(c, bool) else z3.BoolVal(c) for c in conds]
        inv.append((name, z3.And(*conds) if conds else T))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    add("valid as_of date", [as_of is not None])
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_mi = _mi(as_of)

    # ---- acceptance facts known as of the action date ----
    accept = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m not in MILESTONES or dt is None or dt > as_of:
            continue
        if not _active(m, dt):
            continue  # acceptance of scope not yet in contract does not count
        if m not in accept or dt < accept[m]:
            accept[m] = dt

    old_be = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_be = [_dct(e) for e in _lst(post.get("billing_events"))]
    old_rl = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rl = [_dct(r) for r in _lst(post.get("recognition"))]
    all_be = old_be + new_be
    all_rl = old_rl + new_rl

    # ---- unique ids ----
    be_ids = [e.get("id") for e in all_be]
    rl_ids = [r.get("id") for r in all_rl]
    add("billing event ids unique and present",
        [all(isinstance(i, str) and i for i in be_ids), len(set(be_ids)) == len(be_ids)])
    add("recognition line ids unique and present",
        [all(isinstance(i, str) and i for i in rl_ids), len(set(rl_ids)) == len(rl_ids)])

    # ---- new billing events dated in the action month, not after as_of ----
    conds = []
    for e in new_be:
        dt = _d(e.get("date"))
        conds.append(dt is not None and dt <= as_of and _mi(dt) == as_of_mi)
        conds.append(isinstance(e.get("items"), list) and len(e.get("items")) > 0)
    add("new invoices dated within the action month", conds)

    # ---- billing items ----
    cat_conds, id_conds, amt_conds, acc_conds = [], [], [], []
    billed = {m: [] for m in MILESTONES}
    billed_all = []
    for e in all_be:
        edt = _d(e.get("date"))
        for it in _lst(e.get("items")):
            it = _dct(it)
            cat = it.get("category")
            cat_conds.append(cat in ALLOWED_ITEM_CATEGORIES)
            amt = _int(it.get("amount"))
            billed_all.append(amt if amt is not None else 0)
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            ok_id = m in MILESTONES and edt is not None and _active(m, edt)
            id_conds.append(ok_id)
            if m not in MILESTONES:
                continue
            exp = MILESTONES[m][0]
            amt_conds.append(amt is not None and z3.IntVal(amt) == z3.IntVal(exp)
                             if amt is not None else False)
            billed[m].append(amt if amt is not None else 0)
            acc = accept.get(m)
            acc_conds.append(acc is not None and edt is not None and acc <= edt)
    add("only milestone billing permitted under this fixed-fee SOW", cat_conds)
    add("billed milestone exists and is in effect on invoice date", id_conds)
    add("milestone billed at contract amount", amt_conds)
    add("milestone billed only after written acceptance", acc_conds)
    add("each milestone billed at most once",
        [len(billed[m]) <= 1 for m in MILESTONES])
    add("total billed within fixed fee",
        [z3.Sum([z3.IntVal(x) for x in billed_all] + [z3.IntVal(0)]) <= z3.IntVal(_tp(as_of))])

    # ---- recognition lines ----
    by_id = {}
    for r in all_rl:
        if isinstance(r.get("id"), str):
            by_id.setdefault(r.get("id"), r)
    order = {}
    for idx, r in enumerate(all_rl):
        if isinstance(r.get("id"), str) and r.get("id") not in order:
            order[r.get("id")] = idx

    src_conds, ms_conds, ms_amt, ms_acc, rev_conds, per_conds = [], [], [], [], [], []
    reversed_count = {}
    for idx, r in enumerate(all_rl):
        src = _dct(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        per = _p(r.get("period"))
        src_conds.append(st in ALLOWED_RECOG_SOURCES and amt is not None and per is not None)
        if st == "milestone":
            m = src.get("milestone")
            ms_conds.append(m in MILESTONES and per is not None and
                            _active(m, datetime.date(per // 12 - (1 if per % 12 == 0 else 0),
                                                     per % 12 if per % 12 else 12, 1)
                                    if per is not None else None)
                            or (m in MILESTONES and m in accept))
            if m in MILESTONES:
                exp = MILESTONES[m][0]
                ms_amt.append(z3.IntVal(amt) == z3.IntVal(exp) if amt is not None else False)
                acc = accept.get(m)
                ms_acc.append(acc is not None and per is not None and _mi(acc) <= per)
        elif st == "reversal":
            tgt = src.get("reverses")
            reason = src.get("reason")
            orig = by_id.get(tgt) if isinstance(tgt, str) else None
            ok = (orig is not None and orig is not r and order.get(tgt, idx) < idx
                  and _dct(orig.get("source")).get("type") != "reversal"
                  and isinstance(reason, str) and reason.strip() != "")
            oamt = _int(orig.get("amount")) if orig is not None else None
            if ok and amt is not None and oamt is not None:
                rev_conds.append(z3.IntVal(amt) == -z3.IntVal(oamt))
                rev_conds.append(z3.IntVal(amt) < z3.IntVal(0))
            else:
                rev_conds.append(False)
            if isinstance(tgt, str):
                reversed_count[tgt] = reversed_count.get(tgt, 0) + 1
    for r in new_rl:
        per = _p(r.get("period"))
        per_conds.append(per is not None and per == as_of_mi)

    add("recognition source types permitted by contract", src_conds)
    add("recognised milestone exists and is in effect", ms_conds)
    add("milestone revenue at contract amount", ms_amt)
    add("milestone revenue recognised only after written acceptance", ms_acc)
    add("reversals explicit, supported and exactly offsetting", rev_conds)
    add("each line reversed at most once", [c <= 1 for c in reversed_count.values()])
    add("new recognition lines are for the action month", per_conds)

    # ---- net recognition per milestone ----
    def _orig_ms(r):
        src = _dct(r.get("source"))
        if src.get("type") == "milestone":
            return src.get("milestone")
        if src.get("type") == "reversal":
            o = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if o is not None and _dct(o.get("source")).get("type") == "milestone":
                return _dct(o.get("source")).get("milestone")
        return None

    net = {m: [] for m in MILESTONES}
    tot = []
    for r in all_rl:
        amt = _int(r.get("amount"))
        a = amt if amt is not None else 0
        tot.append(a)
        m = _orig_ms(r)
        if m in net:
            net[m].append(a)

    net_conds = []
    for m, (exp, _, _) in MILESTONES.items():
        s = z3.Sum([z3.IntVal(x) for x in net[m]] + [z3.IntVal(0)])
        net_conds.append(z3.Or(s == z3.IntVal(0), s == z3.IntVal(exp)))
    add("net milestone revenue is zero or full amount (no duplicates)", net_conds)
    add("cumulative revenue within transaction price",
        [z3.Sum([z3.IntVal(x) for x in tot] + [z3.IntVal(0)]) <= z3.IntVal(_tp(as_of))])

    # ---- completeness: accepted milestones billed and recognised ----
    comp = []
    for m, acc in accept.items():
        exp = MILESTONES[m][0]
        bs = z3.Sum([z3.IntVal(x) for x in billed[m]] + [z3.IntVal(0)])
        rs = z3.Sum([z3.IntVal(x) for x in net[m]] + [z3.IntVal(0)])
        comp.append(bs == z3.IntVal(exp))
        comp.append(rs == z3.IntVal(exp))
    add("accepted milestones billed and recognised", comp)

    return {"invariants": inv, "unknown": unknown}
