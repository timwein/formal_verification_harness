import datetime
import functools

import z3

# ---- Contract constants (Retainer Services Agreement, no change orders on record) ----
TERM_START = "2026-04-01"
TERM_END = "2026-09-30"
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
RETAINER_CENTS = 700000          # $7,000 per month, invoiced on the 1st, earned in that month
INCLUDED_Q = 160                 # 40 hours included per month, in quarter-hours
CARRY_CAP_Q = 160                # carried-forward balance never exceeds 40 hours
RATE_CENTS_PER_HOUR = 17500      # $175 per hour overage; amount = hours_q * rate / 4
# Contract quarters: (quarter end date, months in quarter). Final month earns the true-up.
QUARTERS = [
    ("2026-06-30", ["2026-04", "2026-05", "2026-06"]),
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"]),
]
RECOGNISED_TYPES_ALLOWED = ("retainer_fee", "true_up")


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x)
    except Exception:
        return None


def _ieq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _B(x):
    return z3.BoolVal(bool(x))


def _conj(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    return z3.And(xs)


def _zsum(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return functools.reduce(lambda a, b: a + b, xs)


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    asof_m = as_of[:7]

    due_months = [m for m in TERM_MONTHS if m <= asof_m]
    due_qe = [qe for qe, _ in QUARTERS if qe <= as_of]

    # ---- Hours used per month from approved, billable timecards (quarter-hours) ----
    hours = {m: 0 for m in TERM_MONTHS}
    lo = TERM_START
    hi = min(as_of, TERM_END) if as_of else TERM_START
    for tc in history.get("timecards", []) or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start", ""))
        if ws is None:
            continue
        hq = tc.get("hours_q") or []
        for i, h in enumerate(list(hq)[:7]):
            hv = _int(h)
            if hv is None:
                continue
            d = (ws + datetime.timedelta(days=i)).isoformat()
            if lo <= d <= hi and d[:7] in hours:
                hours[d[:7]] += hv

    # ---- Carry-forward and monthly overage ----
    carry = 0
    over = {}
    for m in TERM_MONTHS:
        if m > asof_m:
            break
        avail = INCLUDED_Q + carry
        used = hours[m]
        over[m] = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))

    qover = {qe: sum(over.get(m, 0) for m in ms) for qe, ms in QUARTERS}
    qexp = {qe: qover[qe] * RATE_CENTS_PER_HOUR // 4 for qe, _ in QUARTERS}

    # ---- Billing items ----
    bill_items = []
    for ev in (ledger.get("billing_events", []) or []) + (post.get("billing_events", []) or []):
        if not isinstance(ev, dict):
            continue
        d = str(ev.get("date", ""))
        for it in ev.get("items", []) or []:
            if isinstance(it, dict):
                bill_items.append((d, it))
            else:
                bill_items.append((d, {"category": None}))

    kind_checks = []
    ret_item_checks = []
    ret_count = {m: 0 for m in TERM_MONTHS}
    tu_items = {qe: [] for qe, _ in QUARTERS}

    for d, it in bill_items:
        cat = it.get("category")
        comp = it.get("component")
        is_ret = cat == "Miscellaneous Adjustment" and comp == "retainer_fee"
        is_tu = cat == "Miscellaneous Adjustment" and comp == "true_up"
        kind_checks.append(_B(is_ret or is_tu))
        if is_ret:
            m = it.get("month")
            if m in ret_count:
                ret_count[m] += 1
            amt = _int(it.get("amount"))
            ok = _B(m in due_months and d == f"{m}-01") if isinstance(m, str) else _B(False)
            ret_item_checks.append(z3.And(ok, _ieq(amt, RETAINER_CENTS)))
        elif is_tu:
            qe = it.get("quarter_end")
            if qe in tu_items:
                tu_items[qe].append(it)
                amt = _int(it.get("amount"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                ok = _B(qe in due_qe and d == qe)
                ret_item_checks.append(_conj([
                    ok,
                    _ieq(hq, qover[qe]),
                    _ieq(rate, RATE_CENTS_PER_HOUR),
                    _ieq(amt, qexp[qe]),
                ]))
            else:
                ret_item_checks.append(_B(False))

    inv_billing_kinds = ("billing items are only retainer fees or quarterly true-ups",
                         _conj(kind_checks))
    inv_billing_items = ("retainer and true-up billing items match contract terms and dates",
                         _conj(ret_item_checks))

    inv_ret_once = ("retainer fee invoiced once per due month",
                    _conj([_ieq(ret_count[m], 1) for m in due_months]))
    inv_ret_none_future = ("no retainer fee invoiced for months not yet reached",
                           _conj([_ieq(ret_count[m], 0) for m in TERM_MONTHS if m not in due_months]))

    tu_checks = []
    for qe, _ in QUARTERS:
        items = tu_items[qe]
        if qe in due_qe:
            amt_sum = 0
            valid_amt = True
            for it in items:
                a = _int(it.get("amount"))
                if a is None:
                    valid_amt = False
                else:
                    amt_sum += a
            tu_checks.append(_conj([
                _B(len(items) <= 1),
                _B(valid_amt),
                _ieq(amt_sum, qexp[qe]) if valid_amt else _B(False),
            ]))
        else:
            tu_checks.append(_B(len(items) == 0))
    inv_tu = ("quarterly true-up billed once at computed overage, only after quarter end", _conj(tu_checks))

    # ---- Recognition lines ----
    rec_lines = []
    for ln in (ledger.get("recognition", []) or []) + (post.get("recognition", []) or []):
        if isinstance(ln, dict):
            rec_lines.append(ln)
    by_id = {}
    for ln in rec_lines:
        if ln.get("id") is not None:
            by_id.setdefault(ln.get("id"), ln)

    reversal_count = {}
    for ln in rec_lines:
        src = ln.get("source") or {}
        if isinstance(src, dict) and src.get("type") == "reversal":
            tgt = src.get("reverses")
            reversal_count[tgt] = reversal_count.get(tgt, 0) + 1

    def key_of(ln):
        src = ln.get("source") or {}
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            return ("ret", src.get("month"))
        if t == "true_up":
            return ("tu", src.get("quarter_end"))
        return None

    line_valid = []
    net = {}
    nonrev_count = {}
    rev_count = {}
    for ln in rec_lines:
        src = ln.get("source") or {}
        t = src.get("type") if isinstance(src, dict) else None
        period = ln.get("period")
        amt = _int(ln.get("amount"))
        period_ok = isinstance(period, str) and period <= asof_m
        key = None
        valid = False
        if t == "retainer_fee":
            m = src.get("month")
            key = ("ret", m)
            valid = _conj([
                _B(period_ok),
                _B(m in due_months and period == m),
                _ieq(amt, RETAINER_CENTS),
            ])
            nonrev_count[key] = nonrev_count.get(key, 0) + 1
        elif t == "true_up":
            qe = src.get("quarter_end")
            key = ("tu", qe)
            fm = None
            for q, ms in QUARTERS:
                if q == qe:
                    fm = ms[-1]
            valid = _conj([
                _B(period_ok),
                _B(qe in due_qe and fm is not None and period == fm),
                _ieq(amt, qexp.get(qe) if qe in qexp else None),
            ])
            nonrev_count[key] = nonrev_count.get(key, 0) + 1
        elif t == "reversal":
            tgt_id = src.get("reverses")
            tgt = by_id.get(tgt_id)
            reason = src.get("reason")
            if tgt is not None and tgt is not ln:
                tsrc = tgt.get("source") or {}
                tt = tsrc.get("type") if isinstance(tsrc, dict) else None
                tamt = _int(tgt.get("amount"))
                key = key_of(tgt)
                valid = _conj([
                    _B(period_ok),
                    _B(tt in RECOGNISED_TYPES_ALLOWED),
                    _B(tamt is not None and amt is not None and amt == -tamt),
                    _B(isinstance(reason, str) and reason.strip() != ""),
                    _B(reversal_count.get(tgt_id, 0) == 1),
                ])
                rev_count[key] = rev_count.get(key, 0) + 1
            else:
                valid = _B(False)
        else:
            valid = _B(False)

        line_valid.append(valid)
        if key is not None and amt is not None:
            net[key] = net.get(key, 0) + amt
        elif key is not None:
            net[key] = None  # unreadable amount; forces mismatch

    inv_lines = ("every recognition line is an allowed, dated, correctly amounted entry",
                 _conj(line_valid))

    # Expected earned amount per key
    expected = {}
    for m in TERM_MONTHS:
        expected[("ret", m)] = RETAINER_CENTS if m in due_months else 0
    for qe, _ in QUARTERS:
        expected[("tu", qe)] = qexp[qe] if qe in due_qe else 0

    net_checks = []
    dup_checks = []
    for k, exp in expected.items():
        v = net.get(k, 0)
        if v is None:
            net_checks.append(_B(False))
        else:
            net_checks.append(_ieq(v, exp) if True else None)
        dup_checks.append(_B(nonrev_count.get(k, 0) <= 1 + rev_count.get(k, 0)))

    inv_net = ("recognised revenue per retainer month and quarter equals amount earned to date",
               _conj(net_checks))
    inv_dup = ("no duplicate recognition for a month or quarter without a supporting reversal",
               _conj(dup_checks))

    # Cumulative recognition cannot exceed what is earned to date
    total_net_terms = []
    for k in expected:
        v = net.get(k, 0)
        if v is not None:
            total_net_terms.append(z3.IntVal(v))
    total_earned = sum(expected.values())
    inv_cap = ("cumulative recognised revenue does not exceed earned fees",
               _zsum(total_net_terms) <= z3.IntVal(total_earned))

    invariants = [
        ("billing kinds allowed", inv_billing_kinds[1]),
        ("billing items match contract", inv_billing_items[1]),
        ("retainer invoiced once per due month", inv_ret_once[1]),
        ("no retainer invoiced ahead of time", inv_ret_none_future[1]),
        ("true-up billed at computed overage", inv_tu),
        ("recognition lines allowed and valid", inv_lines[1]),
        ("recognition equals earned per month and quarter", inv_net[1]),
        ("no duplicate recognition", inv_dup[1]),
        ("recognition within earned fees", inv_cap),
    ]

    return {"invariants": invariants, "unknown": []}
