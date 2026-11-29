import z3

# ---- Contract figures (integer cents) ----
MILESTONE_AMOUNT = {"M1": 15000000, "M2": 10000000, "M3": 7500000, "M4": 5400000}
# M1-M3 from the original SOW; M4 added by Change Order No. 1, effective 2026-07-01.
MILESTONE_EFFECTIVE = {"M1": "0000-01-01", "M2": "0000-01-01",
                       "M3": "0000-01-01", "M4": "2026-07-01"}
BASE_FIXED_FEE = 32500000          # $325,000
CO1_EFFECTIVE = "2026-07-01"
CO1_ADDED_FEE = 5400000            # $54,000 (M4)
# Fixed-fee SOW: only milestone billing and milestone/reversal revenue exist.
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_TYPES = {"milestone", "reversal"}


def _s(x):
    return x if isinstance(x, str) else None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _list(x):
    return x if isinstance(x, list) else []


def _all(exprs):
    return z3.And(exprs) if exprs else z3.BoolVal(True)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _total(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(v)
    return t


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _s(action.get("as_of")) or ""
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    fee = BASE_FIXED_FEE + (CO1_ADDED_FEE if as_of >= CO1_EFFECTIVE else 0)

    # Earliest written acceptance per milestone, dated on or before as_of.
    approvals = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if isinstance(m, str) and m in MILESTONE_AMOUNT and d is not None and d <= as_of:
            if m not in approvals or d < approvals[m]:
                approvals[m] = d

    def earned(m):
        d = approvals.get(m)
        return d is not None and d >= MILESTONE_EFFECTIVE[m]

    # ---------- Billing ----------
    bill_items = []          # (event_date, item)
    bill_structure_ok = True
    raw_bills = _list(ledger.get("billing_events")) + _list(post.get("billing_events"))
    for ev in raw_bills:
        if not isinstance(ev, dict):
            bill_structure_ok = False
            continue
        d = _s(ev.get("date"))
        items = ev.get("items")
        if not isinstance(items, list):
            bill_structure_ok = False
            continue
        for it in items:
            if isinstance(it, dict):
                bill_items.append((d, it))
            else:
                bill_structure_ok = False

    billing_category_ok = []
    for d, it in bill_items:
        billing_category_ok.append(
            z3.BoolVal(it.get("category") in ALLOWED_BILLING_CATEGORIES))

    ms_bill = []
    for d, it in bill_items:
        if it.get("category") == "Milestone":
            ms_bill.append((d, it))

    billing_amount_exprs = []
    billing_accept_exprs = []
    billed_counts = {}
    billed_amounts = []
    for d, it in ms_bill:
        m = it.get("milestone")
        valid_m = isinstance(m, str) and m in MILESTONE_AMOUNT
        amt = _i(it.get("amount"))
        if valid_m:
            billing_amount_exprs.append(_eq(amt, MILESTONE_AMOUNT[m]))
            ok = (earned(m) and d is not None and d <= as_of and approvals[m] <= d)
            billing_accept_exprs.append(z3.BoolVal(bool(ok)))
            billed_counts[m] = billed_counts.get(m, 0) + 1
        else:
            billing_amount_exprs.append(z3.BoolVal(False))
            billing_accept_exprs.append(z3.BoolVal(False))
        billed_amounts.append(amt if amt is not None else 0)

    billing_dup_exprs = [z3.IntVal(c) <= z3.IntVal(1) for c in billed_counts.values()]

    billing_fee_expr = _le_expr = (_total(billed_amounts) <= z3.IntVal(fee))

    # ---------- Recognition ----------
    raw_recs = _list(ledger.get("recognition")) + _list(post.get("recognition"))
    rec_structure_ok = True
    recs = []
    for r in raw_recs:
        if not isinstance(r, dict):
            rec_structure_ok = False
            continue
        recs.append(r)

    kind_exprs = []
    amount_int_exprs = []
    for r in recs:
        src = r.get("source")
        if not isinstance(src, dict):
            kind_exprs.append(z3.BoolVal(False))
        else:
            kind_exprs.append(z3.BoolVal(src.get("type") in ALLOWED_RECOGNITION_TYPES))
        amount_int_exprs.append(z3.BoolVal(_i(r.get("amount")) is not None))

    reversal_lines = []
    reversed_count = {}
    for r in recs:
        src = r.get("source")
        if isinstance(src, dict) and src.get("type") == "reversal":
            reversal_lines.append(r)
            tgt = _s(src.get("reverses"))
            if tgt is not None:
                reversed_count[tgt] = reversed_count.get(tgt, 0) + 1
    reversed_ids = set(reversed_count.keys())

    ms_lines = []
    for r in recs:
        src = r.get("source")
        if isinstance(src, dict) and src.get("type") == "milestone":
            ms_lines.append((r, src.get("milestone")))

    rec_amount_exprs = []
    rec_accept_exprs = []
    active_count = {m: 0 for m in MILESTONE_AMOUNT}
    for r, m in ms_lines:
        amt = _i(r.get("amount"))
        valid_m = isinstance(m, str) and m in MILESTONE_AMOUNT
        if valid_m:
            rec_amount_exprs.append(_eq(amt, MILESTONE_AMOUNT[m]))
            period = _s(r.get("period"))
            ok = earned(m) and period is not None and period == approvals[m][:7]
            rec_accept_exprs.append(z3.BoolVal(bool(ok)))
            rid = _s(r.get("id"))
            if rid is None or rid not in reversed_ids:
                active_count[m] += 1
        else:
            rec_amount_exprs.append(z3.BoolVal(False))
            rec_accept_exprs.append(z3.BoolVal(False))

    rec_dup_exprs = [z3.IntVal(active_count[m]) <= z3.IntVal(1) for m in MILESTONE_AMOUNT]

    # Reversals: explicit, against an existing non-reversal line, exact negation.
    rev_exprs = []
    by_id = {}
    for r in recs:
        rid = _s(r.get("id"))
        if rid is not None and rid not in by_id:
            by_id[rid] = r
    for r in reversal_lines:
        src = r.get("source")
        tgt_id = _s(src.get("reverses"))
        reason = _s(src.get("reason"))
        period = _s(r.get("period"))
        rev_amt = _i(r.get("amount"))
        tgt = by_id.get(tgt_id) if tgt_id is not None else None
        ok_target = False
        tgt_amt = None
        if tgt is not None and tgt is not r:
            tsrc = tgt.get("source")
            if isinstance(tsrc, dict) and tsrc.get("type") != "reversal":
                ok_target = True
                tgt_amt = _i(tgt.get("amount"))
        once = reversed_count.get(tgt_id, 0) == 1 if tgt_id is not None else False
        neg_ok = (rev_amt is not None and tgt_amt is not None and rev_amt == -tgt_amt)
        reason_ok = reason is not None and reason.strip() != ""
        period_ok = period is not None and period == as_of[:7]
        if ok_target and neg_ok:
            rev_exprs.append(z3.BoolVal(bool(once and reason_ok and period_ok)))
            rev_exprs.append(_eq(rev_amt, -tgt_amt))
        else:
            rev_exprs.append(z3.BoolVal(False))

    # Every milestone accepted on or before as_of must be recognised once.
    omission_exprs = []
    for m in MILESTONE_AMOUNT:
        if m in approvals and earned(m):
            omission_exprs.append(z3.IntVal(active_count[m]) == z3.IntVal(1))

    rec_amounts = [(_i(r.get("amount")) or 0) for r in recs]
    rec_fee_expr = _total(rec_amounts) <= z3.IntVal(fee)

    invariants = [
        ("billing items are milestone billings only",
         _all([z3.BoolVal(bill_structure_ok)] + billing_category_ok)),
        ("billing milestone amount matches contract",
         _all(billing_amount_exprs)),
        ("billing milestone only after written acceptance, dated on or before billing",
         _all(billing_accept_exprs)),
        ("milestone billed at most once",
         _all(billing_dup_exprs)),
        ("billed milestones within fee in effect",
         billing_fee_expr),
        ("recognition line types allowed and amounts are integers",
         _all([z3.BoolVal(rec_structure_ok)] + kind_exprs + amount_int_exprs)),
        ("milestone revenue amount matches contract",
         _all(rec_amount_exprs)),
        ("milestone revenue only after written acceptance, in the acceptance month",
         _all(rec_accept_exprs)),
        ("milestone revenue recognised at most once",
         _all(rec_dup_exprs)),
        ("reversals explicit, exact, once, with reason, in the posting month",
         _all(rev_exprs)),
        ("every accepted milestone recognised",
         _all(omission_exprs)),
        ("cumulative recognition within fee in effect",
         rec_fee_expr),
    ]

    return {"invariants": invariants, "unknown": []}
