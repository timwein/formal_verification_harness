import calendar
import datetime
from collections import defaultdict

import z3

# ---- Contract figures (integer cents / quarter-hours) ----
FEE_BEFORE_CO1 = 1200000        # $12,000 per month
FEE_FROM_CO1 = 1800000          # $18,000 per month (Change Order No. 1)
CO1_EFFECTIVE = datetime.date(2026, 11, 1)
INCLUDED_Q_BEFORE_CO1 = 320     # 80 hours = 320 quarter-hours
INCLUDED_Q_FROM_CO1 = 480       # 120 hours = 480 quarter-hours (Change Order No. 1)
CARRY_CAP_Q = 80                # carried-forward balance never exceeds 20 hours
RATE_CENTS_PER_HOUR = 16000     # $160 per hour
AMOUNT_PER_QTR_HOUR = RATE_CENTS_PER_HOUR // 4
TERM_MONTHS = [(2026, m) for m in range(7, 13)]
QUARTERS = [
    (datetime.date(2026, 9, 30), [(2026, 7), (2026, 8), (2026, 9)]),
    (datetime.date(2026, 12, 31), [(2026, 10), (2026, 11), (2026, 12)]),
]
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")
PENDING_STATUSES = ("Saved", "Submitted")


# ---- helpers ----
def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _safe_int(x):
    return x if _is_int(x) else 0


def _date(x):
    if isinstance(x, str):
        try:
            return datetime.date.fromisoformat(x)
        except ValueError:
            return None
    return None


def _month_key(y, m):
    return "%04d-%02d" % (y, m)


def _parse_month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except ValueError:
        return None
    if 1 <= m <= 12:
        return (y, m)
    return None


def _rkey(y, m):
    return "R:" + _month_key(y, m)


def _tkey(q):
    return "T:" + q.isoformat()


def _month_last(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _sum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + z3.IntVal(_safe_int(v))
    return total


def _and(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _usage(history, as_of):
    """Hours (quarter-hours) by (year, month) of work date, up to as_of."""
    usage = defaultdict(int)
    nonbill = defaultdict(int)
    pending = defaultdict(int)
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        status = tc.get("status")
        billable = tc.get("billable")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            if not _is_int(h) or h <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            mk = (day.year, day.month)
            if status == "Approved":
                if billable is True:
                    usage[mk] += h
                else:
                    nonbill[mk] += h
            elif status in PENDING_STATUSES and billable is True:
                pending[mk] += h
    return usage, nonbill, pending


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_a_valid_date", z3.BoolVal(False))],
                "unknown": []}

    post = _dict(action.get("post"))
    bill_events = _list(ledger.get("billing_events")) + _list(post.get("billing_events"))
    rec_lines = _list(ledger.get("recognition")) + _list(post.get("recognition"))

    # ---- expected figures from the contract and the approved time ----
    usage, nonbill, pending = _usage(history, as_of)

    carry = 0
    over_m = {}
    for (y, m) in TERM_MONTHS:
        start = datetime.date(y, m, 1)
        incl = INCLUDED_Q_FROM_CO1 if start >= CO1_EFFECTIVE else INCLUDED_Q_BEFORE_CO1
        avail = incl + carry
        used = usage.get((y, m), 0)
        over_m[(y, m)] = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))

    exp_amt = {}
    exp_hours = {}
    due = {}
    for (y, m) in TERM_MONTHS:
        start = datetime.date(y, m, 1)
        key = _rkey(y, m)
        d = _month_last(y, m) <= as_of
        due[key] = d
        fee = FEE_FROM_CO1 if start >= CO1_EFFECTIVE else FEE_BEFORE_CO1
        exp_amt[key] = fee if d else 0
        exp_hours[key] = 0

    for qend, qmonths in QUARTERS:
        key = _tkey(qend)
        d = qend <= as_of
        due[key] = d
        hrs = sum(over_m[x] for x in qmonths)
        exp_hours[key] = hrs if d else 0
        exp_amt[key] = hrs * AMOUNT_PER_QTR_HOUR if d else 0

    quarter_dates = [q for q, _ in QUARTERS]
    term_set = set(TERM_MONTHS)

    # ---- walk billing events ----
    wf = True
    kinds = True
    keys_ok = True
    date_ok = True
    t_terms = []
    ids_b = []
    bill_sum = defaultdict(list)
    bill_hours = defaultdict(list)

    for ev in bill_events:
        if not isinstance(ev, dict):
            wf = False
            kinds = False
            continue
        ids_b.append(ev.get("id"))
        if not isinstance(ev.get("id"), str):
            wf = False
        edate = _date(ev.get("date"))
        if edate is None:
            wf = False
        items = ev.get("items")
        if not isinstance(items, list):
            wf = False
            continue
        for it in items:
            if not isinstance(it, dict):
                wf = False
                kinds = False
                continue
            comp = it.get("component")
            if it.get("category") != "Miscellaneous Adjustment" or comp not in ALLOWED_COMPONENTS:
                kinds = False
                continue
            amt = it.get("amount")
            if not _is_int(amt):
                wf = False
                amt = 0
            if comp == "retainer_fee":
                ym = _parse_month(it.get("month"))
                if ym is None or ym not in term_set:
                    keys_ok = False
                    continue
                key = _rkey(*ym)
                if edate != datetime.date(ym[0], ym[1], 1):
                    date_ok = False
                bill_sum[key].append(amt)
            else:
                qe = _date(it.get("quarter_end"))
                if qe is None or qe not in quarter_dates:
                    keys_ok = False
                    continue
                key = _tkey(qe)
                hq = it.get("hours_q")
                rate = it.get("rate")
                if not _is_int(hq):
                    wf = False
                    hq = 0
                if not _is_int(rate):
                    wf = False
                    rate = 0
                ok_date_rate = (edate == qe) and (rate == RATE_CENTS_PER_HOUR)
                t_terms.append(z3.And(
                    z3.BoolVal(ok_date_rate),
                    z3.IntVal(amt) * z3.IntVal(4) == z3.IntVal(hq) * z3.IntVal(RATE_CENTS_PER_HOUR),
                ))
                bill_sum[key].append(amt)
                bill_hours[key].append(hq)

    # ---- walk recognition lines ----
    rec_by_id = {}
    ids_r = []
    for ln in rec_lines:
        if not isinstance(ln, dict):
            wf = False
            continue
        ids_r.append(ln.get("id"))
        if not isinstance(ln.get("id"), str):
            wf = False
        else:
            rec_by_id.setdefault(ln.get("id"), ln)

    def _line_key(src):
        t = src.get("type")
        if t == "retainer_fee":
            ym = _parse_month(src.get("month"))
            if ym is None or ym not in term_set:
                return None
            return _rkey(*ym)
        if t == "true_up":
            qe = _date(src.get("quarter_end"))
            if qe is None or qe not in quarter_dates:
                return None
            return _tkey(qe)
        return None

    periods_ok = True
    rec_sum = defaultdict(list)
    rev_by_target = defaultdict(list)
    reversal_bools = []

    for ln in rec_lines:
        if not isinstance(ln, dict):
            continue
        amt = ln.get("amount")
        if not _is_int(amt):
            wf = False
            amt = 0
        src = ln.get("source")
        if not isinstance(src, dict):
            wf = False
            kinds = False
            continue
        t = src.get("type")
        period = ln.get("period")
        if t not in ALLOWED_SOURCES:
            kinds = False
            continue
        if t == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            ok = False
            if tgt is not None:
                tsrc = _dict(tgt.get("source"))
                tkey = _line_key(tsrc)
                reason = src.get("reason")
                ok = (
                    tsrc.get("type") != "reversal"
                    and tkey is not None
                    and _is_int(tgt.get("amount"))
                    and _is_int(amt) and amt < 0
                    and isinstance(reason, str) and reason.strip() != ""
                    and period == tgt.get("period")
                )
                if tkey is not None:
                    rec_sum[tkey].append(amt)
                rev_by_target[tgt_id].append(amt)
            reversal_bools.append(ok)
            continue
        if t == "retainer_fee":
            ym = _parse_month(src.get("month"))
            if ym is None or ym not in term_set:
                keys_ok = False
                continue
            key = _rkey(*ym)
            if period != _month_key(*ym):
                periods_ok = False
        else:
            qe = _date(src.get("quarter_end"))
            if qe is None or qe not in quarter_dates:
                keys_ok = False
                continue
            key = _tkey(qe)
            if period != _month_key(qe.year, qe.month):
                periods_ok = False
        rec_sum[key].append(amt)

    rev_cum = []
    for tid, amts in rev_by_target.items():
        tgt = rec_by_id.get(tid)
        if tgt is not None and _is_int(tgt.get("amount")):
            rev_cum.append(_sum(amts) >= z3.IntVal(-tgt.get("amount")))
        else:
            rev_cum.append(z3.BoolVal(False))

    uniq = (len(set(ids_b)) == len(ids_b)) and (len(set(ids_r)) == len(ids_r))

    # ---- assemble invariants ----
    inv = []
    inv.append(("well_formed_entries", z3.BoolVal(wf)))
    inv.append(("only_contract_billing_and_recognition_kinds", z3.BoolVal(kinds)))
    inv.append(("unique_entry_ids", z3.BoolVal(uniq)))
    inv.append(("keys_within_term_and_contract_quarters", z3.BoolVal(keys_ok)))
    inv.append(("retainer_invoiced_on_first_of_month", z3.BoolVal(date_ok)))
    inv.append(("true_up_invoice_terms", _and(t_terms)))
    inv.append(("recognition_in_correct_month", z3.BoolVal(periods_ok)))
    inv.append(("reversals_explicit_and_supported", _and([z3.BoolVal(b) for b in reversal_bools] + rev_cum)))

    for key in exp_amt:
        short = key[2:]
        if key.startswith("R:"):
            billed = _sum(bill_sum.get(key, []))
            inv.append(("retainer_billed_" + short, billed == z3.IntVal(exp_amt[key])))
            rec = _sum(rec_sum.get(key, []))
            inv.append(("retainer_recognized_" + short, rec == z3.IntVal(exp_amt[key])))
        else:
            billed = _sum(bill_sum.get(key, []))
            inv.append(("true_up_billed_" + short, billed == z3.IntVal(exp_amt[key])))
            hrs = _sum(bill_hours.get(key, []))
            inv.append(("true_up_hours_" + short, hrs == z3.IntVal(exp_hours[key])))
            rec = _sum(rec_sum.get(key, []))
            inv.append(("true_up_recognized_" + short, rec == z3.IntVal(exp_amt[key])))

    # ---- unknowns: judgments the contract leaves open and no decision records ----
    unknown = []
    for qend, qmonths in QUARTERS:
        if qend > as_of:
            continue
        for mk in qmonths:
            label = _month_key(*mk)
            if pending.get(mk, 0) > 0:
                unknown.append(
                    "Timecards in %s are Saved or Submitted, not Approved; the true-up for the "
                    "quarter ending %s depends on them" % (label, qend.isoformat()))
            if nonbill.get(mk, 0) > 0:
                unknown.append(
                    "Approved non-billable hours in %s: the contract does not say whether they "
                    "use included hours; the true-up for the quarter ending %s depends on this"
                    % (label, qend.isoformat()))

    return {"invariants": inv, "unknown": unknown}
