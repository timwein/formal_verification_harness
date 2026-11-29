import z3
import datetime
import calendar
from collections import Counter, defaultdict

# ---------------- Contract constants ----------------
CONTRACT = "Fractional Solution Architecture"
PROVIDER = "Ironbridge Professional Services, LLC"
CLIENT = "Coppermine Logistics, Inc."

TERM_START = datetime.date(2025, 12, 1)
ORIGINAL_TERM_END = datetime.date(2026, 8, 31)

CO1_EFFECTIVE = datetime.date(2026, 6, 1)
CO1_TERM_END = datetime.date(2026, 11, 30)

MONTHLY_FEE = 560000                  # $5,600.00 in cents
INCLUDED_Q_PER_MONTH = 40 * 4         # 40 hours in quarter-hours
OVERAGE_RATE_ORIGINAL = 17500         # $175/hour
OVERAGE_RATE_CO1 = 19000              # $190/hour from CO1 effective date
CARRY_IN_Q = 0                        # unused hours expire monthly; nothing carries

ALLOWED_RECOG_TYPES = ("retainer_fee", "true_up", "reversal")


# ---------------- helpers ----------------
def _gi(d, k):
    return d.get(k) if isinstance(d, dict) else None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
        if 1 <= m <= 12:
            return (y, m)
    except Exception:
        return None
    return None


def _mkey(ym):
    return ym[0] * 100 + ym[1]


def _add_months(d, n):
    t = d.year * 12 + (d.month - 1) + n
    return datetime.date(t // 12, t % 12 + 1, 1)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _term_end(as_of):
    return CO1_TERM_END if as_of >= CO1_EFFECTIVE else ORIGINAL_TERM_END


def _overage_rate(on_date):
    return OVERAGE_RATE_CO1 if on_date >= CO1_EFFECTIVE else OVERAGE_RATE_ORIGINAL


def _list(x):
    return x if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        if not isinstance(cond, z3.BoolRef):
            cond = z3.BoolVal(bool(cond))
        inv.append((name, cond))

    as_of = _pdate(_gi(action, "as_of"))
    if as_of is None:
        add("valid_as_of", z3.BoolVal(False))
        return {"invariants": inv, "unknown": []}

    AM = (as_of.year, as_of.month)
    AMK = _mkey(AM)
    term_end = _term_end(as_of)

    # term months
    term_months = []
    d = TERM_START
    while d <= term_end:
        term_months.append((d.year, d.month))
        d = _add_months(d, 1)
    term_month_set = set(term_months)

    # contract quarters
    quarters = []  # (start, end, n_months)
    s = TERM_START
    while s <= term_end:
        nxt = _add_months(s, 3)
        e = min(nxt - datetime.timedelta(days=1), term_end)
        nm = 0
        x = s
        while x <= e:
            nm += 1
            x = _add_months(x, 1)
        quarters.append((s, e, nm))
        s = nxt
    qend_index = {q[1]: i for i, q in enumerate(quarters)}

    # ---------------- hours used per quarter ----------------
    used_q = [0] * len(quarters)
    seen_tc = set()
    hist = history if isinstance(history, dict) else {}
    for tc in _list(hist.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, (str, int)) and not isinstance(tid, bool):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        if ws is None:
            continue
        hrs = tc.get("hours_q")
        if not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hv = _int(h)
            if hv is None or hv <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > as_of or day < TERM_START or day > term_end:
                continue
            for qi, (qs, qe, _) in enumerate(quarters):
                if qs <= day <= qe:
                    used_q[qi] += hv
                    break
    overage_q = [max(0, used_q[i] - quarters[i][2] * INCLUDED_Q_PER_MONTH - CARRY_IN_Q)
                 for i in range(len(quarters))]

    led = ledger if isinstance(ledger, dict) else {}
    post = _gi(action, "post")
    post = post if isinstance(post, dict) else {}

    # ---------------- billing ----------------
    events = [(e, False) for e in _list(led.get("billing_events"))] + \
             [(e, True) for e in _list(post.get("billing_events"))]
    be_ids = Counter()
    ret_bill_count = Counter()
    tu_bill_count = Counter()
    tu_bill_sum = defaultdict(int)

    for idx, (ev, is_new) in enumerate(events):
        if not isinstance(ev, dict):
            add("billing_event_well_formed #%d" % idx, z3.BoolVal(False))
            continue
        eid = ev.get("id")
        if not isinstance(eid, str):
            add("billing_event_id #%d" % idx, z3.BoolVal(False))
        else:
            be_ids[eid] += 1
        edate = _pdate(ev.get("date"))
        if edate is None:
            add("billing_event_date %s" % eid, z3.BoolVal(False))
        if is_new:
            if edate is None:
                add("billing_date_in_period %s" % eid, z3.BoolVal(False))
            else:
                add("billing_date_in_period %s" % eid,
                    z3.And(z3.IntVal(edate.year * 100 + edate.month) == z3.IntVal(AMK),
                           z3.IntVal(edate.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = ev.get("items")
        if not isinstance(items, list):
            add("billing_items_list %s" % eid, z3.BoolVal(False))
            continue
        for j, it in enumerate(items):
            cat = _gi(it, "category")
            comp = _gi(it, "component")
            tag = "%s[%d]" % (eid, j)
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                m = _pmonth(_gi(it, "month"))
                amt = _int(_gi(it, "amount"))
                if m is None:
                    add("retainer_item_month %s" % tag, z3.BoolVal(False))
                    continue
                ret_bill_count[m] += 1
                first = datetime.date(m[0], m[1], 1)
                add("retainer_month_in_term %s" % tag, z3.BoolVal(m in term_month_set))
                add("retainer_invoiced_first_of_month %s" % tag,
                    z3.BoolVal(False) if edate is None else
                    z3.IntVal(edate.toordinal()) == z3.IntVal(first.toordinal()))
                add("retainer_amount %s" % tag, _eq(amt, MONTHLY_FEE))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = _pdate(_gi(it, "quarter_end"))
                hq = _int(_gi(it, "hours_q"))
                rate = _int(_gi(it, "rate"))
                amt = _int(_gi(it, "amount"))
                qi = qend_index.get(qe) if qe is not None else None
                if qi is None:
                    add("true_up_valid_quarter %s" % tag, z3.BoolVal(False))
                    continue
                tu_bill_count[qi] += 1
                tu_bill_sum[qi] += amt if amt is not None else 0
                add("true_up_invoiced_quarter_end %s" % tag,
                    z3.BoolVal(False) if edate is None else
                    z3.IntVal(edate.toordinal()) == z3.IntVal(qe.toordinal()))
                add("true_up_rate %s" % tag, _eq(rate, _overage_rate(qe)))
                if hq is None or rate is None or amt is None:
                    add("true_up_amount %s" % tag, z3.BoolVal(False))
                else:
                    add("true_up_amount %s" % tag,
                        z3.And(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate),
                               z3.IntVal(hq) > 0))
                if is_new:
                    add("true_up_hours %s" % tag, _eq(hq, overage_q[qi]))
            else:
                add("allowed_billing_item %s" % tag, z3.BoolVal(False))

    for k, c in be_ids.items():
        if c > 1:
            add("unique_billing_event_id %s" % k, z3.IntVal(c) == z3.IntVal(1))

    due_months = [m for m in term_months if _mkey(m) <= AMK]
    due_set = set(due_months)
    for m in due_months:
        add("retainer_billed_once %04d-%02d" % m, z3.IntVal(ret_bill_count[m]) == z3.IntVal(1))
    for m, c in ret_bill_count.items():
        if m not in due_set:
            add("no_retainer_billing_outside_due %04d-%02d" % m, z3.IntVal(c) == z3.IntVal(0))

    for qi, (qs, qe, nm) in enumerate(quarters):
        c = tu_bill_count[qi]
        add("true_up_billed_at_most_once %s" % qe.isoformat(), z3.IntVal(c) <= z3.IntVal(1))
        if qe > as_of:
            add("no_true_up_before_quarter_end %s" % qe.isoformat(), z3.IntVal(c) == z3.IntVal(0))
        elif (qe.year, qe.month) == AM:
            add("true_up_billed_iff_overage %s" % qe.isoformat(),
                z3.IntVal(c) == z3.IntVal(1 if overage_q[qi] > 0 else 0))

    # ---------------- recognition ----------------
    lines = [(l, False) for l in _list(led.get("recognition"))] + \
            [(l, True) for l in _list(post.get("recognition"))]
    rt_ids = Counter()
    by_id = {}
    for l, _ in lines:
        lid = _gi(l, "id")
        if isinstance(lid, str):
            rt_ids[lid] += 1
            if lid not in by_id:
                by_id[lid] = l
    for k, c in rt_ids.items():
        if c > 1:
            add("unique_recognition_id %s" % k, z3.IntVal(c) == z3.IntVal(1))

    reversed_ids = set()
    rev_count = Counter()
    for idx, (l, is_new) in enumerate(lines):
        if not isinstance(l, dict):
            add("recognition_well_formed #%d" % idx, z3.BoolVal(False))
            continue
        lid = l.get("id")
        if not isinstance(lid, str):
            add("recognition_id #%d" % idx, z3.BoolVal(False))
        per = _pmonth(l.get("period"))
        if per is None:
            add("recognition_period_valid %s" % lid, z3.BoolVal(False))
        if is_new:
            add("recognition_in_action_period %s" % lid,
                z3.BoolVal(False) if per is None else z3.IntVal(_mkey(per)) == z3.IntVal(AMK))
        src = l.get("source")
        st = _gi(src, "type")
        if st not in ALLOWED_RECOG_TYPES:
            add("allowed_recognition_source %s" % lid, z3.BoolVal(False))
            continue
        if st == "reversal":
            tid = _gi(src, "reverses")
            amt = _int(l.get("amount"))
            reason = _gi(src, "reason")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            ok = tgt is not None and tgt is not l and tid != lid and \
                _gi(_gi(tgt, "source"), "type") != "reversal"
            tamt = _int(_gi(tgt, "amount")) if tgt is not None else None
            if not ok or amt is None or tamt is None:
                add("reversal_valid %s" % lid, z3.BoolVal(False))
            else:
                add("reversal_valid %s" % lid,
                    z3.And(z3.IntVal(amt) == -z3.IntVal(tamt), z3.IntVal(amt) < 0,
                           z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
                reversed_ids.add(tid)
                rev_count[tid] += 1
    for k, c in rev_count.items():
        add("reversed_at_most_once %s" % k, z3.IntVal(c) <= z3.IntVal(1))

    ret_rec_count = Counter()
    tu_rec_count = Counter()
    for l, is_new in lines:
        if not isinstance(l, dict):
            continue
        lid = l.get("id")
        if isinstance(lid, str) and lid in reversed_ids:
            continue
        src = l.get("source")
        st = _gi(src, "type")
        per = _pmonth(l.get("period"))
        amt = _int(l.get("amount"))
        if st == "retainer_fee":
            m = _pmonth(_gi(src, "month"))
            if m is None:
                add("retainer_recognition_month %s" % lid, z3.BoolVal(False))
                continue
            ret_rec_count[m] += 1
            add("retainer_recognition_in_term %s" % lid, z3.BoolVal(m in term_month_set))
            add("retainer_earned_in_its_month %s" % lid,
                z3.BoolVal(False) if per is None else z3.IntVal(_mkey(per)) == z3.IntVal(_mkey(m)))
            add("retainer_recognition_amount %s" % lid, _eq(amt, MONTHLY_FEE))
        elif st == "true_up":
            qe = _pdate(_gi(src, "quarter_end"))
            qi = qend_index.get(qe) if qe is not None else None
            if qi is None:
                add("true_up_recognition_quarter %s" % lid, z3.BoolVal(False))
                continue
            tu_rec_count[qi] += 1
            add("true_up_earned_in_final_month %s" % lid,
                z3.BoolVal(False) if per is None else
                z3.IntVal(_mkey(per)) == z3.IntVal(qe.year * 100 + qe.month))
            add("true_up_recognition_matches_billing %s" % lid,
                z3.BoolVal(False) if amt is None else
                z3.And(z3.IntVal(amt) == z3.IntVal(tu_bill_sum[qi]), z3.IntVal(amt) > 0))

    for m in due_months:
        add("retainer_recognised_once %04d-%02d" % m, z3.IntVal(ret_rec_count[m]) == z3.IntVal(1))
    for m, c in ret_rec_count.items():
        if m not in due_set:
            add("no_retainer_revenue_outside_due %04d-%02d" % m, z3.IntVal(c) == z3.IntVal(0))
    for qi, (qs, qe, nm) in enumerate(quarters):
        c = tu_rec_count[qi]
        if qe > as_of:
            add("no_true_up_revenue_early %s" % qe.isoformat(), z3.IntVal(c) == z3.IntVal(0))
        else:
            add("true_up_recognised_iff_billed %s" % qe.isoformat(),
                z3.IntVal(c) == z3.IntVal(tu_bill_count[qi]))

    if not inv:
        add("trivial", z3.BoolVal(True))
    return {"invariants": inv, "unknown": []}
