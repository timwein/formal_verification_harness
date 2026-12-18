import datetime
import z3

# ---- Contract constants (SOW plus Change Orders 1 and 2) ----
AGREEMENT_DATE = datetime.date(2026, 2, 26)

# milestone id -> (amount in cents, date from which the milestone exists)
MILESTONES = {
    "M1": (112000, AGREEMENT_DATE),
    "M2": (168000, AGREEMENT_DATE),
    "M3": (140000, AGREEMENT_DATE),
    "M4": (84000, AGREEMENT_DATE),
    "M5": (60000, datetime.date(2026, 4, 10)),   # Change Order No. 1, effective date
    "M6": (99000, datetime.date(2026, 5, 6)),    # Change Order No. 2, effective date
}

DEPOSIT_AMOUNT = 126000
DEPOSIT_DATE = AGREEMENT_DATE

ALLOWED_BILLING_CATEGORIES = {"Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC_COMPONENTS = {"deposit"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str):
        return None
    try:
        dt = datetime.datetime.strptime(s, "%Y-%m")
        return (dt.year, dt.month)
    except Exception:
        return None


def _month_str(d):
    return f"{d.year:04d}-{d.month:02d}"


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _zsum(xs):
    e = z3.IntVal(0)
    for x in xs:
        e = e + x
    return e


def _conj(xs):
    if not xs:
        return z3.BoolVal(True)
    return z3.And(*xs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", z3.BoolVal(False))],
                "unknown": []}
    as_of_ym = (as_of.year, as_of.month)

    # Contract fee in force at as_of
    fee_at_asof = sum(a for (a, eff) in MILESTONES.values() if eff <= as_of)

    # Facts from history dated on or before as_of
    accepted = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        ms = a.get("milestone")
        d = _d(a.get("actual_date"))
        if not isinstance(ms, str) or d is None or d > as_of:
            continue
        if ms not in accepted or d < accepted[ms]:
            accepted[ms] = d

    # Combined ledger (prior postings plus proposed postings)
    bill_events = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    bill_events += [e for e in _lst(post.get("billing_events")) if isinstance(e, dict)]
    rec_lines = [l for l in _lst(ledger.get("recognition")) if isinstance(l, dict)]
    rec_lines += [l for l in _lst(post.get("recognition")) if isinstance(l, dict)]

    inv = []

    # Unique identifiers (no duplicate postings)
    bill_ids = [e.get("id") for e in bill_events]
    rec_ids = [l.get("id") for l in rec_lines]
    unique = (all(isinstance(x, str) for x in bill_ids + rec_ids)
              and len(set(bill_ids)) == len(bill_ids)
              and len(set(rec_ids)) == len(rec_ids))
    inv.append(("unique_ids", z3.BoolVal(unique)))

    # ---- Billing ----
    category_ok = []
    date_ok = []
    ms_bill_ok = []
    ms_bill_amounts = []
    ms_bill_counts = {}
    dep_pos = []   # (amount, date)
    dep_neg = []   # amounts (negative)
    dep_other_bad = []

    for ev in bill_events:
        d = _d(ev.get("date"))
        date_ok.append(d is not None and d <= as_of)
        for it in _lst(ev.get("items")):
            it = _dct(it)
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Milestone":
                category_ok.append(True)
                ms = it.get("milestone")
                if isinstance(ms, str):
                    ms_bill_counts[ms] = ms_bill_counts.get(ms, 0) + 1
                ok = False
                if (isinstance(ms, str) and ms in MILESTONES and amt is not None
                        and d is not None and ms in accepted):
                    price, eff = MILESTONES[ms]
                    acc = accepted[ms]
                    ok = (amt == price and acc <= d and d <= as_of
                          and acc >= eff)
                ms_bill_ok.append(ok)
                ms_bill_amounts.append(z3.IntVal(amt if amt is not None else 0))
            elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_MISC_COMPONENTS:
                category_ok.append(True)
                if amt is None:
                    dep_other_bad.append(True)
                elif amt > 0:
                    dep_pos.append((amt, d))
                elif amt < 0:
                    dep_neg.append(amt)
            else:
                category_ok.append(False)

    inv.append(("billing_categories_allowed",
                z3.BoolVal(all(category_ok))))
    inv.append(("billing_event_dates_valid",
                z3.BoolVal(all(date_ok))))
    inv.append(("milestone_billing_accepted_and_priced",
                z3.BoolVal(all(ms_bill_ok) and not dep_other_bad)))
    inv.append(("milestone_billed_once",
                z3.BoolVal(all(c <= 1 for c in ms_bill_counts.values()))))

    billed_expr = _zsum(ms_bill_amounts)
    inv.append(("milestone_billing_within_fee",
                billed_expr <= z3.IntVal(fee_at_asof)))

    # Deposit: invoiced once on the Agreement Date, credited against
    # milestone invoices in acceptance order until used up.
    dep_invoice_ok = (len(dep_pos) <= 1
                      and all(a == DEPOSIT_AMOUNT and d == DEPOSIT_DATE
                              for (a, d) in dep_pos))
    inv.append(("deposit_invoice_once_at_agreement",
                z3.BoolVal(dep_invoice_ok)))

    credits_expr = _zsum([z3.IntVal(-a) for a in dep_neg])
    expected_credit = z3.If(billed_expr <= z3.IntVal(DEPOSIT_AMOUNT),
                            billed_expr, z3.IntVal(DEPOSIT_AMOUNT))
    inv.append(("deposit_credits_follow_milestones",
                credits_expr == expected_credit))

    # ---- Recognition ----
    by_id = {}
    for l in rec_lines:
        lid = l.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = l

    src_ok = []
    rec_static = []
    ms_net = {}          # milestone -> list of z3 amounts
    reversal_counts = {}
    rec_amounts = []

    for l in rec_lines:
        src = _dct(l.get("source"))
        typ = src.get("type")
        amt = _i(l.get("amount"))
        period = l.get("period")
        rec_amounts.append(z3.IntVal(amt if amt is not None else 0))

        if typ == "milestone":
            src_ok.append(True)
            ms = src.get("milestone")
            ok = False
            if isinstance(ms, str) and ms in MILESTONES and ms in accepted and amt is not None:
                price, eff = MILESTONES[ms]
                acc = accepted[ms]
                ok = (amt == price and acc >= eff
                      and isinstance(period, str) and period == _month_str(acc))
            rec_static.append(ok)
            if isinstance(ms, str):
                ms_net.setdefault(ms, []).append(z3.IntVal(amt if amt is not None else 0))
        elif typ == "reversal":
            src_ok.append(True)
            orig_id = src.get("reverses")
            orig = by_id.get(orig_id) if isinstance(orig_id, str) else None
            ok = False
            if orig is not None and orig is not l:
                orig_src = _dct(orig.get("source"))
                orig_amt = _i(orig.get("amount"))
                orig_ms = orig_src.get("milestone")
                reason = src.get("reason")
                p_ym = _ym(period)
                if (orig_src.get("type") == "milestone" and orig_amt is not None
                        and amt is not None and amt == -orig_amt
                        and isinstance(reason, str) and reason.strip() != ""
                        and p_ym is not None and p_ym <= as_of_ym
                        and isinstance(orig_ms, str)):
                    ok = True
                    reversal_counts[orig_id] = reversal_counts.get(orig_id, 0) + 1
                    ms_net.setdefault(orig_ms, []).append(z3.IntVal(amt))
            rec_static.append(ok)
        else:
            src_ok.append(False)

    inv.append(("recognition_sources_allowed", z3.BoolVal(all(src_ok))))
    inv.append(("milestone_recognition_on_acceptance",
                z3.BoolVal(all(rec_static))))
    inv.append(("reversals_explicit_and_supported",
                z3.BoolVal(all(c <= 1 for c in reversal_counts.values()))))

    net_checks = []
    for ms, (price, _eff) in MILESTONES.items():
        net = _zsum(ms_net.get(ms, []))
        net_checks.append(z3.Or(net == z3.IntVal(0), net == z3.IntVal(price)))
    inv.append(("milestone_recognized_net_once", _conj(net_checks)))

    inv.append(("recognition_within_fee",
                _zsum(rec_amounts) <= z3.IntVal(fee_at_asof)))

    return {"invariants": inv, "unknown": []}
