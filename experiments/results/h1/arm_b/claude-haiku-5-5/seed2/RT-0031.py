import z3
import datetime
import calendar

TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = [
    {"months": ["2026-02", "2026-03", "2026-04"], "end": "2026-04-30", "final": "2026-04"},
    {"months": ["2026-05", "2026-06", "2026-07"], "end": "2026-07-31", "final": "2026-07"},
]
QUARTER_BY_END = {q["end"]: q for q in QUARTERS}

# Quarter-hours: 1 hour = 4 units.
INCLUDED_Q = 320            # 80 hours included per month
CAP_BEFORE_CO1_Q = 160      # 40 hours carry-forward cap before CO1
CAP_FROM_CO1_Q = 320        # 80 hours carry-forward cap from CO1
CO1_EFFECTIVE = "2026-05-01"

FEE_BEFORE_CO2 = 1760000    # $17,600 in cents
FEE_FROM_CO2 = 1880000      # $18,800 in cents
CO2_EFFECTIVE = "2026-06-01"

RATE_BEFORE_CO2 = 22500     # $225/hour in cents
RATE_FROM_CO2 = 24000       # $240/hour in cents

APPROVED = "Approved"
SUBMITTED = "Submitted"
MISC = "Miscellaneous Adjustment"
ALLOWED_BILL = {(MISC, "retainer_fee"), (MISC, "true_up")}


def _date(s):
    return datetime.date.fromisoformat(str(s))


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def _month_end(m):
    y = int(m[:4])
    mo = int(m[5:7])
    return "%04d-%02d-%02d" % (y, mo, calendar.monthrange(y, mo)[1])


def _month_start(m):
    return m + "-01"


def _fee(m):
    return FEE_FROM_CO2 if _month_start(m) >= CO2_EFFECTIVE else FEE_BEFORE_CO2


def _cap(m):
    return CAP_FROM_CO1_Q if _month_start(m) >= CO1_EFFECTIVE else CAP_BEFORE_CO1_Q


def _rate_for_end(e):
    return RATE_FROM_CO2 if e >= CO2_EFFECTIVE else RATE_BEFORE_CO2


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _count(nets):
    if not nets:
        return z3.IntVal(0)
    return z3.Sum([z3.If(z3.IntVal(n) != 0, z3.IntVal(1), z3.IntVal(0)) for n in nets])


def _and(xs):
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _false():
    return z3.BoolVal(False)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    as_of_d = _date(as_of)
    as_of_m = as_of[:7]
    unknown = []
    invs = []

    # ---- hours used per month (approved, billable, dated on or before as_of)
    used = {m: 0 for m in TERM_MONTHS}
    pending = 0
    for tc in history.get("timecards") or []:
        if not tc.get("billable"):
            continue
        st = tc.get("status")
        if st not in (APPROVED, SUBMITTED):
            continue
        ws = _date(tc["week_start"])
        for i, h in enumerate(list(tc.get("hours_q") or [])[:7]):
            day = ws + datetime.timedelta(days=i)
            hv = _int(h)
            if day > as_of_d or hv == 0:
                continue
            m = day.strftime("%Y-%m")
            if m not in used:
                continue
            if st == APPROVED:
                used[m] += hv
            else:
                pending += hv

    # ---- overage with carry-forward (quarter-hours)
    over = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        over[m] = max(0, u - avail)
        left = avail - u
        carry = min(_cap(m), left) if left > 0 else 0

    H = {q["end"]: sum(over[m] for m in q["months"]) for q in QUARTERS}

    # ---- collect entries
    bills = []
    for ev in (ledger.get("billing_events") or []) + (post.get("billing_events") or []):
        d = str(ev.get("date") or "")
        for it in ev.get("items") or []:
            bills.append((d, it))
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    def stype(ln):
        return (ln.get("source") or {}).get("type")

    by_id = {}
    for ln in recs:
        if ln.get("id") is not None:
            by_id[ln.get("id")] = ln

    rev_lines = [ln for ln in recs if stype(ln) == "reversal"]
    rev_count = {}
    rev_sum = {}
    for r in rev_lines:
        ref = (r.get("source") or {}).get("reverses")
        rev_count[ref] = rev_count.get(ref, 0) + 1
        rev_sum[ref] = rev_sum.get(ref, 0) + _int(r.get("amount"))

    def net(ln):
        return _int(ln.get("amount")) + rev_sum.get(ln.get("id"), 0)

    # ---- per-entry permission and timing checks
    def bill_ok(d, it):
        cat = it.get("category")
        comp = it.get("component")
        amt = _int(it.get("amount"))
        if d > as_of:
            return _false()
        if (cat, comp) not in ALLOWED_BILL:
            return _false()
        if comp == "retainer_fee":
            m = it.get("month")
            if m not in TERM_MONTHS or m > as_of_m:
                return _false()
            return z3.And(z3.BoolVal(d == _month_end(m)),
                          z3.IntVal(amt) == z3.IntVal(_fee(m)))
        if comp == "true_up":
            e = it.get("quarter_end")
            if e not in QUARTER_BY_END or e > as_of:
                return _false()
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            return z3.And(z3.BoolVal(d == e),
                          z3.IntVal(rate) == z3.IntVal(_rate_for_end(e)),
                          z3.IntVal(4 * amt) == z3.IntVal(hq * rate))
        return _false()

    def rec_ok(ln):
        src = ln.get("source") or {}
        t = src.get("type")
        per = str(ln.get("period") or "")
        amt = _int(ln.get("amount"))
        if per not in TERM_MONTHS or per > as_of_m:
            return _false()
        if t == "retainer_fee":
            m = src.get("month")
            if m not in TERM_MONTHS:
                return _false()
            return z3.And(z3.BoolVal(per == m),
                          z3.IntVal(amt) == z3.IntVal(_fee(m)))
        if t == "true_up":
            e = src.get("quarter_end")
            if e not in QUARTER_BY_END or e > as_of:
                return _false()
            return z3.BoolVal(per == QUARTER_BY_END[e]["final"])
        if t == "reversal":
            ref = src.get("reverses")
            orig = by_id.get(ref) if ref is not None else None
            if orig is None or stype(orig) == "reversal":
                return _false()
            if not src.get("reason"):
                return _false()
            return z3.And(z3.IntVal(amt) == z3.IntVal(-_int(orig.get("amount"))),
                          z3.BoolVal(rev_count.get(ref, 0) == 1))
        return _false()

    bill_exprs = [bill_ok(d, it) for d, it in bills]
    rec_exprs = [rec_ok(ln) for ln in recs]
    invs.append(("billing_items_permitted_and_timed", _and(bill_exprs)))
    invs.append(("recognition_lines_permitted_and_timed", _and(rec_exprs)))

    # ---- retainer: each active month billed and recognised exactly once at the right fee
    for m in TERM_MONTHS:
        if m > as_of_m:
            continue
        fee = _fee(m)
        items = [it for _, it in bills
                 if it.get("category") == MISC and it.get("component") == "retainer_fee"
                 and it.get("month") == m]
        amts = [_int(it.get("amount")) for it in items]
        billed = z3.And(_sum(amts) == z3.IntVal(fee), z3.BoolVal(len(items) == 1))
        invs.append(("retainer_billed_" + m, billed))

        lines = [ln for ln in recs
                 if stype(ln) == "retainer_fee" and (ln.get("source") or {}).get("month") == m]
        nets = [net(ln) for ln in lines]
        recognised = z3.And(_sum(nets) == z3.IntVal(fee), _count(nets) == 1)
        invs.append(("retainer_recognised_" + m, recognised))

    # ---- true-up: each quarter that has ended by as_of
    total_expected = sum(_fee(m) for m in TERM_MONTHS if m <= as_of_m)
    for q in QUARTERS:
        e = q["end"]
        if e > as_of:
            continue
        h = H[e]
        rate = _rate_for_end(e)
        exp_amt = h * rate // 4
        total_expected += exp_amt

        items = [it for _, it in bills
                 if it.get("category") == MISC and it.get("component") == "true_up"
                 and it.get("quarter_end") == e]
        hrs = [_int(it.get("hours_q")) for it in items]
        amts = [_int(it.get("amount")) for it in items]
        hours_ok = _sum(hrs) == z3.IntVal(h)
        amt_ok = _sum(amts) == z3.IntVal(exp_amt)
        count_ok = z3.BoolVal(len(items) == 1) if h > 0 else z3.BoolVal(len(items) <= 1)
        invs.append(("trueup_billed_" + e, z3.And(hours_ok, amt_ok, count_ok)))

        lines = [ln for ln in recs
                 if stype(ln) == "true_up" and (ln.get("source") or {}).get("quarter_end") == e]
        nets = [net(ln) for ln in lines]
        n_expr = (_count(nets) == 1) if h > 0 else (_count(nets) <= 1)
        invs.append(("trueup_recognised_" + e,
                     z3.And(_sum(nets) == z3.IntVal(exp_amt), n_expr)))

    # ---- cumulative recognition cannot exceed the price earned to date
    all_nets = [net(ln) for ln in recs if stype(ln) in ("retainer_fee", "true_up")]
    invs.append(("recognition_within_price", _sum(all_nets) <= z3.IntVal(total_expected)))

    # ---- judgment items
    if pending > 0:
        unknown.append("Submitted but not approved billable timecards fall in the Term; "
                       "whether they count toward overage is not settled by the contract")
    for r in rev_lines:
        ref = (r.get("source") or {}).get("reverses")
        orig = by_id.get(ref) if ref is not None else None
        if orig is not None and str(r.get("period")) != str(orig.get("period")):
            unknown.append("Reversal posted in a different period from the line it reverses; "
                           "treatment is not specified")

    return {"invariants": invs, "unknown": unknown}
