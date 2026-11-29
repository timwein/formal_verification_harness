import datetime
import re
import functools
import z3

# ---- Contract figures -------------------------------------------------------
_TERM_START = datetime.date(2026, 3, 30)
_TERM_END = datetime.date(2026, 11, 20)
_CO1_EFF = datetime.date(2026, 5, 1)    # CO1: M1/M3 revised, M7 added, fee 747,000, holdback 74,700
_CO2_EFF = datetime.date(2026, 6, 26)   # CO2: M3 -> 107,000, M5 -> 135,500
_CO3_EFF = datetime.date(2026, 8, 17)   # CO3: target dates only, no amount effect

_FEE_BASE = 626000
_FEE_CO1 = 747000
_HOLDBACK_BASE = 62600
_HOLDBACK_CO1 = 74700

_MILESTONES = ("M1", "M2", "M3", "M4", "M5", "M6", "M7")
_ALLOWED_REC_TYPES = ("milestone", "holdback", "reversal")
_ALLOWED_BILL_CATEGORIES = ("Milestone", "Miscellaneous Adjustment")
_ALLOWED_MISC_COMPONENTS = ("holdback_release",)


# ---- Helpers ----------------------------------------------------------------
def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pm(s):
    if not isinstance(s, str):
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if 1 <= mo <= 12:
        return (y, mo)
    return None


def _ym(d):
    return (d.year, d.month)


def _lst(x):
    return x if isinstance(x, list) else []


def _d(x):
    return x if isinstance(x, dict) else {}


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _ms(x):
    return x if isinstance(x, str) and x in _MILESTONES else None


def _ms_amount(m, d):
    """Milestone amount in effect on date d (None if the milestone does not exist then)."""
    if m == "M1":
        return 39000 if d >= _CO1_EFF else 56500
    if m == "M2":
        return 112500
    if m == "M3":
        if d < _CO1_EFF:
            return 112500
        if d < _CO2_EFF:
            return 130000
        return 107000
    if m == "M4":
        return 84500
    if m == "M5":
        return 135500 if d >= _CO2_EFF else 112500
    if m == "M6":
        return 84900
    if m == "M7":
        return 108900 if d >= _CO1_EFF else None
    return None


def _price(d):
    return _FEE_CO1 if d >= _CO1_EFF else _FEE_BASE


def _holdback(F):
    return _HOLDBACK_CO1 if F >= _CO1_EFF else _HOLDBACK_BASE


def _zsum(xs):
    return functools.reduce(lambda a, b: a + b, [z3.IntVal(x) for x in xs], z3.IntVal(0))


def _all(terms):
    terms = list(terms)
    if not terms:
        return z3.BoolVal(True)
    if len(terms) == 1:
        return terms[0]
    return z3.And(*terms)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    hist = _d(history)
    led = _d(ledger)
    act = _d(action)

    asof = _pd(act.get("as_of"))
    if asof is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    post = _d(act.get("post"))

    raw_bes = _lst(led.get("billing_events")) + _lst(post.get("billing_events"))
    raw_recs = _lst(led.get("recognition")) + _lst(post.get("recognition"))
    bes = [b for b in raw_bes if isinstance(b, dict)]
    recs = [r for r in raw_recs if isinstance(r, dict)]

    items = []  # (billing event date, item)
    raw_items_ok = True
    for be in bes:
        raw = be.get("items")
        if not isinstance(raw, list):
            raw_items_ok = False
            continue
        for it in raw:
            if isinstance(it, dict):
                items.append((_pd(be.get("date")), it))
            else:
                raw_items_ok = False

    shape_ok = (len(bes) == len(raw_bes) and len(recs) == len(raw_recs) and raw_items_ok)
    inv.append(("entries are well-formed records", z3.BoolVal(shape_ok)))

    ids = [b.get("id") for b in bes] + [r.get("id") for r in recs]
    ids_ok = all(isinstance(i, str) and i != "" for i in ids)
    if ids_ok:
        ids_ok = len(set(ids)) == len(ids)
    inv.append(("record ids present and unique", z3.BoolVal(ids_ok)))

    # ---- Acceptances (approvals), earned amounts, final acceptance ----------
    appr = {}
    for a in _lst(hist.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = _ms(a.get("milestone"))
        d = _pd(a.get("actual_date"))
        if m is None or d is None or d > asof:
            continue
        if d < _TERM_START or d > _TERM_END:
            unknown.append("acceptance of %s dated %s is outside the Term; treatment needs a decision"
                           % (m, a.get("actual_date")))
            continue
        if _ms_amount(m, d) is None:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    exp = {}
    for m in _MILESTONES:
        exp[m] = _ms_amount(m, appr[m]) if m in appr else 0

    F = max(appr.values()) if all(m in appr for m in _MILESTONES) else None
    HB = _holdback(F) if F is not None else 0
    E = sum(exp.values()) + HB
    price = _price(asof)

    # ---- Recognition lines ---------------------------------------------------
    rec_ids = {}
    for r in recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_ids:
            rec_ids[rid] = r

    def _src(r):
        return _d(r.get("source"))

    def _type(r):
        return _src(r).get("type")

    def _amt(r):
        return _int(r.get("amount"))

    def _target(r):
        t = _src(r).get("reverses")
        return rec_ids.get(t) if isinstance(t, str) else None

    ms_lines = [r for r in recs if _type(r) == "milestone"]
    hb_lines = [r for r in recs if _type(r) == "holdback"]
    rev_lines = [r for r in recs if _type(r) == "reversal"]

    inv.append(("recognition types are permitted for this fixed-fee contract",
                z3.BoolVal(all(_type(r) in _ALLOWED_REC_TYPES for r in recs))))

    inv.append(("recognition periods are valid and not after the as_of month",
                z3.BoolVal(all(_pm(r.get("period")) is not None and _pm(r.get("period")) <= _ym(asof)
                               for r in recs))))

    # Each milestone line: correct milestone, accepted, in the acceptance month, at the earned amount.
    ms_terms = []
    for r in ms_lines:
        m = _ms(_src(r).get("milestone"))
        a = _amt(r)
        p = _pm(r.get("period"))
        if m is None or m not in appr or a is None or p is None:
            ms_terms.append(z3.BoolVal(False))
            continue
        ms_terms.append(z3.And(z3.IntVal(a) == z3.IntVal(exp[m]),
                               z3.BoolVal(p == _ym(appr[m]))))
    inv.append(("milestone revenue posted in acceptance month at the earned amount", _all(ms_terms)))

    # Net recognition per milestone equals its earned amount (catches duplicates, omissions, bad reversals).
    for m in _MILESTONES:
        nonrev = [r for r in ms_lines if _ms(_src(r).get("milestone")) == m]
        ids_m = {id(r) for r in nonrev}
        revs = [r for r in rev_lines if _target(r) is not None and id(_target(r)) in ids_m]
        contribs = [(_amt(r) or 0) for r in nonrev] + [(_amt(r) or 0) for r in revs]
        inv.append(("net recognition for %s equals its earned amount" % m,
                    _zsum(contribs) == z3.IntVal(exp[m])))

    # Holdback recognition.
    hb_terms = []
    for r in hb_lines:
        a = _amt(r)
        p = _pm(r.get("period"))
        if a is None or p is None or F is None:
            hb_terms.append(z3.BoolVal(False))
            continue
        hb_terms.append(z3.And(z3.IntVal(a) == z3.IntVal(HB), z3.BoolVal(p == _ym(F))))
    inv.append(("holdback revenue posted in final acceptance month at the holdback amount", _all(hb_terms)))

    hb_ids = {id(r) for r in hb_lines}
    hb_revs = [r for r in rev_lines if _target(r) is not None and id(_target(r)) in hb_ids]
    hb_contribs = [(_amt(r) or 0) for r in hb_lines] + [(_amt(r) or 0) for r in hb_revs]
    inv.append(("net holdback recognition equals the holdback earned at Final Acceptance",
                _zsum(hb_contribs) == z3.IntVal(HB)))

    # Reversals: explicit, exact negation of an earlier milestone/holdback line, with a reason, at most once.
    reversal_counts = {}
    for r in rev_lines:
        t = _target(r)
        if t is not None:
            reversal_counts[id(t)] = reversal_counts.get(id(t), 0) + 1
    rev_terms = []
    for r in rev_lines:
        t = _target(r)
        a = _amt(r)
        reason = _src(r).get("reason")
        if t is None or _type(t) not in ("milestone", "holdback") or a is None:
            rev_terms.append(z3.BoolVal(False))
            continue
        ta = _amt(t)
        if ta is None:
            rev_terms.append(z3.BoolVal(False))
            continue
        ok = (z3.IntVal(a) == z3.IntVal(-ta))
        rev_terms.append(z3.And(
            ok,
            z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
            z3.BoolVal(reversal_counts.get(id(t), 0) == 1),
        ))
    inv.append(("reversals exactly undo one earlier milestone or holdback line, with a reason", _all(rev_terms)))

    allowed_recs = [r for r in recs if _type(r) in _ALLOWED_REC_TYPES]
    inv.append(("total recognised revenue equals total earned to date",
                _zsum([(_amt(r) or 0) for r in allowed_recs]) == z3.IntVal(E)))
    inv.append(("recognised revenue does not exceed the transaction price in effect",
                _zsum([(_amt(r) or 0) for r in allowed_recs]) <= z3.IntVal(price)))

    # ---- Billing -------------------------------------------------------------
    bill_date_ok = all(_pd(b.get("date")) is not None and _pd(b.get("date")) <= asof for b in bes)
    inv.append(("billing events are dated on or before as_of", z3.BoolVal(bill_date_ok)))

    def _cat(it):
        return it.get("category")

    def _cat_ok(it):
        c = _cat(it)
        if c == "Milestone":
            return True
        if c == "Miscellaneous Adjustment":
            return it.get("component") in _ALLOWED_MISC_COMPONENTS
        return False

    inv.append(("billed items are milestone or holdback release only",
                z3.BoolVal(all(_cat_ok(it) for _, it in items))))

    ms_bill = [(bd, it) for bd, it in items if _cat(it) == "Milestone"]
    ms_bill_terms = []
    for bd, it in ms_bill:
        m = _ms(it.get("milestone"))
        a = _int(it.get("amount"))
        if m is None or m not in appr or a is None or bd is None:
            ms_bill_terms.append(z3.BoolVal(False))
        else:
            ms_bill_terms.append(z3.And(z3.IntVal(a) == z3.IntVal(exp[m]),
                                        z3.BoolVal(bd >= appr[m])))
    inv.append(("milestone billing equals the earned amount and follows acceptance", _all(ms_bill_terms)))

    for m in _MILESTONES:
        mb = [it for _, it in ms_bill if _ms(it.get("milestone")) == m]
        amts = [(_int(it.get("amount")) or 0) for it in mb]
        inv.append(("milestone %s billed at most once and not beyond its earned amount" % m,
                    z3.And(z3.BoolVal(len(mb) <= 1), _zsum(amts) <= z3.IntVal(exp[m]))))

    hb_bill = [(bd, it) for bd, it in items
               if _cat(it) == "Miscellaneous Adjustment" and it.get("component") == "holdback_release"]
    hb_bill_terms = [z3.BoolVal(len(hb_bill) <= 1)]
    for bd, it in hb_bill:
        a = _int(it.get("amount"))
        if F is None or bd is None or a is None:
            hb_bill_terms.append(z3.BoolVal(False))
        else:
            hb_bill_terms.append(z3.And(z3.BoolVal(bd >= F), z3.IntVal(a) == z3.IntVal(HB)))
    inv.append(("holdback billed once, after Final Acceptance, at the holdback amount", _all(hb_bill_terms)))

    inv.append(("billed total does not exceed the transaction price in effect",
                _zsum([(_int(it.get("amount")) or 0) for _, it in items]) <= z3.IntVal(price)))

    return {"invariants": inv, "unknown": unknown}
