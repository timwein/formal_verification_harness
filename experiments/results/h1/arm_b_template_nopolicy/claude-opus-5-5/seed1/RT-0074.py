import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Platform Administration
# Services. Provider Sablewood Analytics, Inc.; client Tidewater Plains Credit
# Union; agreement dated 2025-07-17. No change orders have been provided.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Tidewater Plains Credit Union"
AGREEMENT_DATE = datetime.date(2025, 7, 17)
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)

MONTHLY_FEE = 460000          # $4,600.00 per calendar month of the Term
INCLUDED_Q = 80               # 20 hours included per month (quarter-hours)
CARRY_CAP_Q = 80              # carried-forward balance never exceeds 20 hours
OVERAGE_RATE = 26500          # $265 per overage hour (cents per hour)

TERM_MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11",
               "2025-12", "2026-01", "2026-02"]

# Contract Quarters run in three-month blocks from the Term start; the last
# one is shorter. The true-up is invoiced on each quarter's last day.
QUARTERS = [
    ("2025-10-31", ["2025-08", "2025-09", "2025-10"]),
    ("2026-01-31", ["2025-11", "2025-12", "2026-01"]),
    ("2026-02-28", ["2026-02"]),
]
QUARTER_ENDS = [q[0] for q in QUARTERS]

ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_RECOGNITION_TYPES = ("retainer_fee", "true_up", "reversal")


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[0:4])
        m = int(s[5:7])
    except Exception:
        return None
    if 1 <= m <= 12:
        return "%04d-%02d" % (y, m)
    return None


def _list(d, k):
    if not isinstance(d, dict):
        return None
    v = d.get(k)
    return v if isinstance(v, list) else None


def _B(x):
    return z3.BoolVal(bool(x))


def _eq(a, b):
    if _int(a) is None or _int(b) is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _hours_by_month(history, as_of):
    res = {m: 0 for m in TERM_MONTHS}
    tcs = _list(history, "timecards") or []
    seen = set()
    for tc in tcs:
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        try:
            if tid in seen:
                continue
            seen.add(tid)
        except Exception:
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            res["%04d-%02d" % (d.year, d.month)] += h
    return res


def _overages(hours):
    over = {}
    carry = 0
    for qe, months in QUARTERS:
        used = sum(hours[m] for m in months)
        avail = INCLUDED_Q * len(months) + carry
        over[qe] = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))
    return over


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, conds):
        conds = [c for c in conds]
        inv.append((name, z3.And(*conds) if conds else z3.BoolVal(True)))

    as_of = _date(action.get("as_of")) if isinstance(action, dict) else None
    if as_of is None:
        add("valid action date", [z3.BoolVal(False)])
        return {"invariants": inv, "unknown": unknown}
    cur_month = "%04d-%02d" % (as_of.year, as_of.month)
    month_first = datetime.date(as_of.year, as_of.month, 1)

    hours = _hours_by_month(history if isinstance(history, dict) else {}, as_of)
    over = _overages(hours)
    true_up_amount = {qe: over[qe] * OVERAGE_RATE // 4 for qe in QUARTER_ENDS}

    post = action.get("post") if isinstance(action, dict) else None
    wf = []
    new_events_raw = _list(post, "billing_events")
    new_lines_raw = _list(post, "recognition")
    wf.append(_B(isinstance(post, dict)))
    wf.append(_B(new_events_raw is not None))
    wf.append(_B(new_lines_raw is not None))
    new_events_raw = new_events_raw or []
    new_lines_raw = new_lines_raw or []
    old_events = [e for e in (_list(ledger, "billing_events") or []) if isinstance(e, dict)]
    old_lines = [l for l in (_list(ledger, "recognition") or []) if isinstance(l, dict)]

    new_events = []
    for e in new_events_raw:
        ok = isinstance(e, dict) and isinstance(e.get("id"), str) \
            and _date(e.get("date")) is not None and isinstance(e.get("items"), list) \
            and all(isinstance(i, dict) for i in e.get("items"))
        wf.append(_B(ok))
        if isinstance(e, dict):
            new_events.append(e)
    new_lines = []
    for l in new_lines_raw:
        ok = isinstance(l, dict) and isinstance(l.get("id"), str) \
            and _month(l.get("period")) is not None and _int(l.get("amount")) is not None \
            and isinstance(l.get("source"), dict) and isinstance(l["source"].get("type"), str)
        wf.append(_B(ok))
        if isinstance(l, dict):
            new_lines.append(l)
    add("posting is well formed", wf)

    # ---- unique ids -------------------------------------------------------
    uq = []
    seen = set()
    for e in old_events:
        try:
            seen.add(e.get("id"))
        except Exception:
            pass
    for e in new_events:
        i = e.get("id")
        try:
            uq.append(_B(i not in seen))
            seen.add(i)
        except Exception:
            uq.append(_B(False))
    seen = set()
    for l in old_lines:
        try:
            seen.add(l.get("id"))
        except Exception:
            pass
    for l in new_lines:
        i = l.get("id")
        try:
            uq.append(_B(i not in seen))
            seen.add(i)
        except Exception:
            uq.append(_B(False))
    add("no duplicate ids", uq)

    # ---- billing items ----------------------------------------------------
    def items_of(e):
        it = e.get("items")
        return [i for i in it if isinstance(i, dict)] if isinstance(it, list) else []

    all_items = []  # (event, item, is_new)
    for e in old_events:
        for it in items_of(e):
            all_items.append((e, it, False))
    for e in new_events:
        for it in items_of(e):
            all_items.append((e, it, True))

    def comp(it):
        if it.get("category") == "Miscellaneous Adjustment":
            return it.get("component")
        return None

    retainer_count = {}
    trueup_count = {}
    for e, it, _n in all_items:
        c = comp(it)
        if c == "retainer_fee":
            m = _month(it.get("month"))
            retainer_count[m] = retainer_count.get(m, 0) + 1
        elif c == "true_up":
            q = it.get("quarter_end") if isinstance(it.get("quarter_end"), str) else None
            trueup_count[q] = trueup_count.get(q, 0) + 1

    date_c = []
    for e in new_events:
        d = _date(e.get("date"))
        date_c.append(_B(d is not None and month_first <= d <= as_of))
    add("invoice dated within the action month", date_c)

    allowed_c = []
    ret_c = []
    tu_c = []
    touched_ret = set()
    touched_tu = set()
    for e, it, is_new in all_items:
        if not is_new:
            continue
        c = comp(it)
        allowed_c.append(_B(c in ALLOWED_BILLING_COMPONENTS))
        ed = e.get("date")
        if c == "retainer_fee":
            m = _month(it.get("month"))
            touched_ret.add(m)
            ret_c.append(_B(m in TERM_MONTHS))
            ret_c.append(_B(m is not None and ed == m + "-01"))
            ret_c.append(_eq(it.get("amount"), MONTHLY_FEE))
        elif c == "true_up":
            q = it.get("quarter_end") if isinstance(it.get("quarter_end"), str) else None
            touched_tu.add(q)
            h = _int(it.get("hours_q"))
            r = _int(it.get("rate"))
            a = _int(it.get("amount"))
            tu_c.append(_B(q in QUARTER_ENDS))
            tu_c.append(_B(q is not None and ed == q))
            if q in QUARTER_ENDS and h is not None and r is not None and a is not None:
                tu_c.append(z3.IntVal(h) == z3.IntVal(over[q]))
                tu_c.append(z3.IntVal(h) > z3.IntVal(0))
                tu_c.append(z3.IntVal(r) == z3.IntVal(OVERAGE_RATE))
                tu_c.append(z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r))
            else:
                tu_c.append(z3.BoolVal(False))
    add("only retainer fee and quarterly true-up may be billed", allowed_c)
    add("retainer invoice: $4,600 for a Term month, dated the 1st", ret_c)
    add("true-up invoice: overage hours at $265 on quarter end", tu_c)

    once_c = []
    for m in touched_ret:
        once_c.append(z3.IntVal(retainer_count.get(m, 0)) == z3.IntVal(1))
    for q in touched_tu:
        once_c.append(z3.IntVal(trueup_count.get(q, 0)) == z3.IntVal(1))
    add("each retainer month and quarter billed at most once", once_c)

    req_c = []
    if cur_month in TERM_MONTHS:
        req_c.append(z3.IntVal(retainer_count.get(cur_month, 0)) == z3.IntVal(1))
    cur_qe = None
    for qe in QUARTER_ENDS:
        if qe[:7] == cur_month and _date(qe) <= as_of:
            cur_qe = qe
    if cur_qe is not None:
        if over[cur_qe] > 0:
            req_c.append(z3.IntVal(trueup_count.get(cur_qe, 0)) == z3.IntVal(1))
        else:
            req_c.append(z3.IntVal(trueup_count.get(cur_qe, 0)) == z3.IntVal(0))
    add("required retainer and true-up invoices present", req_c)

    # ---- recognition ------------------------------------------------------
    all_lines = [(l, False) for l in old_lines] + [(l, True) for l in new_lines]
    by_id = {}
    for l, _n in all_lines:
        i = l.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = l

    def src(l):
        s = l.get("source")
        return s if isinstance(s, dict) else {}

    def key_of(l, depth=0):
        s = src(l)
        t = s.get("type")
        if t == "retainer_fee":
            return ("R", _month(s.get("month")))
        if t == "true_up":
            q = s.get("quarter_end")
            return ("T", q if isinstance(q, str) else None)
        if t == "reversal" and depth == 0:
            tgt = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if tgt is not None and tgt is not l:
                return key_of(tgt, 1)
        return None

    rev_count = {}
    for l, _n in all_lines:
        s = src(l)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_count[s["reverses"]] = rev_count.get(s["reverses"], 0) + 1

    src_c = []
    per_c = []
    rr_c = []
    tr_c = []
    rv_c = []
    touched_keys = set()
    for l in new_lines:
        s = src(l)
        t = s.get("type")
        a = _int(l.get("amount"))
        src_c.append(_B(t in ALLOWED_RECOGNITION_TYPES))
        per_c.append(_B(_month(l.get("period")) == cur_month))
        k = key_of(l)
        if k is not None:
            touched_keys.add(k)
        if t == "retainer_fee":
            m = _month(s.get("month"))
            rr_c.append(_B(m in TERM_MONTHS and m <= cur_month))
            rr_c.append(_eq(a, MONTHLY_FEE))
            rr_c.append(_B(retainer_count.get(m, 0) >= 1))
        elif t == "true_up":
            q = s.get("quarter_end") if isinstance(s.get("quarter_end"), str) else None
            if q in QUARTER_ENDS and _date(q) <= as_of and a is not None:
                tr_c.append(z3.IntVal(over[q]) > z3.IntVal(0))
                tr_c.append(z3.IntVal(a) == z3.IntVal(true_up_amount[q]))
                tr_c.append(_B(trueup_count.get(q, 0) >= 1))
            else:
                tr_c.append(z3.BoolVal(False))
        elif t == "reversal":
            r = s.get("reverses")
            tgt = by_id.get(r) if isinstance(r, str) else None
            ok = tgt is not None and tgt is not l and src(tgt).get("type") in ("retainer_fee", "true_up")
            rv_c.append(_B(ok))
            reason = s.get("reason")
            rv_c.append(_B(isinstance(reason, str) and reason.strip() != ""))
            ta = _int(tgt.get("amount")) if tgt is not None else None
            if ok and a is not None and ta is not None:
                rv_c.append(z3.IntVal(a) == -z3.IntVal(ta))
                rv_c.append(z3.IntVal(a) < z3.IntVal(0))
                rv_c.append(z3.IntVal(rev_count.get(r, 0)) == z3.IntVal(1))
            else:
                rv_c.append(z3.BoolVal(False))
    add("only retainer, true-up and reversal recognition allowed", src_c)
    add("recognition posted in the action month", per_c)
    add("retainer revenue: $4,600 for a billed Term month", rr_c)
    add("true-up revenue equals billed quarterly overage", tr_c)
    add("reversals are explicit and undo one earlier line exactly", rv_c)

    def net(key, include_new):
        tot = 0
        for l, is_new in all_lines:
            if is_new and not include_new:
                continue
            if key_of(l) == key:
                a = _int(l.get("amount"))
                tot += a if a is not None else 0
        return tot

    required = set()
    if cur_month in TERM_MONTHS:
        required.add(("R", cur_month))
    if cur_qe is not None and over[cur_qe] > 0:
        required.add(("T", cur_qe))

    net_c = []
    for k in sorted(touched_keys | required, key=lambda x: (x[0], str(x[1]))):
        kind, ref = k
        if kind == "R":
            if ref not in TERM_MONTHS:
                net_c.append(z3.BoolVal(False))
                continue
            target = MONTHLY_FEE
        else:
            if ref not in QUARTER_ENDS or _date(ref) > as_of:
                net_c.append(z3.BoolVal(False))
                continue
            target = true_up_amount[ref]
        after = net(k, True)
        before = net(k, False)
        A = z3.IntVal(after)
        T = z3.IntVal(target)
        net_c.append(z3.Or(A == z3.IntVal(0), A == T))
        if k in required or before == target:
            net_c.append(A == T)
    add("net revenue per month and quarter equals entitlement", net_c)

    return {"invariants": inv, "unknown": unknown}
