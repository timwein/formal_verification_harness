import datetime
import collections
import z3

AGREEMENT_DATE = datetime.date(2026, 5, 4)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)
CO1_EFFECTIVE = datetime.date(2026, 7, 1)

# Milestone Amounts in integer cents (Exhibit A, as amended by Change Order No. 1).
MILESTONE_AMOUNT = {"M1": 15000000, "M2": 10000000, "M3": 7500000, "M4": 5400000}
# Date from which a milestone is a Milestone under the Agreement (None = from the Agreement).
MILESTONE_FROM = {"M1": None, "M2": None, "M3": None, "M4": CO1_EFFECTIVE}
# Fixed Fee in cents: $325,000 before Change Order No. 1, $379,000 from its Effective Date.
FEE_BASE = 32500000
FEE_AS_AMENDED = 37900000


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _as_list(x):
    return x if isinstance(x, list) else []


def _as_dict(x):
    return x if isinstance(x, dict) else {}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    y, m = s[:4], s[5:]
    if not (y.isdigit() and m.isdigit()):
        return None
    m = int(m)
    if not (1 <= m <= 12):
        return None
    return (int(y), m)


def _ms(m):
    if isinstance(m, str) and m in MILESTONE_AMOUNT:
        return m
    return None


def _milestone_open(m, d):
    """True if a written acceptance of milestone m on date d is one the Agreement recognises."""
    if m is None or d is None:
        return False
    if d < TERM_START or d > TERM_END or d < AGREEMENT_DATE:
        return False
    start = MILESTONE_FROM[m]
    return start is None or d >= start


def _fee_at(d):
    return FEE_AS_AMENDED if d >= CO1_EFFECTIVE else FEE_BASE


def _conj(xs):
    xs = list(xs)
    return z3.And(*xs) if xs else z3.BoolVal(True)


def _zsum(vals):
    vals = [z3.IntVal(0)] + [z3.IntVal(int(v)) for v in vals]
    return z3.Sum(*vals)


def _b(x):
    return z3.BoolVal(bool(x))


def _bill_pairs(events):
    out = []
    for ev in _as_list(events):
        ev = _as_dict(ev)
        for it in _as_list(ev.get("items")):
            out.append((ev, _as_dict(it)))
    return out


def _is_ms_item(it):
    return it.get("category") == "Milestone" and _ms(it.get("milestone")) is not None


def _is_ms_line(ln):
    src = _as_dict(ln.get("source"))
    return src.get("type") == "milestone" and _ms(src.get("milestone")) is not None


def _line_amount(ln):
    a = ln.get("amount")
    return a if _is_int(a) else 0


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _as_dict(history)
    ledger = _as_dict(ledger)
    action = _as_dict(action)
    post = _as_dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    as_of_m = (as_of.year, as_of.month)

    # Earliest written acceptance of each milestone dated on or before as_of.
    accepted = {}
    for ap in _as_list(history.get("approvals")):
        ap = _as_dict(ap)
        m = _ms(ap.get("milestone"))
        d = _date(ap.get("actual_date"))
        if m is None or d is None or d > as_of:
            continue
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    ledger_bill = _bill_pairs(ledger.get("billing_events"))
    post_bill = _bill_pairs(post.get("billing_events"))
    post_events = [_as_dict(e) for e in _as_list(post.get("billing_events"))]
    ledger_rec = [_as_dict(x) for x in _as_list(ledger.get("recognition"))]
    post_rec = [_as_dict(x) for x in _as_list(post.get("recognition"))]
    all_rec = ledger_rec + post_rec

    inv = []

    # 1. Post is well formed.
    well = (post.get("billing_events") is None or isinstance(post.get("billing_events"), list)) and \
           (post.get("recognition") is None or isinstance(post.get("recognition"), list))
    inv.append(("post lists are well formed", _b(well)))

    # 2. Only Milestone billing items exist in this contract.
    inv.append(("only Milestone billing items are allowed",
                _conj(_b(_is_ms_item(it) and _is_int(it.get("amount"))) for _, it in post_bill)))

    # 3. Only milestone revenue lines exist in this contract.
    inv.append(("only milestone revenue lines are allowed",
                _conj(_b(isinstance(ln.get("source"), dict) and _is_ms_line(ln) and _is_int(ln.get("amount")))
                      for ln in post_rec)))

    # 4. Billed amount equals the Milestone Amount.
    inv.append(("billed amount equals Milestone Amount",
                _conj(z3.IntVal(it["amount"] if _is_int(it.get("amount")) else 0)
                      == z3.IntVal(MILESTONE_AMOUNT[it["milestone"]])
                      for _, it in post_bill if _is_ms_item(it))))

    # 5. Billing events dated on or before as_of.
    inv.append(("billing event dated on or before as_of",
                _conj(_b(_date(ev.get("date")) is not None and _date(ev.get("date")) <= as_of)
                      for ev in post_events)))

    # 6. Milestone billed only after valid written acceptance, and not before it.
    conds = []
    for ev, it in post_bill:
        if not _is_ms_item(it):
            continue
        m = it["milestone"]
        d_ev = _date(ev.get("date"))
        acc = accepted.get(m)
        conds.append(_b(d_ev is not None and acc is not None and _milestone_open(m, acc) and acc <= d_ev))
    inv.append(("milestone billed only after valid written acceptance", _conj(conds)))

    # 7. Each milestone billed at most once across ledger and posting.
    counts = collections.Counter(it["milestone"] for _, it in ledger_bill + post_bill if _is_ms_item(it))
    inv.append(("milestone billed at most once", _b(all(c <= 1 for c in counts.values()))))

    # 8. Recognised amount equals the Milestone Amount.
    inv.append(("recognised amount equals Milestone Amount",
                _conj(z3.IntVal(_line_amount(ln)) == z3.IntVal(MILESTONE_AMOUNT[ln["source"]["milestone"]])
                      for ln in post_rec if _is_ms_line(ln))))

    # 9. Recognition period is the acceptance month and not after as_of.
    conds = []
    for ln in post_rec:
        if not _is_ms_line(ln):
            continue
        m = ln["source"]["milestone"]
        p = _period(ln.get("period"))
        acc = accepted.get(m)
        conds.append(_b(p is not None and acc is not None and p == (acc.year, acc.month) and p <= as_of_m))
    inv.append(("revenue recognised in acceptance month, not after as_of", _conj(conds)))

    # 10. Revenue only after valid written acceptance.
    conds = []
    for ln in post_rec:
        if not _is_ms_line(ln):
            continue
        m = ln["source"]["milestone"]
        acc = accepted.get(m)
        conds.append(_b(acc is not None and _milestone_open(m, acc)))
    inv.append(("revenue only for validly accepted milestones", _conj(conds)))

    # 11. Each milestone recognised at most once across ledger and posting.
    rcounts = collections.Counter(ln["source"]["milestone"] for ln in all_rec if _is_ms_line(ln))
    inv.append(("milestone recognised at most once", _b(all(c <= 1 for c in rcounts.values()))))

    # 12. Every validly accepted milestone is recognised (no omissions).
    recognised = set(ln["source"]["milestone"] for ln in all_rec if _is_ms_line(ln))
    inv.append(("every validly accepted milestone is recognised",
                _b(all(m in recognised for m, d in accepted.items() if _milestone_open(m, d)))))

    # 13. Cumulative revenue within the Fixed Fee at as_of.
    inv.append(("cumulative revenue within Fixed Fee",
                _zsum(_line_amount(ln) for ln in all_rec) <= z3.IntVal(_fee_at(as_of))))

    # 14. Cumulative milestone billing within the Fixed Fee at as_of.
    inv.append(("cumulative milestone billing within Fixed Fee",
                _zsum(it["amount"] if _is_int(it.get("amount")) else 0
                      for _, it in ledger_bill + post_bill if _is_ms_item(it))
                <= z3.IntVal(_fee_at(as_of))))

    # 15. No duplicate identifiers between posting and ledger.
    ledger_ids = set()
    for ev in _as_list(ledger.get("billing_events")):
        if isinstance(_as_dict(ev).get("id"), str):
            ledger_ids.add(ev["id"])
    for ln in ledger_rec:
        if isinstance(ln.get("id"), str):
            ledger_ids.add(ln["id"])
    post_ids = [ev["id"] for ev in post_events if isinstance(ev.get("id"), str)]
    post_ids += [ln["id"] for ln in post_rec if isinstance(ln.get("id"), str)]
    inv.append(("no duplicate entry identifiers",
                _b(len(set(post_ids)) == len(post_ids) and not (set(post_ids) & ledger_ids))))

    return {"invariants": inv, "unknown": []}
