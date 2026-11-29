import z3
import datetime
import calendar

TERM_START = (2025, 11)
N_MONTHS = 18  # Nov 2025 .. Apr 2027
FEE = 410000
INCLUDED_Q = 80
CARRY_CAP_Q = 40
OVER_RATE = 21500


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _midx(y, m):
    return (y - TERM_START[0]) * 12 + m - TERM_START[1]


def _mstr(i):
    t = TERM_START[1] - 1 + i
    return "%04d-%02d" % (TERM_START[0] + t // 12, t % 12 + 1)


def _mend(i):
    t = TERM_START[1] - 1 + i
    y, m = TERM_START[0] + t // 12, t % 12 + 1
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _mstart(i):
    t = TERM_START[1] - 1 + i
    return datetime.date(TERM_START[0] + t // 12, t % 12 + 1, 1)


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    asof = _d(action.get("as_of", ""))
    if asof is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    ai = min(_midx(asof.year, asof.month), N_MONTHS - 1)

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # usage
    asg = {a.get("id"): a for a in (history.get("assignments") or [])}
    used = [0] * N_MONTHS
    for tc in history.get("timecards") or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start", ""))
        hrs = tc.get("hours_q") or []
        if ws is None:
            continue
        for i, h in enumerate(hrs[:7]):
            if _int(h) is None:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > asof:
                continue
            k = _midx(day.year, day.month)
            if 0 <= k < N_MONTHS:
                used[k] += h
    over = [0] * N_MONTHS
    carry = 0
    for k in range(N_MONTHS):
        avail = INCLUDED_Q + carry
        over[k] = max(0, used[k] - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used[k]))
    nq = N_MONTHS // 3
    qover = [sum(over[3 * q:3 * q + 3]) for q in range(nq)]
    qend_dates = {_mend(3 * q + 2): q for q in range(nq)}

    # billing items
    items_ok = True
    ret_count = {}
    tu_count = {}
    tu_hours = {}
    ids = []
    for ev in events:
        if not isinstance(ev, dict):
            items_ok = False
            continue
        ids.append(ev.get("id"))
        ed = _d(ev.get("date", ""))
        if ed is None or ed > asof:
            items_ok = False
        for it in ev.get("items") or []:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                items_ok = False
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                md = _d((it.get("month") or "") + "-01") if isinstance(it.get("month"), str) else None
                if md is None:
                    items_ok = False
                    continue
                k = _midx(md.year, md.month)
                if not (0 <= k <= ai) or it.get("amount") != FEE or ed != md:
                    items_ok = False
                    continue
                ret_count[k] = ret_count.get(k, 0) + 1
            elif comp == "true_up":
                qd = _d(it.get("quarter_end", "")) if isinstance(it.get("quarter_end"), str) else None
                if qd is None or qd not in qend_dates or qd > asof or ed != qd:
                    items_ok = False
                    continue
                q = qend_dates[qd]
                h = _int(it.get("hours_q"))
                a = _int(it.get("amount"))
                if h is None or a is None or it.get("rate") != OVER_RATE or a * 4 != h * OVER_RATE or h <= 0:
                    items_ok = False
                    continue
                tu_count[q] = tu_count.get(q, 0) + 1
                tu_hours[q] = tu_hours.get(q, 0) + h
            else:
                items_ok = False

    ret_ok = all(ret_count.get(k, 0) == 1 for k in range(ai + 1)) if ai >= 0 else True
    complete_q = [q for q in range(nq) if _mend(3 * q + 2) <= asof]
    tu_ok = True
    for q in range(nq):
        if q in complete_q:
            exp_c = 1 if qover[q] > 0 else 0
            if tu_count.get(q, 0) != exp_c or tu_hours.get(q, 0) != qover[q]:
                tu_ok = False
        elif tu_count.get(q, 0) != 0:
            tu_ok = False

    # recognition
    rec_ok = True
    byid = {}
    for r in recs:
        if isinstance(r, dict):
            byid[r.get("id")] = r
        ids.append(r.get("id") if isinstance(r, dict) else None)
    ret_net = {}
    tu_net = {}
    rev_total = {}
    for r in recs:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        amt = _int(r.get("amount"))
        src = r.get("source")
        per = r.get("period")
        pd = _d(per + "-01") if isinstance(per, str) else None
        if amt is None or not isinstance(src, dict) or pd is None or _midx(pd.year, pd.month) > ai:
            rec_ok = False
            continue
        t = src.get("type")
        if t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or amt >= 0 or not isinstance(reason, str) or not reason.strip():
                rec_ok = False
                continue
            rev_total[tgt.get("id")] = rev_total.get(tgt.get("id"), 0) + amt
        elif t not in ("retainer_fee", "true_up"):
            rec_ok = False
    for r in recs:
        if not isinstance(r, dict) or not isinstance(r.get("source"), dict):
            continue
        src = r["source"]
        amt = _int(r.get("amount"))
        per = r.get("period")
        t = src.get("type")
        net = None
        if amt is None:
            continue
        if t == "reversal":
            continue
        net = amt + rev_total.get(r.get("id"), 0)
        if net < 0:
            rec_ok = False
        if t == "retainer_fee":
            md = _d(src.get("month", "") + "-01") if isinstance(src.get("month"), str) else None
            if md is None:
                rec_ok = False
                continue
            k = _midx(md.year, md.month)
            if not (0 <= k <= ai) or per != _mstr(k):
                rec_ok = False
                continue
            ret_net[k] = ret_net.get(k, 0) + net
        elif t == "true_up":
            qd = _d(src.get("quarter_end", "")) if isinstance(src.get("quarter_end"), str) else None
            if qd is None or qd not in qend_dates or qd > asof:
                rec_ok = False
                continue
            q = qend_dates[qd]
            if per != _mstr(3 * q + 2):
                rec_ok = False
                continue
            tu_net[q] = tu_net.get(q, 0) + net
    ret_rec = z3.And([z3.IntVal(ret_net.get(k, 0)) == z3.IntVal(FEE) for k in range(ai + 1)] + [z3.BoolVal(True)])
    tu_terms = []
    for q in range(nq):
        exp = qover[q] * OVER_RATE // 4 if q in complete_q else 0
        tu_terms.append(z3.IntVal(tu_net.get(q, 0)) == z3.IntVal(exp))
    tu_rec = z3.And(tu_terms)

    ids_clean = [i for i in ids if i is not None]
    unique = len(ids_clean) == len(set(ids_clean)) and len(ids_clean) == len(ids)

    return {
        "invariants": [
            ("billing items allowed and correct", z3.BoolVal(items_ok)),
            ("retainer fee invoiced once per month", z3.BoolVal(ret_ok)),
            ("quarterly true-up matches hours used", z3.BoolVal(tu_ok)),
            ("recognition lines valid", z3.BoolVal(rec_ok)),
            ("retainer revenue earned in its month", ret_rec),
            ("true-up revenue earned in quarter final month", tu_rec),
            ("unique ids", z3.BoolVal(unique)),
        ],
        "unknown": [],
    }
