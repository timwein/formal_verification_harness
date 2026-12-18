import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
FEE = 700000
INCLUDED_Q = 160
CARRY_CAP_Q = 160
OVERAGE_RATE = 17500
QUARTERS = [("2026-06-30", ["2026-04", "2026-05", "2026-06"]),
            ("2026-09-30", ["2026-07", "2026-08", "2026-09"])]
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of", "")) or TERM_START
    as_of_month = "%04d-%02d" % (as_of.year, as_of.month)

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- expected overage
    used = {m: 0 for m in MONTHS}
    asg = {}
    seen = set()
    for tc in history.get("timecards") or []:
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        tid = tc.get("id")
        if tid in seen:
            continue
        seen.add(tid)
        ws = _d(tc.get("week_start", ""))
        if ws is None:
            continue
        hrs = tc.get("hours_q") or []
        for k, h in enumerate(hrs[:7]):
            day = ws + datetime.timedelta(days=k)
            if day < TERM_START or day > TERM_END or day > as_of:
                continue
            m = "%04d-%02d" % (day.year, day.month)
            used[m] += _i(h)
    carry = 0
    over_m = {}
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        over_m[m] = max(0, used[m] - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used[m]))
    exp_over = {}
    for qe, ms in QUARTERS:
        done = _d(qe) <= as_of
        exp_over[qe] = sum(over_m[m] for m in ms) if done else 0
    qlast = {qe: ms[-1] for qe, ms in QUARTERS}

    # ---- billing aggregation
    bad_items = 0
    bad_dates = 0
    bad_rate = 0
    ret_billed = {}
    tu_hours = {}
    tu_amt = {}
    for ev in events:
        edate = ev.get("date", "")
        d = _d(edate)
        if d is None or d > as_of:
            bad_dates += 1
        for it in ev.get("items") or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                m = it.get("month")
                ret_billed[m] = ret_billed.get(m, 0) + _i(it.get("amount"))
                if edate != "%s-01" % m:
                    bad_dates += 1
            elif comp == "true_up":
                qe = it.get("quarter_end")
                h = _i(it.get("hours_q"))
                tu_hours[qe] = tu_hours.get(qe, 0) + h
                tu_amt[qe] = tu_amt.get(qe, 0) + _i(it.get("amount"))
                if _i(it.get("rate")) != OVERAGE_RATE or \
                        _i(it.get("amount")) * 4 != h * _i(it.get("rate")):
                    bad_rate += 1
                if edate != qe:
                    bad_dates += 1
            else:
                bad_items += 1

    # ---- recognition aggregation
    src_by_id = {}
    for r in recs:
        src_by_id[r.get("id")] = r.get("source") or {}
    bad_rec = 0
    ret_rec = {}
    tu_rec = {}
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        amt = _i(r.get("amount"))
        per = r.get("period")
        if t == "reversal":
            orig = src_by_id.get(s.get("reverses"))
            if orig is None or orig.get("type") == "reversal" or amt >= 0 or not s.get("reason"):
                bad_rec += 1
                continue
            s = orig
            t = s.get("type")
        elif amt < 0:
            bad_rec += 1
        if t == "retainer_fee":
            m = s.get("month")
            ret_rec[m] = ret_rec.get(m, 0) + amt
            if r.get("source", {}).get("type") != "reversal" and per != m:
                bad_rec += 1
        elif t == "true_up":
            qe = s.get("quarter_end")
            tu_rec[qe] = tu_rec.get(qe, 0) + amt
            if r.get("source", {}).get("type") != "reversal" and per != qlast.get(qe):
                bad_rec += 1
        else:
            bad_rec += 1

    def exp_ret(m):
        return FEE if (m in MONTHS and m <= as_of_month) else 0

    inv = []
    inv.append(("only retainer and true-up billing items",
                z3.IntVal(bad_items) == 0))
    inv.append(("billing dates", z3.IntVal(bad_dates) == 0))
    inv.append(("true-up rate and amount", z3.IntVal(bad_rate) == 0))

    rb = [z3.IntVal(ret_billed.get(m, 0)) == z3.IntVal(exp_ret(m)) for m in
          sorted(set(MONTHS) | set(k for k in ret_billed if isinstance(k, str)))]
    rb += [z3.BoolVal(False) for k in ret_billed if not isinstance(k, str)]
    inv.append(("retainer fee billed once per month", z3.And(rb)))

    rr = [z3.IntVal(ret_rec.get(m, 0)) == z3.IntVal(exp_ret(m)) for m in
          sorted(set(MONTHS) | set(k for k in ret_rec if isinstance(k, str)))]
    rr += [z3.BoolVal(False) for k in ret_rec if not isinstance(k, str)]
    inv.append(("retainer fee revenue earned in month", z3.And(rr)))

    qkeys = [q for q, _ in QUARTERS]
    allq = sorted(set(qkeys) | set(k for k in list(tu_hours) + list(tu_rec) if isinstance(k, str)))
    th = [z3.IntVal(tu_hours.get(q, 0)) == z3.IntVal(exp_over.get(q, 0)) for q in allq]
    ta = [z3.IntVal(tu_amt.get(q, 0)) * 4 == z3.IntVal(exp_over.get(q, 0) * OVERAGE_RATE) for q in allq]
    inv.append(("true-up hours match overage", z3.And(th)))
    inv.append(("true-up amount matches overage", z3.And(ta)))
    tr = [z3.IntVal(tu_rec.get(q, 0)) * 4 == z3.IntVal(exp_over.get(q, 0) * OVERAGE_RATE) for q in allq]
    inv.append(("true-up revenue matches overage", z3.And(tr)))
    inv.append(("recognition lines valid", z3.IntVal(bad_rec) == 0))

    return {"invariants": inv, "unknown": []}
