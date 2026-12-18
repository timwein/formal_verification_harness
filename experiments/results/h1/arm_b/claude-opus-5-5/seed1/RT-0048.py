import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Halcyon Wharf Partners, LLC
# and City of Easton Falls (Fractional Solution Architecture), with Change
# Orders 1 and 2.
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "City of Easton Falls"
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2027, 4, 30)

BASE_MONTHLY_FEE_DOLLARS = 6400          # $6,400 per month
ANNUAL_INCREASE_PCT = 4                  # +4% on each anniversary, compounding
INCLUDED_Q = 30 * 4                      # 30 hours per month, in quarter-hours

CARRY_CAP_ORIG_Q = 15 * 4                # 15 hours
CO1_EFFECTIVE = (2026, 12)               # CO1 effective 2026-12-01
CARRY_CAP_CO1_Q = 30 * 4                 # 30 hours

OVERAGE_RATE_ORIG = 26000                # $260 per hour, in cents
CO2_EFFECTIVE = (2027, 1)                # CO2 effective 2027-01-01
OVERAGE_RATE_CO2 = 28500                 # $285 per hour, in cents

ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_SOURCES = ("retainer_fee", "true_up", "reversal")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pd(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pym(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return (y, m)


def _month_end(mo):
    return datetime.date(mo[0], mo[1], calendar.monthrange(mo[0], mo[1])[1])


def _next_month(mo):
    y, m = mo
    return (y + 1, 1) if m == 12 else (y, m + 1)


def _term_months():
    out = []
    mo = (TERM_START.year, TERM_START.month)
    end = (TERM_END.year, TERM_END.month)
    while mo <= end:
        out.append(mo)
        mo = _next_month(mo)
    return out


TERM_MONTHS = _term_months()
QUARTERS = [TERM_MONTHS[i:i + 3] for i in range(0, len(TERM_MONTHS), 3)]
QUARTER_ENDS = [min(_month_end(q[-1]), TERM_END) for q in QUARTERS]
MONTH_TO_Q = {}
for _qi, _q in enumerate(QUARTERS):
    for _mo in _q:
        MONTH_TO_Q[_mo] = _qi


def _fee_cents(mo):
    fee = BASE_MONTHLY_FEE_DOLLARS
    first = datetime.date(mo[0], mo[1], 1)
    k = 1
    while True:
        try:
            anniv = datetime.date(TERM_START.year + k, TERM_START.month, TERM_START.day)
        except Exception:
            break
        if anniv <= first:
            fee = (fee * (100 + ANNUAL_INCREASE_PCT) + 50) // 100
            k += 1
        else:
            break
    return fee * 100


def _carry_cap(mo):
    return CARRY_CAP_CO1_Q if mo >= CO1_EFFECTIVE else CARRY_CAP_ORIG_Q


def _overage_rate(mo):
    return OVERAGE_RATE_CO2 if mo >= CO2_EFFECTIVE else OVERAGE_RATE_ORIG


def _I(x):
    return z3.IntVal(x)


def _zsum(vals):
    vals = [_I(v) for v in vals]
    if not vals:
        return _I(0)
    return z3.Sum(vals)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("valid_as_of_date", z3.BoolVal(False))
        return {"invariants": inv, "unknown": unknown}
    as_of_mo = (as_of.year, as_of.month)

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    led_events = [e for e in _lst(ledger, "billing_events") if isinstance(e, dict)]
    led_rec = [r for r in _lst(ledger, "recognition") if isinstance(r, dict)]
    raw_post_events = _lst(post, "billing_events")
    raw_post_rec = _lst(post, "recognition")

    # ------------------------------------------------------------------
    # Usage of hours from approved billable timecards dated <= as_of
    # ------------------------------------------------------------------
    usage = {}
    seen_tc = set()
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            if not _isint(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            mo = (d.year, d.month)
            usage[mo] = usage.get(mo, 0) + h

    # Monthly overage with carry-forward balance
    req_hours = [dict() for _ in QUARTERS]   # quarter -> {rate: hours_q}
    carry = 0
    for mo in TERM_MONTHS:
        used = usage.get(mo, 0)
        avail = INCLUDED_Q + carry
        if used > avail:
            ov = used - avail
            carry = 0
        else:
            ov = 0
            carry = min(_carry_cap(mo), avail - used)
        if ov > 0:
            qi = MONTH_TO_Q[mo]
            r = _overage_rate(mo)
            req_hours[qi][r] = req_hours[qi].get(r, 0) + ov
    req_amount = [sum(h * r // 4 for r, h in d.items()) for d in req_hours]

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    led_be_ids = set(e.get("id") for e in led_events if isinstance(e.get("id"), str))
    combined_items = []  # (event_date, item)
    for e in led_events:
        ed = _pd(e.get("date"))
        for it in _lst(e, "items"):
            if isinstance(it, dict):
                combined_items.append((ed, it))

    post_be_ids = []
    post_retainer_months = set()
    post_true_up_q = set()
    for e in raw_post_events:
        if not isinstance(e, dict):
            add("billing_event_well_formed", z3.BoolVal(False))
            continue
        eid = e.get("id")
        ok_id = isinstance(eid, str) and eid not in led_be_ids and eid not in post_be_ids
        add("billing_event_id_unique", z3.BoolVal(ok_id))
        if isinstance(eid, str):
            post_be_ids.append(eid)
        ed = _pd(e.get("date"))
        add("billing_date_is_posting_date", z3.BoolVal(ed is not None and ed == as_of))
        items = e.get("items")
        if not isinstance(items, list) or len(items) == 0:
            add("billing_event_has_items", z3.BoolVal(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                add("billing_item_well_formed", z3.BoolVal(False))
                continue
            combined_items.append((ed, it))
            cat = it.get("category")
            comp = it.get("component")
            allowed = (cat == "Miscellaneous Adjustment" and comp in ALLOWED_BILLING_COMPONENTS)
            add("billing_item_kind_allowed", z3.BoolVal(allowed))
            if not allowed:
                continue
            amt = it.get("amount")
            if comp == "retainer_fee":
                mo = _pym(it.get("month"))
                if mo is None or mo not in TERM_MONTHS:
                    add("retainer_fee_month_in_term", z3.BoolVal(False))
                    continue
                post_retainer_months.add(mo)
                add("retainer_fee_invoice_date",
                    z3.BoolVal(ed is not None and ed == _month_end(mo)))
                if not _isint(amt):
                    add("retainer_fee_amount", z3.BoolVal(False))
                else:
                    add("retainer_fee_amount", _I(amt) == _I(_fee_cents(mo)))
            else:  # true_up
                qd = _pd(it.get("quarter_end"))
                if qd is None or qd not in QUARTER_ENDS:
                    add("true_up_quarter_valid", z3.BoolVal(False))
                    continue
                qi = QUARTER_ENDS.index(qd)
                post_true_up_q.add(qi)
                add("true_up_invoice_date", z3.BoolVal(ed is not None and ed == qd))
                h = it.get("hours_q")
                r = it.get("rate")
                if not (_isint(h) and _isint(r) and _isint(amt)) or h <= 0 or r <= 0:
                    add("true_up_item_values", z3.BoolVal(False))
                    continue
                add("true_up_item_amount", _I(amt) * 4 == _I(h) * _I(r))

    def _combined_retainer_items(mo):
        res = []
        for ed, it in combined_items:
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee" \
                    and _pym(it.get("month")) == mo:
                res.append(it)
        return res

    def _combined_true_up_items(qi):
        res = []
        for ed, it in combined_items:
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up" \
                    and _pd(it.get("quarter_end")) == QUARTER_ENDS[qi]:
                res.append(it)
        return res

    def _true_up_billing_expr(qi):
        items = _combined_true_up_items(qi)
        by_rate = {}
        for it in items:
            h = it.get("hours_q")
            r = it.get("rate")
            if not (_isint(h) and _isint(r)):
                return z3.BoolVal(False)
            by_rate.setdefault(r, []).append(h)
        rates = set(by_rate.keys()) | set(req_hours[qi].keys())
        conds = []
        for r in sorted(rates):
            conds.append(_zsum(by_rate.get(r, [])) == _I(req_hours[qi].get(r, 0)))
        if not conds:
            return z3.BoolVal(True)
        return z3.And(conds)

    for mo in sorted(post_retainer_months):
        add("retainer_fee_billed_once", _I(len(_combined_retainer_items(mo))) == _I(1))
        add("retainer_fee_not_billed_early", z3.BoolVal(mo <= as_of_mo))
    for qi in sorted(post_true_up_q):
        add("true_up_not_billed_early", z3.BoolVal(QUARTER_ENDS[qi] <= as_of))
        add("true_up_hours_and_rate", _true_up_billing_expr(qi))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    led_rec_ids = set(r.get("id") for r in led_rec if isinstance(r.get("id"), str))
    post_rec = []
    post_rec_ids = []
    for r in raw_post_rec:
        if not isinstance(r, dict):
            add("recognition_line_well_formed", z3.BoolVal(False))
            continue
        rid = r.get("id")
        ok_id = isinstance(rid, str) and rid not in led_rec_ids and rid not in post_rec_ids
        add("recognition_id_unique", z3.BoolVal(ok_id))
        if isinstance(rid, str):
            post_rec_ids.append(rid)
        post_rec.append(r)

    combined_rec = led_rec + post_rec
    by_id = {}
    for r in combined_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def _src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    reversed_count = {}
    for r in combined_rec:
        s = _src(r)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            reversed_count[s.get("reverses")] = reversed_count.get(s.get("reverses"), 0) + 1

    def _key(r):
        s = _src(r)
        t = s.get("type")
        if t == "retainer_fee":
            mo = _pym(s.get("month"))
            return ("R", mo) if mo is not None else None
        if t == "true_up":
            qd = _pd(s.get("quarter_end"))
            if qd is not None and qd in QUARTER_ENDS:
                return ("Q", QUARTER_ENDS.index(qd))
        return None

    affected = set()
    for r in post_rec:
        s = _src(r)
        t = s.get("type")
        per = _pym(r.get("period"))
        amt = r.get("amount")
        add("recognition_source_allowed", z3.BoolVal(t in ALLOWED_REC_SOURCES))
        if t not in ALLOWED_REC_SOURCES:
            continue
        if per is None or not _isint(amt):
            add("recognition_line_well_formed", z3.BoolVal(False))
            continue
        add("recognition_not_future_period", z3.BoolVal(per <= as_of_mo))
        if t == "retainer_fee":
            mo = _pym(s.get("month"))
            if mo is None or mo not in TERM_MONTHS:
                add("retainer_revenue_month_in_term", z3.BoolVal(False))
                continue
            affected.add(("R", mo))
            add("retainer_revenue_in_earned_month", z3.BoolVal(per == mo))
            add("retainer_revenue_amount", _I(amt) == _I(_fee_cents(mo)))
        elif t == "true_up":
            qd = _pd(s.get("quarter_end"))
            if qd is None or qd not in QUARTER_ENDS:
                add("true_up_revenue_quarter_valid", z3.BoolVal(False))
                continue
            qi = QUARTER_ENDS.index(qd)
            affected.add(("Q", qi))
            add("true_up_revenue_in_final_month", z3.BoolVal(per == QUARTERS[qi][-1]))
            add("true_up_revenue_not_early", z3.BoolVal(qd <= as_of))
            add("true_up_revenue_line_amount", _I(amt) == _I(req_amount[qi]))
        else:  # reversal
            tgt_id = s.get("reverses")
            reason = s.get("reason")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is None or tgt is r or _src(tgt).get("type") == "reversal":
                add("reversal_target_exists", z3.BoolVal(False))
                continue
            add("reversal_has_reason", z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            add("reversal_once", _I(reversed_count.get(tgt_id, 0)) == _I(1))
            tamt = tgt.get("amount")
            if not _isint(tamt):
                add("reversal_amount", z3.BoolVal(False))
            else:
                add("reversal_amount", z3.And(_I(amt) < _I(0), _I(amt) == -_I(tamt)))
            tper = _pym(tgt.get("period"))
            add("reversal_period", z3.BoolVal(tper is not None and tper <= per))
            k = _key(tgt)
            if k is not None:
                affected.add(k)

    def _active_lines(key):
        res = []
        for r in combined_rec:
            if _src(r).get("type") == "reversal":
                continue
            rid = r.get("id")
            if isinstance(rid, str) and reversed_count.get(rid, 0) > 0:
                continue
            if _key(r) == key:
                res.append(r)
        return res

    def _amts(lines):
        return [l.get("amount") if _isint(l.get("amount")) else 0 for l in lines]

    def _retainer_rev_expr(mo):
        lines = _active_lines(("R", mo))
        return z3.And(_I(len(lines)) == _I(1), _zsum(_amts(lines)) == _I(_fee_cents(mo)))

    def _true_up_rev_expr(qi):
        lines = _active_lines(("Q", qi))
        if req_amount[qi] > 0:
            return z3.And(_I(len(lines)) == _I(1), _zsum(_amts(lines)) == _I(req_amount[qi]))
        return _I(len(lines)) == _I(0)

    for k in sorted(affected, key=lambda x: (x[0], x[1] if x[1] is not None else (0, 0))):
        if k[0] == "R":
            if k[1] in TERM_MONTHS:
                add("retainer_revenue_once", _retainer_rev_expr(k[1]))
        else:
            add("true_up_revenue_amount", _true_up_rev_expr(k[1]))

    # ------------------------------------------------------------------
    # Completeness for the month (and quarter) the action covers
    # ------------------------------------------------------------------
    if as_of_mo in TERM_MONTHS and as_of == _month_end(as_of_mo):
        add("retainer_fee_billed_for_month",
            _I(len(_combined_retainer_items(as_of_mo))) == _I(1))
        add("retainer_revenue_for_month", _retainer_rev_expr(as_of_mo))
    if as_of in QUARTER_ENDS:
        qi = QUARTER_ENDS.index(as_of)
        add("true_up_billed_for_quarter", _true_up_billing_expr(qi))
        add("true_up_revenue_for_quarter", _true_up_rev_expr(qi))

    return {"invariants": inv, "unknown": unknown}
