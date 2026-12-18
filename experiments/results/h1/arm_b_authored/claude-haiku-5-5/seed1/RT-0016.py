import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Retainer Services Agreement, Exhibit A, CO-1, CO-2) ----
_TERM_START = datetime.date(2025, 10, 1)
_TERM_END = datetime.date(2027, 9, 30)
_FEE_BASE_DOLLARS = 6000          # Monthly Fee at Commencement Date
_ADJ_PCT = 4                      # Annual Adjustment, compounding, rounded to whole dollar
_INCLUDED_Q = 30 * 4              # Included Hours: 30 hours per month, in quarter-hours
_CAP_Q_OLD = 30 * 4               # Carry-Forward Cap before CO-1 (30 hours)
_CAP_Q_NEW = 60 * 4               # Carry-Forward Cap from CO-1 (60 hours)
_CAP_CHANGE = datetime.date(2026, 2, 1)   # CO-1 effective date
_RATE_OLD = 23000                 # Overage Rate $230/hour, cents
_RATE_NEW = 25000                 # Overage Rate $250/hour, cents (CO-2)
_RATE_CHANGE = datetime.date(2026, 10, 1)  # CO-2 effective date

_REVENUE_KINDS_RECOG = ("retainer_fee", "true_up", "reversal")
_BILLING_COMPONENTS = ("retainer_fee", "true_up")


def _term_months():
    out = []
    y, m = 2025, 10
    while (y, m) <= (2027, 9):
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


_TERM_MONTHS = _term_months()
_QUARTER_MONTHS = [ym for ym in _TERM_MONTHS if ym[1] in (3, 6, 9, 12)]


def _last_day(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _ym_str(y, m):
    return "%04d-%02d" % (y, m)


def _fee_cents(y, m):
    # Anniversaries of the Term start (1 October) on or before the month
    k = 0
    for ay in range(2026, y + 1):
        if (ay, 10) <= (y, m):
            k += 1
    dollars = _FEE_BASE_DOLLARS
    for _ in range(k):
        # compounding 4%, rounded to nearest whole dollar (half up)
        dollars = (dollars * (100 + _ADJ_PCT) + 50) // 100
    return dollars * 100


def _simulate(month_hours, complete):
    # Carried-forward balance and monthly overage, in quarter-hours
    carry = 0
    over = {}
    for ym in complete:
        y, m = ym
        cap = _CAP_Q_NEW if _last_day(y, m) >= _CAP_CHANGE else _CAP_Q_OLD
        used = month_hours.get(ym, 0)
        avail = _INCLUDED_Q + carry
        over[ym] = max(0, used - avail)
        carry = min(cap, max(0, avail - used))
    return over


def _eq(a, b):
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool) and not isinstance(b, bool):
        return z3.IntVal(a) == z3.IntVal(b)
    return z3.BoolVal(False)


def _beq(a, b):
    return z3.BoolVal(a == b)


def _all(parts):
    if not parts:
        return z3.BoolVal(True)
    if len(parts) == 1:
        return parts[0]
    return z3.And(*parts)


def _key_of(line):
    src = line.get("source") or {}
    t = src.get("type")
    if t == "retainer_fee":
        return ("R", src.get("month"))
    if t == "true_up":
        return ("T", src.get("quarter_end"))
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    unknown = []

    try:
        as_of = datetime.date.fromisoformat(action.get("as_of"))
    except Exception:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") or {}
    billing_events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recognition = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- Timecards: approved, billable hours by calendar month of work date ----
    month_hours = collections.defaultdict(int)
    pending = collections.defaultdict(int)
    approved_seen = {}
    dup_flag = False
    seen_ids = set()
    day_cap = min(as_of, _TERM_END)
    for tc in history.get("timecards") or []:
        tid = tc.get("id")
        if tid in seen_ids:
            continue
        seen_ids.add(tid)
        status = tc.get("status")
        if not bool(tc.get("billable")):
            continue
        if status not in ("Approved", "Saved", "Submitted"):
            continue
        try:
            ws = datetime.date.fromisoformat(tc.get("week_start"))
        except Exception:
            continue
        if status == "Approved":
            aw = (tc.get("assignment"), tc.get("week_start"))
            if aw in approved_seen:
                dup_flag = True
            approved_seen[aw] = tid
        for i, h in enumerate(tc.get("hours_q") or []):
            day = ws + datetime.timedelta(days=i)
            if day < _TERM_START or day > day_cap:
                continue
            ym = (day.year, day.month)
            if status == "Approved":
                month_hours[ym] += int(h)
            else:
                pending[ym] += int(h)

    # ---- Required obligations as of the action date ----
    complete = [ym for ym in _TERM_MONTHS if _last_day(*ym) <= as_of]
    req_ret = {_ym_str(*ym): ym for ym in complete}
    over = _simulate(month_hours, complete)

    quarters = [ym for ym in _QUARTER_MONTHS if _last_day(*ym) <= as_of]
    q_exp = {}
    for ym in quarters:
        y, m = ym
        qe = _last_day(y, m)
        hours = sum(over.get((y, m - i), 0) for i in range(3))
        rate = _RATE_OLD if qe < _RATE_CHANGE else _RATE_NEW
        amount = hours * rate // 4
        q_exp[qe.isoformat()] = (hours, rate, amount)

    if any(pending.get(ym, 0) > 0 for ym in complete):
        unknown.append("Billable timecards in a completed month are Submitted or Saved, not Approved; "
                       "whether they count as Services hours has not been decided")
    if dup_flag:
        unknown.append("Approved timecards share an assignment and week; whether they are duplicates has not been decided")

    # ---- Parse billing events ----
    bad_kinds = 0
    date_bad = False
    ret_items = collections.defaultdict(list)
    tu_items = collections.defaultdict(list)
    for ev in billing_events:
        ev_date_str = ev.get("date")
        try:
            ev_date = datetime.date.fromisoformat(ev_date_str)
            if ev_date > as_of:
                date_bad = True
        except Exception:
            date_bad = True
        for it in ev.get("items") or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_kinds += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                ret_items[it.get("month")].append((ev_date_str, it.get("amount")))
            elif comp == "true_up":
                tu_items[it.get("quarter_end")].append((ev_date_str, it))
            else:
                bad_kinds += 1

    # ---- Parse recognition ----
    lines_by_id = {ln.get("id"): ln for ln in recognition}
    net = collections.defaultdict(int)
    period_bad = set()
    kinds_bad = 0
    rev_bad = 0
    rec_date_bad = False
    for ln in recognition:
        src = ln.get("source") or {}
        t = src.get("type")
        p = ln.get("period")
        try:
            pdate = datetime.date(int(p[:4]), int(p[5:7]), 1)
            if pdate > as_of:
                rec_date_bad = True
        except Exception:
            rec_date_bad = True
        amt = ln.get("amount")
        if t == "retainer_fee":
            k = ("R", src.get("month"))
            net[k] += amt if isinstance(amt, int) else 0
            if p != k[1]:
                period_bad.add(k)
        elif t == "true_up":
            k = ("T", src.get("quarter_end"))
            net[k] += amt if isinstance(amt, int) else 0
            if p != str(k[1])[:7]:
                period_bad.add(k)
        elif t == "reversal":
            target = lines_by_id.get(src.get("reverses"))
            tk = _key_of(target) if target is not None else None
            if target is None or tk is None or target is ln:
                rev_bad += 1
            else:
                net[tk] += amt if isinstance(amt, int) else 0
            if not isinstance(amt, int) or amt >= 0:
                rev_bad += 1
            reason = src.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                rev_bad += 1
        else:
            kinds_bad += 1

    # ---- Billing checks: retainer ----
    ret_count_parts = []
    ret_date_parts = []
    ret_keys = set(req_ret.keys()) | set(ret_items.keys())
    for m in sorted(ret_keys, key=lambda x: str(x)):
        items = ret_items.get(m, [])
        if m in req_ret:
            y, mm = req_ret[m]
            fee = _fee_cents(y, mm)
            if len(items) == 1:
                d, a = items[0]
                ret_count_parts.append(z3.BoolVal(True))
                ret_count_parts.append(_eq(a, fee))
                ret_date_parts.append(_beq(d, _last_day(y, mm).isoformat()))
            else:
                ret_count_parts.append(z3.BoolVal(False))
        else:
            ret_count_parts.append(z3.BoolVal(len(items) == 0))

    # ---- Billing checks: true-up ----
    tu_count_parts = []
    tu_date_parts = []
    q_keys = set(q_exp.keys()) | set(tu_items.keys())
    for qe in sorted(q_keys, key=lambda x: str(x)):
        items = tu_items.get(qe, [])
        if qe in q_exp:
            hours, rate, amount = q_exp[qe]
            if len(items) == 0:
                tu_count_parts.append(z3.BoolVal(hours == 0))
            elif len(items) == 1:
                d, it = items[0]
                tu_count_parts.append(z3.BoolVal(True))
                tu_count_parts.append(_eq(it.get("hours_q"), hours))
                tu_count_parts.append(_eq(it.get("rate"), rate))
                tu_count_parts.append(_eq(it.get("amount"), amount))
                tu_date_parts.append(_beq(d, qe))
            else:
                tu_count_parts.append(z3.BoolVal(False))
        else:
            tu_count_parts.append(z3.BoolVal(len(items) == 0))

    # ---- Recognition checks ----
    ret_rec_parts = []
    rkeys = set(("R", m) for m in req_ret.keys()) | set(k for k in net if k[0] == "R")
    for k in sorted(rkeys, key=lambda x: str(x)):
        m = k[1]
        if m in req_ret:
            y, mm = req_ret[m]
            expected = _fee_cents(y, mm)
        else:
            expected = 0
        ret_rec_parts.append(_eq(net.get(k, 0), expected))
        ret_rec_parts.append(z3.BoolVal(k not in period_bad))

    tu_rec_parts = []
    tkeys = set(("T", qe) for qe in q_exp.keys()) | set(k for k in net if k[0] == "T")
    for k in sorted(tkeys, key=lambda x: str(x)):
        qe = k[1]
        expected = q_exp[qe][2] if qe in q_exp else 0
        tu_rec_parts.append(_eq(net.get(k, 0), expected))
        tu_rec_parts.append(z3.BoolVal(k not in period_bad))

    invariants = [
        ("entry_kinds_allowed_by_contract",
         z3.BoolVal(bad_kinds == 0 and kinds_bad == 0)),
        ("entries_dated_on_or_before_as_of",
         z3.BoolVal((not date_bad) and (not rec_date_bad))),
        ("retainer_billed_once_per_month_at_monthly_fee",
         _all(ret_count_parts)),
        ("retainer_billed_on_last_day_of_month",
         _all(ret_date_parts)),
        ("retainer_recognized_in_month_at_fee",
         _all(ret_rec_parts)),
        ("true_up_billed_once_per_quarter_at_overage_and_rate",
         _all(tu_count_parts)),
        ("true_up_billed_on_quarter_end",
         _all(tu_date_parts)),
        ("true_up_recognized_in_final_month_at_overage",
         _all(tu_rec_parts)),
        ("reversals_explicit_and_supported",
         z3.BoolVal(rev_bad == 0)),
    ]

    return {"invariants": invariants, "unknown": unknown}
