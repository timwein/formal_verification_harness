import z3

# Fixed-fee Statement of Work, Larkspur / Sablewood. Amounts in integer cents.
# No Change Orders are on record, so the SOW terms below apply unchanged.
FIXED_FEE = 39600000  # $396,000

MILESTONE_AMOUNT = {
    "M1": 10800000,  # $108,000
    "M2": 9000000,   # $90,000
    "M3": 9000000,   # $90,000
    "M4": 10800000,  # $108,000
}

# Only milestone acceptance, in writing, creates billing and revenue under this SOW.
ALLOWED_BILLING_CATEGORY = "Milestone"
ALLOWED_RECOGNITION_SOURCE = "milestone"
REVERSAL_SOURCE = "reversal"


def _lst(x):
    return x if isinstance(x, list) else []


def _int(x):
    try:
        if isinstance(x, bool):
            return 0
        return int(x)
    except Exception:
        return 0


def _str(x):
    return x if isinstance(x, str) else ""


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _str(action.get("as_of"))
    as_of_month = as_of[:7]

    l_b = [e for e in _lst(ledger.get("billing_events"))]
    l_r = [r for r in _lst(ledger.get("recognition"))]
    p_b = [e for e in _lst(post.get("billing_events"))]
    p_r = [r for r in _lst(post.get("recognition"))]
    all_b = l_b + p_b
    all_r = l_r + p_r

    # Acceptance in writing on or before as_of, earliest date per milestone.
    approved = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _str(a.get("actual_date"))
        if m in MILESTONE_AMOUNT and d and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    # ---- Billing events ----
    bad_bill_items = 0
    late_events = 0
    bill_ids = []
    bill_total = 0
    bill_by_m = {m: [] for m in MILESTONE_AMOUNT}
    for be in all_b:
        if not isinstance(be, dict):
            bad_bill_items += 1
            continue
        bill_ids.append(_str(be.get("id")))
        d = _str(be.get("date"))
        if not d or d > as_of:
            late_events += 1
        for it in _lst(be.get("items")):
            if not isinstance(it, dict):
                bad_bill_items += 1
                continue
            bill_total += _int(it.get("amount"))
            if (it.get("category") == ALLOWED_BILLING_CATEGORY
                    and it.get("milestone") in MILESTONE_AMOUNT):
                bill_by_m[it["milestone"]].append(_int(it.get("amount")))
            else:
                # Timecard, retainer, true-up, holdback, deposit, top-up, descope: not in this SOW.
                bad_bill_items += 1

    # ---- Recognition lines ----
    bad_rec_lines = 0
    rec_ids = []
    rec_total = 0
    ms_lines = {m: [] for m in MILESTONE_AMOUNT}
    reversals = []
    for r in all_r:
        if not isinstance(r, dict):
            bad_rec_lines += 1
            continue
        rec_ids.append(_str(r.get("id")))
        rec_total += _int(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        if typ == ALLOWED_RECOGNITION_SOURCE and src.get("milestone") in MILESTONE_AMOUNT:
            ms_lines[src["milestone"]].append(r)
        elif typ == REVERSAL_SOURCE:
            reversals.append(r)
        else:
            bad_rec_lines += 1

    dup_count = (len(bill_ids) - len(set(bill_ids))) + (len(rec_ids) - len(set(rec_ids)))

    # Reversals: must undo an existing ledger milestone line exactly, once, with a reason.
    ledger_by_id = {}
    for r in l_r:
        if isinstance(r, dict) and r.get("id") is not None:
            ledger_by_id[_str(r.get("id"))] = r
    ref_count = {}
    for rv in reversals:
        src = rv.get("source") if isinstance(rv.get("source"), dict) else {}
        ref = _str(src.get("reverses"))
        ref_count[ref] = ref_count.get(ref, 0) + 1

    rev_bad = 0
    reversed_net = {m: 0 for m in MILESTONE_AMOUNT}
    for rv in reversals:
        src = rv.get("source") if isinstance(rv.get("source"), dict) else {}
        ref = _str(src.get("reverses"))
        orig = ledger_by_id.get(ref)
        ok = True
        if orig is None:
            ok = False
        else:
            osrc = orig.get("source") if isinstance(orig.get("source"), dict) else {}
            if osrc.get("type") != ALLOWED_RECOGNITION_SOURCE or osrc.get("milestone") not in MILESTONE_AMOUNT:
                ok = False
            else:
                if _int(rv.get("amount")) != -_int(orig.get("amount")):
                    ok = False
                if ref_count.get(ref, 0) != 1:
                    ok = False
                p_orig = _str(orig.get("period"))
                p_rev = _str(rv.get("period"))
                if not (p_orig and p_rev and p_orig <= p_rev <= as_of_month):
                    ok = False
                if not _str(src.get("reason")).strip():
                    ok = False
                reversed_net[osrc["milestone"]] += _int(rv.get("amount"))
        if not ok:
            rev_bad += 1

    invariants = []
    unknown = []

    invariants.append(("only contract-permitted billing and recognition kinds",
                       z3.IntVal(bad_bill_items + bad_rec_lines) == z3.IntVal(0)))
    invariants.append(("billing events dated on or before as_of",
                       z3.IntVal(late_events) == z3.IntVal(0)))
    invariants.append(("billing and recognition ids are unique",
                       z3.IntVal(dup_count) == z3.IntVal(0)))
    invariants.append(("reversals undo an existing milestone line exactly once, with reason, in a valid period",
                       z3.IntVal(rev_bad) == z3.IntVal(0)))

    for m, amt in MILESTONE_AMOUNT.items():
        bl = bill_by_m[m]
        billed = sum(bl)
        b_count = len(bl)
        is_appr = m in approved
        invariants.append((f"{m} billed at most once for exactly its accepted amount",
                           z3.And(z3.IntVal(b_count) <= z3.IntVal(1),
                                  z3.Or(z3.IntVal(billed) == z3.IntVal(0),
                                        z3.IntVal(billed) == z3.IntVal(amt)))))
        invariants.append((f"{m} billed only after written acceptance",
                           z3.Or(z3.IntVal(billed) == z3.IntVal(0),
                                 z3.BoolVal(is_appr))))

        lines = ms_lines[m]
        net = sum(_int(r.get("amount")) for r in lines) + reversed_net[m]
        l_count = len(lines)
        if is_appr:
            appr_month = approved[m][:7]
            period_ok = all(_str(r.get("period")) == appr_month for r in lines)
        else:
            period_ok = (l_count == 0)
        amounts_ok = all(_int(r.get("amount")) == amt for r in lines)
        invariants.append((f"{m} recognised at most once, at its accepted amount, after acceptance, in acceptance month",
                           z3.And(z3.IntVal(l_count) <= z3.IntVal(1),
                                  z3.Or(z3.IntVal(net) == z3.IntVal(0),
                                        z3.IntVal(net) == z3.IntVal(amt)),
                                  z3.BoolVal(period_ok),
                                  z3.BoolVal(amounts_ok),
                                  z3.Or(z3.IntVal(net) == z3.IntVal(0),
                                        z3.BoolVal(is_appr)))))

    fee = z3.IntVal(FIXED_FEE)
    invariants.append(("cumulative billing within fixed fee",
                       z3.IntVal(bill_total) <= fee))
    invariants.append(("cumulative recognition within fixed fee",
                       z3.IntVal(rec_total) <= fee))

    return {"invariants": invariants, "unknown": unknown}
