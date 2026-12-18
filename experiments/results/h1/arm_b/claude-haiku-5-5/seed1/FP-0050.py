import datetime
import z3

FIXED_FEE = 39600000  # $396,000.00 in cents
MILESTONE_FEES = {
    "M1": 10800000,  # $108,000
    "M2": 9000000,   # $90,000
    "M3": 9000000,   # $90,000
    "M4": 10800000,  # $108,000
}
ALLOWED_BILLING = {"Milestone"}
ALLOWED_RECOGNITION = {"milestone", "reversal"}


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    if not isinstance(x, list):
        return []
    return [i for i in x if isinstance(i, dict)]


def _date(s):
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
        y, m = s.split("-")
        y, m = int(y), int(m)
        if 1 <= m <= 12:
            return (y, m)
    except Exception:
        pass
    return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _conj(items):
    items = list(items)
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def _sum(vals):
    vals = list(vals)
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    as_of_ok = as_of is not None
    if not as_of_ok:
        as_of = datetime.date(1, 1, 1)
    as_of_ym = (as_of.year, as_of.month)

    # Earliest written acceptance of each milestone, dated on or before as_of.
    approvals = {}
    for a in _list(history.get("approvals")):
        d = _date(a.get("actual_date"))
        m = a.get("milestone")
        if d is not None and d <= as_of and isinstance(m, str):
            if m not in approvals or d < approvals[m]:
                approvals[m] = d

    # ---------- Billing ----------
    events = [(e, False) for e in _list(ledger.get("billing_events"))] + \
             [(e, True) for e in _list(post.get("billing_events"))]

    event_dates_ok = []
    bill_rows = []
    for ev, _is_new in events:
        d = _date(ev.get("date"))
        event_dates_ok.append(d is not None and d <= as_of)
        for it in _list(ev.get("items")):
            bill_rows.append({
                "cat": it.get("category"),
                "m": it.get("milestone"),
                "amt": _int(it.get("amount")),
                "date": d,
            })

    invariants = []
    invariants.append(("as_of_is_valid", z3.BoolVal(as_of_ok)))
    invariants.append((
        "billing_event_dated_on_or_before_as_of",
        _conj(z3.BoolVal(x) for x in event_dates_ok),
    ))
    invariants.append((
        "billing_categories_allowed_by_contract",
        _conj(z3.BoolVal(r["cat"] in ALLOWED_BILLING) for r in bill_rows),
    ))

    fee_terms = []
    for r in bill_rows:
        if r["cat"] == "Milestone":
            fee = MILESTONE_FEES.get(r["m"])
            ok = fee is not None and r["amt"] is not None
            fee_terms.append(z3.And(
                z3.BoolVal(ok),
                z3.IntVal(r["amt"] or 0) == z3.IntVal(fee or 0),
            ))
    invariants.append(("milestone_billed_at_full_fee", _conj(fee_terms)))

    once = []
    for m in MILESTONE_FEES:
        c = sum(1 for r in bill_rows if r["cat"] == "Milestone" and r["m"] == m)
        once.append(z3.IntVal(c) <= 1)
    invariants.append(("milestone_billed_at_most_once", _conj(once)))

    after_acc = []
    for r in bill_rows:
        if r["cat"] == "Milestone":
            m = r["m"]
            ok = (m in approvals and r["date"] is not None and approvals[m] <= r["date"])
            after_acc.append(z3.BoolVal(ok))
    invariants.append(("milestone_billed_only_after_written_acceptance", _conj(after_acc)))

    invariants.append((
        "billing_amounts_are_integers",
        _conj(z3.BoolVal(r["amt"] is not None) for r in bill_rows),
    ))
    bill_amts = [z3.IntVal(r["amt"]) for r in bill_rows if r["amt"] is not None]
    invariants.append(("billing_total_within_fixed_fee", _sum(bill_amts) <= FIXED_FEE))

    # ---------- Recognition ----------
    rec_lines = _list(ledger.get("recognition")) + _list(post.get("recognition"))
    rec_rows = []
    for line in rec_lines:
        src = _dict(line.get("source"))
        rec_rows.append({
            "id": line.get("id"),
            "period": _ym(line.get("period")),
            "amt": _int(line.get("amount")),
            "type": src.get("type"),
            "m": src.get("milestone"),
            "reverses": src.get("reverses"),
            "reason": src.get("reason"),
        })

    invariants.append((
        "recognition_amounts_are_integers",
        _conj(z3.BoolVal(r["amt"] is not None) for r in rec_rows),
    ))
    invariants.append((
        "recognition_sources_allowed_by_contract",
        _conj(z3.BoolVal(r["type"] in ALLOWED_RECOGNITION) for r in rec_rows),
    ))
    ids = [r["id"] for r in rec_rows]
    invariants.append((
        "recognition_line_ids_unique",
        z3.BoolVal(len(ids) == len(set(map(repr, ids)))),
    ))
    invariants.append((
        "recognition_periods_valid_and_not_future",
        _conj(z3.BoolVal(r["period"] is not None and r["period"] <= as_of_ym) for r in rec_rows),
    ))

    ms_terms = []
    for r in rec_rows:
        if r["type"] == "milestone":
            m = r["m"]
            fee = MILESTONE_FEES.get(m)
            acc = approvals.get(m)
            ok = (fee is not None and acc is not None and r["period"] is not None
                  and (acc.year, acc.month) <= r["period"])
            ms_terms.append(z3.And(
                z3.BoolVal(ok),
                z3.IntVal(r["amt"] or 0) == z3.IntVal(fee or 0),
            ))
    invariants.append(("milestone_recognised_at_full_fee_on_acceptance", _conj(ms_terms)))

    ms_once = []
    for m in MILESTONE_FEES:
        c = sum(1 for r in rec_rows if r["type"] == "milestone" and r["m"] == m)
        ms_once.append(z3.IntVal(c) <= 1)
    invariants.append(("milestone_recognised_at_most_once", _conj(ms_once)))

    ms_by_id = {}
    for r in rec_rows:
        if r["type"] == "milestone" and r["id"] is not None:
            ms_by_id[r["id"]] = r

    rev_terms = []
    rev_rows = [r for r in rec_rows if r["type"] == "reversal"]
    for r in rev_rows:
        orig = ms_by_id.get(r["reverses"])
        ok = (orig is not None and isinstance(r["reason"], str)
              and r["reason"].strip() != "" and r["amt"] is not None
              and orig["amt"] is not None)
        rev_terms.append(z3.And(
            z3.BoolVal(ok),
            z3.IntVal(r["amt"] or 0) == z3.IntVal(-(orig["amt"] or 0) if orig else 0),
        ))
    invariants.append(("reversal_explicit_supported_and_equal_to_original", _conj(rev_terms)))

    rev_once = []
    for line_id in ms_by_id:
        c = sum(1 for r in rev_rows if r["reverses"] == line_id)
        rev_once.append(z3.IntVal(c) <= 1)
    invariants.append(("milestone_line_reversed_at_most_once", _conj(rev_once)))

    net_terms = []
    for m, fee in MILESTONE_FEES.items():
        parts = [z3.IntVal(r["amt"]) for r in rec_rows
                 if r["type"] == "milestone" and r["m"] == m and r["amt"] is not None]
        for r in rev_rows:
            orig = ms_by_id.get(r["reverses"])
            if orig is not None and orig["m"] == m and r["amt"] is not None:
                parts.append(z3.IntVal(r["amt"]))
        net = _sum(parts)
        net_terms.append(z3.And(net >= 0, net <= fee))
    invariants.append(("net_milestone_recognition_between_zero_and_fee", _conj(net_terms)))

    rec_amts = [z3.IntVal(r["amt"]) for r in rec_rows if r["amt"] is not None]
    invariants.append(("recognition_total_within_fixed_fee", _sum(rec_amts) <= FIXED_FEE))

    return {"invariants": invariants, "unknown": []}
