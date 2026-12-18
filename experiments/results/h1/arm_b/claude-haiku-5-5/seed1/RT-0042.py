import z3
import datetime as _dt

# ---- Contract constants (Retainer Services Agreement, no change orders on file) ----
RETAINER_FEE = 700000            # $7,000 per month, in cents
INCLUDED_Q = 160                 # 40 hours per month, in quarter-hours
CARRY_CAP_Q = 160                # carried-forward balance never exceeds 40 hours
RATE = 17500                     # $175 per hour, in cents
TERM_START = _dt.date(2026, 4, 1)
TERM_END = _dt.date(2026, 9, 30)
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
# (quarter end date, months in quarter); final month of quarter earns the true-up
QUARTERS = [
    ("2026-06-30", ["2026-04", "2026-05", "2026-06"]),
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"]),
]
RETAINER_CATEGORY = "Miscellaneous Adjustment"
PERMITTED_COMPONENTS = {"retainer_fee", "true_up"}
PERMITTED_SOURCES = {"retainer_fee", "true_up", "reversal"}


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _ii(x, default=0):
    try:
        return int(x)
    except Exception:
        return default


def _month_of(d):
    return "%04d-%02d" % (d.year, d.month)


def _mstart(m):
    y, mo = m.split("-")
    return _dt.date(int(y), int(mo), 1)


def _ok(b):
    return z3.BoolVal(bool(b))


def _S(xs):
    xs = [z3.IntVal(int(x)) for x in xs]
    return z3.Sum(xs) if xs else z3.IntVal(0)


def _and(lst):
    lst = list(lst) if lst else []
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    unknown = []

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", _ok(False))],
                "unknown": ["action as_of date is missing or invalid"]}

    post = action.get("post") or {}
    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- Hours used per month (approved, billable, dated in term and on/before as_of) ----
    hours = {m: 0 for m in MONTHS}
    pending = False
    horizon = min(as_of, TERM_END)
    for tc in history.get("timecards") or []:
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        status = tc.get("status")
        billable = bool(tc.get("billable"))
        hq_list = tc.get("hours_q") or []
        for i, hq in enumerate(hq_list[:7]):
            d = ws + _dt.timedelta(days=i)
            if d < TERM_START or d > horizon:
                continue
            h = _ii(hq)
            if not billable:
                continue
            if status == "Approved":
                hours[_month_of(d)] += h
            elif status in ("Saved", "Submitted") and h > 0:
                pending = True

    # ---- Carry-forward and overage per month, summed per quarter ----
    carry = 0
    over_q = [0, 0]
    for m in MONTHS:
        qi = 0 if m in QUARTERS[0][1] else 1
        avail = INCLUDED_Q + carry
        used = hours[m]
        over = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))
        over_q[qi] += over

    # Entitlements
    expected_ret_months = [m for m in MONTHS if _mstart(m) <= as_of]
    quarter_ended = [_d(qe) <= as_of for qe, _ in QUARTERS]
    known_qends = {qe for qe, _ in QUARTERS}

    # ---- Gather billing items ----
    ret_items, tu_items, other_items = [], [], []
    for ev in events:
        ed = _d(ev.get("date"))
        for it in ev.get("items") or []:
            cat = it.get("category")
            comp = it.get("component")
            if cat == RETAINER_CATEGORY and comp == "retainer_fee":
                ret_items.append((ed, it))
            elif cat == RETAINER_CATEGORY and comp == "true_up":
                tu_items.append((ed, it))
            else:
                other_items.append(it)

    inv = []

    # 1. Only retainer and true-up billing items are permitted
    inv.append(("billing_items_permitted", _ok(len(other_items) == 0)))

    # 2. Unique ids
    bids = [ev.get("id") for ev in events]
    inv.append(("unique_billing_event_ids", _ok(len(set(bids)) == len(bids))))
    rids = [r.get("id") for r in recs]
    inv.append(("unique_recognition_ids", _ok(len(set(rids)) == len(rids))))

    # 3. Retainer invoices: exactly one per term month up to as_of, dated the 1st, $7,000
    inv.append(("retainer_billing_in_term",
                _ok(all(it.get("month") in MONTHS for _, it in ret_items))))
    ret_terms = []
    for m in MONTHS:
        its = [(d, it) for d, it in ret_items if it.get("month") == m]
        amts = [_ii(it.get("amount")) for _, it in its]
        if m in expected_ret_months:
            date_ok = all(d == _mstart(m) for d, _ in its)
            ret_terms.append(z3.And(
                z3.IntVal(len(its)) == z3.IntVal(1),
                _S(amts) == z3.IntVal(RETAINER_FEE),
                _ok(date_ok)))
        else:
            ret_terms.append(z3.IntVal(len(its)) == z3.IntVal(0))
    inv.append(("retainer_billed_once_per_month", _and(ret_terms)))

    # 4. True-up invoices: match computed overage per quarter, dated on quarter end
    tu_known = all(it.get("quarter_end") in known_qends for _, it in tu_items)
    inv.append(("trueup_quarter_known", _ok(tu_known)))
    tu_terms = []
    for qi, (qe, _) in enumerate(QUARTERS):
        qd = _d(qe)
        its = [(d, it) for d, it in tu_items if it.get("quarter_end") == qe]
        if quarter_ended[qi]:
            expected_amt = over_q[qi] * RATE // 4
            per_item = all(
                _ii(it.get("rate")) == RATE
                and _ii(it.get("amount")) * 4 == _ii(it.get("hours_q")) * RATE
                and d == qd
                for d, it in its)
            tu_terms.append(z3.And(
                _S([_ii(it.get("hours_q")) for _, it in its]) == z3.IntVal(over_q[qi]),
                _S([_ii(it.get("amount")) for _, it in its]) == z3.IntVal(expected_amt),
                _ok(per_item)))
        else:
            tu_terms.append(z3.IntVal(len(its)) == z3.IntVal(0))
    inv.append(("trueup_billing_matches_overage", _and(tu_terms)))

    # ---- Recognition ----
    by_id = {}
    for r in recs:
        if r.get("id") is not None:
            by_id.setdefault(r.get("id"), r)

    def _key(line, depth=0):
        src = line.get("source") or {}
        st = src.get("type")
        if st == "retainer_fee":
            return ("ret", src.get("month"))
        if st == "true_up":
            return ("tu", src.get("quarter_end"))
        if st == "reversal" and depth < 8:
            ref = by_id.get(src.get("reverses"))
            if ref is None:
                return None
            return _key(ref, depth + 1)
        return None

    # 5. Sources permitted; reversals reference an existing line and carry a reason
    src_ok = True
    for r in recs:
        src = r.get("source") or {}
        st = src.get("type")
        if st not in PERMITTED_SOURCES:
            src_ok = False
            continue
        if st == "reversal":
            ref = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if ref is None or not isinstance(reason, str) or not reason.strip():
                src_ok = False
            if _ii(r.get("amount")) >= 0:
                src_ok = False
            if _key(r) is None:
                src_ok = False
    inv.append(("recognition_sources_permitted", _ok(src_ok)))

    # 6. Periods: retainer lines in their month; true-up lines in final month of quarter
    per_ok = True
    for r in recs:
        src = r.get("source") or {}
        st = src.get("type")
        if st == "retainer_fee":
            if r.get("period") != src.get("month"):
                per_ok = False
        elif st == "true_up":
            qe = src.get("quarter_end")
            match = [m for q, m in QUARTERS if q == qe]
            if not match or r.get("period") != match[0][-1]:
                per_ok = False
    inv.append(("recognition_periods_match_earning", _ok(per_ok)))

    # Net recognition per key (reversals net against the line they reverse)
    net = {}
    for r in recs:
        k = _key(r)
        if k is None:
            continue
        net.setdefault(k, []).append(_ii(r.get("amount")))

    # 7. Retainer recognition: $7,000 per month earned, nothing else
    ret_rec = []
    for m in MONTHS:
        exp = RETAINER_FEE if m in expected_ret_months else 0
        ret_rec.append(_S(net.get(("ret", m), [])) == z3.IntVal(exp))
    stray_ret = [k for k in net if k[0] == "ret" and k[1] not in MONTHS]
    for k in stray_ret:
        ret_rec.append(_S(net[k]) == z3.IntVal(0))
    inv.append(("retainer_recognition_matches_earning", _and(ret_rec)))

    # 8. True-up recognition: quarter overage, only after quarter end
    tu_rec = []
    for qi, (qe, _) in enumerate(QUARTERS):
        exp = over_q[qi] * RATE // 4 if quarter_ended[qi] else 0
        tu_rec.append(_S(net.get(("tu", qe), [])) == z3.IntVal(exp))
    stray_tu = [k for k in net if k[0] == "tu" and k[1] not in known_qends]
    for k in stray_tu:
        tu_rec.append(_S(net[k]) == z3.IntVal(0))
    inv.append(("trueup_recognition_matches_overage", _and(tu_rec)))

    # ---- Judgment left open ----
    if pending:
        unknown.append("Saved or Submitted billable timecard hours fall in the term up to as_of; "
                       "approval may change monthly overage and the true-up")

    return {"invariants": inv, "unknown": unknown}
