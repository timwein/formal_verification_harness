import z3
import datetime
import calendar

FEE = 460000
INCL_Q = 80          # 20 hours in quarter-hours
CAP_Q = 80
RATE = 26500         # cents per hour
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
QUARTERS = [MONTHS[0:3], MONTHS[3:6], MONTHS[6:7]]


def _ld(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _mend(p):
    y, m = int(p[:4]), int(p[5:7])
    return _ld(y, m).isoformat()


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = action.get("as_of") or ""
    ao = _d(as_of)
    ao_s = ao.isoformat() if ao else "0000-00-00"
    ao_m = ao_s[:7]

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    events = [e for e in events if isinstance(e, dict)]
    recs = [r for r in recs if isinstance(r, dict)]

    exp_months = [m for m in MONTHS if m <= ao_m]
    quarters = []
    for q in QUARTERS:
        qend = _mend(q[-1])
        quarters.append((q, qend, qend <= ao_s))
    ended = {qend: q for q, qend, ok in quarters if ok}

    # overage computation
    used = {}
    for i, q in enumerate(QUARTERS):
        used[i] = 0
    q_of_day = {}
    for i, q in enumerate(QUARTERS):
        for m in q:
            y, mm = int(m[:4]), int(m[5:7])
            for d in range(1, calendar.monthrange(y, mm)[1] + 1):
                q_of_day[datetime.date(y, mm, d)] = i
    asg_ok = True
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start") or "")
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for k, h in enumerate(hrs[:7]):
            day = ws + datetime.timedelta(days=k)
            if day > ao or day not in q_of_day or _int(h) is None:
                continue
            used[q_of_day[day]] += h
    over = {}
    carry = 0
    for i, q in enumerate(QUARTERS):
        incl = INCL_Q * len(q)
        over[i] = max(0, used[i] - incl - carry)
        carry = min(CAP_Q, max(0, carry + incl - used[i]))

    # flatten items
    items = []
    bad_events = 0
    for e in events:
        ed = e.get("date")
        if not (_d(ed or "") and _d(ed) <= ao):
            bad_events += 1
        its = e.get("items")
        if not isinstance(its, list):
            continue
        for it in its:
            items.append((e, it if isinstance(it, dict) else {}))

    disallowed = 0
    bad_dates = 0
    ret_items = {m: [] for m in exp_months}
    tu_items = {qe: [] for qe in ended}
    for e, it in items:
        comp = it.get("component")
        if it.get("category") != "Miscellaneous Adjustment":
            disallowed += 1
        elif comp == "retainer_fee":
            m = it.get("month")
            if m in ret_items:
                ret_items[m].append((e, it))
                if e.get("date") != m + "-01":
                    bad_dates += 1
            else:
                disallowed += 1
        elif comp == "true_up":
            qe = it.get("quarter_end")
            if qe in tu_items:
                tu_items[qe].append((e, it))
                if e.get("date") != qe:
                    bad_dates += 1
            else:
                disallowed += 1
        else:
            disallowed += 1

    invs = []
    invs.append(("billing dates not after as_of", z3.IntVal(bad_events) == 0))
    invs.append(("only retainer and true-up billing in term", z3.IntVal(disallowed) == 0))
    invs.append(("billing event dates match contract", z3.IntVal(bad_dates) == 0))

    # retainer billing
    bad = 0
    for m in exp_months:
        lst = ret_items[m]
        tot = sum(_int(it.get("amount")) or 0 for _, it in lst)
        if not (len(lst) == 1 and tot == FEE):
            bad += 1
        invs.append(("retainer invoiced once at fee " + m,
                     z3.And(z3.IntVal(len(lst)) == 1,
                            z3.Sum([z3.IntVal(_int(it.get("amount")) or 0) for _, it in lst] + [z3.IntVal(0)]) == z3.IntVal(FEE))))

    # true-up billing
    for i, (q, qe, ok) in enumerate(quarters):
        if not ok:
            continue
        lst = tu_items[qe]
        o = over[i]
        exp_amt = o * RATE // 4
        if o == 0:
            cond = z3.IntVal(len(lst)) == 0
        else:
            good = False
            if len(lst) == 1:
                it = lst[0][1]
                good = (_int(it.get("hours_q")) == o and _int(it.get("rate")) == RATE
                        and _int(it.get("amount")) == exp_amt)
            cond = z3.BoolVal(good)
        invs.append(("true-up invoice correct " + qe, cond))

    # recognition
    ids = {}
    for r in recs:
        if isinstance(r.get("id"), str):
            ids[r["id"]] = r
    bad_rec = 0
    reversal_net = {}
    for r in recs:
        s = r.get("source")
        s = s if isinstance(s, dict) else {}
        t = s.get("type")
        amt = _int(r.get("amount"))
        per = r.get("period")
        if amt is None or not isinstance(per, str) or per > ao_m or per not in MONTHS:
            bad_rec += 1
            continue
        if t == "retainer_fee":
            if s.get("month") not in exp_months or per != s.get("month"):
                bad_rec += 1
        elif t == "true_up":
            qe = s.get("quarter_end")
            if qe not in ended or per != ended[qe][-1]:
                bad_rec += 1
        elif t == "reversal":
            tg = ids.get(s.get("reverses"))
            reason = s.get("reason")
            if (tg is None or amt >= 0 or not isinstance(reason, str) or not reason.strip()
                    or (tg.get("source") or {}).get("type") == "reversal"):
                bad_rec += 1
            else:
                reversal_net[s["reverses"]] = reversal_net.get(s["reverses"], 0) + amt
        else:
            bad_rec += 1
    invs.append(("recognition lines valid", z3.IntVal(bad_rec) == 0))

    def net(typ, key, val):
        tot = 0
        for r in recs:
            s = r.get("source")
            if isinstance(s, dict) and s.get("type") == typ and s.get(key) == val:
                a = _int(r.get("amount"))
                if a is None:
                    continue
                tot += a + reversal_net.get(r.get("id"), 0)
        return tot

    for m in exp_months:
        invs.append(("retainer revenue " + m, z3.IntVal(net("retainer_fee", "month", m)) == z3.IntVal(FEE)))
    for i, (q, qe, ok) in enumerate(quarters):
        if not ok:
            continue
        invs.append(("true-up revenue " + qe,
                     z3.IntVal(net("true_up", "quarter_end", qe)) == z3.IntVal(over[i] * RATE // 4)))

    return {"invariants": invs, "unknown": []}
