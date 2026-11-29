import z3
import datetime
import functools

# ---- Contract figures (integer cents) ----
PRICES = {
    "M1": 4000000,   # $40,000   Solution Design Approval
    "M2": 9950000,   # $99,500   Configuration Complete
    "M3": 11950000,  # $119,500  Data Migration Dry Run Complete
    "M4": 4900000,   # $49,000   Additional Integration: Payment Gateway (Change Order No. 1)
}
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 27)
CO1_EFFECTIVE = datetime.date(2026, 8, 26)
# A milestone exists, and can be accepted or billed, only from this date.
START = {
    "M1": TERM_START,
    "M2": TERM_START,
    "M3": TERM_START,
    "M4": CO1_EFFECTIVE,
}
BASE_FEE = 25900000  # $259,000 original fixed fee


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _key(x):
    return x if isinstance(x, str) else None


def _lst(x):
    return x if isinstance(x, list) else []


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _B(x):
    return x if isinstance(x, z3.BoolRef) else z3.BoolVal(bool(x))


def _conj(xs):
    xs = [_B(x) for x in xs]
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _zsum(xs):
    return functools.reduce(lambda a, b: a + b, xs, z3.IntVal(0))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))], "unknown": []}

    # Fee in force at as_of: milestones that exist on that date.
    cap_milestones = [m for m in PRICES if as_of >= START[m]]
    fee_cap = sum(PRICES[m] for m in cap_milestones)

    # Earliest written acceptance per milestone dated on or before as_of.
    appr = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = _key(a.get("milestone"))
        d = _d(a.get("actual_date"))
        if m in PRICES and d is not None and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    def accepted(m):
        d = appr.get(m)
        return d is not None and d >= START[m] and d <= as_of

    lbe = [be for be in _lst(ledger.get("billing_events")) if isinstance(be, dict)]
    pbe = [be for be in _lst(post.get("billing_events")) if isinstance(be, dict)]
    lrec = [ln for ln in _lst(ledger.get("recognition")) if isinstance(ln, dict)]
    prec = [ln for ln in _lst(post.get("recognition")) if isinstance(ln, dict)]

    def src(ln):
        s = ln.get("source")
        return s if isinstance(s, dict) else {}

    ledger_lines = {}
    ledger_reversed = set()
    for ln in lrec:
        lid = ln.get("id")
        if isinstance(lid, str):
            ledger_lines[lid] = ln
        s = src(ln)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            if isinstance(t, str):
                ledger_reversed.add(t)

    post_reversal_count = {}
    for ln in prec:
        s = src(ln)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            if isinstance(t, str):
                post_reversal_count[t] = post_reversal_count.get(t, 0) + 1

    # ---------- Billing ----------
    cat_checks = []
    item_amount_checks = []
    timing_checks = []
    event_date_checks = []
    bill_amounts = {m: [] for m in PRICES}
    bill_counts = {m: 0 for m in PRICES}
    all_bill_amounts = []

    for be in lbe:
        for it in _lst(be.get("items")):
            if not isinstance(it, dict):
                continue
            m = _key(it.get("milestone"))
            if it.get("category") == "Milestone" and m in PRICES:
                amt = _int(it.get("amount")) or 0
                bill_amounts[m].append(z3.IntVal(amt))
                all_bill_amounts.append(z3.IntVal(amt))
                bill_counts[m] += 1

    for be in pbe:
        bd = _d(be.get("date"))
        event_date_checks.append(bd is not None and bd <= as_of)
        for it in _lst(be.get("items")):
            if not isinstance(it, dict):
                cat_checks.append(False)
                continue
            if it.get("category") != "Milestone":
                cat_checks.append(False)
                continue
            m = _key(it.get("milestone"))
            amt = _int(it.get("amount"))
            if m not in PRICES:
                item_amount_checks.append(False)
                timing_checks.append(False)
                continue
            if amt is None:
                item_amount_checks.append(False)
            else:
                item_amount_checks.append(z3.IntVal(amt) == z3.IntVal(PRICES[m]))
                bill_amounts[m].append(z3.IntVal(amt))
                all_bill_amounts.append(z3.IntVal(amt))
            bill_counts[m] += 1
            ok_time = (
                accepted(m)
                and bd is not None
                and bd <= as_of
                and bd >= appr[m]
            )
            timing_checks.append(ok_time)
            cat_checks.append(True)

    billed_once = []
    for m in PRICES:
        billed_once.append(bill_counts[m] <= 1)
        billed_once.append(_zsum(bill_amounts[m]) <= z3.IntVal(PRICES[m]))

    # ---------- Recognition ----------
    rec_type_checks = []
    rec_int_checks = []
    ms_line_checks = []
    reversal_checks = []

    for ln in prec:
        s = src(ln)
        typ = s.get("type")
        amt = _int(ln.get("amount"))
        rec_int_checks.append(amt is not None)
        rec_type_checks.append(typ in ("milestone", "reversal"))

        if typ == "milestone":
            m = _key(s.get("milestone"))
            if m in PRICES and amt is not None and accepted(m):
                ms_line_checks.append(
                    z3.And(
                        z3.IntVal(amt) == z3.IntVal(PRICES[m]),
                        z3.BoolVal(ln.get("period") == _ym(appr[m])),
                    )
                )
            else:
                ms_line_checks.append(False)

        elif typ == "reversal":
            tid = s.get("reverses")
            t = ledger_lines.get(tid) if isinstance(tid, str) else None
            tsrc = src(t) if t is not None else {}
            tamt = _int(t.get("amount")) if t is not None else None
            reason = s.get("reason")
            ok = (
                t is not None
                and tsrc.get("type") == "milestone"
                and isinstance(tid, str)
                and tid not in ledger_reversed
                and post_reversal_count.get(tid, 0) == 1
                and isinstance(reason, str)
                and reason.strip() != ""
                and amt is not None
                and tamt is not None
            )
            if ok:
                reversal_checks.append(z3.IntVal(amt) == z3.IntVal(-tamt))
            else:
                reversal_checks.append(False)
        else:
            ms_line_checks.append(False)

    # Net milestone recognition per milestone, counting reversals via their target.
    net_parts = {m: [] for m in PRICES}
    all_line_amounts = []
    for ln in lrec + prec:
        s = src(ln)
        amt = _int(ln.get("amount")) or 0
        all_line_amounts.append(z3.IntVal(amt))
        typ = s.get("type")
        if typ == "milestone":
            m = _key(s.get("milestone"))
            if m in PRICES:
                net_parts[m].append(z3.IntVal(amt))
        elif typ == "reversal":
            tid = s.get("reverses")
            t = ledger_lines.get(tid) if isinstance(tid, str) else None
            if t is not None and src(t).get("type") == "milestone":
                m = _key(src(t).get("milestone"))
                if m in PRICES:
                    net_parts[m].append(z3.IntVal(amt))

    net_checks = []
    for m in PRICES:
        total = _zsum(net_parts[m])
        net_checks.append(z3.And(total <= z3.IntVal(PRICES[m]), total >= z3.IntVal(0)))

    # Totals against the fee in force at as_of.
    cap = z3.IntVal(fee_cap)

    invariants = [
        ("billing_items_are_milestones_only", _conj(cat_checks)),
        ("billing_milestone_amounts_match_contract", _conj(item_amount_checks)),
        ("billing_milestone_after_written_acceptance", _conj(timing_checks)),
        ("billing_events_dated_on_or_before_as_of", _conj(event_date_checks)),
        ("milestone_billed_once_and_within_price", _conj(billed_once)),
        ("recognition_sources_allowed", _conj(rec_type_checks)),
        ("recognition_amounts_are_integers", _conj(rec_int_checks)),
        ("milestone_recognition_matches_acceptance", _conj(ms_line_checks)),
        ("reversals_explicit_and_supported", _conj(reversal_checks)),
        ("milestone_net_recognition_within_price", _conj(net_checks)),
        ("cumulative_billing_within_fee_cap", _zsum(all_bill_amounts) <= cap),
        ("cumulative_recognition_within_fee_cap", _zsum(all_line_amounts) <= cap),
    ]

    return {"invariants": invariants, "unknown": []}
