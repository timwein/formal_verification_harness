import z3
from datetime import date, timedelta
import calendar

FEE_OLD = 560000          # $5,600 (Feb 2026 - Jan 2027)
FEE_NEW = 580000          # $5,800 from CO-1 effective 2027-02-01 (supersedes the 5% adjustment)
CO1_MONTH = (2027, 2)
TERM_START = (2026, 2)
N_MONTHS = 24             # Feb 2026 .. Jan 2028
INCLUDED_Q = 160          # 40 hours per month
CARRY_CAP_Q = 80          # 20 hours
OVERAGE_RATE = 16000      # cents per hour
Q_RATE = OVERAGE_RATE // 4  # cents per quarter-hour


def _mi(k):
    y = TERM_START[0] + (TERM_START[1] - 1 + k) // 12
    m = (TERM_START[1] - 1 + k) % 12 + 1
    return y, m


def _ms(k):
    y, m = _mi(k)
    return "%04d-%02d" % (y, m)


def _fee(k):
    return FEE_NEW if _mi(k) >= CO1_MONTH else FEE_OLD


def _qend(qk):
    y, m = _mi(3 * qk + 2)
    return date(y, m, calendar.monthrange(y, m)[1])


def _month_index(s):
    for k in range(N_MONTHS):
        if _ms(k) == s:
            return k
    return None


def check(history, ledger, action):
    inv = []
    unknown = []
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    try:
        as_of = date.fromisoformat(str(action.get("as_of")))
    except Exception:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    as_of_m = (as_of.year, as_of.month)

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- billing items
    bad_items = 0
    retainer = []   # (month_str, amount, event_date)
    trueups = []    # (quarter_end, hours_q, rate, amount, event_date)
    ev_ids = []
    for e in events:
        ev_ids.append(e.get("id"))
        for it in (e.get("items") or []):
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee":
                retainer.append((str(it.get("month")), it.get("amount", 0), str(e.get("date")), it))
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up":
                trueups.append((str(it.get("quarter_end")), it.get("hours_q", 0), it.get("rate", 0),
                                it.get("amount", 0), str(e.get("date"))))
            else:
                bad_items += 1
    inv.append(("only retainer fee and true-up billing items allowed", z3.BoolVal(bad_items == 0)))

    rec_ids = [r.get("id") for r in recs]
    inv.append(("unique ids", z3.BoolVal(len(set(map(str, ev_ids))) == len(ev_ids)
                                         and len(set(map(str, rec_ids))) == len(rec_ids))))

    def num(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else 0

    # ---- retainer billing
    conds = []
    for (ms, amt, d, it) in retainer:
        k = _month_index(ms)
        if k is None or _mi(k) > as_of_m or d != ms + "-01":
            conds.append(z3.BoolVal(False))
    for k in range(N_MONTHS):
        if _mi(k) > as_of_m:
            continue
        ms = _ms(k)
        amts = [num(a) for (m, a, d, it) in retainer if m == ms]
        conds.append(z3.IntVal(len(amts)) == 1)
        conds.append(z3.Sum([z3.IntVal(a) for a in amts] + [z3.IntVal(0)]) == z3.IntVal(_fee(k)))
    inv.append(("monthly retainer billed once at correct fee on first of month",
                z3.And(conds) if conds else z3.BoolVal(True)))

    # ---- hours used
    cards = {}
    for tc in (history.get("timecards") or []):
        cards[str(tc.get("id"))] = tc
    used = [0] * N_MONTHS
    for tc in cards.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        try:
            ws = date.fromisoformat(str(tc.get("week_start")))
        except Exception:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            dd = ws + timedelta(days=i)
            if dd > as_of or not isinstance(h, int):
                continue
            k = _month_index("%04d-%02d" % (dd.year, dd.month))
            if k is not None:
                used[k] += h

    # ---- quarterly overage
    carry = 0
    over = {}
    for qk in range(8):
        u = sum(used[3 * qk:3 * qk + 3])
        avail = 3 * INCLUDED_Q + carry
        over[qk] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    due = [qk for qk in range(8) if _qend(qk) <= as_of]
    qends = {_qend(qk).isoformat(): qk for qk in range(8)}

    conds = []
    for (qe, h, r, a, d) in trueups:
        if qe not in qends or qends[qe] not in due or d != qe:
            conds.append(z3.BoolVal(False))
    for qk in due:
        qe = _qend(qk).isoformat()
        items = [t for t in trueups if t[0] == qe]
        o = over[qk]
        conds.append(z3.IntVal(len(items)) == (1 if o > 0 else 0))
        conds.append(z3.Sum([z3.IntVal(num(t[1])) for t in items] + [z3.IntVal(0)]) == z3.IntVal(o))
        conds.append(z3.Sum([z3.IntVal(num(t[3])) for t in items] + [z3.IntVal(0)]) == z3.IntVal(o * Q_RATE))
        for t in items:
            conds.append(z3.IntVal(num(t[2])) == z3.IntVal(OVERAGE_RATE))
            conds.append(z3.IntVal(num(t[3])) == z3.IntVal(num(t[1])) * z3.IntVal(num(t[2])) / 4
                         if False else z3.IntVal(num(t[3]) * 4) == z3.IntVal(num(t[1]) * num(t[2])))
    inv.append(("quarterly true-up billed correctly from approved hours",
                z3.And(conds) if conds else z3.BoolVal(True)))

    # ---- recognition
    by_id = {str(r.get("id")): r for r in recs}
    rev_by_target = {}
    rec_bad = 0
    rev_bad = 0
    ret_lines = {}
    tu_lines = {}
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = num(r.get("amount", 0))
        per = str(r.get("period"))
        pk = _month_index(per)
        if pk is not None and _mi(pk) > as_of_m:
            rec_bad += 1
        if t == "retainer_fee":
            ms = str(src.get("month"))
            if per != ms or _month_index(ms) is None:
                rec_bad += 1
            ret_lines.setdefault(ms, []).append(r)
        elif t == "true_up":
            qe = str(src.get("quarter_end"))
            if qe not in qends or qends[qe] not in due or per != qe[:7]:
                rec_bad += 1
            tu_lines.setdefault(qe, []).append(r)
        elif t == "reversal":
            tgt = by_id.get(str(src.get("reverses")))
            if (tgt is None or amt >= 0 or not src.get("reason")
                    or (tgt.get("source") or {}).get("type") not in ("retainer_fee", "true_up")):
                rev_bad += 1
            else:
                rev_by_target.setdefault(str(src.get("reverses")), []).append(amt)
        else:
            rec_bad += 1
    for tid, lst in rev_by_target.items():
        if sum(lst) + num(by_id[tid].get("amount", 0)) < 0:
            rev_bad += 1
    inv.append(("recognition lines of allowed kind and period", z3.BoolVal(rec_bad == 0)))
    inv.append(("reversals explicit and supported", z3.BoolVal(rev_bad == 0)))

    def net(lines):
        s = 0
        for l in lines:
            s += num(l.get("amount", 0)) + sum(rev_by_target.get(str(l.get("id")), []))
        return s

    conds = []
    for k in range(N_MONTHS):
        if _mi(k) > as_of_m:
            continue
        conds.append(z3.IntVal(net(ret_lines.get(_ms(k), []))) == z3.IntVal(_fee(k)))
    inv.append(("retainer revenue recognised in its month at the fee", z3.And(conds) if conds else z3.BoolVal(True)))

    conds = []
    for qk in due:
        qe = _qend(qk).isoformat()
        conds.append(z3.IntVal(net(tu_lines.get(qe, []))) == z3.IntVal(over[qk] * Q_RATE))
    inv.append(("true-up revenue recognised in final month of quarter", z3.And(conds) if conds else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": unknown}
