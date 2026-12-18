import z3

# ---- Contract constants (SOW dated 2026-05-07, Change Orders No. 1 and No. 2) ----
AGREEMENT_DATE = "2026-05-07"
TERM_START = "2026-05-18"
TERM_END_ORIGINAL = "2026-09-21"      # SOW 2.1
TERM_END_AFTER_CO2 = "2026-10-30"     # CO-2 2.1
CO1_EFFECTIVE = "2026-06-22"          # CO-1 effective date
CO2_EFFECTIVE = "2026-07-29"          # CO-2 effective date
FIXED_FEE_ORIGINAL = 282000           # SOW 4.1, in dollars
FIXED_FEE_AFTER_CO1 = 327000          # 282000 + 45000 (CO-1 2.3)

# Milestone amounts in cents, with the date from which each amount applies.
# CO-1 amounts apply only from its effective date (CO-1 s.3, SOW 10.2).
# CO-2 changes only the M3 target date (not used for money) and the Term.
MILESTONE_SCHEDULE = {
    "M1": [("0000-01-01", 10600000), (CO1_EFFECTIVE, 11350000)],
    "M2": [("0000-01-01", 10600000)],
    "M3": [("0000-01-01", 7000000), (CO1_EFFECTIVE, 6250000)],
    "M4": [(CO1_EFFECTIVE, 4500000)],
}

# The SOW is fixed fee on milestones only. No timecard, retainer, true-up,
# minimum, holdback, deposit or descope billing or recognition is provided for.
_ALLOWED_BILLING_CATEGORIES = {"Milestone"}
_ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _list(x):
    return x if isinstance(x, list) else []


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _str(x):
    return x if isinstance(x, str) else None


def _c(x):
    if isinstance(x, bool):
        return z3.BoolVal(x)
    return x


def _all(conds):
    conds = [_c(c) for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _sum(terms):
    total = z3.IntVal(0)
    for t in terms:
        total = total + t
    return total


def _eq_int(x, y):
    if x is None or y is None:
        return z3.BoolVal(False)
    return z3.IntVal(x) == z3.IntVal(y)


def _amount_at(m, d):
    """Milestone amount (cents) in force on date d, or None if not a milestone then."""
    sched = MILESTONE_SCHEDULE.get(m) if isinstance(m, str) else None
    if sched is None or not isinstance(d, str):
        return None
    amt = None
    for eff, a in sched:
        if d >= eff:
            amt = a
    return amt


def _term_end(d):
    return TERM_END_AFTER_CO2 if d >= CO2_EFFECTIVE else TERM_END_ORIGINAL


def _transaction_price(as_of):
    return FIXED_FEE_AFTER_CO1 * 100 if as_of >= CO1_EFFECTIVE else FIXED_FEE_ORIGINAL * 100


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _str(action.get("as_of")) or ""
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    well_formed = True
    unknown = []

    # ---- Acceptances (written client acceptance, dated on or before as_of) ----
    accepted = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            well_formed = False
            continue
        m = _str(a.get("milestone"))
        d = _str(a.get("actual_date"))
        if m is None or d is None:
            well_formed = False
            continue
        if d > as_of:
            continue
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    # ---- Billing items (ledger and proposed) ----
    bills = []
    for origin, src in (("ledger", ledger), ("post", post)):
        for ev in _list(src.get("billing_events")):
            if not isinstance(ev, dict):
                well_formed = False
                continue
            d = _str(ev.get("date"))
            if d is None:
                well_formed = False
                d = ""
            for it in _list(ev.get("items")):
                if not isinstance(it, dict):
                    well_formed = False
                    continue
                cat = _str(it.get("category"))
                rec = {
                    "origin": origin,
                    "date": d,
                    "category": cat,
                    "milestone": _str(it.get("milestone")),
                    "amount": 0,
                }
                if cat == "Milestone":
                    amt = _int(it.get("amount"))
                    if amt is None or rec["milestone"] is None:
                        well_formed = False
                    else:
                        rec["amount"] = amt
                bills.append(rec)

    # ---- Recognition lines (ledger and proposed) ----
    recs = []
    for origin, src in (("ledger", ledger), ("post", post)):
        for ln in _list(src.get("recognition")):
            if not isinstance(ln, dict):
                well_formed = False
                continue
            lid = _str(ln.get("id"))
            period = _str(ln.get("period"))
            amt = _int(ln.get("amount"))
            if lid is None or period is None or amt is None:
                well_formed = False
            source = ln.get("source") if isinstance(ln.get("source"), dict) else {}
            stype = _str(source.get("type"))
            if stype is None:
                well_formed = False
            recs.append({
                "origin": origin,
                "id": lid,
                "period": period or "",
                "amount": amt if amt is not None else 0,
                "stype": stype,
                "milestone": _str(source.get("milestone")),
                "reverses": _str(source.get("reverses")),
                "reason": _str(source.get("reason")),
            })

    mb = [b for b in bills if b["category"] == "Milestone"]
    ml = [r for r in recs if r["stype"] == "milestone"]
    rv = [r for r in recs if r["stype"] == "reversal"]

    by_id = {}
    for r in ml:
        if r["id"] is not None and r["id"] not in by_id:
            by_id[r["id"]] = r

    inv = []

    def add(name, conds):
        inv.append((name, _all(conds)))

    # ---- Structural ----
    add("entries_well_formed", [well_formed])
    add("billing_categories_are_contract_categories",
        [b["category"] in _ALLOWED_BILLING_CATEGORIES for b in bills])
    add("recognition_sources_are_contract_sources",
        [r["stype"] in _ALLOWED_RECOGNITION_SOURCES for r in recs])

    # ---- Billing ----
    t_bill, a_bill = [], []
    for b in mb:
        acc = accepted.get(b["milestone"])
        exp = _amount_at(b["milestone"], acc) if acc is not None else None
        if exp is None:
            t_bill.append(False)
            a_bill.append(False)
        else:
            t_bill.append(b["date"] >= acc and b["date"] <= as_of)
            a_bill.append(_eq_int(b["amount"], exp))
    add("billing_only_after_acceptance_within_term", t_bill)
    add("billing_amount_matches_schedule", a_bill)

    once, cap = [], []
    for m in MILESTONE_SCHEDULE:
        items = [b for b in mb if b["milestone"] == m]
        if not items:
            continue
        acc = accepted.get(m)
        exp = _amount_at(m, acc) if acc is not None else None
        once.append(_sum([z3.IntVal(1) for _ in items]) <= z3.IntVal(1))
        total = _sum([z3.IntVal(b["amount"]) for b in items])
        if exp is None:
            cap.append(z3.BoolVal(False))
        else:
            cap.append(total <= z3.IntVal(exp))
    add("milestone_billed_once", once)
    add("milestone_billed_within_milestone_amount", cap)

    tp = _transaction_price(as_of)
    add("billed_within_transaction_price",
        [_sum([z3.IntVal(b["amount"]) for b in mb]) <= z3.IntVal(tp)])
    add("billing_dates_not_after_as_of", [b["date"] <= as_of for b in bills])

    # ---- Recognition: milestone lines ----
    t_rec, a_rec, once_rec = [], [], []
    for r in ml:
        acc = accepted.get(r["milestone"])
        exp = _amount_at(r["milestone"], acc) if acc is not None else None
        if exp is None:
            t_rec.append(False)
            a_rec.append(False)
        else:
            t_rec.append(r["period"] == acc[:7] and r["period"] <= as_of[:7] and r["period"] != "")
            a_rec.append(_eq_int(r["amount"], exp))
    add("milestone_recognised_in_acceptance_month", t_rec)
    add("milestone_recognition_amount_matches_schedule", a_rec)

    for m in MILESTONE_SCHEDULE:
        n = sum(1 for r in ml if r["milestone"] == m)
        if n:
            once_rec.append(z3.IntVal(n) <= z3.IntVal(1))
    add("milestone_recognised_at_most_once", once_rec)

    # ---- Reversals ----
    cond_rev = []
    rev_cnt = {}
    for r in rv:
        tgt = r["reverses"]
        target = by_id.get(tgt) if tgt is not None else None
        rev_cnt[tgt] = rev_cnt.get(tgt, 0) + 1
        reason_ok = bool(r["reason"] and r["reason"].strip())
        period_ok = r["period"] != "" and r["period"] <= as_of[:7]
        if target is None:
            cond_rev.append(z3.BoolVal(False))
        else:
            cond_rev.append(z3.And(_eq_int(r["amount"], -target["amount"]),
                                   z3.BoolVal(reason_ok and period_ok)))
    add("reversal_matches_reversed_milestone_line", cond_rev)
    add("reversal_at_most_once", [z3.IntVal(v) <= z3.IntVal(1) for v in rev_cnt.values()])

    # ---- Net recognition per milestone equals amount earned ----
    net_conds = []
    for m in MILESTONE_SCHEDULE:
        acc = accepted.get(m)
        if acc is None:
            want = 0
        else:
            want = _amount_at(m, acc)
        terms = [z3.IntVal(r["amount"]) for r in ml if r["milestone"] == m]
        for r in rv:
            target = by_id.get(r["reverses"]) if r["reverses"] is not None else None
            if target is not None and target["milestone"] == m:
                terms.append(z3.IntVal(r["amount"]))
        net = _sum(terms)
        if want is None:
            net_conds.append(z3.BoolVal(False))
        else:
            net_conds.append(net == z3.IntVal(want))
    add("net_recognition_equals_earned_milestone_amount", net_conds)

    total_rec = _sum([z3.IntVal(r["amount"]) for r in ml] + [z3.IntVal(r["amount"]) for r in rv])
    add("recognised_within_transaction_price", [total_rec <= z3.IntVal(tp)])

    # ---- Term ----
    add("acceptance_within_term",
        [acc <= _term_end(acc) for m, acc in accepted.items() if m in MILESTONE_SCHEDULE])

    # ---- Unknown: acceptance dated before the Agreement Date ----
    pre = {m for m, d in accepted.items() if m in MILESTONE_SCHEDULE and d < AGREEMENT_DATE}
    touched = set()
    for b in mb:
        if b["origin"] == "post" and b["milestone"] is not None:
            touched.add(b["milestone"])
    for r in ml:
        if r["origin"] == "post" and r["milestone"] is not None:
            touched.add(r["milestone"])
    for m in sorted(touched & pre):
        unknown.append(
            f"{m} acceptance dated {accepted[m]} precedes the Agreement Date {AGREEMENT_DATE} "
            f"and the Term start {TERM_START}; the SOW does not say whether such an acceptance "
            f"is earned under it, and no decision is recorded."
        )

    return {"invariants": inv, "unknown": unknown}
