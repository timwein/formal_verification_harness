import datetime
import z3

# ---- Contract constants (Retainer Services Agreement, CO1, CO2) ----
_START_YM = (2026, 1)          # Term start
_N_MONTHS = 24                 # Jan 2026 .. Dec 2027
_BASE_FEE_DOLLARS = 25600      # monthly fee at start of Term
_ANNUAL_INCREASE_PCT = 3       # compounding, rounded to nearest dollar
_CO1_EFF = (2026, 10)          # Change Order 1 effective date
_CO1_FEE_DOLLARS = 19200
_CO1_INCL_Q = 120 * 4          # 120 included hours, in quarter-hours
_BASE_INCL_Q = 160 * 4         # 160 included hours, in quarter-hours
_BASE_CARRY_CAP_Q = 40 * 4     # carry-forward cap, 40 hours
_CO2_EFF = (2027, 11)          # Change Order 2 effective date
_CO2_CARRY_CAP_Q = 60 * 4      # carry-forward cap, 60 hours
_RATE_CENTS_PER_HR = 175 * 100 # $175 per hour, in cents

_RETAINER = "retainer_fee"
_TRUEUP = "true_up"
_MISC = "Miscellaneous Adjustment"
_ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")
_REVERSIBLE = ("retainer_fee", "true_up")
_PENDING_STATUS = ("Saved", "Submitted")


def _idx(y, m):
    return y * 12 + (m - 1)


def _ym(i):
    y, r = divmod(i, 12)
    return (y, r + 1)


_START_IDX = _idx(*_START_YM)


def _int(x, default=0):
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, int):
        return x
    try:
        return int(x)
    except Exception:
        return default


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _src(r):
    s = r.get("source")
    return s if isinstance(s, dict) else {}


def _is_misc(it, comp):
    return it.get("category") == _MISC and it.get("component") == comp


def _zsum(vals):
    tot = z3.IntVal(0)
    for v in vals:
        tot = tot + z3.IntVal(_int(v))
    return tot


def _all(parts):
    parts = list(parts)
    if not parts:
        return z3.BoolVal(True)
    return z3.And(*parts)


def _bv(b):
    return z3.BoolVal(bool(b))


def _fee_schedule():
    """Monthly fee in whole dollars by (year, month), across the Term."""
    fees = {}
    fee = _BASE_FEE_DOLLARS
    for k in range(_N_MONTHS):
        y, m = _ym(_START_IDX + k)
        if (y, m) == _CO1_EFF:
            fee = _CO1_FEE_DOLLARS
        if m == 1 and k > 0:  # anniversary of the Term start
            fee = (fee * (100 + _ANNUAL_INCREASE_PCT) + 50) // 100
        fees[(y, m)] = fee
    return fees


def _used_by_month(history, as_of):
    """Hours (quarter-hours) used per month: approved, billable, dated on or before as_of."""
    used = {}
    for tc in history.get("timecards", []) or []:
        if not isinstance(tc, dict):
            continue
        if not tc.get("billable") or tc.get("status") != "Approved":
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(tc.get("hours_q", []) or []):
            d = ws + datetime.timedelta(days=i)
            if d > as_of:
                continue
            key = _idx(d.year, d.month)
            used[key] = used.get(key, 0) + _int(h)
    return used


def _overage_by_month(used):
    """Monthly overage in quarter-hours, with carry-forward and quarterly expiry."""
    over = {}
    carry = 0
    for k in range(_N_MONTHS):
        i = _START_IDX + k
        y, m = _ym(i)
        if k % 3 == 0:  # carried balance expires at end of each Contract Quarter
            carry = 0
        incl = _CO1_INCL_Q if (y, m) >= _CO1_EFF else _BASE_INCL_Q
        cap = _CO2_CARRY_CAP_Q if (y, m) >= _CO2_EFF else _BASE_CARRY_CAP_Q
        u = used.get(i, 0)
        avail = incl + carry
        over[i] = max(0, u - avail)
        carry = max(0, min(cap, avail - u))
    return over


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of date is valid", z3.BoolVal(False))], "unknown": []}

    as_str = as_of.isoformat()
    a_period = "%04d-%02d" % (as_of.year, as_of.month)
    a_idx = _idx(as_of.year, as_of.month)
    k_a = a_idx - _START_IDX
    in_term = 0 <= k_a < _N_MONTHS
    is_qend = in_term and (k_a % 3 == 2)
    qend_str = as_str if is_qend else None

    fees = _fee_schedule()
    exp_fee = fees[(as_of.year, as_of.month)] * 100 if in_term else 0
    exp_ret_cnt = 1 if in_term else 0

    over = _overage_by_month(_used_by_month(history, as_of))
    exp_hours = sum(over.get(i, 0) for i in range(a_idx - 2, a_idx + 1)) if is_qend else 0
    exp_tu_amt = exp_hours * _RATE_CENTS_PER_HR // 4

    post = action.get("post") or {}
    p_bes = [b for b in (post.get("billing_events") or []) if isinstance(b, dict)]
    p_recs = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    l_bes = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)]
    l_recs = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]

    p_items = [it for b in p_bes for it in (b.get("items") or []) if isinstance(it, dict)]
    l_items = [it for b in l_bes for it in (b.get("items") or []) if isinstance(it, dict)]

    p_ret = [it for it in p_items if _is_misc(it, _RETAINER)]
    l_ret = [it for it in l_items if _is_misc(it, _RETAINER)]
    p_tu = [it for it in p_items if _is_misc(it, _TRUEUP)]
    l_tu = [it for it in l_items if _is_misc(it, _TRUEUP)]

    def qmatch(x):
        return qend_str is not None and x == qend_str

    inv = []

    # 1. Only retainer fee and true-up billing items are allowed.
    inv.append(("billing items limited to retainer fee and quarterly true-up",
                _bv(all(_is_misc(it, _RETAINER) or _is_misc(it, _TRUEUP) for it in p_items))))

    # 2. Only retainer, true-up and reversal recognition lines are allowed.
    inv.append(("recognition lines limited to retainer, true-up and valid reversal",
                _bv(all(_src(r).get("type") in _ALLOWED_SOURCES for r in p_recs))))

    # 3. Reversals must reverse an existing retainer or true-up line, exactly, once, with a reason.
    l_by_id = {r.get("id"): r for r in l_recs if r.get("id") is not None}
    l_reversed = [_src(r).get("reverses") for r in l_recs if _src(r).get("type") == "reversal"]
    p_rev = [r for r in p_recs if _src(r).get("type") == "reversal"]
    p_rev_targets = [_src(r).get("reverses") for r in p_rev]

    def rev_ok(r):
        s = _src(r)
        tgt = l_by_id.get(s.get("reverses"))
        if tgt is None:
            return False
        if s.get("reverses") in l_reversed:
            return False
        if p_rev_targets.count(s.get("reverses")) != 1:
            return False
        if _src(tgt).get("type") not in _REVERSIBLE:
            return False
        if _int(r.get("amount")) != -_int(tgt.get("amount")):
            return False
        reason = s.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return False
        return True

    inv.append(("reversals reverse an existing line exactly, once, with a reason",
                _bv(all(rev_ok(r) for r in p_rev))))

    # 4. Billing events are dated on the as_of month end (invoiced on the last day).
    inv.append(("billing events dated on the month end being posted",
                _bv(all(b.get("date") == as_str for b in p_bes))))

    # 5. Recognition lines fall in the month being posted.
    inv.append(("recognition lines fall in the period being posted",
                _bv(all(r.get("period") == a_period for r in p_recs))))

    # 6. Retainer fee billed exactly once for this month, at the fee in effect.
    ret_m_l = [it for it in l_ret if it.get("month") == a_period]
    ret_m_p = [it for it in p_ret if it.get("month") == a_period]
    tot_ret_bill = _zsum([it.get("amount") for it in ret_m_l + ret_m_p])
    cnt_ret_bill = len(ret_m_l) + len(ret_m_p)
    ok_ret_month = all(it.get("month") == a_period for it in p_ret)
    inv.append(("monthly retainer billed once at the fee in effect",
                _all([tot_ret_bill == z3.IntVal(exp_fee),
                      z3.IntVal(cnt_ret_bill) == z3.IntVal(exp_ret_cnt),
                      _bv(ok_ret_month)])))

    # 7. Retainer recognised once for this month, at the fee in effect, reversals applied.
    def rec_ret(r):
        s = _src(r)
        return s.get("type") == "retainer_fee" and s.get("month") == a_period

    ret_rec_all = [r for r in l_recs + p_recs if rec_ret(r)]
    ret_ids = {r.get("id") for r in l_recs if rec_ret(r)}
    rev_on_ret = [r for r in l_recs + p_recs
                  if _src(r).get("type") == "reversal" and _src(r).get("reverses") in ret_ids]
    tot_ret_rec = _zsum([r.get("amount") for r in ret_rec_all + rev_on_ret])
    p_ret_recs = [r for r in p_recs if _src(r).get("type") == "retainer_fee"]
    ok_p_ret_rec = all(_src(r).get("month") == a_period for r in p_ret_recs)
    inv.append(("monthly retainer recognised once at the fee in effect",
                _all([tot_ret_rec == z3.IntVal(exp_fee),
                      z3.IntVal(len(p_ret_recs)) == z3.IntVal(exp_ret_cnt),
                      _bv(ok_p_ret_rec)]))
                )

    # 8. True-up billing: only at a quarter end, exact overage hours and amount, once.
    tu_l_q = [it for it in l_tu if qmatch(it.get("quarter_end"))]
    tu_p_q = [it for it in p_tu if qmatch(it.get("quarter_end"))]
    tot_tu_amt = _zsum([it.get("amount") for it in tu_l_q + tu_p_q])
    tot_tu_hrs = _zsum([it.get("hours_q") for it in tu_l_q + tu_p_q])
    cnt_tu = len(tu_l_q) + len(tu_p_q)
    inv.append(("quarterly true-up billed at quarter end, exact overage, once",
                _all([tot_tu_amt == z3.IntVal(exp_tu_amt),
                      tot_tu_hrs == z3.IntVal(exp_hours),
                      z3.IntVal(cnt_tu) <= z3.IntVal(1),
                      _bv(len(tu_p_q) == len(p_tu))]))
                )

    # 9. Each posted true-up item priced at $175/hour: amount = hours_q * rate / 4.
    tu_price_checks = []
    for it in p_tu:
        rate = z3.IntVal(_int(it.get("rate")))
        amt = z3.IntVal(_int(it.get("amount")))
        hrs = z3.IntVal(_int(it.get("hours_q")))
        tu_price_checks.append(z3.And(rate == z3.IntVal(_RATE_CENTS_PER_HR),
                                      amt * z3.IntVal(4) == hrs * z3.IntVal(_RATE_CENTS_PER_HR)))
    inv.append(("true-up priced at $175 per hour, amount = hours x rate / 4",
                _all(tu_price_checks)))

    # 10. True-up recognised once in the final month of the quarter, matching the overage.
    def rec_tu(r):
        s = _src(r)
        return s.get("type") == "true_up" and qmatch(s.get("quarter_end"))

    tu_rec_all = [r for r in l_recs + p_recs if rec_tu(r)]
    tu_ids = {r.get("id") for r in l_recs if rec_tu(r)}
    rev_on_tu = [r for r in l_recs + p_recs
                 if _src(r).get("type") == "reversal" and _src(r).get("reverses") in tu_ids]
    tot_tu_rec = _zsum([r.get("amount") for r in tu_rec_all + rev_on_tu])
    p_tu_recs = [r for r in p_recs if _src(r).get("type") == "true_up"]
    ok_p_tu_rec = all(qmatch(_src(r).get("quarter_end")) and r.get("period") == a_period
                      for r in p_tu_recs)
    inv.append(("quarterly true-up recognised once in final month at exact overage",
                _all([tot_tu_rec == z3.IntVal(exp_tu_amt),
                      z3.IntVal(len(tu_rec_all)) <= z3.IntVal(1),
                      _bv(ok_p_tu_rec)]))
                )

    unknown = []
    if is_qend:
        qs = datetime.date(*_ym(a_idx - 2), 1)
        pending = False
        for tc in history.get("timecards", []) or []:
            if not isinstance(tc, dict):
                continue
            if not tc.get("billable") or tc.get("status") not in _PENDING_STATUS:
                continue
            ws = _date(tc.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate(tc.get("hours_q", []) or []):
                d = ws + datetime.timedelta(days=i)
                if _int(h) > 0 and qs <= d <= as_of:
                    pending = True
        if pending:
            unknown.append("quarter-end true-up depends on billable timecards not yet approved")

    return {"invariants": inv, "unknown": unknown}
