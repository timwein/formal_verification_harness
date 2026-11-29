import datetime
import re
from collections import Counter

import z3

# ---- Contract constants (SOW plus Change Order No. 1) ----------------------
_TERM_START = datetime.date(2025, 11, 24)
_CO1_EFFECTIVE = datetime.date(2026, 4, 27)

_FEE_BASE = 316000            # original total fixed fee
_HOLDBACK_BASE = 47400        # 15% of 316000
_CO1_FEE_ADD = 73000          # CO1 adds M7 and this fee
_CO1_HOLDBACK_ADD = 10950     # 15% of 73000

_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
_MS_AMOUNT = {
    "M1": 53500,
    "M2": 32000,
    "M3": 43000,
    "M4": 43000,
    "M5": 32000,
    "M6": 65100,
    "M7": 62050,   # added by CO1
}
_MS_START = {m: _TERM_START for m in _ORDER}
_MS_START["M7"] = _CO1_EFFECTIVE

_DEEMED_MS = "M6"             # substantial completion, as determined by Client
_HB_COMPONENT = "holdback_release"
_ALLOWED_SOURCES = ("milestone", "holdback", "reversal")


# ---- helpers ----------------------------------------------------------------
def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str):
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if mo < 1 or mo > 12:
        return None
    return y * 12 + mo - 1


def _mkey(d):
    return d.year * 12 + d.month - 1


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _amt(x):
    return x if _isint(x) else 0


def _b(x):
    return z3.BoolVal(x) if isinstance(x, bool) else x


def _all(conds):
    return z3.And([_b(c) for c in conds] + [z3.BoolVal(True)])


def _sum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


def _dicts(x):
    return [d for d in x if isinstance(d, dict)] if isinstance(x, list) else []


def _src(l):
    s = l.get("source")
    return s if isinstance(s, dict) else {}


def _src_type(l):
    t = _src(l).get("type")
    return t if isinstance(t, str) else None


def _ms_key(mid):
    return mid if isinstance(mid, str) and mid in _MS_AMOUNT else None


def _get_str(d, k):
    v = d.get(k)
    return v if isinstance(v, str) else None


# ---- main -------------------------------------------------------------------
def _check(history, ledger, action):
    asof = _pdate(action.get("as_of"))
    if asof is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    asof_m = _mkey(asof)

    price = _FEE_BASE + (_CO1_FEE_ADD if asof >= _CO1_EFFECTIVE else 0)
    hb_amt = _HOLDBACK_BASE + (_CO1_HOLDBACK_ADD if asof >= _CO1_EFFECTIVE else 0)
    active = [m for m in _ORDER if _MS_START[m] <= asof]

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    events = _dicts(ledger.get("billing_events")) + _dicts(post.get("billing_events"))
    lines = _dicts(ledger.get("recognition")) + _dicts(post.get("recognition"))

    approvals = _dicts(history.get("approvals"))
    claims = _dicts(history.get("claims"))
    dets = _dicts(history.get("determinations"))

    # Acceptance date of each milestone as of as_of (None if not accepted).
    def accepted(mid):
        if mid not in _MS_AMOUNT:
            return None
        start = _MS_START[mid]
        cands = []
        for a in approvals:
            if a.get("milestone") == mid:
                d = _pdate(a.get("actual_date"))
                if d is not None and start <= d <= asof:
                    cands.append(d)
        if mid == _DEEMED_MS:
            # Substantial completion is accepted only on a granted Client determination.
            for c in claims:
                if c.get("milestone") != mid:
                    continue
                cd = _pdate(c.get("claimed_date"))
                if cd is None or cd > asof:
                    continue
                for dt in dets:
                    if dt.get("judgment") == c.get("judgment") and dt.get("granted") is True:
                        dd = _pdate(dt.get("date"))
                        if dd is not None and dd <= asof:
                            cands.append(dd)
        return min(cands) if cands else None

    accs = {m: accepted(m) for m in _ORDER}

    # M6 claim with no decision on record yet (needs a person).
    def pending_judgment():
        if accs[_DEEMED_MS] is not None:
            return None
        for c in claims:
            if c.get("milestone") != _DEEMED_MS:
                continue
            cd = _pdate(c.get("claimed_date"))
            if cd is None or cd > asof:
                continue
            j = c.get("judgment")
            decided = False
            for dt in dets:
                dd = _pdate(dt.get("date"))
                if dt.get("judgment") == j and dd is not None and dd <= asof:
                    decided = True
            if not decided:
                return j
        return None

    pend_j = pending_judgment()

    if active and all(accs[m] is not None for m in active):
        final = max(accs[m] for m in active)
    else:
        final = None

    # Items flattened with their event dates.
    items = []
    for e in events:
        ed = _pdate(e.get("date"))
        for it in _dicts(e.get("items") if isinstance(e.get("items"), list) else []):
            items.append((ed, it))

    orig_by_id = {}
    for l in lines:
        i = l.get("id")
        if isinstance(i, str) and _src_type(l) != "reversal" and i not in orig_by_id:
            orig_by_id[i] = l

    def key_of(l):
        t = _src_type(l)
        if t == "milestone":
            mid = _ms_key(_src(l).get("milestone"))
            return ("milestone", mid) if mid else None
        if t == "holdback":
            return ("holdback",)
        if t == "reversal":
            tgt = _get_str(_src(l), "reverses")
            o = orig_by_id.get(tgt) if tgt is not None else None
            return key_of(o) if o is not None else None
        return None

    # ---- well-formedness ----
    wf = []
    for e in events:
        wf.append(_pdate(e.get("date")) is not None)
        wf.append(isinstance(e.get("items"), list))
        for it in (e.get("items") if isinstance(e.get("items"), list) else []):
            wf.append(isinstance(it, dict))
            if isinstance(it, dict):
                wf.append(_isint(it.get("amount")))
    for l in lines:
        wf.append(_isint(l.get("amount")))
        wf.append(_pmonth(l.get("period")) is not None)
        wf.append(_src_type(l) is not None)

    inv = []
    inv.append(("well-formed records", _all(wf)))

    ids_ev = [e.get("id") for e in events if isinstance(e.get("id"), str)]
    ids_ln = [l.get("id") for l in lines if isinstance(l.get("id"), str)]
    inv.append(("unique record ids", _all([len(set(ids_ev)) == len(ids_ev),
                                           len(set(ids_ln)) == len(ids_ln)])))

    inv.append(("billing dates not after as_of",
                _all([(_pdate(e.get("date")) is not None and _pdate(e.get("date")) <= asof)
                      for e in events])))

    def billing_kind_ok(it):
        cat = it.get("category")
        if cat == "Milestone":
            return _ms_key(it.get("milestone")) is not None
        if cat == "Miscellaneous Adjustment":
            return it.get("component") == _HB_COMPONENT
        return False

    inv.append(("only billing kinds the SOW allows",
                _all([billing_kind_ok(it) for _, it in items])))
    inv.append(("only recognition sources the SOW allows",
                _all([_src_type(l) in _ALLOWED_SOURCES for l in lines])))

    # Milestone billing: scheduled amount, after acceptance, once each.
    ms_bill = [(ed, it) for ed, it in items if it.get("category") == "Milestone"]
    conds = []
    counts = Counter()
    for ed, it in ms_bill:
        mid = _ms_key(it.get("milestone"))
        amt = _amt(it.get("amount"))
        sched = _MS_AMOUNT.get(mid, 0) if mid else 0
        a = accs.get(mid) if mid else None
        ok = a is not None and ed is not None and a <= ed and ed <= asof
        conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(sched), _b(ok)))
        if mid:
            counts[mid] += 1
    inv.append(("milestone billed at scheduled amount after acceptance", _all(conds)))
    inv.append(("each milestone billed at most once",
                _all([z3.IntVal(counts.get(m, 0)) <= z3.IntVal(1) for m in _ORDER])))

    # Holdback billing: only at Final Acceptance, once, at holdback amount.
    hb_bill = [(ed, it) for ed, it in items
               if it.get("category") == "Miscellaneous Adjustment"
               and it.get("component") == _HB_COMPONENT]
    conds = []
    for ed, it in hb_bill:
        amt = _amt(it.get("amount"))
        ok = final is not None and ed is not None and final <= ed
        conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(hb_amt), _b(ok)))
    inv.append(("holdback billed only on Final Acceptance at holdback amount", _all(conds)))
    inv.append(("holdback billed at most once",
                z3.IntVal(len(hb_bill)) <= z3.IntVal(1)))

    # Milestone recognition lines.
    conds = []
    for l in lines:
        if _src_type(l) != "milestone":
            continue
        mid = _ms_key(_src(l).get("milestone"))
        amt = _amt(l.get("amount"))
        sched = _MS_AMOUNT.get(mid, 0) if mid else 0
        p = _pmonth(l.get("period"))
        a = accs.get(mid) if mid else None
        ok = a is not None and p is not None and p >= _mkey(a) and p <= asof_m
        conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(sched), _b(ok)))
    inv.append(("milestone revenue at scheduled amount, from acceptance month", _all(conds)))

    # Holdback recognition lines.
    conds = []
    for l in lines:
        if _src_type(l) != "holdback":
            continue
        amt = _amt(l.get("amount"))
        p = _pmonth(l.get("period"))
        ok = final is not None and p is not None and p >= _mkey(final) and p <= asof_m
        conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(hb_amt), _b(ok)))
    inv.append(("holdback revenue only after Final Acceptance", _all(conds)))

    # Reversals: explicit, reverse an original line exactly, with reason.
    conds = []
    rev_counts = Counter()
    for l in lines:
        if _src_type(l) != "reversal":
            continue
        s = _src(l)
        tgt = _get_str(s, "reverses")
        if tgt is not None:
            rev_counts[tgt] += 1
        o = orig_by_id.get(tgt) if tgt is not None else None
        amt = _amt(l.get("amount"))
        orig_amt = _amt(o.get("amount")) if o is not None else 0
        p = _pmonth(l.get("period"))
        op = _pmonth(o.get("period")) if o is not None else None
        reason = s.get("reason")
        ok = (o is not None and p is not None and op is not None
              and p >= op and p <= asof_m
              and isinstance(reason, str) and reason.strip() != "")
        conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(-orig_amt), _b(ok)))
    inv.append(("reversals explicit, exact and supported", _all(conds)))
    inv.append(("each line reversed at most once",
                _all([z3.IntVal(c) <= z3.IntVal(1) for c in rev_counts.values()])))

    # Net revenue per milestone and holdback stays within its amount.
    groups = {}
    for l in lines:
        k = key_of(l)
        if k is not None:
            groups.setdefault(k, []).append(_amt(l.get("amount")))
    conds = []
    for m in _ORDER:
        net = _sum(groups.get(("milestone", m), []))
        conds.append(z3.And(net >= 0, net <= z3.IntVal(_MS_AMOUNT[m])))
    net_h = _sum(groups.get(("holdback",), []))
    conds.append(z3.And(net_h >= 0, net_h <= z3.IntVal(hb_amt)))
    inv.append(("net revenue per milestone and holdback within its amount", _all(conds)))

    inv.append(("recognition periods valid and not after as_of",
                _all([(_pmonth(l.get("period")) is not None
                       and _pmonth(l.get("period")) <= asof_m) for l in lines])))

    total_rev = _sum([_amt(l.get("amount")) for l in lines])
    inv.append(("cumulative revenue within 0 and transaction price",
                z3.And(total_rev >= 0, total_rev <= z3.IntVal(price))))

    total_bill = _sum([_amt(it.get("amount")) for _, it in items])
    inv.append(("cumulative billing within transaction price",
                total_bill <= z3.IntVal(price)))

    inv.append(("milestones and holdback reconcile to fixed fee",
                _sum([_MS_AMOUNT[m] for m in active] + [hb_amt]) == z3.IntVal(price)))

    # ---- unknown: a person must decide the M6 substantial completion judgment ----
    unknown = []
    touches = (any(it.get("category") == "Milestone" and it.get("milestone") == _DEEMED_MS
                   for _, it in items)
               or any(it.get("category") == "Miscellaneous Adjustment"
                      and it.get("component") == _HB_COMPONENT for _, it in items)
               or any(_src_type(l) == "holdback" for l in lines)
               or any(_src(l).get("milestone") == _DEEMED_MS for l in lines))
    if pend_j is not None and touches:
        unknown.append("M6 substantial completion is for Client to determine (judgment %s); "
                       "no decision on record as of as_of" % (pend_j,))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
