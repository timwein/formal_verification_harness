import z3
import datetime
import calendar

# ---- Contract figures (integer cents / quarter-hours / whole dollars) ----
START_FEE_DOLLARS = 25600          # monthly retainer from Term start
CO1_EFFECTIVE = (2026, 10)         # Change Order No. 1 effective date
CO1_FEE_DOLLARS = 19200            # monthly retainer from CO1
CO1_INCLUDED_BEFORE_Q = 640        # 160 hours in quarter-hours
CO1_INCLUDED_AFTER_Q = 480         # 120 hours in quarter-hours
CO2_EFFECTIVE = (2027, 11)         # Change Order No. 2 effective date
CAP_BEFORE_CO2_Q = 160             # 40 hours carry-forward cap in quarter-hours
CAP_AFTER_CO2_Q = 240              # 60 hours carry-forward cap in quarter-hours
RATE_CENTS_PER_HOUR = 17500        # $175 per hour overage rate
ANNUAL_PCT = 103                   # 3% annual adjustment, compounding
TERM_START_YEAR = 2026
N_MONTHS = 24                      # Jan 2026 .. Dec 2027
N_QUARTERS = 8

ALLOWED_BILL_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_SOURCES = ("retainer_fee", "true_up", "reversal")


def _mon(k):
    return (TERM_START_YEAR + k // 12, k % 12 + 1)


def _k_of(y, m):
    return (y - TERM_START_YEAR) * 12 + (m - 1)


def _valid_k(k):
    return isinstance(k, int) and 0 <= k < N_MONTHS


def _last_date(k):
    y, m = _mon(k)
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _month_str(k):
    y, m = _mon(k)
    return "%04d-%02d" % (y, m)


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _parse_month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:7])
    except Exception:
        return None
    if not (1 <= m <= 12):
        return None
    k = _k_of(y, m)
    return k if _valid_k(k) else None


def _qe_k(s):
    """Month index of a quarter-end date string, or None."""
    d = _parse_date(s)
    if d is None:
        return None
    k = _k_of(d.year, d.month)
    if not _valid_k(k) or k % 3 != 2:
        return None
    if d != _last_date(k):
        return None
    return k


def _fee_cents(k):
    fee = START_FEE_DOLLARS
    for j in range(k + 1):
        y, m = _mon(j)
        if (y, m) == CO1_EFFECTIVE:
            fee = CO1_FEE_DOLLARS
        if m == 1 and y > TERM_START_YEAR:
            # annual 3% compounding, rounded to nearest whole dollar
            fee = (fee * ANNUAL_PCT + 50) // 100
    return fee * 100


def _included_q(k):
    return CO1_INCLUDED_BEFORE_Q if _mon(k) < CO1_EFFECTIVE else CO1_INCLUDED_AFTER_Q


def _cap_q(k):
    return CAP_BEFORE_CO2_Q if _mon(k) < CO2_EFFECTIVE else CAP_AFTER_CO2_Q


def _dicts(seq, st):
    if seq is None:
        return []
    if not isinstance(seq, list):
        st["bad"] = True
        return []
    out = []
    for e in seq:
        if isinstance(e, dict):
            out.append(e)
        else:
            st["bad"] = True
    return out


def _zsum(xs):
    return z3.Sum([z3.IntVal(x) for x in xs]) if xs else z3.IntVal(0)


def _and(conds):
    return z3.And(conds) if conds else z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    st = {"bad": False, "allowed": True, "timing": True,
          "rec": True, "rev": True}
    unknown = []

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_a_date", z3.BoolVal(False))],
                "unknown": ["as_of is missing or unreadable"]}

    a = _k_of(as_of.year, as_of.month)
    last = min(a, N_MONTHS - 1)
    if 0 <= a < N_MONTHS and as_of == _last_date(a):
        complete_last = a
    else:
        complete_last = a - 1  # only fully elapsed months must be complete
    complete_last = min(complete_last, N_MONTHS - 1)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def ival(v):
        if isinstance(v, int) and not isinstance(v, bool):
            return v
        st["bad"] = True
        return 0

    # ---- Hours from timecards (only facts dated on or before as_of) ----
    used = [0] * N_MONTHS
    pending = [0] * N_QUARTERS
    for tc in _dicts(history.get("timecards"), {"bad": False}):
        ws = _parse_date(tc.get("week_start"))
        if ws is None:
            continue
        status = tc.get("status")
        billable = tc.get("billable") is True
        hq = tc.get("hours_q")
        if not isinstance(hq, list):
            continue
        for i, h in enumerate(hq):
            if not isinstance(h, int) or isinstance(h, bool):
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of:
                continue
            k = _k_of(d.year, d.month)
            if not _valid_k(k):
                continue
            if billable and status == "Approved":
                used[k] += h
            elif billable and status == "Submitted":
                pending[k // 3] += h

    # ---- Monthly / quarterly overage simulation ----
    over_q = [0] * N_QUARTERS
    carry = 0
    for k in range(N_MONTHS):
        if k % 3 == 0:
            carry = 0
        avail = _included_q(k) + carry
        u = used[k]
        over_q[k // 3] += max(0, u - avail)
        rem = max(0, avail - u)
        carry = 0 if k % 3 == 2 else min(_cap_q(k), rem)

    # ---- Collect ledger + proposed entries ----
    events = (_dicts(ledger.get("billing_events"), st)
              + _dicts(post.get("billing_events"), st))
    lines = (_dicts(ledger.get("recognition"), st)
             + _dicts(post.get("recognition"), st))

    ev_ids = [e.get("id") for e in events]
    ln_ids = [e.get("id") for e in lines]
    ids_ok = (all(isinstance(i, str) and i for i in ev_ids)
              and len(set(ev_ids)) == len(ev_ids)
              and all(isinstance(i, str) and i for i in ln_ids)
              and len(set(ln_ids)) == len(ln_ids))

    # ---- Billing items ----
    ret_items = {}   # k -> [amount]
    tu_items = {}    # q -> [(hours_q, rate, amount)]
    for ev in events:
        evd = _parse_date(ev.get("date"))
        for it in _dicts(ev.get("items"), st):
            if it.get("category") != "Miscellaneous Adjustment":
                st["allowed"] = False
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                k = _parse_month(it.get("month"))
                if k is None:
                    st["allowed"] = False
                    continue
                amt = ival(it.get("amount"))
                ret_items.setdefault(k, []).append(amt)
                if evd is None or k > a or evd != _last_date(k):
                    st["timing"] = False
            elif comp == "true_up":
                qk = _qe_k(it.get("quarter_end"))
                if qk is None:
                    st["allowed"] = False
                    continue
                hrs = ival(it.get("hours_q"))
                rate = ival(it.get("rate"))
                amt = ival(it.get("amount"))
                tu_items.setdefault(qk // 3, []).append((hrs, rate, amt))
                if evd is None or qk > a or evd != _last_date(qk):
                    st["timing"] = False
            else:
                st["allowed"] = False

    # ---- Recognition lines ----
    ret_net = {}
    tu_net = {}
    by_id = {}
    rev_count = {}
    revs = []
    for ln in lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = ln
        src = ln.get("source")
        if not isinstance(src, dict):
            st["allowed"] = False
            continue
        stype = src.get("type")
        amt = ival(ln.get("amount"))
        period = ln.get("period")
        if stype == "retainer_fee":
            k = _parse_month(src.get("month"))
            if k is None:
                st["allowed"] = False
                continue
            ret_net.setdefault(k, []).append(amt)
            if period != _month_str(k) or k > a:
                st["rec"] = False
        elif stype == "true_up":
            qk = _qe_k(src.get("quarter_end"))
            if qk is None:
                st["allowed"] = False
                continue
            tu_net.setdefault(qk // 3, []).append(amt)
            if period != _month_str(qk) or qk > a:
                st["rec"] = False
        elif stype == "reversal":
            revs.append((ln, src))
        else:
            st["allowed"] = False

    # ---- Reversals: explicit, supported, not double-reversed ----
    for ln, src in revs:
        tid = src.get("reverses")
        if not isinstance(tid, str):
            st["rev"] = False
            continue
        rev_count[tid] = rev_count.get(tid, 0) + 1
        target = by_id.get(tid)
        if target is None or target is ln:
            st["rev"] = False
            continue
        tsrc = target.get("source")
        if not isinstance(tsrc, dict):
            st["rev"] = False
            continue
        tt = tsrc.get("type")
        amt = ival(ln.get("amount"))
        tamt = ival(target.get("amount"))
        if amt != -tamt:
            st["rev"] = False
        reason = src.get("reason")
        if not (isinstance(reason, str) and reason.strip()):
            st["rev"] = False
        if tt == "retainer_fee":
            k = _parse_month(tsrc.get("month"))
            if k is None:
                st["rev"] = False
            else:
                ret_net.setdefault(k, []).append(amt)
        elif tt == "true_up":
            qk = _qe_k(tsrc.get("quarter_end"))
            if qk is None:
                st["rev"] = False
            else:
                tu_net.setdefault(qk // 3, []).append(amt)
        else:
            st["rev"] = False
    for tid, cnt in rev_count.items():
        if cnt > 1:
            st["rev"] = False

    # ---- Unknown: judgment left open by the record ----
    for q in range(N_QUARTERS):
        if 3 * q + 2 <= complete_last and pending[q] > 0:
            unknown.append(
                "Quarter %d has %d billable hours (quarter-hours) Submitted but "
                "not Approved; their treatment in the true-up is not decided"
                % (q + 1, pending[q]))

    # ---- Invariants ----
    ret_conds = []
    rr_conds = []
    for k in range(complete_last + 1):
        amts = ret_items.get(k, [])
        ret_conds.append(z3.And(z3.IntVal(len(amts)) == 1,
                                _zsum(amts) == z3.IntVal(_fee_cents(k))))
        rr_conds.append(_zsum(ret_net.get(k, [])) == z3.IntVal(_fee_cents(k)))

    tu_conds = []
    tr_conds = []
    for q in range(N_QUARTERS):
        if 3 * q + 2 > complete_last:
            continue
        items = tu_items.get(q, [])
        over = over_q[q]
        expected_amt = over * RATE_CENTS_PER_HOUR // 4
        tu_conds.append(z3.IntVal(len(items)) <= 1)
        tu_conds.append(_zsum([h for h, _, _ in items]) == z3.IntVal(over))
        tu_conds.append(_zsum([m for _, _, m in items]) == z3.IntVal(expected_amt))
        for h, r, m in items:
            tu_conds.append(z3.IntVal(r) == RATE_CENTS_PER_HOUR)
            tu_conds.append(z3.IntVal(4 * m) == z3.IntVal(h * RATE_CENTS_PER_HOUR))
        tr_conds.append(_zsum(tu_net.get(q, [])) == z3.IntVal(expected_amt))

    invariants = [
        ("only_contract_entry_kinds", z3.BoolVal(st["allowed"])),
        ("well_formed_numeric_fields", z3.BoolVal(not st["bad"])),
        ("unique_ids_present", z3.BoolVal(ids_ok)),
        ("billing_dated_on_invoice_date_not_future", z3.BoolVal(st["timing"])),
        ("retainer_billed_once_at_contract_fee", _and(ret_conds)),
        ("trueup_billed_once_at_overage_rate", _and(tu_conds)),
        ("retainer_recognized_at_fee_per_month", _and(rr_conds)),
        ("trueup_recognized_at_overage_per_quarter", _and(tr_conds)),
        ("recognition_period_matches_earning_month", z3.BoolVal(st["rec"])),
        ("reversals_supported_and_explicit", z3.BoolVal(st["rev"])),
    ]

    return {"invariants": invariants, "unknown": unknown}
