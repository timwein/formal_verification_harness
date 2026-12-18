import z3
import datetime
import calendar
from collections import Counter

# ---- Contract constants (Retainer Services Agreement, Change Orders 1 and 2) ----
TERM_START = datetime.date(2025, 10, 1)
TERM_END = datetime.date(2027, 9, 30)
N_MONTHS = 24
N_QUARTERS = 8
INCLUDED_Q = 120                 # 30 hours per month, in quarter-hours
CARRY_CAP_Q_BASE = 120           # 30 hours, until Change Order 1
CARRY_CAP_Q_CO1 = 240            # 60 hours, from Change Order 1
CO1_EFFECTIVE = datetime.date(2026, 2, 1)
BASE_FEE_DOLLARS = 6000
ANNUAL_PCT = 4
ANNIVERSARIES = [datetime.date(2026, 10, 1), datetime.date(2027, 10, 1)]
RATE_BASE_CENTS = 23000          # $230/hour
RATE_CO2_CENTS = 25000           # $250/hour from Change Order 2
CO2_EFFECTIVE = datetime.date(2026, 10, 1)
ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


# ---- Helpers ----
def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_start(i):
    y = 2025 + (9 + i) // 12
    m = (9 + i) % 12 + 1
    return datetime.date(y, m, 1)


def _month_end(i):
    s = _month_start(i)
    last = calendar.monthrange(s.year, s.month)[1]
    return datetime.date(s.year, s.month, last)


def _month_key(i):
    s = _month_start(i)
    return "%04d-%02d" % (s.year, s.month)


def _month_idx_of_date(d):
    if d is None:
        return None
    i = (d.year - 2025) * 12 + d.month - 10
    return i if 0 <= i < N_MONTHS else None


def _idx_of_key(key):
    if not isinstance(key, str):
        return None
    d = _date(key + "-01")
    return _month_idx_of_date(d)


def _quarter_of_end(qe):
    if qe is None:
        return None
    for k in range(N_QUARTERS):
        if _month_end(3 * k + 2) == qe:
            return k
    return None


def _fee_cents(i):
    s = _month_start(i)
    dollars = BASE_FEE_DOLLARS
    for a in ANNIVERSARIES:
        if s >= a:
            dollars = (dollars * (100 + ANNUAL_PCT) + 50) // 100
    return dollars * 100


def _carry_cap(i):
    return CARRY_CAP_Q_CO1 if _month_start(i) >= CO1_EFFECTIVE else CARRY_CAP_Q_BASE


def _quarter_rate(qe):
    return RATE_CO2_CENTS if qe >= CO2_EFFECTIVE else RATE_BASE_CENTS


def _eq(a, b):
    if _is_int(a) and _is_int(b):
        return z3.IntVal(a) == z3.IntVal(b)
    return z3.BoolVal(False)


def _all(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def _b(flag):
    return z3.BoolVal(bool(flag))


def check(history: dict, ledger: dict, action: dict) -> dict:
    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", z3.BoolVal(False))],
                "unknown": ["action date missing or invalid"]}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of_key = "%04d-%02d" % (as_of.year, as_of.month)

    # Obligations due as of the action date (month end and quarter end on or before as_of).
    due_m = {i for i in range(N_MONTHS) if _month_end(i) <= as_of}
    due_q = {k for k in range(N_QUARTERS) if _month_end(3 * k + 2) <= as_of}

    # ---- Hours used (approved, billable, dated within term and up to as_of) ----
    hours = [0] * N_MONTHS
    pending = False
    tcs = history.get("timecards", [])
    if not isinstance(tcs, list):
        tcs = []
    for tc in tcs:
        if not isinstance(tc, dict):
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        billable = tc.get("billable") is True
        status = tc.get("status")
        for i, h in enumerate(hq[:7]):
            if not _is_int(h):
                continue
            d = ws + datetime.timedelta(days=i)
            idx = _month_idx_of_date(d)
            if idx is None or d > as_of or not billable:
                continue
            if status == "Approved":
                hours[idx] += h
            elif status in ("Saved", "Submitted") and h > 0 and (idx // 3) in due_q:
                pending = True

    # ---- Monthly carry-forward and quarterly overage ----
    carry = 0
    over = [0] * N_MONTHS
    for i in range(N_MONTHS):
        avail = INCLUDED_Q + carry
        used = hours[i]
        over[i] = max(0, used - avail)
        unused = max(0, avail - used)
        carry = min(_carry_cap(i), unused)
    qover = [sum(over[3 * k:3 * k + 3]) for k in range(N_QUARTERS)]
    qrate = [_quarter_rate(_month_end(3 * k + 2)) for k in range(N_QUARTERS)]
    qexp = [qover[k] * qrate[k] // 4 for k in range(N_QUARTERS)]

    # ---- Collect billing events and recognition lines (ledger + proposed) ----
    structure_ok = True
    events = []
    for src in (ledger.get("billing_events", []), post.get("billing_events", [])):
        if isinstance(src, list):
            events.extend(src)
        else:
            structure_ok = False
    lines = []
    for src in (ledger.get("recognition", []), post.get("recognition", [])):
        if isinstance(src, list):
            lines.extend(src)
        else:
            structure_ok = False

    billing_allowed = True
    ret_items = {}
    tu_items = {}
    event_ids = []
    for ev in events:
        if not isinstance(ev, dict):
            billing_allowed = False
            continue
        event_ids.append(ev.get("id"))
        items = ev.get("items", [])
        if not isinstance(items, list):
            billing_allowed = False
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                billing_allowed = False  # Timecard, Milestone, or unknown categories
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                i = _idx_of_key(it.get("month"))
                if i is None:
                    billing_allowed = False
                    continue
                ret_items.setdefault(i, []).append((ev.get("date"), it))
            elif comp == "true_up":
                k = _quarter_of_end(_date(it.get("quarter_end")))
                if k is None:
                    billing_allowed = False
                    continue
                tu_items.setdefault(k, []).append((ev.get("date"), it))
            else:
                billing_allowed = False  # components not in this contract

    # Retainer billing: exactly one per due month, correct amount, invoiced on month end.
    ret_bill_conds = []
    for i in range(N_MONTHS):
        items = ret_items.get(i, [])
        if i in due_m:
            ret_bill_conds.append(_b(len(items) == 1))
            for dt, it in items:
                ret_bill_conds.append(_b(dt == _month_end(i).isoformat()))
                ret_bill_conds.append(_eq(it.get("amount"), _fee_cents(i)))
        else:
            ret_bill_conds.append(_b(len(items) == 0))

    # True-up billing: per closed quarter, hours, rate, amount and invoice date.
    tu_bill_conds = []
    for k in range(N_QUARTERS):
        items = tu_items.get(k, [])
        if k in due_q:
            exp_h = qover[k]
            if exp_h > 0:
                tu_bill_conds.append(_b(len(items) == 1))
            else:
                tu_bill_conds.append(_b(len(items) <= 1))
            for dt, it in items:
                tu_bill_conds.append(_eq(it.get("hours_q"), exp_h))
                tu_bill_conds.append(_eq(it.get("rate"), qrate[k]))
                tu_bill_conds.append(_eq(it.get("amount"), qexp[k]))
                tu_bill_conds.append(_b(dt == _month_end(3 * k + 2).isoformat()))
        else:
            tu_bill_conds.append(_b(len(items) == 0))

    # ---- Recognition lines ----
    rec_src_ok = True
    id_list = []
    nonrev = []
    reversals = []
    for ln in lines:
        if not isinstance(ln, dict):
            rec_src_ok = False
            continue
        lid = ln.get("id")
        id_list.append(lid)
        src = ln.get("source")
        if not isinstance(src, dict) or not isinstance(lid, str):
            rec_src_ok = False
            continue
        t = src.get("type")
        if t not in ALLOWED_REC_TYPES:
            rec_src_ok = False
            continue
        if t == "reversal":
            reversals.append(ln)
        else:
            nonrev.append(ln)

    unique_ids = all(isinstance(x, str) for x in id_list) and \
        len(set(id_list)) == len(id_list)
    unique_ids = unique_ids and all(isinstance(x, str) for x in event_ids) and \
        len(set(event_ids)) == len(event_ids)

    byid = {}
    for ln in nonrev:
        byid[ln["id"]] = ln

    target_ids = []
    for r in reversals:
        tid = r["source"].get("reverses")
        target_ids.append(tid if isinstance(tid, str) else None)
    target_count = Counter(target_ids)
    reversed_ids = set(t for t in target_ids if t is not None)

    # Retainer recognition: one active line per due month with the fee; none otherwise.
    ret_rec_conds = []
    ret_active = [0] * N_MONTHS
    tu_rec_conds = []
    tu_active = [0] * N_QUARTERS
    for ln in nonrev:
        src = ln["source"]
        t = src.get("type")
        if t == "retainer_fee":
            month = src.get("month")
            i = _idx_of_key(month)
            if i is None or ln.get("period") != month or i not in due_m:
                ret_rec_conds.append(z3.BoolVal(False))
                continue
            if ln["id"] in reversed_ids:
                continue
            ret_active[i] += 1
            ret_rec_conds.append(_eq(ln.get("amount"), _fee_cents(i)))
        elif t == "true_up":
            k = _quarter_of_end(_date(src.get("quarter_end")))
            if k is None or ln.get("period") != _month_key(3 * k + 2) or k not in due_q:
                tu_rec_conds.append(z3.BoolVal(False))
                continue
            if ln["id"] in reversed_ids:
                continue
            tu_active[k] += 1
            tu_rec_conds.append(_eq(ln.get("amount"), qexp[k]))

    for i in range(N_MONTHS):
        if i in due_m:
            ret_rec_conds.append(_b(ret_active[i] == 1))
        else:
            ret_rec_conds.append(_b(ret_active[i] == 0))
    for k in range(N_QUARTERS):
        if k in due_q:
            if qover[k] > 0:
                tu_rec_conds.append(_b(tu_active[k] == 1))
            else:
                tu_rec_conds.append(_b(tu_active[k] <= 1))
        else:
            tu_rec_conds.append(_b(tu_active[k] == 0))

    # Reversals: explicit, correct amount, in the posting month, supported, not repeated.
    rev_conds = []
    for r in reversals:
        src = r["source"]
        tid = src.get("reverses")
        tgt = byid.get(tid) if isinstance(tid, str) else None
        rev_conds.append(_b(tgt is not None))
        if tgt is None:
            continue
        rev_conds.append(_b(tid != r.get("id")))
        rev_conds.append(_b(r.get("period") == as_of_key))
        reason = src.get("reason")
        rev_conds.append(_b(isinstance(reason, str) and reason.strip() != ""))
        rev_conds.append(_b(target_count[tid] == 1))
        if _is_int(r.get("amount")) and _is_int(tgt.get("amount")):
            rev_conds.append(z3.IntVal(r["amount"]) == z3.IntVal(-tgt["amount"]))
        else:
            rev_conds.append(z3.BoolVal(False))

    invariants = [
        ("allowed_billing_items", _b(structure_ok and billing_allowed)),
        ("allowed_recognition_sources", _b(structure_ok and rec_src_ok)),
        ("unique_ids", _b(unique_ids)),
        ("retainer_billing_exact", _all(ret_bill_conds)),
        ("trueup_billing_exact", _all(tu_bill_conds)),
        ("retainer_recognition_exact", _all(ret_rec_conds)),
        ("trueup_recognition_exact", _all(tu_rec_conds)),
        ("reversals_valid", _all(rev_conds)),
    ]

    unknown = []
    if pending:
        unknown.append("timecard in a closed contract quarter is not yet approved; "
                       "the true-up may change and no decision is recorded")

    return {"invariants": invariants, "unknown": unknown}
