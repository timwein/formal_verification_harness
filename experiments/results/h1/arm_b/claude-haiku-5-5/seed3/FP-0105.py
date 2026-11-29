import datetime
import z3

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Fixed Fee), ERP Financials Migration
# Amounts in integer cents.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)
CO1_EFFECTIVE = datetime.date(2025, 9, 26)   # adds M7
CO2_EFFECTIVE = datetime.date(2025, 12, 29)  # changes target dates only; no fee effect

# milestone -> (amount in cents, date from which it is part of the fee)
MILESTONES = {
    "M1": (8400000, AGREEMENT_DATE),
    "M2": (8400000, AGREEMENT_DATE),
    "M3": (8400000, AGREEMENT_DATE),
    "M4": (8400000, AGREEMENT_DATE),
    "M5": (5600000, AGREEMENT_DATE),
    "M6": (14000000, AGREEMENT_DATE),
    "M7": (5200000, CO1_EFFECTIVE),
}

# Only milestone billing and milestone recognition (plus explicit reversals of
# those) are provided for by this contract. No timecard, retainer, true-up,
# minimum top-up, holdback, deposit or descope mechanism exists.
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _pdate(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _fee_at(d):
    return sum(amt for amt, eff in MILESTONES.values() if d >= eff)


def _earliest_approval(history, m, asof):
    dates = []
    for a in (history or {}).get("approvals") or []:
        if not isinstance(a, dict) or a.get("milestone") != m:
            continue
        d = _pdate(a.get("actual_date"))
        if d is not None and d <= asof:
            dates.append(d)
    return min(dates) if dates else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    asof = _pdate(action.get("as_of"))
    post = action.get("post") or {}

    if asof is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))],
                "unknown": []}

    old_bill = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)]
    old_rec = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    raw_new_bill = post.get("billing_events") or []
    raw_new_rec = post.get("recognition") or []
    new_bill = [b for b in raw_new_bill if isinstance(b, dict)]
    new_rec = [r for r in raw_new_rec if isinstance(r, dict)]

    shape_ok = (len(new_bill) == len(raw_new_bill) and len(new_rec) == len(raw_new_rec))

    def items_of(events):
        out, bad = [], False
        for b in events:
            its = b.get("items") or []
            if not isinstance(its, list):
                bad = True
                continue
            for it in its:
                if isinstance(it, dict):
                    out.append(it)
                else:
                    bad = True
        return out, bad

    old_items, _ = items_of(old_bill)
    new_items, new_items_bad = items_of(new_bill)
    shape_ok = shape_ok and not new_items_bad

    # ---- kinds of entry -------------------------------------------------
    kinds_ok = shape_ok
    for it in new_items:
        if it.get("category") not in ALLOWED_BILLING_CATEGORIES:
            kinds_ok = False
    for r in new_rec:
        src = r.get("source")
        if not isinstance(src, dict) or src.get("type") not in ALLOWED_RECOGNITION_SOURCES:
            kinds_ok = False

    # ---- identifiers -----------------------------------------------------
    old_bids = {b.get("id") for b in old_bill}
    old_rids = {r.get("id") for r in old_rec}
    new_bids = [b.get("id") for b in new_bill]
    new_rids = [r.get("id") for r in new_rec]
    ids_ok = (len(set(new_bids)) == len(new_bids) and len(set(new_rids)) == len(new_rids)
              and not (set(new_bids) & old_bids) and not (set(new_rids) & old_rids)
              and None not in new_bids and None not in new_rids)

    # ---- billing dates ---------------------------------------------------
    bill_dates_ok = True
    for b in new_bill:
        d = _pdate(b.get("date"))
        if d is None or d > asof:
            bill_dates_ok = False

    # ---- milestone billing -----------------------------------------------
    old_billed_count = {}
    for it in old_items:
        if it.get("category") == "Milestone":
            m = it.get("milestone")
            old_billed_count[m] = old_billed_count.get(m, 0) + 1
    new_billed_count = {}
    bill_ms_ok = True
    for it in new_items:
        if it.get("category") != "Milestone":
            continue
        m = it.get("milestone")
        if m not in MILESTONES:
            bill_ms_ok = False
            continue
        amt = _int(it.get("amount"))
        if amt is None or amt != MILESTONES[m][0]:
            bill_ms_ok = False
        if _earliest_approval(history, m, asof) is None:
            bill_ms_ok = False   # payable only once accepted in writing
        if MILESTONES[m][1] > asof:
            bill_ms_ok = False
        new_billed_count[m] = new_billed_count.get(m, 0) + 1
    for m, c in new_billed_count.items():
        if c != 1 or old_billed_count.get(m, 0) != 0:
            bill_ms_ok = False

    # ---- milestone recognition -------------------------------------------
    old_rec_ms_count = {}
    for r in old_rec:
        s = r.get("source") or {}
        if isinstance(s, dict) and s.get("type") == "milestone":
            m = s.get("milestone")
            old_rec_ms_count[m] = old_rec_ms_count.get(m, 0) + 1
    new_rec_ms_count = {}
    rec_ms_ok = True
    for r in new_rec:
        s = r.get("source") or {}
        if not isinstance(s, dict) or s.get("type") != "milestone":
            continue
        m = s.get("milestone")
        if m not in MILESTONES:
            rec_ms_ok = False
            continue
        amt = _int(r.get("amount"))
        if amt is None or amt != MILESTONES[m][0]:
            rec_ms_ok = False
        appr = _earliest_approval(history, m, asof)
        if appr is None or appr < MILESTONES[m][1]:
            rec_ms_ok = False
        elif r.get("period") != _month(appr):
            rec_ms_ok = False   # revenue in the month the milestone was earned
        new_rec_ms_count[m] = new_rec_ms_count.get(m, 0) + 1
    for m, c in new_rec_ms_count.items():
        if c != 1 or old_rec_ms_count.get(m, 0) != 0:
            rec_ms_ok = False

    # ---- reversals -------------------------------------------------------
    old_rec_by_id = {r.get("id"): r for r in old_rec}
    all_rev = [r for r in old_rec + new_rec
               if isinstance(r.get("source"), dict) and r["source"].get("type") == "reversal"]
    rev_ok = True
    asof_month = _month(asof)
    for r in new_rec:
        s = r.get("source") or {}
        if not isinstance(s, dict) or s.get("type") != "reversal":
            continue
        amt = _int(r.get("amount"))
        if amt is None or amt >= 0:
            rev_ok = False
        target_id = s.get("reverses")
        orig = old_rec_by_id.get(target_id)
        if orig is None:
            rev_ok = False
            continue
        osrc = orig.get("source") or {}
        if not isinstance(osrc, dict) or osrc.get("type") != "milestone":
            rev_ok = False
        reason = s.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            rev_ok = False
        if r.get("period") != asof_month:
            rev_ok = False
        orig_amt = _int(orig.get("amount"))
        if orig_amt is None:
            rev_ok = False
            continue
        reversed_sum = 0
        for x in all_rev:
            xs = x.get("source") or {}
            if xs.get("reverses") == target_id:
                xa = _int(x.get("amount"))
                reversed_sum += xa if xa is not None else 0
        if orig_amt + reversed_sum < 0:
            rev_ok = False

    # ---- periods of new non-reversal lines are not in the future ----------
    period_ok = True
    for r in new_rec:
        p = r.get("period")
        if not isinstance(p, str) or len(p) != 7:
            period_ok = False
            continue
        if p > asof_month:
            period_ok = False

    # ---- cumulative figures (z3) -----------------------------------------
    all_bill_items = old_items + new_items
    bill_amounts = [_int(it.get("amount")) for it in all_bill_items]
    bill_amounts = [a for a in bill_amounts if a is not None]
    billed_total = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in bill_amounts])

    all_rec = old_rec + new_rec
    rec_amounts = [_int(r.get("amount")) for r in all_rec]
    rec_amounts = [a for a in rec_amounts if a is not None]
    rec_total = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in rec_amounts])

    ms_rec_amounts = []
    for r in all_rec:
        s = r.get("source") or {}
        if isinstance(s, dict) and s.get("type") == "milestone":
            a = _int(r.get("amount"))
            if a is not None:
                ms_rec_amounts.append(a)
    ms_rec_total = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in ms_rec_amounts])

    ms_bill_amounts = [_int(it.get("amount")) for it in all_bill_items
                       if it.get("category") == "Milestone"]
    ms_bill_amounts = [a for a in ms_bill_amounts if a is not None]
    ms_bill_total = z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in ms_bill_amounts])

    approved_value = 0
    for m, (amt, eff) in MILESTONES.items():
        if eff <= asof and _earliest_approval(history, m, asof) is not None:
            approved_value += amt
    approved_total = z3.IntVal(approved_value)
    fee = z3.IntVal(_fee_at(asof))

    invariants = [
        ("well-formed new entries", z3.BoolVal(shape_ok)),
        ("only contract-provided entry kinds", z3.BoolVal(kinds_ok)),
        ("unique entry identifiers", z3.BoolVal(ids_ok)),
        ("billing dated on or before as_of", z3.BoolVal(bill_dates_ok)),
        ("milestone billed at schedule amount, once, after written acceptance",
         z3.BoolVal(bill_ms_ok)),
        ("milestone recognised at schedule amount, once, after acceptance, in acceptance month",
         z3.BoolVal(rec_ms_ok)),
        ("reversals explicit, reference a milestone line, reason given, not over-reversed, in as_of period",
         z3.BoolVal(rev_ok)),
        ("recognition periods not after as_of month", z3.BoolVal(period_ok)),
        ("cumulative billing within fixed fee in effect at as_of",
         billed_total <= fee),
        ("cumulative recognition within fixed fee in effect at as_of",
         rec_total <= fee),
        ("cumulative recognition not negative", rec_total >= z3.IntVal(0)),
        ("recognised milestone value within accepted milestones",
         ms_rec_total <= approved_total),
        ("billed milestone value within accepted milestones",
         ms_bill_total <= approved_total),
    ]

    return {"invariants": invariants, "unknown": []}
