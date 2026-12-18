import datetime
import z3

# ---- Contract figures (integer cents) -------------------------------------
AGREEMENT_DATE = "2026-06-19"
TERM_START = "2026-07-06"
TERM_END = "2027-03-12"
FEE_CENTS = 19400000
DEPOSIT_CENTS = 4800000
MILESTONES = {
    "M1": 3700000,
    "M2": 5550000,
    "M3": 2750000,
    "M4": 1850000,
    "M5": 1850000,
    "M6": 3700000,
}
ALLOWED_BILL_CATEGORIES = {"Milestone"}
ALLOWED_MISC_COMPONENTS = {"deposit"}
ALLOWED_REVENUE_SOURCES = {"milestone", "reversal"}


# ---- Helpers ----------------------------------------------------------------
def _lst(x):
    return x if isinstance(x, list) else []


def _s(x):
    return x if isinstance(x, str) else ""


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _i(x):
    return x if _is_int(x) else 0


def _conj(cs):
    exprs = [c if z3.is_expr(c) else z3.BoolVal(bool(c)) for c in cs]
    if not exprs:
        return z3.BoolVal(True)
    r = exprs[0]
    for e in exprs[1:]:
        r = z3.And(r, e)
    return r


def _sumz(xs):
    r = z3.IntVal(0)
    for x in xs:
        r = r + x
    return r


def _valid_date(s):
    try:
        datetime.date.fromisoformat(s)
        return True
    except Exception:
        return False


def _src(line):
    s = line.get("source")
    return s if isinstance(s, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _s(action.get("as_of"))
    period = as_of[:7]
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    old_events_raw = _lst(ledger.get("billing_events"))
    old_lines_raw = _lst(ledger.get("recognition"))
    new_events_raw = _lst(post.get("billing_events"))
    new_lines_raw = _lst(post.get("recognition"))

    old_events = [e for e in old_events_raw if isinstance(e, dict)]
    new_events = [e for e in new_events_raw if isinstance(e, dict)]
    all_events = old_events + new_events
    old_lines = [l for l in old_lines_raw if isinstance(l, dict)]
    new_lines = [l for l in new_lines_raw if isinstance(l, dict)]
    all_lines = old_lines + new_lines

    # Accepted milestones (earliest written acceptance on or before as_of)
    accepted = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in MILESTONES and d and d <= as_of:
            if m not in accepted or d < accepted[m]:
                accepted[m] = d

    def items_of(events):
        out = []
        for e in events:
            d = _s(e.get("date"))
            for it in _lst(e.get("items")):
                if isinstance(it, dict):
                    out.append((d, it))
        return out

    all_items = items_of(all_events)
    new_items = items_of(new_events)

    def amt_of(obj):
        return z3.IntVal(_i(obj.get("amount")))

    invariants = []
    unknown = []

    # 0. Well-formedness of the proposed posting
    wf = []
    wf.append(as_of and _valid_date(as_of))
    wf.append(len(new_events_raw) == len(new_events))
    wf.append(len(new_lines_raw) == len(new_lines))
    for e in new_events:
        wf.append(_valid_date(_s(e.get("date"))))
        raw_items = _lst(e.get("items"))
        for it in raw_items:
            wf.append(isinstance(it, dict))
            if isinstance(it, dict):
                wf.append(_is_int(it.get("amount")))
    for l in new_lines:
        wf.append(_is_int(l.get("amount")))
        wf.append(isinstance(l.get("source"), dict))
    invariants.append(("well_formed_posting", _conj(wf)))

    # 1. Billing events dated no later than as_of
    invariants.append((
        "billing_event_dated_by_as_of",
        _conj([z3.BoolVal(_s(e.get("date")) != "" and _s(e.get("date")) <= as_of)
               for e in new_events]),
    ))

    # 2. Only fixed-fee billing types (milestones and the deposit) are allowed
    type_conds = []
    for d, it in items_of(new_events):
        cat = it.get("category")
        comp = it.get("component")
        ok = (cat in ALLOWED_BILL_CATEGORIES) or (
            cat == "Miscellaneous Adjustment" and comp in ALLOWED_MISC_COMPONENTS)
        type_conds.append(z3.BoolVal(ok))
    invariants.append(("billing_item_types_allowed", _conj(type_conds)))

    # 3. Milestone billing: schedule amount and acceptance on or before billing date
    ms_conds = []
    for d, it in items_of(new_events):
        if it.get("category") != "Milestone":
            continue
        m = it.get("milestone")
        if m in MILESTONES:
            ok = (m in accepted) and accepted[m] <= d
            ms_conds.append(z3.And(z3.BoolVal(ok),
                                   amt_of(it) == z3.IntVal(MILESTONES[m])))
        else:
            ms_conds.append(z3.BoolVal(False))
    invariants.append(("milestone_billed_at_schedule_amount_after_acceptance",
                       _conj(ms_conds)))

    # 4. Each milestone invoiced exactly once
    once_conds = []
    for d, it in items_of(new_events):
        if it.get("category") != "Milestone":
            continue
        m = it.get("milestone")
        count = sum(1 for _, o in all_items
                    if o.get("category") == "Milestone" and o.get("milestone") == m)
        once_conds.append(z3.BoolVal(count == 1))
    invariants.append(("milestone_billed_once", _conj(once_conds)))

    # 5. Deposit invoice: exactly one, DEPOSIT amount, dated on Agreement Date
    dep_invoices = [(d, it) for d, it in all_items
                    if it.get("category") == "Miscellaneous Adjustment"
                    and it.get("component") == "deposit"
                    and _i(it.get("amount")) > 0]
    dep_credits = [(d, it) for d, it in all_items
                   if it.get("category") == "Miscellaneous Adjustment"
                   and it.get("component") == "deposit"
                   and _i(it.get("amount")) < 0]
    expected_n = 1 if as_of >= AGREEMENT_DATE else 0
    dep_conds = [z3.BoolVal(len(dep_invoices) == expected_n)]
    for d, it in dep_invoices:
        dep_conds.append(z3.And(amt_of(it) == z3.IntVal(DEPOSIT_CENTS),
                                z3.BoolVal(d == AGREEMENT_DATE)))
    invariants.append(("deposit_invoiced_once_on_agreement_date", _conj(dep_conds)))

    # 6. Deposit credits: applied against milestone billings until used up
    credits_total = _sumz([z3.IntVal(-_i(it.get("amount"))) for _, it in dep_credits])
    billed_total = _sumz([amt_of(it) for _, it in all_items
                          if it.get("category") == "Milestone"])
    invariants.append((
        "deposit_credit_equals_min_of_deposit_and_billed",
        credits_total == z3.If(billed_total >= z3.IntVal(DEPOSIT_CENTS),
                               z3.IntVal(DEPOSIT_CENTS), billed_total),
    ))

    # 7. Recognition lines belong to the period being posted
    invariants.append((
        "recognition_period_is_action_month",
        _conj([z3.BoolVal(_s(l.get("period")) == period) for l in new_lines]),
    ))

    # 8. Only milestone revenue and explicit reversals are allowed
    src_conds = []
    for l in new_lines:
        st = _s(_src(l).get("type"))
        src_conds.append(z3.BoolVal(st in ALLOWED_REVENUE_SOURCES))
    invariants.append(("revenue_sources_allowed", _conj(src_conds)))

    # 9. Milestone revenue: schedule amount, accepted, recognised in acceptance month, once
    ms_rev_conds = []
    for l in new_lines:
        src = _src(l)
        if _s(src.get("type")) != "milestone":
            continue
        m = src.get("milestone")
        if m in MILESTONES:
            ok = (m in accepted) and accepted[m][:7] == _s(l.get("period"))
            count = sum(1 for o in all_lines
                        if _s(_src(o).get("type")) == "milestone"
                        and _src(o).get("milestone") == m)
            ms_rev_conds.append(z3.And(
                z3.BoolVal(ok),
                z3.BoolVal(count == 1),
                amt_of(l) == z3.IntVal(MILESTONES[m])))
        else:
            ms_rev_conds.append(z3.BoolVal(False))
    invariants.append(("milestone_revenue_valid", _conj(ms_rev_conds)))

    # 10. Reversals: reference an existing non-reversal line, exact negative, reason, once
    rev_conds = []
    for l in new_lines:
        src = _src(l)
        if _s(src.get("type")) != "reversal":
            continue
        ref = _s(src.get("reverses"))
        ref_line = None
        for o in all_lines:
            if ref and _s(o.get("id")) == ref:
                ref_line = o
                break
        if ref_line is None or _s(_src(ref_line).get("type")) == "reversal":
            rev_conds.append(z3.BoolVal(False))
            continue
        reversals_of_ref = sum(
            1 for o in all_lines
            if _s(_src(o).get("type")) == "reversal"
            and _s(_src(o).get("reverses")) == ref)
        has_reason = bool(_s(src.get("reason")).strip())
        rev_conds.append(z3.And(
            z3.BoolVal(reversals_of_ref == 1),
            z3.BoolVal(has_reason),
            amt_of(l) == -amt_of(ref_line)))
    invariants.append(("reversals_explicit_and_exact", _conj(rev_conds)))

    # 11. Completeness and exactness: each milestone's net revenue equals its fee
    #     if accepted by as_of, otherwise zero.
    net_conds = []
    for m, fee in MILESTONES.items():
        ids_m = {_s(o.get("id")) for o in all_lines
                 if _s(_src(o).get("type")) == "milestone"
                 and _src(o).get("milestone") == m and _s(o.get("id"))}
        terms = []
        for o in all_lines:
            st = _s(_src(o).get("type"))
            if st == "milestone" and _src(o).get("milestone") == m:
                terms.append(amt_of(o))
            elif st == "reversal" and _s(_src(o).get("reverses")) in ids_m:
                terms.append(amt_of(o))
        expected = fee if m in accepted else 0
        net_conds.append(_sumz(terms) == z3.IntVal(expected))
    invariants.append(("milestone_revenue_net_equals_accepted_fee", _conj(net_conds)))

    # 12. Total recognised revenue never exceeds the fixed fee
    invariants.append((
        "recognised_within_fixed_fee",
        _sumz([amt_of(l) for l in all_lines]) <= z3.IntVal(FEE_CENTS),
    ))

    # 13. Total billed milestones never exceed the fixed fee
    invariants.append((
        "billed_milestones_within_fixed_fee",
        billed_total <= z3.IntVal(FEE_CENTS),
    ))

    return {"invariants": invariants, "unknown": unknown}
