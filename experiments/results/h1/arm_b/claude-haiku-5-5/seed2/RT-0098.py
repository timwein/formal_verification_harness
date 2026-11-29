import z3
import datetime
import calendar

# Contract figures (Retainer Services Agreement, Ironbridge / Larkspur).
# No Change Orders appear in the record, so these terms apply throughout the Term.
RETAINER_CENTS = 680000          # $6,800 monthly fee
INCLUDED_HOURS = 30              # hours included per calendar month
INCLUDED_Q = INCLUDED_HOURS * 4  # quarter-hours included per month
RATE_CENTS_PER_HOUR = 26500      # $265 per overage hour
AMOUNT_PER_QHOUR = RATE_CENTS_PER_HOUR // 4  # 6625 cents per quarter-hour
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)

ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REVENUE_TYPES = ("retainer_fee", "true_up")


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(x):
    if not isinstance(x, str):
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _key(ym):
    return "%04d-%02d" % (ym[0], ym[1])


def _last(ym):
    return datetime.date(ym[0], ym[1], calendar.monthrange(ym[0], ym[1])[1])


def _build_term_months():
    out = []
    y, m = 2026, 4
    for _ in range(12):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


TERM_MONTHS = _build_term_months()
# Contract Quarters: each three months from the start of the Term.
QUARTERS = [TERM_MONTHS[i * 3:(i + 1) * 3] for i in range(4)]


def _qidx_of_month(ym):
    for i, q in enumerate(QUARTERS):
        if ym in q:
            return i
    return None


def _and(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


def _sum(vals):
    return z3.Sum([z3.IntVal(v) for v in vals] + [z3.IntVal(0)])


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    unknown = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))],
                "unknown": []}

    post = _dict(action.get("post"))

    bill_events = [e for e in _list(ledger.get("billing_events")) + _list(post.get("billing_events"))
                   if isinstance(e, dict)]
    rec_lines = [r for r in _list(ledger.get("recognition")) + _list(post.get("recognition"))
                 if isinstance(r, dict)]

    bill_items = []
    for ev in bill_events:
        for it in _list(ev.get("items")):
            if isinstance(it, dict):
                bill_items.append((ev, it))

    # Months and quarters whose close has arrived at as_of.
    due_months = [m for m in TERM_MONTHS if _last(m) <= as_of]
    due_q = [i for i, q in enumerate(QUARTERS) if _last(q[2]) <= as_of]

    # Hours used per month from approved billable timecards, day by day, dated on/before as_of.
    used = {m: 0 for m in TERM_MONTHS}
    pending_q = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict) or tc.get("billable") is not True:
            continue
        status = tc.get("status")
        if status not in ("Approved", "Saved", "Submitted"):
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(_list(tc.get("hours_q"))[:7]):
            hv = _int(h)
            if hv is None or hv <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day < TERM_START or day > TERM_END or day > as_of:
                continue
            ym = (day.year, day.month)
            if status == "Approved":
                used[ym] += hv
            else:
                qi = _qidx_of_month(ym)
                if qi is not None:
                    pending_q.add(qi)

    over_m = {m: max(0, used[m] - INCLUDED_Q) for m in TERM_MONTHS}
    over_q = [sum(over_m[m] for m in q) for q in QUARTERS]

    inv = []

    # 1. Only the kinds of billing and revenue this contract allows.
    bad_billing = 0
    for ev, it in bill_items:
        if not (it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") in ALLOWED_BILLING_COMPONENTS):
            bad_billing += 1
    inv.append(("only_contract_billing_kinds",
                z3.IntVal(bad_billing) == z3.IntVal(0)))

    bad_rec = 0
    for r in rec_lines:
        src = _dict(r.get("source"))
        if src.get("type") not in ALLOWED_REVENUE_TYPES:
            bad_rec += 1
    inv.append(("only_contract_revenue_sources",
                z3.IntVal(bad_rec) == z3.IntVal(0)))

    # 2. Retainer billing: exactly one per due month, correct amount, dated last day of month.
    term_keys = set(_key(m) for m in TERM_MONTHS)
    ret_items = [(ev, it) for ev, it in bill_items
                 if it.get("category") == "Miscellaneous Adjustment"
                 and it.get("component") == "retainer_fee"]
    outside = sum(1 for ev, it in ret_items if not (isinstance(it.get("month"), str)
                                                    and it.get("month") in term_keys))
    cnt_terms = []
    amt_terms = []
    valid = True
    for m in TERM_MONTHS:
        k = _key(m)
        items = [(ev, it) for ev, it in ret_items if isinstance(it.get("month"), str) and it.get("month") == k]
        expn = 1 if m in due_months else 0
        cnt_terms.append(z3.IntVal(len(items)) == z3.IntVal(expn))
        for ev, it in items:
            a = _int(it.get("amount"))
            if a != RETAINER_CENTS:
                valid = False
            if _date(ev.get("date")) != _last(m):
                valid = False
            amt_terms.append(a if a is not None else 0)
    inv.append(("retainer_billed_once_per_due_month",
                _and(cnt_terms + [z3.IntVal(outside) == z3.IntVal(0)])))
    inv.append(("retainer_billing_amount_and_date",
                z3.And(_sum(amt_terms) == z3.IntVal(RETAINER_CENTS * len(due_months)),
                       z3.BoolVal(valid))))

    # 3. Retainer revenue: one line per due month, earned in that month.
    rr = [r for r in rec_lines if _dict(r.get("source")).get("type") == "retainer_fee"]
    rr_outside = 0
    rcnt = []
    ramt = []
    rvalid = True
    for r in rr:
        mk = _dict(r.get("source")).get("month")
        if not (isinstance(mk, str) and mk in term_keys):
            rr_outside += 1
    for m in TERM_MONTHS:
        k = _key(m)
        lines = [r for r in rr if isinstance(_dict(r.get("source")).get("month"), str)
                 and _dict(r.get("source")).get("month") == k]
        expn = 1 if m in due_months else 0
        rcnt.append(z3.IntVal(len(lines)) == z3.IntVal(expn))
        for r in lines:
            a = _int(r.get("amount"))
            if a != RETAINER_CENTS:
                rvalid = False
            if r.get("period") != k:
                rvalid = False
            ramt.append(a if a is not None else 0)
    inv.append(("retainer_revenue_once_per_due_month",
                _and(rcnt + [z3.IntVal(rr_outside) == z3.IntVal(0)])))
    inv.append(("retainer_revenue_amount_and_period",
                z3.And(_sum(ramt) == z3.IntVal(RETAINER_CENTS * len(due_months)),
                       z3.BoolVal(rvalid))))

    # 4. Overage true-up billing per closed Contract Quarter.
    q_ends = [_last(q[2]) for q in QUARTERS]
    tu_items = [(ev, it) for ev, it in bill_items
                if it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") == "true_up"]
    tu_outside = sum(1 for ev, it in tu_items if _date(it.get("quarter_end")) not in q_ends)
    tu_cnt = []
    tu_amt = []
    tu_valid = True
    tu_count_by_q = {}
    for i, q in enumerate(QUARTERS):
        qe = q_ends[i]
        over = over_q[i]
        is_due = i in due_q
        items = [(ev, it) for ev, it in tu_items if _date(it.get("quarter_end")) == qe]
        if not is_due:
            allowed = {0}
        elif over > 0:
            allowed = {1}
        else:
            allowed = {0, 1}
        c = len(items)
        tu_count_by_q[i] = c
        tu_cnt.append(z3.Or([z3.IntVal(c) == z3.IntVal(a) for a in sorted(allowed)]))
        for ev, it in items:
            h = _int(it.get("hours_q"))
            rt = _int(it.get("rate"))
            a = _int(it.get("amount"))
            if h != over or rt != RATE_CENTS_PER_HOUR or a != over * AMOUNT_PER_QHOUR:
                tu_valid = False
            if _date(ev.get("date")) != qe:
                tu_valid = False
            tu_amt.append(a if a is not None else 0)
    inv.append(("true_up_billed_once_per_closed_quarter",
                _and(tu_cnt + [z3.IntVal(tu_outside) == z3.IntVal(0)])))
    inv.append(("true_up_hours_rate_amount_and_date",
                z3.And(_sum(tu_amt) == z3.IntVal(
                    sum(over_q[i] * AMOUNT_PER_QHOUR * tu_count_by_q[i] for i in range(4))),
                    z3.BoolVal(tu_valid))))

    # 5. Overage revenue per closed quarter, earned in the quarter's final month.
    tr = [r for r in rec_lines if _dict(r.get("source")).get("type") == "true_up"]
    tr_outside = sum(1 for r in tr if _date(_dict(r.get("source")).get("quarter_end")) not in q_ends)
    tr_cnt = []
    tr_amt = []
    tr_valid = True
    tr_count_by_q = {}
    for i, q in enumerate(QUARTERS):
        qe = q_ends[i]
        over = over_q[i]
        is_due = i in due_q
        lines = [r for r in tr if _date(_dict(r.get("source")).get("quarter_end")) == qe]
        if not is_due:
            allowed = {0}
        elif over > 0:
            allowed = {1}
        else:
            allowed = {0, 1}
        c = len(lines)
        tr_count_by_q[i] = c
        tr_cnt.append(z3.Or([z3.IntVal(c) == z3.IntVal(a) for a in sorted(allowed)]))
        final_key = _key(q[2])
        for r in lines:
            a = _int(r.get("amount"))
            if a != over * AMOUNT_PER_QHOUR or r.get("period") != final_key:
                tr_valid = False
            tr_amt.append(a if a is not None else 0)
    inv.append(("true_up_revenue_once_per_closed_quarter",
                _and(tr_cnt + [z3.IntVal(tr_outside) == z3.IntVal(0)])))
    inv.append(("true_up_revenue_amount_and_period",
                z3.And(_sum(tr_amt) == z3.IntVal(
                    sum(over_q[i] * AMOUNT_PER_QHOUR * tr_count_by_q[i] for i in range(4))),
                    z3.BoolVal(tr_valid)))

    # 6. No duplicate postings.
    bev_ids = [repr(e.get("id")) for e in bill_events]
    rec_ids = [repr(r.get("id")) for r in rec_lines]
    inv.append(("billing_event_ids_unique",
                z3.IntVal(len(set(bev_ids))) == z3.IntVal(len(bev_ids))))
    inv.append(("recognition_ids_unique",
                z3.IntVal(len(set(rec_ids))) == z3.IntVal(len(rec_ids))))

    # Judgment: a closing quarter with billable timecards still Saved or Submitted
    # may change its overage once they are approved. A person should decide whether to wait.
    for i in due_q:
        if tu_count_by_q.get(i, 0) == 0 and i in pending_q:
            unknown.append("Quarter %d has billable timecards not yet approved; "
                           "overage may change before the true-up is posted" % (i + 1))

    return {"invariants": inv, "unknown": unknown}
