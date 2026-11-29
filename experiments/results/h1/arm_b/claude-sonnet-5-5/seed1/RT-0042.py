import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
FEE = 700000
INCLUDED_Q = 160
CAP_Q = 160
RATE = 17500
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
QUARTERS = [
    {"end": "2026-06-30", "months": MONTHS[0:3]},
    {"end": "2026-09-30", "months": MONTHS[3:6]},
]


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(v):
    try:
        return int(v)
    except Exception:
        return 0


def _eq(total, expected):
    return z3.Sum([z3.IntVal(total)]) == z3.IntVal(expected)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(1900, 1, 1)

    # ---- usage per month
    used = {m: 0 for m in MONTHS}
    seen = set()
    asg = {}
    for tc in history.get("timecards", []) or []:
        try:
            if tc.get("status") != "Approved" or not tc.get("billable", True):
                continue
            tid = tc.get("id")
            if tid in seen:
                continue
            seen.add(tid)
            ws = _d(tc.get("week_start"))
            if ws is None:
                continue
            for k, h in enumerate(tc.get("hours_q") or []):
                day = ws + datetime.timedelta(days=k)
                if day > as_of or day < TERM_START or day > TERM_END:
                    continue
                used[day.strftime("%Y-%m")] += _i(h)
        except Exception:
            continue

    overage = {}
    carry = 0
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(CAP_Q, max(0, avail - u))

    def month_start(m):
        return _d(m + "-01")

    due_months = [m for m in MONTHS if month_start(m) <= as_of]
    due_q = [q for q in QUARTERS if _d(q["end"]) <= as_of]
    exp_over = {q["end"]: sum(overage[m] for m in q["months"]) for q in due_q}
    exp_tu = {e: h * RATE // 4 for e, h in exp_over.items()}

    # ---- billing
    bad_items = 0
    ret_tot = {}
    tu_tot = {}
    tu_hours = {}
    ret_date_bad = 0
    tu_date_bad = 0
    tu_inconsistent = 0
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    for ev in events:
        try:
            edate = str(ev.get("date"))
            for it in ev.get("items", []) or []:
                if it.get("category") != "Miscellaneous Adjustment":
                    bad_items += 1
                    continue
                comp = it.get("component")
                if comp == "retainer_fee":
                    m = str(it.get("month"))
                    ret_tot[m] = ret_tot.get(m, 0) + _i(it.get("amount"))
                    if edate != m + "-01":
                        ret_date_bad += 1
                elif comp == "true_up":
                    qe = str(it.get("quarter_end"))
                    amt = _i(it.get("amount"))
                    h = _i(it.get("hours_q"))
                    tu_tot[qe] = tu_tot.get(qe, 0) + amt
                    tu_hours[qe] = tu_hours.get(qe, 0) + h
                    if edate != qe:
                        tu_date_bad += 1
                    if _i(it.get("rate")) != RATE or h * RATE != amt * 4:
                        tu_inconsistent += 1
                else:
                    bad_items += 1
        except Exception:
            bad_items += 1

    # ---- recognition
    rec_lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    by_id = {}
    for ln in rec_lines:
        try:
            by_id[ln.get("id")] = ln
        except Exception:
            pass
    bad_rec = 0
    rev_bad = 0
    period_bad = 0
    rret = {}
    rtu = {}

    def key_of(ln):
        src = ln.get("source") or {}
        t = src.get("type")
        if t == "retainer_fee":
            m = str(src.get("month"))
            if str(ln.get("period")) != m:
                return "pbad", None
            return "R", m
        if t == "true_up":
            qe = str(src.get("quarter_end"))
            last = None
            for q in QUARTERS:
                if q["end"] == qe:
                    last = q["months"][-1]
            if last is None or str(ln.get("period")) != last:
                return "pbad", None
            return "T", qe
        return None, None

    for ln in rec_lines:
        try:
            src = ln.get("source") or {}
            t = src.get("type")
            amt = _i(ln.get("amount"))
            if t == "reversal":
                tgt = by_id.get(src.get("reverses"))
                if tgt is None or not str(src.get("reason") or "").strip() or amt >= 0:
                    rev_bad += 1
                    continue
                k, v = key_of(tgt)
                if k is None or k == "pbad":
                    rev_bad += 1
                    continue
            else:
                k, v = key_of(ln)
                if k == "pbad":
                    period_bad += 1
                    continue
                if k is None:
                    bad_rec += 1
                    continue
            d = rret if k == "R" else rtu
            d[v] = d.get(v, 0) + amt
        except Exception:
            bad_rec += 1

    inv = []
    inv.append(("no disallowed billing items", z3.IntVal(bad_items) == 0))
    ok = z3.And([_eq(ret_tot.get(m, 0), FEE) for m in due_months]) if due_months else z3.BoolVal(True)
    inv.append(("retainer billed once per month", ok))
    unexp_r = [m for m in ret_tot if m not in due_months]
    inv.append(("no retainer billed outside term", z3.IntVal(len(unexp_r)) == 0))
    inv.append(("retainer invoice date", z3.IntVal(ret_date_bad) == 0))
    ok = z3.And([_eq(tu_tot.get(e, 0), exp_tu[e]) for e in exp_tu]) if exp_tu else z3.BoolVal(True)
    inv.append(("true-up amount correct", ok))
    ok = z3.And([_eq(tu_hours.get(e, 0), exp_over[e]) for e in exp_over]) if exp_over else z3.BoolVal(True)
    inv.append(("true-up hours correct", ok))
    unexp_t = [e for e in tu_tot if e not in exp_tu]
    inv.append(("no true-up outside due quarter", z3.IntVal(len(unexp_t)) == 0))
    inv.append(("true-up rate and arithmetic", z3.IntVal(tu_inconsistent) == 0))
    inv.append(("true-up invoice date", z3.IntVal(tu_date_bad) == 0))
    inv.append(("no disallowed recognition", z3.IntVal(bad_rec) == 0))
    inv.append(("recognition period matches", z3.IntVal(period_bad) == 0))
    inv.append(("reversals supported", z3.IntVal(rev_bad) == 0))
    ok = z3.And([_eq(rret.get(m, 0), FEE) for m in due_months]) if due_months else z3.BoolVal(True)
    inv.append(("retainer revenue each month", ok))
    unexp = [m for m in rret if m not in due_months]
    inv.append(("no retainer revenue outside term", z3.IntVal(len(unexp)) == 0))
    ok = z3.And([_eq(rtu.get(e, 0), exp_tu[e]) for e in exp_tu]) if exp_tu else z3.BoolVal(True)
    inv.append(("true-up revenue correct", ok))
    unexp = [e for e in rtu if e not in exp_tu]
    inv.append(("no true-up revenue before due", z3.IntVal(len(unexp)) == 0))

    return {"invariants": inv, "unknown": []}
