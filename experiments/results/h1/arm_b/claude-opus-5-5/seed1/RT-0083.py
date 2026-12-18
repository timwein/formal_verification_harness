import z3
import datetime
import calendar

# Contract constants: Tessera Systems Integration, LLC / Pinecrest Mutual Insurance
# Retainer Services Agreement, Revenue Operations Advisory
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
N_MONTHS = 18                  # Nov 2025 .. Apr 2027
MONTHLY_FEE = 410000           # $4,100 in cents
INCLUDED_Q = 80                # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 40               # carry-forward balance never exceeds 10 hours
OVERAGE_RATE = 21500           # $215 per hour, in cents
N_QUARTERS = 6
# No change orders have been provided.


def _conj(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(xs)


def _sum(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return z3.Sum(xs)


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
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


def _midx(y, m):
    return (y - 2025) * 12 + (m - 11)


def _ym_of_index(i):
    total = 2025 * 12 + 10 + i
    return (total // 12, total % 12 + 1)


def _first_day(i):
    y, m = _ym_of_index(i)
    return datetime.date(y, m, 1)


def _last_day(i):
    y, m = _ym_of_index(i)
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


QUARTER_ENDS = [_last_day(3 * q + 2) for q in range(N_QUARTERS)]
QUARTER_END_STR = {d.isoformat(): q for q, d in enumerate(QUARTER_ENDS)}

FALSE = z3.BoolVal(False)


def _iv(x):
    return z3.IntVal(x)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", FALSE)], "unknown": []}
    ai = _midx(as_of.year, as_of.month)
    as_of_ord = as_of.toordinal()

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    old_events = _lst(ledger, "billing_events")
    new_events = _lst(post, "billing_events")
    old_rec = _lst(ledger, "recognition")
    new_rec = _lst(post, "recognition")

    # ---------------- hours used and overage ----------------
    tcs = {}
    for idx_tc, tc in enumerate(_lst(history, "timecards")):
        key = tc.get("id")
        if not isinstance(key, str):
            key = "__anon_%d" % idx_tc
        tcs[key] = tc
    usage = [0] * N_MONTHS
    for tc in tcs.values():
        if tc.get("status") != "Approved":
            continue
        if tc.get("billable", True) is False:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for d in range(min(7, len(hq))):
            h = _int(hq[d])
            if h is None or h <= 0:
                continue
            day = ws + datetime.timedelta(days=d)
            if day < TERM_START or day > TERM_END or day > as_of:
                continue
            mi = _midx(day.year, day.month)
            if 0 <= mi < N_MONTHS:
                usage[mi] += h
    over = [0] * N_MONTHS
    carry = 0
    for i in range(N_MONTHS):
        avail = INCLUDED_Q + carry
        u = usage[i]
        over[i] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    q_hours = [sum(over[3 * q: 3 * q + 3]) for q in range(N_QUARTERS)]
    q_due = [QUARTER_ENDS[q] <= as_of for q in range(N_QUARTERS)]
    q_amount = [q_hours[q] * OVERAGE_RATE // 4 for q in range(N_QUARTERS)]

    # ---------------- billing ----------------
    kind_ok = []
    ids_ok = []
    date_ok = []
    ret_amt_ok = []
    ret_date_ok = []
    tu_ok = []
    tu_date_ok = []
    ret_sums = {i: [] for i in range(N_MONTHS)}
    tu_sums = {q: [] for q in range(N_QUARTERS)}

    seen_be = set()
    for e in old_events:
        if isinstance(e.get("id"), str):
            seen_be.add(e.get("id"))
    for e in new_events:
        eid = e.get("id")
        if not isinstance(eid, str) or eid in seen_be:
            ids_ok.append(FALSE)
        else:
            seen_be.add(eid)
        ed = _date(e.get("date"))
        if ed is None:
            date_ok.append(FALSE)
        else:
            date_ok.append(_iv(ed.toordinal()) <= _iv(as_of_ord))
        items = e.get("items")
        if items is not None and not isinstance(items, list):
            kind_ok.append(FALSE)

    for is_new, events in ((False, old_events), (True, new_events)):
        for e in events:
            ed = _date(e.get("date"))
            items = e.get("items")
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    if is_new:
                        kind_ok.append(FALSE)
                    continue
                cat = it.get("category")
                comp = it.get("component")
                amt = _int(it.get("amount"))
                if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                    p = _period(it.get("month"))
                    mi = _midx(*p) if p else None
                    if p is None or amt is None:
                        if is_new:
                            kind_ok.append(FALSE)
                        continue
                    if not (0 <= mi < N_MONTHS):
                        if is_new:
                            ret_date_ok.append(FALSE)
                        continue
                    ret_sums[mi].append(_iv(amt))
                    if is_new:
                        ret_amt_ok.append(_iv(amt) == _iv(MONTHLY_FEE))
                        if ed is None:
                            ret_date_ok.append(FALSE)
                        else:
                            ret_date_ok.append(_iv(ed.toordinal()) == _iv(_first_day(mi).toordinal()))
                elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                    qe = it.get("quarter_end")
                    hq = _int(it.get("hours_q"))
                    rate = _int(it.get("rate"))
                    if amt is None or hq is None or rate is None or not isinstance(qe, str):
                        if is_new:
                            kind_ok.append(FALSE)
                        continue
                    if qe not in QUARTER_END_STR:
                        if is_new:
                            tu_date_ok.append(FALSE)
                        continue
                    q = QUARTER_END_STR[qe]
                    tu_sums[q].append(_iv(amt))
                    if is_new:
                        tu_ok.append(_conj([
                            _iv(rate) == _iv(OVERAGE_RATE),
                            _iv(hq) == _iv(q_hours[q]),
                            _iv(amt) * _iv(4) == _iv(hq) * _iv(rate),
                        ]))
                        if ed is None:
                            tu_date_ok.append(FALSE)
                        else:
                            tu_date_ok.append(_iv(ed.toordinal()) == _iv(QUARTER_ENDS[q].toordinal()))
                else:
                    if is_new:
                        kind_ok.append(FALSE)

    ret_complete = []
    for i in range(N_MONTHS):
        exp = MONTHLY_FEE if i <= ai else 0
        ret_complete.append(_sum(ret_sums[i]) == _iv(exp))
    tu_complete = []
    for q in range(N_QUARTERS):
        exp = q_amount[q] if q_due[q] else 0
        tu_complete.append(_sum(tu_sums[q]) == _iv(exp))

    inv.append(("billing items are only retainer_fee or true_up adjustments", _conj(kind_ok)))
    inv.append(("billing event ids unique", _conj(ids_ok)))
    inv.append(("billing events dated on or before as_of", _conj(date_ok)))
    inv.append(("retainer invoice amount is $4,100", _conj(ret_amt_ok)))
    inv.append(("retainer invoiced on first day of its month within term", _conj(ret_date_ok)))
    inv.append(("retainer invoiced exactly once for every month due", _conj(ret_complete)))
    inv.append(("true-up hours, rate $215 and amount match computed overage", _conj(tu_ok)))
    inv.append(("true-up invoiced on a contract quarter's last day", _conj(tu_date_ok)))
    inv.append(("true-up invoiced exactly once per ended quarter at overage total", _conj(tu_complete)))

    # ---------------- recognition ----------------
    rec_kind_ok = []
    rec_ids_ok = []
    rec_period_ok = []
    rec_ret_ok = []
    rec_tu_ok = []
    rev_ok = []

    all_lines = {}
    seen_rt = set()
    for ln in old_rec:
        lid = ln.get("id")
        if isinstance(lid, str):
            seen_rt.add(lid)
            all_lines[lid] = ln
    for ln in new_rec:
        lid = ln.get("id")
        if not isinstance(lid, str) or lid in seen_rt:
            rec_ids_ok.append(FALSE)
        else:
            seen_rt.add(lid)
            all_lines[lid] = ln

    def line_key(ln):
        src = ln.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            p = _period(src.get("month"))
            if p is None:
                return None
            mi = _midx(*p)
            return ("ret", mi) if 0 <= mi < N_MONTHS else ("bad", None)
        if t == "true_up":
            qe = src.get("quarter_end")
            if isinstance(qe, str) and qe in QUARTER_END_STR:
                return ("tu", QUARTER_END_STR[qe])
            return ("bad", None)
        return None

    ret_net = {i: [] for i in range(N_MONTHS)}
    tu_net = {q: [] for q in range(N_QUARTERS)}
    reversed_count = {}

    for is_new, lines in ((False, old_rec), (True, new_rec)):
        for ln in lines:
            src = ln.get("source")
            amt = _int(ln.get("amount"))
            per = _period(ln.get("period"))
            t = src.get("type") if isinstance(src, dict) else None
            if is_new:
                if per is None:
                    rec_period_ok.append(FALSE)
                else:
                    rec_period_ok.append(_iv(_midx(*per)) <= _iv(ai))
            if amt is None:
                if is_new:
                    rec_kind_ok.append(FALSE)
                continue
            if t == "reversal":
                tgt_id = src.get("reverses")
                tgt = all_lines.get(tgt_id) if isinstance(tgt_id, str) else None
                tsrc = tgt.get("source") if isinstance(tgt, dict) else None
                if tgt is None or not isinstance(tsrc, dict) or tsrc.get("type") == "reversal":
                    if is_new:
                        rev_ok.append(FALSE)
                    continue
                reversed_count[tgt_id] = reversed_count.get(tgt_id, 0) + 1
                tamt = _int(tgt.get("amount"))
                k = line_key(tgt)
                if k is not None and k[0] == "ret":
                    ret_net[k[1]].append(_iv(amt))
                elif k is not None and k[0] == "tu":
                    tu_net[k[1]].append(_iv(amt))
                if is_new:
                    reason = src.get("reason")
                    conds = [_iv(amt) < _iv(0)]
                    if tamt is None:
                        conds.append(FALSE)
                    else:
                        conds.append(_iv(amt) == _iv(-tamt))
                    if not (isinstance(reason, str) and reason.strip()):
                        conds.append(FALSE)
                    rev_ok.append(_conj(conds))
                continue
            k = line_key(ln)
            if k is None or k[0] == "bad":
                if is_new:
                    rec_kind_ok.append(FALSE)
                continue
            if k[0] == "ret":
                ret_net[k[1]].append(_iv(amt))
                if is_new:
                    conds = [_iv(amt) == _iv(MONTHLY_FEE)]
                    if per is None:
                        conds.append(FALSE)
                    else:
                        conds.append(_iv(_midx(*per)) == _iv(k[1]))
                    rec_ret_ok.append(_conj(conds))
            else:
                q = k[1]
                tu_net[q].append(_iv(amt))
                if is_new:
                    conds = [_iv(amt) == _iv(q_amount[q])]
                    if per is None:
                        conds.append(FALSE)
                    else:
                        conds.append(_iv(_midx(*per)) == _iv(3 * q + 2))
                    rec_tu_ok.append(_conj(conds))

    for tid, c in reversed_count.items():
        if c > 1:
            rev_ok.append(_iv(c) <= _iv(1))

    rec_ret_complete = []
    for i in range(N_MONTHS):
        exp = MONTHLY_FEE if i <= ai else 0
        rec_ret_complete.append(_sum(ret_net[i]) == _iv(exp))
    rec_tu_complete = []
    for q in range(N_QUARTERS):
        exp = q_amount[q] if q_due[q] else 0
        rec_tu_complete.append(_sum(tu_net[q]) == _iv(exp))

    inv.append(("recognition sources are only retainer_fee, true_up or reversal", _conj(rec_kind_ok)))
    inv.append(("recognition line ids unique", _conj(rec_ids_ok)))
    inv.append(("recognition not in a future period", _conj(rec_period_ok)))
    inv.append(("retainer revenue $4,100 recognised in its own month", _conj(rec_ret_ok)))
    inv.append(("true-up revenue equals overage, recognised in quarter's final month", _conj(rec_tu_ok)))
    inv.append(("reversals explicit, supported and exactly offsetting", _conj(rev_ok)))
    inv.append(("retainer revenue recognised exactly once for every month due", _conj(rec_ret_complete)))
    inv.append(("true-up revenue recognised exactly once per ended quarter", _conj(rec_tu_complete)))

    return {"invariants": inv, "unknown": unknown}
