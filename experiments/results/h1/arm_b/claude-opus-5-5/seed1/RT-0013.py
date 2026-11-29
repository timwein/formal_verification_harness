import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Platform Administration
# Services. Provider: Quorum Peak Technologies, Inc. Client: City of Easton Falls.
# Agreement dated 2026-01-30. Change Order No. 1 signed 2027-01-18, effective
# 2027-02-01.
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "City of Easton Falls"
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2028, 1, 31)

BASE_MONTHLY_FEE = 560000            # $5,600 in cents
CO1_EFFECTIVE_MONTH = "2027-02"      # Change Order 1 effective date 2027-02-01
CO1_MONTHLY_FEE = 580000             # $5,800 in cents
# Annual 5% adjustment on 2027-02-01 (5600 -> 5880) is superseded by CO1,
# which sets the fee from that same date. The next anniversary (2028-02-01)
# falls after the Term ends.

INCLUDED_Q_PER_MONTH = 160           # 40 hours, in quarter-hours
CARRY_CAP_Q = 80                     # 20 hours, in quarter-hours
OVERAGE_RATE = 16000                 # $160 per hour, in cents
MONTHS_PER_QUARTER = 3


def _term_months():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


TERM_MONTHS = _term_months()


def _month_last_day(mstr):
    y, m = int(mstr[:4]), int(mstr[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _quarters():
    qs = []
    for i in range(0, len(TERM_MONTHS), MONTHS_PER_QUARTER):
        months = TERM_MONTHS[i:i + MONTHS_PER_QUARTER]
        end = _month_last_day(months[-1])
        if end > TERM_END:
            end = TERM_END
        qs.append((months, end.isoformat()))
    return qs


QUARTERS = _quarters()
QUARTER_END_SET = set(qe for _, qe in QUARTERS)


def _fee(month):
    if month >= CO1_EFFECTIVE_MONTH:
        return CO1_MONTHLY_FEE
    return BASE_MONTHLY_FEE


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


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
        m = int(s[5:7])
        if 1 <= m <= 12 and y > 0:
            return "%04d-%02d" % (y, m)
    except Exception:
        return None
    return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _ok(cond):
    return z3.BoolVal(bool(cond))


# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        inv.append(("valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    asof_month = as_of.strftime("%Y-%m")
    post = _dict(action.get("post"))

    # ---------------- hours used per month (approved, billable timecards) ----
    tcs = {}
    for idx, tc in enumerate(_list(history.get("timecards"))):
        tc = _dict(tc)
        key = tc.get("id") if isinstance(tc.get("id"), str) else ("#%d" % idx)
        tcs[key] = tc
    used = {m: 0 for m in TERM_MONTHS}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = _list(tc.get("hours_q"))
        if ws is None:
            continue
        for i in range(min(7, len(hrs))):
            h = _int(hrs[i])
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            used[d.strftime("%Y-%m")] += h

    # ---------------- quarterly overage with capped carry-forward -----------
    over_q = {}
    balance = 0
    for months, qe in QUARTERS:
        avail = INCLUDED_Q_PER_MONTH * len(months) + balance
        u = sum(used[m] for m in months)
        over_q[qe] = max(0, u - avail)
        balance = min(CARRY_CAP_Q, max(0, avail - u))

    def over_amount(qe):
        return over_q[qe] * OVERAGE_RATE // 4

    # ---------------- billing ------------------------------------------------
    events = [(_dict(e), False) for e in _list(ledger.get("billing_events"))] + \
             [(_dict(e), True) for e in _list(post.get("billing_events"))]
    ev_ids = [e.get("id") for e, _ in events]
    inv.append(("billing event ids unique",
                _ok(all(isinstance(i, str) for i in ev_ids) and len(set(ev_ids)) == len(ev_ids))))

    ret_bill_count = {m: 0 for m in TERM_MONTHS}
    tu_bill_count = {qe: 0 for qe in QUARTER_END_SET}

    for e, is_new in events:
        eid = str(e.get("id"))
        edate = _date(e.get("date"))
        inv.append(("billing date valid " + eid,
                    _ok(edate is not None and (not is_new or edate <= as_of))))
        for k, it in enumerate(_list(e.get("items"))):
            it = _dict(it)
            tag = "%s#%d" % (eid, k)
            if it.get("category") != "Miscellaneous Adjustment":
                inv.append(("billing item kind allowed " + tag, z3.BoolVal(False)))
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                m = _month(it.get("month"))
                valid = m is not None and m in ret_bill_count and m <= asof_month
                inv.append(("retainer bill month valid " + tag, _ok(valid)))
                if not valid:
                    continue
                ret_bill_count[m] += 1
                inv.append(("retainer invoiced on 1st " + tag,
                            _ok(edate is not None and edate.isoformat() == m + "-01")))
                inv.append(("retainer bill amount " + tag, _eq(amt, _fee(m))))
            elif comp == "true_up":
                qe = it.get("quarter_end")
                valid = isinstance(qe, str) and qe in QUARTER_END_SET and \
                    _date(qe) is not None and _date(qe) <= as_of
                inv.append(("true-up quarter valid " + tag, _ok(valid)))
                if not valid:
                    continue
                tu_bill_count[qe] += 1
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                inv.append(("true-up invoiced at quarter end " + tag,
                            _ok(edate is not None and edate.isoformat() == qe)))
                inv.append(("true-up rate " + tag, _eq(rate, OVERAGE_RATE)))
                inv.append(("true-up hours " + tag, _eq(hq, over_q[qe])))
                inv.append(("true-up amount " + tag, _eq(amt, over_amount(qe))))
            else:
                inv.append(("billing component allowed " + tag, z3.BoolVal(False)))

    for m in TERM_MONTHS:
        if m <= asof_month:
            inv.append(("retainer billed once " + m, _eq(ret_bill_count[m], 1)))
    for months, qe in QUARTERS:
        if _date(qe) <= as_of:
            if over_q[qe] > 0:
                inv.append(("true-up billed once " + qe, _eq(tu_bill_count[qe], 1)))
            else:
                inv.append(("true-up billed at most once " + qe,
                            z3.IntVal(tu_bill_count[qe]) <= z3.IntVal(1)))

    # ---------------- recognition --------------------------------------------
    lines = [(_dict(r), False) for r in _list(ledger.get("recognition"))] + \
            [(_dict(r), True) for r in _list(post.get("recognition"))]
    r_ids = [r.get("id") for r, _ in lines]
    inv.append(("recognition ids unique",
                _ok(all(isinstance(i, str) for i in r_ids) and len(set(r_ids)) == len(r_ids))))
    by_id = {}
    for r, _ in lines:
        if isinstance(r.get("id"), str) and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    reversed_ids = {}
    for r, _ in lines:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                reversed_ids[t] = reversed_ids.get(t, 0) + 1

    ret_rec_count = {m: 0 for m in TERM_MONTHS}
    tu_rec_count = {qe: 0 for qe in QUARTER_END_SET}

    for r, is_new in lines:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        st = src.get("type")
        period = _month(r.get("period"))
        amt = _int(r.get("amount"))
        pvalid = period is not None and period in TERM_MONTHS and period <= asof_month
        inv.append(("recognition period valid " + rid, _ok(pvalid)))
        if st == "reversal":
            t = src.get("reverses")
            target = by_id.get(t) if isinstance(t, str) else None
            tsrc = _dict(target.get("source")) if target is not None else {}
            ok = target is not None and tsrc.get("type") in ("retainer_fee", "true_up") \
                and reversed_ids.get(t, 0) == 1 \
                and isinstance(src.get("reason"), str) and src.get("reason").strip() != ""
            tp = _month(target.get("period")) if target is not None else None
            ok = ok and period is not None and tp is not None and period >= tp
            inv.append(("reversal supported " + rid, _ok(ok)))
            tamt = _int(target.get("amount")) if target is not None else None
            inv.append(("reversal amount " + rid,
                        _eq(amt, -tamt if tamt is not None else None)))
            continue
        is_rev = isinstance(r.get("id"), str) and r.get("id") in reversed_ids
        if st == "retainer_fee":
            m = _month(src.get("month"))
            valid = m is not None and m in ret_rec_count and period == m
            inv.append(("retainer earned in its month " + rid, _ok(valid)))
            if valid and not is_rev:
                ret_rec_count[m] += 1
                inv.append(("retainer revenue amount " + rid, _eq(amt, _fee(m))))
        elif st == "true_up":
            qe = src.get("quarter_end")
            valid = isinstance(qe, str) and qe in QUARTER_END_SET and \
                _date(qe) <= as_of and period == qe[:7]
            inv.append(("true-up earned in quarter's last month " + rid, _ok(valid)))
            if valid and not is_rev:
                tu_rec_count[qe] += 1
                inv.append(("true-up revenue amount " + rid, _eq(amt, over_amount(qe))))
        else:
            inv.append(("recognition source allowed " + rid, z3.BoolVal(False)))

    for m in TERM_MONTHS:
        if m <= asof_month:
            inv.append(("retainer recognised once " + m, _eq(ret_rec_count[m], 1)))
    for months, qe in QUARTERS:
        if _date(qe) <= as_of:
            if over_q[qe] > 0:
                inv.append(("true-up recognised once " + qe, _eq(tu_rec_count[qe], 1)))
            else:
                inv.append(("true-up recognised at most once " + qe,
                            z3.IntVal(tu_rec_count[qe]) <= z3.IntVal(1)))

    return {"invariants": inv, "unknown": unknown}
