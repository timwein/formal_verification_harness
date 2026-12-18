import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Halcyon Wharf Partners, LLC /
# City of Easton Falls, "Fractional Solution Architecture", dated 2025-12-29
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "City of Easton Falls"
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2027, 4, 30)

BASE_FEE = 640000                      # $6,400 per month
ANNIVERSARY_1 = (2027, 2)              # first anniversary of the Term start
FEE_AFTER_ANNIV_1 = 665600             # 6400 * 1.04 = $6,656, rounded to whole dollar
INCLUDED_Q = 120                       # 30 hours per month, in quarter-hours

CARRY_CAP_BASE_Q = 60                  # 15 hours
CO1_EFFECTIVE = (2026, 12)             # Change Order 1, effective 2026-12-01
CARRY_CAP_CO1_Q = 120                  # 30 hours

OVERAGE_RATE_BASE = 26000              # $260 per hour
CO2_EFFECTIVE = (2027, 1)              # Change Order 2, effective 2027-01-01
OVERAGE_RATE_CO2 = 28500               # $285 per hour

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _months():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


MONTHS = _months()


def _eom(ym):
    return datetime.date(ym[0], ym[1], calendar.monthrange(ym[0], ym[1])[1])


QUARTERS = []
for _i in range(0, len(MONTHS), 3):
    _ms = MONTHS[_i:_i + 3]
    QUARTERS.append((_eom(_ms[-1]), _ms))
QE_SET = {q[0]: q[1] for q in QUARTERS}


def fee_for(ym):
    return FEE_AFTER_ANNIV_1 if ym >= ANNIVERSARY_1 else BASE_FEE


def cap_for(ym):
    # cap applies to the balance computed at the end of month ym
    return CARRY_CAP_CO1_Q if ym >= CO1_EFFECTIVE else CARRY_CAP_BASE_Q


def rate_for(ym):
    # overage hours priced at the rate in effect in the month they were used
    return OVERAGE_RATE_CO2 if ym >= CO2_EFFECTIVE else OVERAGE_RATE_BASE


# ---------------------------------------------------------------------------
def _I(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _pd(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pm(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y, m = int(s[:4]), int(s[5:])
        if 1 <= m <= 12:
            return (y, m)
    except Exception:
        pass
    return None


def _lst(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _eq(a, b):
    a, b = _I(a), _I(b)
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    cur_ym = (as_of.year, as_of.month)
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    prior_be = _lst(ledger.get("billing_events"))
    prior_rec = _lst(ledger.get("recognition"))
    post_be = _lst(post.get("billing_events"))
    post_rec = _lst(post.get("recognition"))
    all_be = prior_be + post_be
    all_rec = prior_rec + post_rec

    # ----------------------- usage from timecards ---------------------------
    usage = {}
    seen_tc = set()
    for tc in _lst(history.get("timecards")):
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            continue
        for i, h in enumerate(hrs):
            h = _I(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            k = (d.year, d.month)
            usage[k] = usage.get(k, 0) + h

    overage = {}
    carry = 0
    for ym in MONTHS:
        avail = INCLUDED_Q + carry
        u = usage.get(ym, 0)
        overage[ym] = max(0, u - avail)
        carry = min(cap_for(ym), max(0, avail - u))

    def q_expected(qe):
        ms = QE_SET[qe]
        hq = sum(overage[m] for m in ms)
        amt = sum(overage[m] * rate_for(m) // 4 for m in ms)
        return hq, amt

    # ----------------------- billing events ---------------------------------
    inv.append(("new invoices dated on as_of",
                _all([z3.BoolVal(_pd(be.get("date")) == as_of) for be in post_be])))
    be_ids = [be.get("id") for be in all_be]
    inv.append(("unique billing event ids",
                z3.BoolVal(len(be_ids) == len(set(map(str, be_ids))) and None not in be_ids)))

    def items_of(be):
        return _lst(be.get("items"))

    allowed = []
    for be in post_be:
        for it in items_of(be):
            allowed.append(z3.BoolVal(it.get("category") == "Miscellaneous Adjustment"
                                      and it.get("component") in ALLOWED_COMPONENTS))
        if not isinstance(be.get("items"), list):
            allowed.append(z3.BoolVal(False))
    inv.append(("only retainer fee and true-up items are billable", _all(allowed)))

    def retainer_items(bes):
        out = []
        for be in bes:
            for it in items_of(be):
                if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee":
                    out.append((be, it))
        return out

    def trueup_items(bes):
        out = []
        for be in bes:
            for it in items_of(be):
                if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up":
                    out.append((be, it))
        return out

    # retainer billing in this posting: current month, in term, at the fee in effect
    c = []
    for be, it in retainer_items(post_be):
        ym = _pm(it.get("month"))
        c.append(z3.BoolVal(ym is not None and ym == cur_ym and ym in MONTHS
                            and _pd(be.get("date")) == _eom(ym)))
        c.append(_eq(it.get("amount"), fee_for(ym) if ym in MONTHS else -1))
    inv.append(("retainer fee billed for the current month at the fee in effect", _all(c)))

    # every elapsed month billed exactly once, at the right amount; none in advance
    c = []
    all_ret = retainer_items(all_be)
    for ym in MONTHS:
        its = [it for _, it in all_ret if _pm(it.get("month")) == ym]
        if _eom(ym) <= as_of:
            c.append(z3.IntVal(len(its)) == z3.IntVal(1))
            for it in its:
                c.append(_eq(it.get("amount"), fee_for(ym)))
        else:
            c.append(z3.IntVal(len(its)) == z3.IntVal(0))
    c.append(z3.BoolVal(all(_pm(it.get("month")) in MONTHS for _, it in all_ret)))
    inv.append(("each term month's retainer fee billed exactly once, not in advance", _all(c)))

    # true-up items in this posting
    c = []
    for be, it in trueup_items(post_be):
        qe = _pd(it.get("quarter_end"))
        h, r, a = _I(it.get("hours_q")), _I(it.get("rate")), _I(it.get("amount"))
        if qe is None or qe not in QE_SET or qe != as_of or h is None or r is None or a is None:
            c.append(z3.BoolVal(False))
            continue
        rates = {rate_for(m) for m in QE_SET[qe]}
        c.append(z3.BoolVal(_pd(be.get("date")) == qe))
        c.append(z3.IntVal(h) >= 0)
        c.append(z3.Or(*[z3.IntVal(r) == z3.IntVal(x) for x in sorted(rates)]))
        c.append(z3.IntVal(4) * z3.IntVal(a) == z3.IntVal(h) * z3.IntVal(r))
    inv.append(("true-up billed on its quarter end at a contract overage rate", _all(c)))

    if as_of in QE_SET:
        exp_h, exp_a = q_expected(as_of)
        its = [it for _, it in trueup_items(all_be) if _pd(it.get("quarter_end")) == as_of]
        hs = [_I(it.get("hours_q")) for it in its]
        as_ = [_I(it.get("amount")) for it in its]
        if any(x is None for x in hs + as_):
            cond = z3.BoolVal(False)
        else:
            cond = z3.And(z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in hs]) == z3.IntVal(exp_h),
                          z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in as_]) == z3.IntVal(exp_a))
        inv.append(("quarter true-up billed once for the full overage", cond))

    # ----------------------- recognition ------------------------------------
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("unique recognition ids",
                z3.BoolVal(len(rec_ids) == len(set(map(str, rec_ids))) and None not in rec_ids)))

    c = []
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        c.append(z3.BoolVal(_pm(r.get("period")) == cur_ym and src.get("type") in ALLOWED_REC_TYPES
                            and _I(r.get("amount")) is not None))
    inv.append(("new recognition in the current period with an allowed source", _all(c)))

    by_id = {}
    for r in all_rec:
        if r.get("id") not in by_id:
            by_id[r.get("id")] = r

    def key_of(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            return ("ret", _pm(src.get("month")))
        if t == "true_up":
            return ("tu", _pd(src.get("quarter_end")))
        return None

    c = []
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        a = _I(r.get("amount"))
        if t == "retainer_fee":
            ym = _pm(src.get("month"))
            c.append(z3.BoolVal(ym in MONTHS and ym == _pm(r.get("period")) and a is not None and a > 0))
        elif t == "true_up":
            qe = _pd(src.get("quarter_end"))
            c.append(z3.BoolVal(qe in QE_SET and qe == as_of and a is not None and a >= 0
                                and _pm(r.get("period")) == (qe.year, qe.month)))
    inv.append(("revenue earned in its own month or quarter-end month", _all(c)))

    # reversals
    c = []
    touched = set()
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            k = key_of(r)
            if k:
                touched.add(k)
            continue
        tgt = by_id.get(src.get("reverses"))
        tsrc = tgt.get("source") if isinstance(tgt, dict) and isinstance(tgt.get("source"), dict) else {}
        ok = (tgt is not None and tsrc.get("type") in ("retainer_fee", "true_up")
              and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
        a, ta = _I(r.get("amount")), _I(tgt.get("amount")) if tgt else None
        ok = ok and a is not None and ta is not None and a == -ta and a < 0
        n = sum(1 for x in all_rec if isinstance(x.get("source"), dict)
                and x["source"].get("type") == "reversal" and x["source"].get("reverses") == src.get("reverses"))
        ok = ok and n == 1
        c.append(z3.BoolVal(bool(ok)))
        if tgt is not None:
            k = key_of(tgt)
            if k:
                touched.add(k)
    inv.append(("reversals are explicit, exact and single", _all(c)))

    def net(key):
        terms = []
        for r in all_rec:
            src = r.get("source") if isinstance(r.get("source"), dict) else {}
            a = _I(r.get("amount"))
            if a is None:
                continue
            if src.get("type") == "reversal":
                tgt = by_id.get(src.get("reverses"))
                if tgt is not None and key_of(tgt) == key:
                    terms.append(z3.IntVal(a))
            elif key_of(r) == key:
                terms.append(z3.IntVal(a))
        return z3.Sum([z3.IntVal(0)] + terms)

    c = []
    for ym in MONTHS:
        if ym <= cur_ym:
            c.append(net(("ret", ym)) == z3.IntVal(fee_for(ym)))
        else:
            c.append(net(("ret", ym)) == z3.IntVal(0))
    inv.append(("retainer revenue equals the monthly fee for each elapsed month", _all(c)))

    c = []
    qkeys = set(k[1] for k in touched if k[0] == "tu" and k[1] in QE_SET)
    if as_of in QE_SET:
        qkeys.add(as_of)
    for qe in sorted(qkeys):
        if qe <= as_of:
            c.append(net(("tu", qe)) == z3.IntVal(q_expected(qe)[1]))
        else:
            c.append(net(("tu", qe)) == z3.IntVal(0))
    inv.append(("true-up revenue equals the quarter's overage", _all(c)))

    return {"invariants": inv, "unknown": unknown}
