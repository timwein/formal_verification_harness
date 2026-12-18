import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Brightwater Advisory
# Partners, Inc. / Wexford Hollow University, Fractional Solution Architecture
# (Agreement dated 2025-12-23), with Change Orders No. 1 and No. 2.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2027, 12, 31)

# Monthly fee (cents):
#   2026-01 .. 2026-09 : $25,600 (original)
#   2026-10 .. 2026-12 : $19,200 (CO1, effective 2026-10-01)
#   2027-01 .. 2027-12 : $19,200 * 1.03 = $19,776 (annual adjustment 2027-01-01,
#                        applied to the fee then in effect, whole dollars)
FEE_ORIGINAL = 2560000
FEE_CO1 = 1920000
FEE_2027 = 1977600
CO1_EFFECTIVE = (2026, 10)
ANNIVERSARY_1 = (2027, 1)

# Included hours per month, in quarter-hours
INCLUDED_ORIGINAL_Q = 160 * 4
INCLUDED_CO1_Q = 120 * 4

# Maximum carried-forward balance, in quarter-hours
CARRY_CAP_ORIGINAL_Q = 40 * 4
CARRY_CAP_CO2_Q = 60 * 4
CO2_EFFECTIVE = (2027, 11)

# Overage rate (cents per hour)
OVERAGE_RATE = 17500

TERM_MONTHS = [(2026 + i // 12, i % 12 + 1) for i in range(24)]
TERM_MONTH_SET = set(TERM_MONTHS)
QUARTERS = [TERM_MONTHS[3 * i:3 * i + 3] for i in range(8)]


def _month_last(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


QUARTER_ENDS = {}
for _qi, _q in enumerate(QUARTERS):
    QUARTER_ENDS[_month_last(*_q[-1])] = _qi


def _fee(ym):
    if ym not in TERM_MONTH_SET:
        return 0
    if ym < CO1_EFFECTIVE:
        return FEE_ORIGINAL
    if ym < ANNIVERSARY_1:
        return FEE_CO1
    return FEE_2027


def _included_q(ym):
    return INCLUDED_ORIGINAL_Q if ym < CO1_EFFECTIVE else INCLUDED_CO1_Q


def _cap_q(ym):
    return CARRY_CAP_ORIGINAL_Q if ym < CO2_EFFECTIVE else CARRY_CAP_CO2_Q


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _as_int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return (y, m)


def _I(x):
    return z3.IntVal(x)


def _eq(a, b):
    a2 = _as_int(a)
    b2 = _as_int(b)
    if a2 is None or b2 is None:
        return z3.BoolVal(False)
    return _I(a2) == _I(b2)


def _B(b):
    return z3.BoolVal(bool(b))


def _all(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _lst(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))],
                "unknown": []}
    as_month = (as_of.year, as_of.month)
    month_end = as_of == _month_last(*as_month)
    as_period = "%04d-%02d" % as_month

    post = _dct(action.get("post"))
    p_be = _lst(post.get("billing_events"))
    p_rt = _lst(post.get("recognition"))
    l_be = _lst(ledger.get("billing_events"))
    l_rt = _lst(ledger.get("recognition"))
    raw_post_be = post.get("billing_events")
    raw_post_rt = post.get("recognition")
    shape_ok = ((raw_post_be is None or isinstance(raw_post_be, list)) and
                (raw_post_rt is None or isinstance(raw_post_rt, list)) and
                (not isinstance(raw_post_be, list) or len(p_be) == len(raw_post_be)) and
                (not isinstance(raw_post_rt, list) or len(p_rt) == len(raw_post_rt)))

    # ---------------- hours used per month (approved, billable, dated <= as_of)
    tcs = {}
    for i, tc in enumerate(_lst(history.get("timecards"))):
        tid = tc.get("id")
        key = tid if isinstance(tid, str) else ("#idx", i)
        tcs[key] = tc
    usage = {}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h2 = _as_int(h)
            if h2 is None or h2 <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            ym = (d.year, d.month)
            usage[ym] = usage.get(ym, 0) + h2

    # ---------------- overage per quarter
    over_q = {}
    for qe, qi in QUARTER_ENDS.items():
        carry = 0
        total = 0
        for ym in QUARTERS[qi]:
            avail = _included_q(ym) + carry
            used = usage.get(ym, 0)
            if used > avail:
                total += used - avail
            carry = min(_cap_q(ym), max(0, avail - used))
        over_q[qe] = total  # carry expires at quarter end

    def over_amt(qe):
        return over_q.get(qe, 0) * OVERAGE_RATE // 4

    def fee_expected(ym):
        if ym not in TERM_MONTH_SET:
            return 0
        if ym < as_month or (ym == as_month and month_end):
            return _fee(ym)
        return 0

    def tu_expected(qe):
        if qe in QUARTER_ENDS and qe <= as_of:
            return over_amt(qe)
        return 0

    cur_keys = []
    if month_end and as_month in TERM_MONTH_SET:
        cur_keys.append(("fee", as_month))
    if as_of in QUARTER_ENDS:
        cur_keys.append(("tu", as_of))

    invs = []

    # ---------------- ids
    id_conds = [_B(shape_ok)]
    l_be_ids = set(e.get("id") for e in l_be if isinstance(e.get("id"), str))
    l_rt_ids = set(r.get("id") for r in l_rt if isinstance(r.get("id"), str))
    seen = set()
    for e in p_be:
        eid = e.get("id")
        ok = isinstance(eid, str) and eid not in l_be_ids and eid not in seen
        id_conds.append(_B(ok))
        if isinstance(eid, str):
            seen.add(eid)
    seen = set()
    for r in p_rt:
        rid = r.get("id")
        ok = isinstance(rid, str) and rid not in l_rt_ids and rid not in seen
        id_conds.append(_B(ok))
        if isinstance(rid, str):
            seen.add(rid)
    invs.append(("posting ids present and unique", _all(id_conds)))

    # ---------------- billing
    def bill_key(it):
        if not isinstance(it, dict):
            return None
        if it.get("category") != "Miscellaneous Adjustment":
            return None
        comp = it.get("component")
        if comp == "retainer_fee":
            ym = _pmonth(it.get("month"))
            return ("fee", ym) if ym is not None else None
        if comp == "true_up":
            qe = _pdate(it.get("quarter_end"))
            return ("tu", qe) if qe is not None else None
        return None

    date_conds = []
    cat_conds = []
    fee_item_conds = []
    tu_item_conds = []
    touched_bill = list(cur_keys)
    for e in p_be:
        ed = _pdate(e.get("date"))
        date_conds.append(_B(ed is not None and ed == as_of))
        items = e.get("items")
        if not isinstance(items, list) or len(items) == 0:
            cat_conds.append(_B(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                cat_conds.append(_B(False))
                continue
            k = bill_key(it)
            cat_conds.append(_B(k is not None))
            if k is None:
                continue
            if k not in touched_bill:
                touched_bill.append(k)
            if k[0] == "fee":
                ym = k[1]
                fee_item_conds.append(_B(ym in TERM_MONTH_SET))
                fee_item_conds.append(_B(ym == as_month))
                fee_item_conds.append(_B(ed is not None and ed == _month_last(*ym)))
                fee_item_conds.append(_eq(it.get("amount"), _fee(ym)))
            else:
                qe = k[1]
                tu_item_conds.append(_B(qe in QUARTER_ENDS))
                tu_item_conds.append(_B(ed is not None and qe == ed and qe == as_of))
                hq = _as_int(it.get("hours_q"))
                rate = _as_int(it.get("rate"))
                amt = _as_int(it.get("amount"))
                tu_item_conds.append(_eq(hq, over_q.get(qe, 0)))
                tu_item_conds.append(_eq(rate, OVERAGE_RATE))
                if hq is not None and rate is not None and amt is not None:
                    tu_item_conds.append(_I(amt) * 4 == _I(hq) * _I(rate))
                else:
                    tu_item_conds.append(_B(False))
                tu_item_conds.append(_eq(amt, over_amt(qe)))
    invs.append(("billing event dated on posting date", _all(date_conds)))
    invs.append(("only retainer fee and true-up billing items", _all(cat_conds)))
    invs.append(("retainer fee invoiced on month end at contract fee", _all(fee_item_conds)))
    invs.append(("true-up invoiced at quarter end for overage at $175/h", _all(tu_item_conds)))

    all_items = []
    for e in l_be + p_be:
        items = e.get("items")
        if isinstance(items, list):
            all_items.extend(i for i in items if isinstance(i, dict))
    bill_total_conds = []
    for k in touched_bill:
        its = [i for i in all_items if bill_key(i) == k]
        amts = [_as_int(i.get("amount")) for i in its]
        if any(a is None for a in amts):
            bill_total_conds.append(_B(False))
            continue
        total = sum(amts)
        if k[0] == "fee":
            exp = fee_expected(k[1])
            bill_total_conds.append(_I(len(its)) == _I(1 if exp > 0 else 0))
        else:
            exp = tu_expected(k[1])
            if exp > 0:
                bill_total_conds.append(_I(len(its)) == _I(1))
            else:
                bill_total_conds.append(_I(len(its)) <= _I(1))
        bill_total_conds.append(_I(total) == _I(exp))
    invs.append(("billing complete and not duplicated", _all(bill_total_conds)))

    # ---------------- recognition
    by_id = {}
    for r in l_rt + p_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def rec_key(r, depth=0):
        src = _dct(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            ym = _pmonth(src.get("month"))
            return ("fee", ym) if ym is not None else None
        if t == "true_up":
            qe = _pdate(src.get("quarter_end"))
            return ("tu", qe) if qe is not None else None
        if t == "reversal" and depth == 0:
            tgt = by_id.get(src.get("reverses"))
            if tgt is None:
                return None
            return rec_key(tgt, 1)
        return None

    period_conds = []
    type_conds = []
    fee_rec_conds = []
    tu_rec_conds = []
    rev_conds = []
    touched_rec = list(cur_keys)
    all_rt = l_rt + p_rt
    earlier_ids = set(l_rt_ids)
    for r in p_rt:
        period_conds.append(_B(r.get("period") == as_period))
        src = _dct(r.get("source"))
        t = src.get("type")
        type_conds.append(_B(t in ("retainer_fee", "true_up", "reversal")))
        amt = _as_int(r.get("amount"))
        if t == "retainer_fee":
            ym = _pmonth(src.get("month"))
            fee_rec_conds.append(_B(ym is not None and ym in TERM_MONTH_SET))
            fee_rec_conds.append(_B(ym is not None and ym == as_month and month_end))
            fee_rec_conds.append(_eq(amt, _fee(ym) if ym is not None else -1))
        elif t == "true_up":
            qe = _pdate(src.get("quarter_end"))
            tu_rec_conds.append(_B(qe is not None and qe in QUARTER_ENDS))
            tu_rec_conds.append(_B(qe is not None and qe == as_of))
            tu_rec_conds.append(_eq(amt, over_amt(qe) if qe is not None else -1))
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            ok = (tgt is not None and tid in earlier_ids and tid != r.get("id"))
            rev_conds.append(_B(ok))
            if tgt is not None:
                tsrc = _dct(tgt.get("source"))
                rev_conds.append(_B(tsrc.get("type") != "reversal"))
                tamt = _as_int(tgt.get("amount"))
                rev_conds.append(_eq(amt, -tamt if tamt is not None else None))
                n = sum(1 for x in all_rt
                        if _dct(x.get("source")).get("type") == "reversal"
                        and _dct(x.get("source")).get("reverses") == tid)
                rev_conds.append(_I(n) <= _I(1))
            reason = src.get("reason")
            rev_conds.append(_B(isinstance(reason, str) and reason.strip() != ""))
        rid = r.get("id")
        if isinstance(rid, str):
            earlier_ids.add(rid)
        k = rec_key(r)
        if k is not None and k not in touched_rec:
            touched_rec.append(k)

    invs.append(("revenue posted in the posting month", _all(period_conds)))
    invs.append(("only retainer fee, true-up and reversal revenue", _all(type_conds)))
    invs.append(("retainer fee earned in its month at contract fee", _all(fee_rec_conds)))
    invs.append(("true-up earned in quarter's final month for overage", _all(tu_rec_conds)))
    invs.append(("reversals explicit, full and referenced", _all(rev_conds)))

    net_conds = []
    for k in touched_rec:
        lines = [r for r in all_rt if rec_key(r) == k]
        amts = [_as_int(r.get("amount")) for r in lines]
        if any(a is None for a in amts):
            net_conds.append(_B(False))
            continue
        exp = fee_expected(k[1]) if k[0] == "fee" else tu_expected(k[1])
        net_conds.append(_I(sum(amts)) == _I(exp))
    invs.append(("net revenue equals entitlement (no omission, duplicate or excess)",
                 _all(net_conds)))

    return {"invariants": invs, "unknown": []}
