import z3
import datetime
import calendar

TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = [("2026-04-30", ["2026-02", "2026-03", "2026-04"]),
            ("2026-07-31", ["2026-05", "2026-06", "2026-07"])]
INCLUDED_Q = 320  # 80 hours


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _mend(m):
    y, mo = int(m[:4]), int(m[5:7])
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def _fee(m):
    return 1880000 if m >= "2026-06" else 1760000


def _cap(m):
    return 320 if m >= "2026-05" else 160


def _rate(qe):
    return 24000 if qe >= "2026-06-01" else 22500


def _used(history, as_of):
    used = {m: 0 for m in TERM_MONTHS}
    asg = {}
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = _d(tc.get("week_start", ""))
        if ws is None:
            continue
        for i, h in enumerate(tc.get("hours_q", []) or []):
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            m = day.strftime("%Y-%m")
            if m in used and isinstance(h, int):
                used[m] += h
    return used


def check(history, ledger, action):
    inv = []
    unknown = []
    as_of = _d(action.get("as_of", ""))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    post = action.get("post", {}) or {}
    events = list((ledger.get("billing_events", []) or [])) + list(post.get("billing_events", []) or [])
    recs = list((ledger.get("recognition", []) or [])) + list(post.get("recognition", []) or [])

    due_months = [m for m in TERM_MONTHS if _mend(m) <= as_of]
    due_q = [(qe, ms) for qe, ms in QUARTERS if _d(qe) <= as_of]
    used = _used(history, as_of)

    # monthly overage
    carry = 0
    over = {}
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        over[m] = max(0, u - avail)
        carry = min(_cap(m), max(0, avail - u))
    exp_hours = {}
    for qe, ms in QUARTERS:
        exp_hours[qe] = sum(over[m] for m in ms)
    if _d("2026-07-31") <= as_of and over["2026-05"] > 0:
        unknown.append("Overage in May (before the $240 rate effective June 1) in a quarter invoiced after it: rate for those hours is ambiguous")

    # billing items
    bad_items = False
    retainer = {}
    trueup = {}
    for ev in events:
        edate = ev.get("date")
        for it in ev.get("items", []) or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items = True
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in due_months:
                    bad_items = True
                    continue
                retainer.setdefault(m, []).append((edate, it))
            elif comp == "true_up":
                qe = it.get("quarter_end")
                if qe not in [q for q, _ in due_q]:
                    bad_items = True
                    continue
                trueup.setdefault(qe, []).append((edate, it))
            else:
                bad_items = True
    inv.append(("only retainer fee and true-up billing, for due periods", z3.BoolVal(not bad_items)))

    for m in due_months:
        lst = retainer.get(m, [])
        amts = [z3.IntVal(it.get("amount", 0) if isinstance(it.get("amount", 0), int) else -1) for _, it in lst]
        date_ok = all(d == _mend(m).isoformat() for d, _ in lst)
        inv.append(("retainer fee billed once " + m,
                    z3.And(z3.BoolVal(len(lst) == 1 and date_ok),
                           z3.Sum(amts + [z3.IntVal(0)]) == z3.IntVal(_fee(m)))))

    for qe, ms in due_q:
        lst = trueup.get(qe, [])
        eh = exp_hours[qe]
        r = _rate(qe)
        ea = eh * r // 4
        amts = [z3.IntVal(it.get("amount", 0) if isinstance(it.get("amount", 0), int) else -1) for _, it in lst]
        ok = len(lst) <= 1 and all(d == qe for d, _ in lst)
        for _, it in lst:
            if it.get("hours_q") != eh or it.get("rate") != r:
                ok = False
        if eh > 0 and len(lst) != 1:
            ok = False
        inv.append(("true-up billed correctly " + qe,
                    z3.And(z3.BoolVal(ok), z3.Sum(amts + [z3.IntVal(0)]) == z3.IntVal(ea))))

    # recognition
    by_id = {}
    for r_ in recs:
        by_id[r_.get("id")] = r_

    def key_of(r_):
        s = r_.get("source", {}) or {}
        t = s.get("type")
        if t == "retainer_fee":
            return ("retainer_fee", s.get("month"))
        if t == "true_up":
            return ("true_up", s.get("quarter_end"))
        return None

    valid = True
    nets = {}
    period_ok = True
    for r_ in recs:
        s = r_.get("source", {}) or {}
        t = s.get("type")
        amt = r_.get("amount")
        if not isinstance(amt, int):
            valid = False
            continue
        if t in ("retainer_fee", "true_up"):
            k = key_of(r_)
            nets.setdefault(k, []).append(amt)
            if t == "retainer_fee":
                if r_.get("period") != k[1]:
                    period_ok = False
            else:
                if not isinstance(k[1], str) or r_.get("period") != k[1][:7]:
                    period_ok = False
        elif t == "reversal":
            orig = by_id.get(s.get("reverses"))
            if orig is None or not s.get("reason") or amt >= 0 or orig is r_:
                valid = False
                continue
            k = key_of(orig)
            if k is None:
                valid = False
                continue
            nets.setdefault(k, []).append(amt)
        else:
            valid = False
    inv.append(("recognition lines are allowed types and supported reversals", z3.BoolVal(valid)))
    inv.append(("recognition posted in correct period", z3.BoolVal(period_ok)))

    expected = {}
    for m in due_months:
        expected[("retainer_fee", m)] = _fee(m)
    for qe, ms in due_q:
        expected[("true_up", qe)] = exp_hours[qe] * _rate(qe) // 4
    for k, v in nets.items():
        if k not in expected:
            inv.append(("no recognition for period not due " + str(k), z3.BoolVal(False)))
    for k, v in expected.items():
        vals = [z3.IntVal(x) for x in nets.get(k, [])]
        inv.append(("recognised amount " + k[0] + " " + k[1],
                    z3.Sum(vals + [z3.IntVal(0)]) == z3.IntVal(v)))

    return {"invariants": inv, "unknown": unknown}
