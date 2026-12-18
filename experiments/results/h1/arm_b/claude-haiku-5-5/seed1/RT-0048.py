import z3
import datetime
import calendar

# ---- Contract constants (Retainer Services Agreement, Change Orders 1 and 2) ----
_TERM_START_DATE = datetime.date(2026, 2, 1)
_TERM_END_DATE = datetime.date(2027, 4, 30)
_FEE_DOLLARS = 6400                  # monthly retainer, earned and invoiced by month
_INCLUDED_Q = 120                    # 30 included hours per month, in quarter-hours
_CAP_Q_ORIG = 60                     # carry-forward cap 15 hours (original)
_CAP_Q_CO1 = 120                     # carry-forward cap 30 hours (Change Order 1)
_CO1_EFFECTIVE = datetime.date(2026, 12, 1)
_ANNIV_BASE = datetime.date(2026, 2, 1)
_ANNIV_PCT = 4                       # compounding, rounded to whole dollar
_RATE_ORIG = 26000                   # $260/hour in cents
_RATE_CO2 = 28500                    # $285/hour in cents (Change Order 2)
_CO2_EFFECTIVE = datetime.date(2027, 1, 1)
_ALLOWED_BILLING = ("retainer_fee", "true_up")
_ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")
_PENDING = ("Saved", "Submitted")


def _lst(x):
    return x if isinstance(x, list) else []


def _toint(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _pdate(s):
    if not isinstance(s, str):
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
    except Exception:
        return None
    if 1 <= m <= 12:
        return (y, m)
    return None


def _mstr(y, m):
    return "%04d-%02d" % (y, m)


def _last(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _term_months():
    out = []
    y, m = 2026, 2
    while (y, m) <= (2027, 4):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _fee_cents(y, m):
    first = datetime.date(y, m, 1)
    dollars = _FEE_DOLLARS
    k = 1
    while True:
        anniv = datetime.date(_ANNIV_BASE.year + k, _ANNIV_BASE.month, _ANNIV_BASE.day)
        if anniv > first:
            break
        dollars = (dollars * (100 + _ANNIV_PCT) + 50) // 100
        k += 1
    return dollars * 100


def _cap_q(y, m):
    return _CAP_Q_CO1 if datetime.date(y, m, 1) >= _CO1_EFFECTIVE else _CAP_Q_ORIG


def _rate_q(y, m):
    # Overage is earned in the quarter's final month; the rate in force then applies.
    return _RATE_CO2 if datetime.date(y, m, 1) >= _CO2_EFFECTIVE else _RATE_ORIG


def _count_zero(n):
    return z3.IntVal(n) == z3.IntVal(0)


def _label(k):
    if k[0] == "R":
        return "retainer " + k[1]
    if k[0] == "T":
        return "true-up quarter ending " + k[1]
    return str(k)


def _rec_key(src):
    if not isinstance(src, dict):
        return None
    t = src.get("type")
    if t == "retainer_fee":
        ym = _pmonth(src.get("month"))
        return ("R", _mstr(*ym)) if ym else ("R", str(src.get("month")))
    if t == "true_up":
        qe = _pdate(src.get("quarter_end"))
        return ("T", qe.isoformat()) if qe else ("T", str(src.get("quarter_end")))
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    unknown = []

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    as_ym = (as_of.year, as_of.month)
    all_months = _term_months()
    months = [ym for ym in all_months if ym <= as_ym]

    # ---- Usage from approved, billable timecards (quarter-hours), by month ----
    usage = {ym: 0 for ym in months}
    pending = False
    unreadable = False
    seen = set()
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            unreadable = True
            continue
        tid = str(tc.get("id"))
        if tid in seen:
            continue
        seen.add(tid)
        if tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            unreadable = True
            continue
        status = tc.get("status")
        for i, h in enumerate(hrs[:7]):
            d = ws + datetime.timedelta(days=i)
            if d < _TERM_START_DATE or d > _TERM_END_DATE or d > as_of:
                continue
            ym = (d.year, d.month)
            if status == "Approved":
                hv = _toint(h)
                if hv is None:
                    unreadable = True
                    continue
                usage[ym] = usage.get(ym, 0) + hv
            elif status in _PENDING and h != 0:
                pending = True
    if pending:
        unknown.append("billable timecard hours still Saved or Submitted; hours used may change")
    if unreadable:
        unknown.append("unreadable timecard records in history; hours used may be incomplete")

    # ---- Carry-forward simulation and monthly overage (quarter-hours) ----
    over = {}
    carry = 0
    for (y, m) in months:
        avail = _INCLUDED_Q + carry
        u = usage.get((y, m), 0)
        over[(y, m)] = max(0, u - avail)
        rem = max(0, avail - u)
        carry = min(_cap_q(y, m), rem)

    # ---- Expected billing and recognition per key ----
    exp = {}
    exp_date = {}
    exp_period = {}
    for ym in months:
        k = ("R", _mstr(*ym))
        exp[k] = _fee_cents(*ym)
        exp_date[k] = _last(*ym).isoformat()
        exp_period[k] = _mstr(*ym)

    quarters = {}
    for qi in range(0, len(all_months), 3):
        end_idx = min(qi + 2, len(all_months) - 1)
        end_ym = all_months[end_idx]
        if end_ym > as_ym:
            continue
        qmonths = all_months[qi:end_idx + 1]
        H = sum(over[ym] for ym in qmonths)
        rate = _rate_q(*end_ym)
        amount = H * rate // 4
        end_date = _last(*end_ym)
        k = ("T", end_date.isoformat())
        quarters[k] = {"H": H, "rate": rate, "amount": amount}
        exp[k] = amount
        exp_date[k] = end_date.isoformat()
        exp_period[k] = end_date.isoformat()[:7]

    # ---- Billing events (ledger + proposed) ----
    events = _lst(ledger.get("billing_events")) + _lst(post.get("billing_events"))
    net_bill = {}
    disallowed_bill = 0
    malformed_bill = 0
    bad_struct = 0
    event_ids = []
    for ev in events:
        if not isinstance(ev, dict):
            bad_struct += 1
            continue
        event_ids.append(str(ev.get("id")))
        evd = _pdate(ev.get("date"))
        if evd is None or evd > as_of:
            bad_struct += 1
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                disallowed_bill += 1
                continue
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in _ALLOWED_BILLING:
                disallowed_bill += 1
                continue
            amt = _toint(it.get("amount"))
            if amt is None:
                malformed_bill += 1
                continue
            if comp == "retainer_fee":
                ym = _pmonth(it.get("month"))
                k = ("R", _mstr(*ym)) if ym else ("R", str(it.get("month")))
                if k not in exp or evd is None or evd.isoformat() != exp_date[k]:
                    malformed_bill += 1
            else:
                qe = _pdate(it.get("quarter_end"))
                k = ("T", qe.isoformat()) if qe else ("T", str(it.get("quarter_end")))
                q = quarters.get(k)
                hv = _toint(it.get("hours_q"))
                rv = _toint(it.get("rate"))
                if (q is None or hv is None or rv is None or evd is None
                        or evd.isoformat() != k[1] or hv != q["H"] or rv != q["rate"]
                        or amt != hv * rv // 4):
                    malformed_bill += 1
            net_bill[k] = net_bill.get(k, 0) + amt

    # ---- Recognition lines (ledger + proposed) ----
    lines = _lst(ledger.get("recognition")) + _lst(post.get("recognition"))
    id_map = {}
    dup_ids = 0
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        lid = str(ln.get("id"))
        if lid in id_map:
            dup_ids += 1
        else:
            id_map[lid] = ln
    dup_ids += len(event_ids) - len(set(event_ids))

    net_rec = {}
    disallowed_rec = 0
    bad_period = 0
    bad_rev = 0
    for ln in lines:
        if not isinstance(ln, dict):
            bad_struct += 1
            continue
        src = ln.get("source")
        t = src.get("type") if isinstance(src, dict) else None
        amt = _toint(ln.get("amount"))
        if amt is None:
            bad_struct += 1
            continue
        if t == "reversal":
            orig = id_map.get(str(src.get("reverses")))
            reason = src.get("reason")
            ok = (isinstance(reason, str) and reason.strip() != ""
                  and orig is not None and orig is not ln)
            if ok:
                osrc = orig.get("source")
                ot = osrc.get("type") if isinstance(osrc, dict) else None
                oamt = _toint(orig.get("amount"))
                ok = (ot in ("retainer_fee", "true_up") and oamt is not None
                      and amt == -oamt)
            if not ok:
                bad_rev += 1
                continue
            k = _rec_key(orig.get("source"))
            net_rec[k] = net_rec.get(k, 0) + amt
            continue
        if t not in ("retainer_fee", "true_up"):
            disallowed_rec += 1
            continue
        k = _rec_key(src)
        if t == "retainer_fee":
            ym = _pmonth(src.get("month"))
            if ym is None or ln.get("period") != _mstr(*ym):
                bad_period += 1
        else:
            qe = _pdate(src.get("quarter_end"))
            if qe is None or ln.get("period") != qe.isoformat()[:7]:
                bad_period += 1
        net_rec[k] = net_rec.get(k, 0) + amt

    # ---- Invariants ----
    inv = []
    inv.append(("only retainer and true-up billing items", _count_zero(disallowed_bill)))
    inv.append(("billing items well formed (dates, rates, hours, amounts)", _count_zero(malformed_bill)))
    inv.append(("only retainer and true-up recognition sources", _count_zero(disallowed_rec)))
    inv.append(("recognition periods match their source", _count_zero(bad_period)))
    inv.append(("reversals explicit, supported and exact", _count_zero(bad_rev)))
    inv.append(("events and lines well formed and not after as_of", _count_zero(bad_struct)))
    inv.append(("no duplicate event or line ids", _count_zero(dup_ids)))

    keys = []
    kseen = set()
    for k in list(exp.keys()) + list(net_bill.keys()) + list(net_rec.keys()):
        if k not in kseen:
            kseen.add(k)
            keys.append(k)
    for k in keys:
        eb = exp.get(k, 0)
        inv.append(("billed " + _label(k),
                    z3.IntVal(net_bill.get(k, 0)) == z3.IntVal(eb)))
        inv.append(("recognised " + _label(k),
                    z3.IntVal(net_rec.get(k, 0)) == z3.IntVal(eb)))

    return {"invariants": inv, "unknown": unknown}
