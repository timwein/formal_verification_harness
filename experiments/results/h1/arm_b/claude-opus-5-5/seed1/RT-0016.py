import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Halcyon Wharf Partners, LLC
# and Larkspur Medical Devices, Inc., "Managed Analytics Support".
# Agreement dated 2025-09-16.
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Larkspur Medical Devices, Inc."
TERM_START = datetime.date(2025, 10, 1)
TERM_END = datetime.date(2027, 9, 30)
TERM_START_YM = (2025, 10)
TERM_MONTHS = 24                      # Oct 2025 .. Sep 2027

BASE_FEE_DOLLARS = 6000               # monthly retainer, year 1
ESCALATION_PCT = 4                    # +4% each anniversary, compounding, nearest dollar
INCLUDED_Q = 30 * 4                   # 30 included hours per month (quarter-hours)

# Carry-forward cap: 30 h originally; Change Order 1 (effective 2026-02-01) makes it 60 h
CAP_ORIG_Q = 30 * 4
CAP_CO1_Q = 60 * 4
CO1_EFFECTIVE = datetime.date(2026, 2, 1)

# Overage rate: $230/h originally; Change Order 2 (effective 2026-10-01) makes it $250/h
RATE_ORIG = 23000
RATE_CO2 = 25000
CO2_EFFECTIVE = datetime.date(2026, 10, 1)

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _AND(lst):
    lst = list(lst)
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(lst)


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _g(d, k, default=None):
    if isinstance(d, dict):
        return d.get(k, default)
    return default


def _lst(x):
    return x if isinstance(x, list) else []


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _midx(y, m):
    return (y - TERM_START_YM[0]) * 12 + (m - TERM_START_YM[1])


def _ym(i):
    t = TERM_START_YM[0] * 12 + (TERM_START_YM[1] - 1) + i
    return (t // 12, t % 12 + 1)


def _mstr(y, m):
    return "%04d-%02d" % (y, m)


def _parse_month(s):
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


def _fee_cents(i):
    d = BASE_FEE_DOLLARS
    for _ in range(i // 12):
        d = (d * (100 + ESCALATION_PCT) + 50) // 100
    return d * 100


def _cap_for_month(i):
    y, m = _ym(i)
    return CAP_CO1_Q if _month_end(y, m) >= CO1_EFFECTIVE else CAP_ORIG_Q


def _rate_for_quarter_end(qe):
    return RATE_CO2 if qe >= CO2_EFFECTIVE else RATE_ORIG


def _monthly_hours(history, as_of):
    hours = {}
    seen = set()
    for tc in _lst(_g(history, "timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        try:
            if tid in seen:
                continue
            seen.add(tid)
        except TypeError:
            pass
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for k, h in enumerate(hq[:7]):
            if not _isint(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=k)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            i = _midx(d.year, d.month)
            hours[i] = hours.get(i, 0) + h
    return hours


def _quarter_overage_q(hours, qi):
    """Overage quarter-hours for the Contract Quarter ending at month index qi."""
    carry = 0
    total = 0
    for i in range(0, qi + 1):
        avail = INCLUDED_Q + carry
        used = hours.get(i, 0)
        ov = used - avail if used > avail else 0
        if qi - 2 <= i <= qi:
            total += ov
        left = avail - used if avail > used else 0
        cap = _cap_for_month(i)
        carry = left if left < cap else cap
    return total


def _expected_trueup(hours, qe_date):
    """Returns (overage_q, rate, amount) or None if not a valid quarter end in term."""
    if qe_date is None:
        return None
    i = _midx(qe_date.year, qe_date.month)
    if i < 0 or i >= TERM_MONTHS or i % 3 != 2:
        return None
    if qe_date != _month_end(qe_date.year, qe_date.month):
        return None
    ov = _quarter_overage_q(hours, i)
    rate = _rate_for_quarter_end(qe_date)
    return (ov, rate, ov * rate // 4)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    as_of = _pdate(_g(action, "as_of"))
    if as_of is None:
        inv.append(("valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    as_of_str = as_of.isoformat()

    post = _g(action, "post", {})
    post_events = _lst(_g(post, "billing_events"))
    post_recs = _lst(_g(post, "recognition"))
    led_events = _lst(_g(ledger, "billing_events"))
    led_recs = _lst(_g(ledger, "recognition"))

    hours = _monthly_hours(history if isinstance(history, dict) else {}, as_of)

    M = (as_of.year, as_of.month)
    M_str = _mstr(*M)
    Mi = _midx(*M)
    is_month_end = as_of == _month_end(*M)
    due = is_month_end and 0 <= Mi < TERM_MONTHS
    exp_fee = _fee_cents(Mi) if due else 0

    q_due = due and Mi % 3 == 2
    qe_str = as_of_str if q_due else None
    q_exp = _expected_trueup(hours, as_of) if q_due else None

    # ---------------- IDs unique ----------------
    led_ev_ids = [_g(e, "id") for e in led_events]
    post_ev_ids = [_g(e, "id") for e in post_events]
    ok_ids = []
    for k, pid in enumerate(post_ev_ids):
        good = isinstance(pid, str) and pid not in led_ev_ids and pid not in post_ev_ids[:k]
        ok_ids.append(z3.BoolVal(good))
    inv.append(("billing event ids unique", _AND(ok_ids)))

    led_rec_ids = [_g(r, "id") for r in led_recs]
    post_rec_ids = [_g(r, "id") for r in post_recs]
    ok_ids = []
    for k, pid in enumerate(post_rec_ids):
        good = isinstance(pid, str) and pid not in led_rec_ids and pid not in post_rec_ids[:k]
        ok_ids.append(z3.BoolVal(good))
    inv.append(("recognition ids unique", _AND(ok_ids)))

    # ---------------- Billing: structure ----------------
    post_items = []
    date_ok = []
    for ev in post_events:
        if not isinstance(ev, dict):
            date_ok.append(z3.BoolVal(False))
            continue
        d = _pdate(ev.get("date"))
        dord = d.toordinal() if d else -1
        # every invoice on this contract is dated on a month end that is due now
        date_ok.append(z3.And(z3.IntVal(dord) == z3.IntVal(as_of.toordinal()),
                              z3.BoolVal(due)))
        for it in _lst(ev.get("items")):
            post_items.append(it)
        if not isinstance(ev.get("items"), list):
            date_ok.append(z3.BoolVal(False))
    inv.append(("invoice dated on due month end", _AND(date_ok)))

    kind_ok = []
    for it in post_items:
        good = (isinstance(it, dict)
                and it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") in ALLOWED_COMPONENTS)
        kind_ok.append(z3.BoolVal(good))
    inv.append(("only retainer fee and true-up billing allowed", _AND(kind_ok)))

    def _items(evs, comp):
        out = []
        for ev in evs:
            for it in _lst(_g(ev, "items")):
                if (isinstance(it, dict) and it.get("category") == "Miscellaneous Adjustment"
                        and it.get("component") == comp):
                    out.append(it)
        return out

    led_ret_items = _items(led_events, "retainer_fee")
    post_ret_items = [it for it in post_items if isinstance(it, dict)
                      and it.get("category") == "Miscellaneous Adjustment"
                      and it.get("component") == "retainer_fee"]
    led_tu_items = _items(led_events, "true_up")
    post_tu_items = [it for it in post_items if isinstance(it, dict)
                     and it.get("category") == "Miscellaneous Adjustment"
                     and it.get("component") == "true_up"]

    # ---------------- Billing: retainer fee ----------------
    per_ok = [z3.BoolVal(due and it.get("month") == M_str) for it in post_ret_items]
    inv.append(("retainer fee billed for current month only", _AND(per_ok)))

    amt_ok = []
    for it in post_ret_items:
        a = it.get("amount")
        amt_ok.append(z3.IntVal(a) == z3.IntVal(exp_fee) if _isint(a) else z3.BoolVal(False))
    inv.append(("retainer fee amount", _AND(amt_ok)))

    if due:
        cnt = sum(1 for it in led_ret_items + post_ret_items if it.get("month") == M_str)
        inv.append(("retainer fee billed exactly once for month",
                    z3.IntVal(cnt) == z3.IntVal(1)))
        led_amt_ok = []
        for it in led_ret_items:
            if it.get("month") == M_str:
                a = it.get("amount")
                led_amt_ok.append(z3.IntVal(a) == z3.IntVal(exp_fee) if _isint(a) else z3.BoolVal(False))
        inv.append(("retainer fee amount (existing)", _AND(led_amt_ok)))

    # ---------------- Billing: true-up ----------------
    per_ok = [z3.BoolVal(q_due and it.get("quarter_end") == qe_str) for it in post_tu_items]
    inv.append(("true-up billed for current quarter end only", _AND(per_ok)))

    if q_due and q_exp is not None:
        ov, rate, amt = q_exp
        comb = [it for it in led_tu_items + post_tu_items if it.get("quarter_end") == qe_str]
        line_ok = []
        total = 0
        for it in comb:
            h, r, a = it.get("hours_q"), it.get("rate"), it.get("amount")
            if _isint(h) and _isint(r) and _isint(a):
                total += a
                line_ok.append(z3.And(z3.IntVal(h) == z3.IntVal(ov),
                                      z3.IntVal(r) == z3.IntVal(rate),
                                      z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r)))
            else:
                line_ok.append(z3.BoolVal(False))
        inv.append(("true-up hours, rate and amount", _AND(line_ok)))
        inv.append(("true-up total equals quarter overage",
                    z3.IntVal(total) == z3.IntVal(amt)))
        if ov > 0:
            inv.append(("true-up billed exactly once", z3.IntVal(len(comb)) == z3.IntVal(1)))
        else:
            inv.append(("true-up billed at most once", z3.IntVal(len(comb)) <= z3.IntVal(1)))

    # ---------------- Recognition ----------------
    rec_by_id = {}
    for r in led_recs:
        rid = _g(r, "id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    type_ok = []
    period_ok = []
    for r in post_recs:
        st = _g(_g(r, "source"), "type")
        type_ok.append(z3.BoolVal(isinstance(r, dict) and st in ALLOWED_REC_TYPES))
        period_ok.append(z3.BoolVal(_g(r, "period") == M_str and is_month_end))
    inv.append(("only retainer fee, true-up and reversal recognition allowed", _AND(type_ok)))
    inv.append(("recognition posted in current period", _AND(period_ok)))

    def _rt(r):
        return _g(_g(r, "source"), "type")

    led_rev_targets = [_g(_g(r, "source"), "reverses") for r in led_recs if _rt(r) == "reversal"]
    post_revs = [r for r in post_recs if _rt(r) == "reversal"]
    post_rev_targets = [_g(_g(r, "source"), "reverses") for r in post_revs]
    reversed_ids = set(t for t in led_rev_targets + post_rev_targets if isinstance(t, str))

    led_ret_recs = [r for r in led_recs if _rt(r) == "retainer_fee"]
    led_tu_recs = [r for r in led_recs if _rt(r) == "true_up"]

    # Reversals
    corr_months = set()
    corr_qes = set()
    rev_ok = []
    for k, r in enumerate(post_revs):
        tgt_id = _g(_g(r, "source"), "reverses")
        reason = _g(_g(r, "source"), "reason")
        a = _g(r, "amount")
        tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
        if tgt is None or _rt(tgt) == "reversal" or not _isint(a) \
                or not isinstance(reason, str) or not reason.strip():
            rev_ok.append(z3.BoolVal(False))
            continue
        ta = _g(tgt, "amount")
        if not _isint(ta):
            ta_ok = z3.BoolVal(True)
            ta = 0
        already = tgt_id in led_rev_targets or tgt_id in post_rev_targets[:k]
        # Is the reversal supported (target line actually wrong)?
        supported = True
        ttype = _rt(tgt)
        if ttype == "retainer_fee":
            mon = _g(_g(tgt, "source"), "month")
            pm = _parse_month(mon)
            if pm is not None:
                i = _midx(*pm)
                dup = sum(1 for x in led_ret_recs if _g(_g(x, "source"), "month") == mon) > 1
                if 0 <= i < TERM_MONTHS and _g(tgt, "amount") == _fee_cents(i) \
                        and _g(tgt, "period") == mon and not dup:
                    supported = False
                else:
                    corr_months.add(mon)
        elif ttype == "true_up":
            qs = _g(_g(tgt, "source"), "quarter_end")
            exp = _expected_trueup(hours, _pdate(qs))
            if exp is not None:
                dup = sum(1 for x in led_tu_recs if _g(_g(x, "source"), "quarter_end") == qs) > 1
                qd = _pdate(qs)
                if _g(tgt, "amount") == exp[2] and _g(tgt, "period") == _mstr(qd.year, qd.month) \
                        and not dup:
                    supported = False
                else:
                    corr_qes.add(qs)
        rev_ok.append(z3.And(z3.IntVal(a) == -z3.IntVal(ta),
                             z3.BoolVal(not already),
                             z3.BoolVal(supported)))
    inv.append(("reversal explicit, exact and supported", _AND(rev_ok)))

    post_ret_recs = [r for r in post_recs if _rt(r) == "retainer_fee"]
    post_tu_recs = [r for r in post_recs if _rt(r) == "true_up"]

    # Retainer recognition
    allowed_months = set(corr_months)
    if due:
        allowed_months.add(M_str)
    key_ok = [z3.BoolVal(_g(_g(r, "source"), "month") in allowed_months) for r in post_ret_recs]
    inv.append(("retainer fee recognised in month earned", _AND(key_ok)))

    for mon in sorted(allowed_months):
        pm = _parse_month(mon)
        efee = _fee_cents(_midx(*pm)) if pm else 0
        comb = [r for r in led_ret_recs + post_ret_recs
                if _g(_g(r, "source"), "month") == mon and _g(r, "id") not in reversed_ids]
        amts = []
        for r in comb:
            a = _g(r, "amount")
            amts.append(z3.IntVal(a) == z3.IntVal(efee) if _isint(a) else z3.BoolVal(False))
        inv.append(("retainer fee revenue amount " + mon, _AND(amts)))
        inv.append(("retainer fee recognised exactly once " + mon,
                    z3.IntVal(len(comb)) == z3.IntVal(1)))

    # True-up recognition
    allowed_qes = set(corr_qes)
    if q_due:
        allowed_qes.add(qe_str)
    key_ok = [z3.BoolVal(_g(_g(r, "source"), "quarter_end") in allowed_qes) for r in post_tu_recs]
    inv.append(("true-up recognised in final month of quarter", _AND(key_ok)))

    for qs in sorted(allowed_qes):
        exp = _expected_trueup(hours, _pdate(qs))
        if exp is None:
            inv.append(("valid quarter end " + str(qs), z3.BoolVal(False)))
            continue
        ov, rate, amt = exp
        comb = [r for r in led_tu_recs + post_tu_recs
                if _g(_g(r, "source"), "quarter_end") == qs and _g(r, "id") not in reversed_ids]
        total = 0
        ints_ok = True
        for r in comb:
            a = _g(r, "amount")
            if _isint(a):
                total += a
            else:
                ints_ok = False
        inv.append(("true-up revenue equals quarter overage " + qs,
                    z3.And(z3.BoolVal(ints_ok), z3.IntVal(total) == z3.IntVal(amt))))
        if ov > 0:
            inv.append(("true-up recognised exactly once " + qs,
                        z3.IntVal(len(comb)) == z3.IntVal(1)))
        else:
            inv.append(("true-up recognised at most once " + qs,
                        z3.IntVal(len(comb)) <= z3.IntVal(1)))

    return {"invariants": inv, "unknown": unknown}
