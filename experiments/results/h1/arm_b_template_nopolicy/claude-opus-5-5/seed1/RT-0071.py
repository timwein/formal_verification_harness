import z3
import datetime

# ---------------- Contract constants ----------------
TERM_START = datetime.date(2025, 12, 1)
TERM_END_ORIGINAL = datetime.date(2026, 8, 31)
CO1_EFFECTIVE = datetime.date(2026, 6, 1)
TERM_END_CO1 = datetime.date(2026, 11, 30)

MONTHLY_FEE = 560000                 # $5,600 in cents
INCLUDED_Q_PER_MONTH = 160           # 40 hours in quarter-hours
OVERAGE_RATE_ORIGINAL = 17500        # $175/h
OVERAGE_RATE_CO1 = 19000             # $190/h
CARRY_IN_Q = 0                       # unused hours expire; nothing carries forward

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


# ---------------- Helpers ----------------
def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return y * 12 + (m - 1)


def _midx(d):
    return d.year * 12 + (d.month - 1)


def _mfirst(idx):
    return datetime.date(idx // 12, idx % 12 + 1, 1)


def _mlast(idx):
    nxt = idx + 1
    return datetime.date(nxt // 12, nxt % 12 + 1, 1) - datetime.timedelta(days=1)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _ord(d):
    return d.toordinal() if d is not None else None


# ---------------- Main ----------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    unknown = []
    inv = []

    as_of = _date(action.get("as_of"))
    inv.append(("as_of_valid_date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        as_of = TERM_START  # fallback to keep computing safely
    as_of_m = _midx(as_of)

    term_end = TERM_END_CO1 if as_of >= CO1_EFFECTIVE else TERM_END_ORIGINAL
    start_m = _midx(TERM_START)
    end_m = _midx(term_end)
    term_months = list(range(start_m, end_m + 1))

    # Contract quarters
    quarters = []  # (qstart, qend, nmonths, rate)
    m = start_m
    while m <= end_m:
        last = min(m + 2, end_m)
        qs = _mfirst(m)
        qe = _mlast(last)
        rate = OVERAGE_RATE_CO1 if qs >= CO1_EFFECTIVE else OVERAGE_RATE_ORIGINAL
        quarters.append((qs, qe, last - m + 1, rate))
        m += 3
    qend_map = {q[1]: q for q in quarters}

    # Hours used per quarter (approved, billable timecards; dated <= as_of)
    seen_tc = set()
    used = {q[1]: 0 for q in quarters}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid if isinstance(tid, (str, int)) else id(tc))
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(_list(tc.get("hours_q"))[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > term_end:
                continue
            for (qs, qe, n, r) in quarters:
                if qs <= d <= qe:
                    used[qe] += h
                    break

    expected_over_q = {}
    expected_over_amt = {}
    for (qs, qe, n, r) in quarters:
        ov = used[qe] - n * INCLUDED_Q_PER_MONTH - CARRY_IN_Q
        ov = ov if ov > 0 else 0
        expected_over_q[qe] = ov
        expected_over_amt[qe] = ov * r // 4

    # Gather events/lines
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_events = [_dict(e) for e in _list(post.get("billing_events"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]

    # ---- ids unique ----
    led_be_ids = set(e.get("id") for e in led_events if isinstance(e.get("id"), str))
    led_rt_ids = set(r.get("id") for r in led_rec if isinstance(r.get("id"), str))
    ok_ids = True
    seen = set()
    for e in post_events:
        i = e.get("id")
        if not isinstance(i, str) or i in led_be_ids or i in seen:
            ok_ids = False
        else:
            seen.add(i)
    seen = set()
    for r in post_rec:
        i = r.get("id")
        if not isinstance(i, str) or i in led_rt_ids or i in seen:
            ok_ids = False
        else:
            seen.add(i)
    inv.append(("posted_ids_unique", z3.BoolVal(ok_ids)))

    # ---- billing events in post ----
    kind_conds = []
    date_conds = []
    ret_item_conds = []
    tu_item_conds = []
    for e in post_events:
        ed = _date(e.get("date"))
        date_conds.append(z3.And(_le(_ord(TERM_START), _ord(ed)), _le(_ord(ed), _ord(as_of))))
        items = e.get("items")
        if not isinstance(items, list):
            kind_conds.append(z3.BoolVal(False))
            continue
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            comp = it.get("component")
            allowed = cat == "Miscellaneous Adjustment" and comp in ALLOWED_COMPONENTS
            kind_conds.append(z3.BoolVal(allowed))
            if not allowed:
                continue
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                mi = _month(it.get("month"))
                in_term = mi is not None and start_m <= mi <= end_m
                ret_item_conds.append(z3.And(
                    z3.BoolVal(in_term),
                    _le(mi, as_of_m),
                    _eq(amt, MONTHLY_FEE),
                    _eq(_ord(ed), _ord(_mfirst(mi)) if mi is not None else None),
                ))
            else:
                qe = _date(it.get("quarter_end"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                q = qend_map.get(qe) if qe is not None else None
                if q is None:
                    tu_item_conds.append(z3.BoolVal(False))
                    continue
                conds = [
                    _le(_ord(qe), _ord(as_of)),
                    _eq(_ord(ed), _ord(qe)),
                    _eq(rate, q[3]),
                    _eq(hq, expected_over_q[qe]),
                ]
                if hq is not None and rate is not None and amt is not None:
                    conds.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                else:
                    conds.append(z3.BoolVal(False))
                tu_item_conds.append(z3.And(*conds))
    inv.append(("billing_item_kinds_allowed", _all(kind_conds)))
    inv.append(("billing_event_dates_valid", _all(date_conds)))
    inv.append(("retainer_invoice_amount_and_timing", _all(ret_item_conds)))
    inv.append(("true_up_invoice_hours_rate_timing", _all(tu_item_conds)))

    # ---- cumulative billing completeness / duplicates ----
    ret_count = {}
    tu_count = {}
    tu_hours = {}
    tu_amt = {}
    for e in led_events + post_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") != "Miscellaneous Adjustment":
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                mi = _month(it.get("month"))
                ret_count[mi] = ret_count.get(mi, 0) + 1
            elif comp == "true_up":
                qe = _date(it.get("quarter_end"))
                tu_count[qe] = tu_count.get(qe, 0) + 1
                tu_hours[qe] = tu_hours.get(qe, 0) + (_int(it.get("hours_q")) or 0)
                tu_amt[qe] = tu_amt.get(qe, 0) + (_int(it.get("amount")) or 0)
    rb = []
    for mi in term_months:
        if mi <= as_of_m:
            rb.append(_eq(ret_count.get(mi, 0), 1))
    for mi, c in ret_count.items():
        if mi is None or mi not in term_months or mi > as_of_m:
            rb.append(_eq(c, 0))
    inv.append(("retainer_billed_once_each_month", _all(rb)))

    tb = []
    for (qs, qe, n, r) in quarters:
        if qe <= as_of:
            exp = expected_over_q[qe]
            tb.append(_le(tu_count.get(qe, 0), 1))
            tb.append(_eq(tu_hours.get(qe, 0), exp))
            tb.append(_eq(tu_amt.get(qe, 0), expected_over_amt[qe]))
            if exp > 0:
                tb.append(_eq(tu_count.get(qe, 0), 1))
    for qe, c in tu_count.items():
        if qe is None or qe not in qend_map or qe > as_of:
            tb.append(_eq(c, 0))
    inv.append(("true_up_billed_correctly_once", _all(tb)))

    # ---- recognition lines in post ----
    all_rec = led_rec + post_rec
    by_id = {}
    for r in all_rec:
        i = r.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = r

    src_conds = []
    ret_rec_conds = []
    tu_rec_conds = []
    rev_conds = []
    for r in post_rec:
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _int(r.get("amount"))
        per = _month(r.get("period"))
        src_conds.append(z3.And(z3.BoolVal(t in ALLOWED_REC_TYPES),
                                z3.BoolVal(amt is not None),
                                _le(per, as_of_m)))
        if t == "retainer_fee":
            mi = _month(src.get("month"))
            in_term = mi is not None and start_m <= mi <= end_m
            ret_rec_conds.append(z3.And(z3.BoolVal(in_term), _le(mi, per), _le(per, as_of_m),
                                        _le(mi, as_of_m)))
        elif t == "true_up":
            qe = _date(src.get("quarter_end"))
            valid = qe is not None and qe in qend_map and qe <= as_of
            tu_rec_conds.append(z3.And(z3.BoolVal(valid),
                                       _le(_midx(qe) if qe else None, per)))
        elif t == "reversal":
            ref = src.get("reverses")
            reason = src.get("reason")
            orig = by_id.get(ref) if isinstance(ref, str) else None
            ok = orig is not None and orig is not r and \
                isinstance(reason, str) and reason.strip() != ""
            oamt = None
            if ok:
                ot = _dict(orig.get("source")).get("type")
                if ot == "reversal" or ot not in ALLOWED_REC_TYPES:
                    ok = False
                oamt = _int(orig.get("amount"))
            rev_conds.append(z3.And(z3.BoolVal(ok),
                                    _eq(amt, -oamt if oamt is not None else None),
                                    z3.BoolVal(amt is not None and amt < 0)))
    # each line reversed at most once (cumulative)
    rev_targets = {}
    for r in all_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            ref = src.get("reverses")
            rev_targets[ref] = rev_targets.get(ref, 0) + 1
    for ref, c in rev_targets.items():
        rev_conds.append(_le(c, 1))
    inv.append(("recognition_sources_allowed", _all(src_conds)))
    inv.append(("retainer_recognition_timing", _all(ret_rec_conds)))
    inv.append(("true_up_recognition_timing", _all(tu_rec_conds)))
    inv.append(("reversals_explicit_and_valid", _all(rev_conds)))

    # ---- cumulative net recognition ----
    def key_of(line, depth=0):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            return ("R", _month(src.get("month")))
        if t == "true_up":
            return ("T", _date(src.get("quarter_end")))
        if t == "reversal" and depth == 0:
            ref = src.get("reverses")
            orig = by_id.get(ref) if isinstance(ref, str) else None
            if orig is not None and orig is not line:
                return key_of(orig, 1)
        return ("X", None)

    net = {}
    for r in all_rec:
        k = key_of(r)
        net[k] = net.get(k, 0) + (_int(r.get("amount")) or 0)

    rr = []
    for mi in term_months:
        if mi <= as_of_m:
            rr.append(_eq(net.get(("R", mi), 0), MONTHLY_FEE))
    for (kt, kv), v in net.items():
        if kt == "R" and (kv is None or kv not in term_months or kv > as_of_m):
            rr.append(_eq(v, 0))
    inv.append(("retainer_recognised_evenly_each_month", _all(rr)))

    tr = []
    for (qs, qe, n, r) in quarters:
        if qe <= as_of:
            tr.append(_eq(net.get(("T", qe), 0), expected_over_amt[qe]))
    for (kt, kv), v in net.items():
        if kt == "T" and (kv is None or kv not in qend_map or kv > as_of):
            tr.append(_eq(v, 0))
    inv.append(("true_up_recognised_equals_overage", _all(tr)))

    other = net.get(("X", None), 0)
    has_other = any(key_of(r)[0] == "X" for r in all_rec)
    inv.append(("no_unsupported_recognition",
                z3.And(_eq(other, 0), z3.BoolVal(not has_other))))

    # Total recognised cannot exceed transaction price to date
    tp = MONTHLY_FEE * len([mi for mi in term_months if mi <= as_of_m]) + \
        sum(expected_over_amt[q[1]] for q in quarters if q[1] <= as_of)
    total = sum((_int(r.get("amount")) or 0) for r in all_rec)
    inv.append(("cumulative_revenue_within_price", _le(total, tp)))

    return {"invariants": inv, "unknown": unknown}
