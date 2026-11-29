import z3
import datetime
import calendar

# ---- Contract figures (Retainer Services Agreement, Tidewater Plains) ----
_RET_CENTS = 1680000          # $16,800 monthly retainer, earned and invoiced in the month
_INCL_Q = 320                 # 80 included hours, in quarter-hours
_CARRY_CAP_Q = 160            # carried-forward balance never exceeds 40 hours
_RATE = 25000                 # $250 per hour overage, in cents per hour
_TERM_START = datetime.date(2026, 1, 1)
_TERM_END = datetime.date(2026, 6, 30)
_MONTHS = [(2026, m) for m in range(1, 7)]
_QTRS = [
    {"months": [(2026, 1), (2026, 2), (2026, 3)], "end": datetime.date(2026, 3, 31)},
    {"months": [(2026, 4), (2026, 5), (2026, 6)], "end": datetime.date(2026, 6, 30)},
]
_QEND = {q["end"]: i for i, q in enumerate(_QTRS)}
_ALLOWED_BILLING = {"retainer_fee", "true_up"}
_ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}


def _month_end(ym):
    y, m = ym
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _n(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return -1  # sentinel: never matches a valid figure


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _b(x):
    return z3.BoolVal(bool(x))


def _and(lst):
    lst = list(lst)
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(*lst)


def _usage(history, as_of):
    """Billable approved hours per month (quarter-hours), and pending billable hours."""
    use = {mm: 0 for mm in _MONTHS}
    pending = {}
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        status = tc.get("status")
        if ws is None or not isinstance(hq, list):
            continue
        if tc.get("billable") is not True:
            continue
        if status not in ("Approved", "Saved", "Submitted"):
            continue
        for i, h in enumerate(hq[:7]):
            hv = h if isinstance(h, int) and not isinstance(h, bool) else None
            if hv is None or hv <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day < _TERM_START or day > _TERM_END or day > as_of:
                continue
            mk = (day.year, day.month)
            if status == "Approved":
                use[mk] = use.get(mk, 0) + hv
            else:
                pending[mk] = pending.get(mk, 0) + hv
    return use, pending


def _overage(use):
    carry = 0
    over = {}
    for mm in _MONTHS:
        avail = _INCL_Q + carry
        used = use.get(mm, 0)
        over[mm] = max(0, used - avail)
        left = avail - used
        carry = min(_CARRY_CAP_Q, max(0, left))
    return over


def _key_period(key):
    if key[0] == "ret":
        return key[1]
    end = _QTRS[key[1]]["end"]
    return (end.year, end.month)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_a_date", z3.BoolVal(False))],
                "unknown": ["action has no valid as_of date"]}

    unknown = []
    use, pending = _usage(history, as_of)
    over_m = _overage(use)
    over_q = [sum(over_m[mm] for mm in q["months"]) for q in _QTRS]
    exp_tu_amt = [o * _RATE // 4 for o in over_q]
    due_m = {mm: _month_end(mm) <= as_of for mm in _MONTHS}
    due_q = [q["end"] <= as_of for q in _QTRS]

    for qi, q in enumerate(_QTRS):
        if due_q[qi] and any(pending.get(mm, 0) > 0 for mm in q["months"]):
            unknown.append("billable timecards not yet approved fall in a closed quarter; "
                           "true-up may change when they are decided")

    # ---------------- billing events ----------------
    events = _list(ledger.get("billing_events")) + _list(post.get("billing_events"))
    bad_bill = 0
    bad_dates = 0
    ret_items = {mm: [] for mm in _MONTHS}
    tu_items = [[] for _ in _QTRS]
    for ev in events:
        if not isinstance(ev, dict):
            bad_bill += 1
            continue
        ed = _d(ev.get("date"))
        if ed is None or ed < _TERM_START or ed > _TERM_END or ed > as_of:
            bad_dates += 1
        for it in _list(ev.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                bad_bill += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                mm = _ym(it.get("month"))
                if mm not in ret_items:
                    bad_bill += 1
                    continue
                ret_items[mm].append({"amount": _n(it.get("amount")), "date": ed})
            elif comp == "true_up":
                qe = _d(it.get("quarter_end"))
                if qe not in _QEND:
                    bad_bill += 1
                    continue
                tu_items[_QEND[qe]].append({
                    "hours": _n(it.get("hours_q")),
                    "rate": _n(it.get("rate")),
                    "amount": _n(it.get("amount")),
                    "date": ed,
                })
            else:
                bad_bill += 1

    ret_cnt, ret_chk = [], []
    for mm in _MONTHS:
        items = ret_items[mm]
        ret_cnt.append(_eq(len(items), 1 if due_m[mm] else 0))
        for it in items:
            ret_chk.append(_eq(it["amount"], _RET_CENTS))
            ret_chk.append(_b(it["date"] == _month_end(mm)))

    tu_cnt, tu_chk = [], []
    for qi, q in enumerate(_QTRS):
        items = tu_items[qi]
        tu_cnt.append(_eq(len(items), 1 if due_q[qi] else 0))
        for it in items:
            tu_chk.append(_eq(it["hours"], over_q[qi]))
            tu_chk.append(_eq(it["rate"], _RATE))
            tu_chk.append(z3.IntVal(it["amount"]) ==
                          z3.IntVal(it["hours"]) * z3.IntVal(it["rate"]) / z3.IntVal(4))
            tu_chk.append(_b(it["date"] == q["end"]))

    # ---------------- recognition lines ----------------
    rec_lines = _list(ledger.get("recognition")) + _list(post.get("recognition"))
    bad_rec = 0
    originals = []
    reversals = []
    for r in rec_lines:
        if not isinstance(r, dict):
            bad_rec += 1
            continue
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _n(r.get("amount"))
        period = _ym(r.get("period"))
        if t == "reversal":
            reversals.append({"line": r, "src": src, "amt": amt, "period": period})
            continue
        key = None
        if t == "retainer_fee":
            mm = _ym(src.get("month"))
            if mm in ret_items:
                key = ("ret", mm)
        elif t == "true_up":
            qe = _d(src.get("quarter_end"))
            if qe in _QEND:
                key = ("tu", _QEND[qe])
        if key is None:
            bad_rec += 1
            continue
        if t not in _ALLOWED_SOURCES:
            bad_rec += 1
        originals.append({"id": r.get("id"), "key": key, "amt": amt, "period": period})

    if not isinstance(originals, list):
        originals = []

    by_id = {}
    for o in originals:
        if isinstance(o["id"], str) and o["id"] not in by_id:
            by_id[o["id"]] = o

    def _exp_amt(key):
        return _RET_CENTS if key[0] == "ret" else exp_tu_amt[key[1]]

    rec_chk = []
    lines_by_key = {}
    for o in originals:
        key = o["key"]
        rec_chk.append(_eq(o["amt"], _exp_amt(key)))
        rec_chk.append(_b(o["period"] == _key_period(key)))
        lines_by_key.setdefault(key, []).append(o["amt"])

    rev_chk = []
    for rv in reversals:
        r = rv["line"]
        tgt = by_id.get(_dict(rv["src"]).get("reverses"))
        reason = _dict(rv["src"]).get("reason")
        if tgt is None:
            rev_chk.append(z3.BoolVal(False))
            continue
        rev_chk.append(_eq(rv["amt"], -tgt["amt"]))
        rev_chk.append(_b(isinstance(reason, str) and reason.strip() != ""))
        rev_chk.append(_b(rv["period"] is not None and rv["period"] == tgt["period"]))
        lines_by_key.setdefault(tgt["key"], []).append(rv["amt"])

    # net recognised per obligation period must equal what is earned
    net_chk = []
    for mm in _MONTHS:
        key = ("ret", mm)
        net = sum(lines_by_key.get(key, []))
        net_chk.append(_eq(net, _RET_CENTS if due_m[mm] else 0))
    for qi in range(len(_QTRS)):
        key = ("tu", qi)
        net = sum(lines_by_key.get(key, []))
        net_chk.append(_eq(net, exp_tu_amt[qi] if due_q[qi] else 0))

    invariants = [
        ("billing_items_are_contract_items", _eq(bad_bill, 0)),
        ("billing_event_dates_within_term_and_as_of", _eq(bad_dates, 0)),
        ("recognition_lines_are_contract_sources", _eq(bad_rec, 0)),
        ("retainer_invoice_amount_and_date", _and(ret_chk)),
        ("retainer_billed_once_per_month", _and(ret_cnt)),
        ("true_up_invoice_hours_rate_amount_date", _and(tu_chk)),
        ("true_up_billed_once_per_quarter", _and(tu_cnt)),
        ("recognition_amounts_and_periods", _and(rec_chk)),
        ("reversals_explicit_and_valid", _and(rev_chk)),
        ("recognition_net_equals_earned", _and(net_chk)),
    ]
    return {"invariants": invariants, "unknown": unknown}
