import datetime
import calendar
import z3

_TERM_START = datetime.date(2026, 2, 1)
_TERM_END = datetime.date(2027, 4, 30)
_BASE_FEE_DOLLARS = 6400          # monthly retainer, covers 30 hours
_INCLUDED_QH = 120                # 30 hours in quarter-hours
_CAP_BEFORE_QH = 60               # carry-forward cap 15 hours (original terms)
_CAP_AFTER_QH = 120               # carry-forward cap 30 hours (Change Order No. 1)
_CAP_CHANGE = datetime.date(2026, 12, 1)
_RATE_BEFORE = 26000              # overage $260/h in cents (original terms)
_RATE_AFTER = 28500               # overage $285/h in cents (Change Order No. 2)
_RATE_CHANGE = datetime.date(2027, 1, 1)
_ESC_NUM = 104                    # 4% annual adjustment, compounding
_ESC_DEN = 100
_TC_STATUSES = ("Saved", "Submitted", "Approved", "Rejected", "Canceled")
_PENDING = ("Saved", "Submitted")


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _parse_period(p):
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return None
    if not (p[:4].isdigit() and p[5:].isdigit()):
        return None
    y, m = int(p[:4]), int(p[5:])
    if 1 <= m <= 12:
        return (y, m)
    return None


def _mkey(y, m):
    return "%04d-%02d" % (y, m)


def _month_bounds(y, m):
    last = calendar.monthrange(y, m)[1]
    return datetime.date(y, m, 1), datetime.date(y, m, last)


def _term_months():
    out = []
    y, m = _TERM_START.year, _TERM_START.month
    while (y, m) <= (_TERM_END.year, _TERM_END.month):
        out.append((y, m))
        m += 1
        if m == 13:
            m = 1
            y += 1
    return out


def _fee_dollars(month_start):
    d = _BASE_FEE_DOLLARS
    for y in range(_TERM_START.year, _TERM_END.year + 1):
        anniv = datetime.date(y, _TERM_START.month, _TERM_START.day)
        if _TERM_START < anniv <= month_start:
            d = (d * _ESC_NUM + _ESC_DEN // 2) // _ESC_DEN
    return d


def _amt(obj, field="amount"):
    v = obj.get(field) if isinstance(obj, dict) else None
    return v if _is_int(v) else None


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _conj(terms):
    return z3.And([z3.BoolVal(True)] + list(terms))


def _schedule(as_of, timecards):
    usage, pending = {}, {}
    bad = False
    end_day = min(_TERM_END, as_of)
    for tc in timecards:
        if not isinstance(tc, dict):
            bad = True
            continue
        ws = _parse_date(tc.get("week_start"))
        hq = tc.get("hours_q")
        status = tc.get("status")
        billable = tc.get("billable")
        if (ws is None or not isinstance(hq, list) or not isinstance(billable, bool)
                or status not in _TC_STATUSES):
            bad = True
            continue
        if billable is not True or status in ("Rejected", "Canceled"):
            continue
        for i, h in enumerate(hq[:7]):
            if not _is_int(h) or h < 0:
                bad = True
                continue
            day = ws + datetime.timedelta(days=i)
            if day < _TERM_START or day > end_day:
                continue
            ym = (day.year, day.month)
            if status == "Approved":
                usage[ym] = usage.get(ym, 0) + h
            else:
                pending[ym] = pending.get(ym, 0) + h

    months = _term_months()
    rows = {}
    carry = 0
    for ym in months:
        start, end = _month_bounds(*ym)
        avail = _INCLUDED_QH + carry
        used = usage.get(ym, 0)
        over = max(0, used - avail)
        left = max(0, avail - used)
        cap = _CAP_AFTER_QH if end >= _CAP_CHANGE else _CAP_BEFORE_QH
        carry = min(cap, left)
        due = end <= as_of
        rows[ym] = {
            "start": start,
            "end": end,
            "due": due,
            "fee": _fee_dollars(start) * 100 if due else 0,
            "over": over if due else 0,
        }

    quarters = []
    for i in range(0, len(months), 3):
        qm = months[i:i + 3]
        final = qm[-1]
        fstart, fend = _month_bounds(*final)
        due = fend <= as_of
        hq_total = sum(rows[x]["over"] for x in qm)
        rate = _RATE_AFTER if fstart >= _RATE_CHANGE else _RATE_BEFORE
        amount = hq_total * rate // 4
        pend = sum(pending.get(x, 0) for x in qm)
        quarters.append({
            "qe": fend,
            "final": _mkey(*final),
            "due": due,
            "hours": hq_total if due else 0,
            "rate": rate,
            "amount": amount if due else 0,
            "pending": pend if due else 0,
        })
    return months, rows, quarters, bad


def _gather(ledger, post):
    bill, recog = [], []
    bad = False
    for src in (ledger, post):
        evs = src.get("billing_events", [])
        if not isinstance(evs, list):
            bad = True
        else:
            for ev in evs:
                if not isinstance(ev, dict):
                    bad = True
                    continue
                d = _parse_date(ev.get("date"))
                items = ev.get("items", [])
                if not isinstance(items, list):
                    bad = True
                    continue
                for it in items:
                    if isinstance(it, dict):
                        bill.append((d, it))
                    else:
                        bad = True
        lines = src.get("recognition", [])
        if not isinstance(lines, list):
            bad = True
        else:
            for ln in lines:
                if isinstance(ln, dict):
                    recog.append(ln)
                else:
                    bad = True
    return bill, recog, bad


def _is_retainer_item(it):
    return (it.get("category") == "Miscellaneous Adjustment"
            and it.get("component") == "retainer_fee")


def _is_trueup_item(it):
    return (it.get("category") == "Miscellaneous Adjustment"
            and it.get("component") == "true_up")


def _check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    tcs = history.get("timecards") if isinstance(history.get("timecards"), list) else []

    months, rows, quarters, tc_bad = _schedule(as_of, tcs)
    bill, recog, data_bad = _gather(ledger, post)
    malformed = tc_bad or data_bad

    unknown = []
    if tc_bad:
        unknown.append("malformed timecard data; hours used for overage may be wrong")
    for q in quarters:
        if q["due"] and q["pending"] > 0:
            unknown.append("pending billable timecards in quarter ending %s; overage not final"
                           % q["qe"].isoformat())

    month_keys = set(_mkey(*ym) for ym in months)
    qe_by_date = {q["qe"]: q for q in quarters}
    final_of_qe = {q["qe"].isoformat(): q["final"] for q in quarters}
    as_of_month = datetime.date(as_of.year, as_of.month, 1)

    def _period_ok(p):
        pm = _parse_period(p)
        return pm is not None and datetime.date(pm[0], pm[1], 1) <= as_of_month

    idmap = {}
    for line in recog:
        lid = line.get("id")
        if isinstance(lid, str):
            idmap.setdefault(lid, []).append(line)

    def _is_rev(line):
        src = line.get("source")
        return isinstance(src, dict) and src.get("type") == "reversal"

    def _target(line):
        src = line.get("source")
        if not isinstance(src, dict):
            return None
        tid = src.get("reverses")
        if not isinstance(tid, str):
            return None
        cands = idmap.get(tid, [])
        if len(cands) != 1:
            return None
        return cands[0]

    def _rev_ok(line):
        if not _is_rev(line):
            return False
        t = _target(line)
        if t is None or t is line or _is_rev(t):
            return False
        reason = line["source"].get("reason")
        if not (isinstance(reason, str) and reason.strip()):
            return False
        a = _amt(line)
        ta = _amt(t)
        if a is None or ta is None or ta <= 0 or a != -ta:
            return False
        return True

    def _key(line):
        src = line.get("source")
        if not isinstance(src, dict):
            return None
        typ = src.get("type")
        if typ == "retainer_fee":
            m = src.get("month")
            return ("R", m) if isinstance(m, str) and m in month_keys else None
        if typ == "true_up":
            d = _parse_date(src.get("quarter_end"))
            if d is not None and d in qe_by_date:
                return ("T", d.isoformat())
            return None
        if typ == "reversal":
            if not _rev_ok(line):
                return None
            t = _target(line)
            if t is None or _is_rev(t):
                return None
            return _key(t)
        return None

    # Kinds of entries and their periods.
    kinds = True
    for d, it in bill:
        if d is None or not _is_retainer_item(it) and not _is_trueup_item(it):
            kinds = False
            continue
        if _is_retainer_item(it):
            if not (isinstance(it.get("month"), str) and it.get("month") in month_keys):
                kinds = False
        else:
            qd = _parse_date(it.get("quarter_end"))
            if qd is None or qd not in qe_by_date:
                kinds = False
    for line in recog:
        src = line.get("source")
        typ = src.get("type") if isinstance(src, dict) else None
        if typ == "retainer_fee":
            k = _key(line)
            if k is None or line.get("period") != src.get("month"):
                kinds = False
        elif typ == "true_up":
            k = _key(line)
            if k is None or line.get("period") != final_of_qe.get(k[1]):
                kinds = False
        elif typ == "reversal":
            pass
        else:
            kinds = False
        if not _period_ok(line.get("period")):
            kinds = False

    dates_ok = True
    for d, it in bill:
        if d is None or d > as_of:
            dates_ok = False
    for line in recog:
        if not _period_ok(line.get("period")):
            dates_ok = False

    inv = []
    inv.append(("well-formed ledger and posting", z3.BoolVal(not malformed)))
    inv.append(("entries are of kinds this contract allows", z3.BoolVal(kinds)))
    rev_all = all(_rev_ok(l) for l in recog if _is_rev(l))
    inv.append(("reversals are explicit, supported and equal and opposite",
                z3.BoolVal(rev_all)))
    inv.append(("nothing dated after as_of", z3.BoolVal(dates_ok)))

    # Retainer invoices, one per term month.
    for ym in months:
        mk = _mkey(*ym)
        r = rows[ym]
        fee = r["fee"]
        items = [(d, it) for d, it in bill
                 if _is_retainer_item(it) and it.get("month") == mk]
        amts = [_amt(it) for _, it in items]
        bad = any(a is None for a in amts)
        total = sum(a for a in amts if a is not None)
        nz = [(d, it) for d, it in items if _amt(it) not in (None, 0)]
        d_ok = all(d == r["end"] for d, _ in nz)
        expr = _conj([
            _eq(total, fee),
            _eq(len(nz), 1 if fee else 0),
            z3.BoolVal(d_ok and not bad),
        ])
        inv.append(("retainer invoice %s" % mk, expr))

    # Recognition net by key.
    net = {}
    for line in recog:
        k = _key(line)
        a = _amt(line)
        if k is None or a is None:
            continue
        net[k] = net.get(k, 0) + a

    for ym in months:
        mk = _mkey(*ym)
        inv.append(("retainer recognition %s" % mk,
                    _eq(net.get(("R", mk), 0), rows[ym]["fee"])))

    # True-up invoices and recognition per quarter.
    for q in quarters:
        iso = q["qe"].isoformat()
        H, A, R = q["hours"], q["amount"], q["rate"]
        items = [(d, it) for d, it in bill
                 if _is_trueup_item(it) and _parse_date(it.get("quarter_end")) == q["qe"]]
        valid_all = True
        th, ta, nzh = 0, 0, 0
        for d, it in items:
            h = it.get("hours_q")
            r = it.get("rate")
            a = _amt(it)
            if not (_is_int(h) and _is_int(r) and a is not None and h >= 0
                    and d == q["qe"] and 4 * a == h * r and (h == 0 or r == R)):
                valid_all = False
            else:
                th += h
                ta += a
                if h > 0:
                    nzh += 1
        expr = _conj([
            _eq(th, H),
            _eq(ta, A),
            _eq(nzh, 1 if H > 0 else 0),
            z3.BoolVal(valid_all),
        ])
        inv.append(("true-up invoice %s" % iso, expr))
        inv.append(("true-up recognition %s" % iso,
                    _eq(net.get(("T", iso), 0), A)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed ledger and posting", z3.BoolVal(False))],
                "unknown": []}
