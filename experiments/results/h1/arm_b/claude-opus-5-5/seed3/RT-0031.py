import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Brightwater Advisory
# Partners, Inc. -> Coppermine Logistics, Inc., Platform Administration
# Services (Agreement dated 2026-01-16), with Change Orders 1 and 2.
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2026, 7, 31)
TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

INCLUDED_Q = 80 * 4  # 80 included hours per calendar month

# Monthly fee in cents. Base $17,600; Change Order 2 sets $18,800 from 2026-06-01.
MONTHLY_FEE = {
    "2026-02": 1760000, "2026-03": 1760000, "2026-04": 1760000,
    "2026-05": 1760000, "2026-06": 1880000, "2026-07": 1880000,
}
# Carry-forward cap in quarter-hours. Base 40 h; Change Order 1 sets 80 h from 2026-05-01.
CARRY_CAP_Q = {
    "2026-02": 160, "2026-03": 160, "2026-04": 160,
    "2026-05": 320, "2026-06": 320, "2026-07": 320,
}
# Overage rate in cents per hour, by the month in which the hours were used.
# Base $225; Change Order 2 sets $240 from 2026-06-01.
OVERAGE_RATE = {
    "2026-02": 22500, "2026-03": 22500, "2026-04": 22500,
    "2026-05": 22500, "2026-06": 24000, "2026-07": 24000,
}
# Contract Quarters: three-month periods from the start of the Term.
QUARTERS = {
    "2026-04-30": ["2026-02", "2026-03", "2026-04"],
    "2026-07-31": ["2026-05", "2026-06", "2026-07"],
}

ALLOWED_RECOG_TYPES = {"retainer_fee", "true_up", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(ym):
    try:
        y, m = int(ym[0:4]), int(ym[5:7])
        return datetime.date(y, m, calendar.monthrange(y, m)[1])
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _I(x):
    return z3.IntVal(int(x))


def _B(b):
    return z3.BoolVal(bool(b))


def _sum(vals):
    vals = [_I(v) for v in vals]
    if not vals:
        return _I(0)
    return z3.Sum(vals)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    inv.append(("as_of is a valid date", _B(as_of is not None)))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_ym = as_of.strftime("%Y-%m")
    is_month_end = as_of == _month_end(as_of_ym)

    # ---------------- Hours used per month (approved, billable, dated <= as_of)
    tcs = {}
    for i, tc in enumerate(_lst(history.get("timecards"))):
        tc = _dct(tc)
        tcs[tc.get("id", "__idx%d" % i)] = tc
    used = {m: 0 for m in TERM_MONTHS}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for k, h in enumerate(hrs[:7]):
            if not _isint(h) or h <= 0:
                continue
            day = ws + datetime.timedelta(days=k)
            if day > as_of or day < TERM_START or day > TERM_END:
                continue
            ym = day.strftime("%Y-%m")
            if ym in used:
                used[ym] += h

    overage = {}
    bal = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + bal
        overage[m] = max(0, used[m] - avail)
        rem = max(0, avail - used[m])
        bal = min(CARRY_CAP_Q[m], rem)

    def q_expected_by_rate(qe):
        res = {}
        for m in QUARTERS[qe]:
            r = OVERAGE_RATE[m]
            res[r] = res.get(r, 0) + overage[m]
        return res

    def q_expected_amount(qe):
        return sum(overage[m] * OVERAGE_RATE[m] // 4 for m in QUARTERS[qe])

    # ---------------- Billing
    old_events = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_events = [_dct(e) for e in _lst(post.get("billing_events"))]
    old_ids = set(e.get("id") for e in old_events)
    seen = set()
    for e in new_events:
        eid = e.get("id")
        inv.append(("billing event %s id is new and unique" % eid,
                    _B(eid is not None and eid not in old_ids and eid not in seen)))
        seen.add(eid)
        ed = _d(e.get("date"))
        inv.append(("billing event %s dated on the posting date %s" % (eid, as_of),
                    _B(ed is not None and ed == as_of)))
        inv.append(("billing event %s has items list" % eid, _B(isinstance(e.get("items"), list))))

    touched_ret_months = set()
    touched_quarters = set()
    if is_month_end and as_of_ym in MONTHLY_FEE:
        touched_ret_months.add(as_of_ym)
    if as_of.isoformat() in QUARTERS:
        touched_quarters.add(as_of.isoformat())

    for e in new_events:
        eid = e.get("id")
        ed = _d(e.get("date"))
        for j, it in enumerate(_lst(e.get("items"))):
            it = _dct(it)
            tag = "%s item %d" % (eid, j)
            cat = it.get("category")
            comp = it.get("component")
            amt = it.get("amount")
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                mon = it.get("month")
                ok_m = isinstance(mon, str) and mon in MONTHLY_FEE
                inv.append(("%s retainer month within Term" % tag, _B(ok_m)))
                if not ok_m:
                    continue
                touched_ret_months.add(mon)
                inv.append(("%s retainer invoiced on last day of %s" % (tag, mon),
                            _B(ed is not None and ed == _month_end(mon))))
                inv.append(("%s retainer amount equals monthly fee for %s" % (tag, mon),
                            _I(amt if _isint(amt) else -10**15) == _I(MONTHLY_FEE[mon])))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                ok_q = isinstance(qe, str) and qe in QUARTERS
                inv.append(("%s true-up quarter_end is a Contract Quarter end" % tag, _B(ok_q)))
                if not ok_q:
                    continue
                touched_quarters.add(qe)
                hq, rate = it.get("hours_q"), it.get("rate")
                inv.append(("%s true-up invoiced on quarter end %s" % (tag, qe),
                            _B(ed is not None and ed.isoformat() == qe)))
                rates = set(OVERAGE_RATE[m] for m in QUARTERS[qe])
                inv.append(("%s true-up rate is a contract overage rate for the quarter" % tag,
                            _B(_isint(rate) and rate in rates)))
                inv.append(("%s true-up hours positive" % tag, _B(_isint(hq) and hq > 0)))
                if _isint(hq) and _isint(rate) and _isint(amt):
                    inv.append(("%s true-up amount = hours x rate" % tag,
                                _I(amt) * 4 == _I(hq) * _I(rate)))
                else:
                    inv.append(("%s true-up fields are integers" % tag, _B(False)))
            else:
                inv.append(("%s category/component %s/%s not allowed by contract" % (tag, cat, comp),
                            _B(False)))

    all_items = []
    for e in old_events + new_events:
        for it in _lst(e.get("items")):
            all_items.append(_dct(it))

    for mon in sorted(touched_ret_months):
        items = [it for it in all_items if it.get("category") == "Miscellaneous Adjustment"
                 and it.get("component") == "retainer_fee" and it.get("month") == mon]
        inv.append(("retainer for %s billed exactly once" % mon, _I(len(items)) == _I(1)))
        inv.append(("total retainer billed for %s equals fee" % mon,
                    _sum([it.get("amount") if _isint(it.get("amount")) else 0 for it in items])
                    == _I(MONTHLY_FEE[mon])))

    for qe in sorted(touched_quarters):
        items = [it for it in all_items if it.get("category") == "Miscellaneous Adjustment"
                 and it.get("component") == "true_up" and it.get("quarter_end") == qe]
        exp = q_expected_by_rate(qe)
        for r, h in sorted(exp.items()):
            billed = [it.get("hours_q") for it in items
                      if it.get("rate") == r and _isint(it.get("hours_q"))]
            inv.append(("overage hours billed at %d for quarter %s equal overage used" % (r, qe),
                        _sum(billed) == _I(h)))
        inv.append(("total true-up billed for quarter %s equals overage" % qe,
                    _sum([it.get("amount") if _isint(it.get("amount")) else 0 for it in items])
                    == _I(q_expected_amount(qe))))

    # ---------------- Recognition
    old_lines = [_dct(l) for l in _lst(ledger.get("recognition"))]
    new_lines = [_dct(l) for l in _lst(post.get("recognition"))]
    by_id = {}
    for l in old_lines:
        by_id[l.get("id")] = l
    old_rids = set(by_id.keys())
    seen = set()
    for l in new_lines:
        lid = l.get("id")
        inv.append(("recognition %s id is new and unique" % lid,
                    _B(lid is not None and lid not in old_rids and lid not in seen)))
        seen.add(lid)
    for l in new_lines:
        if l.get("id") not in by_id:
            by_id[l.get("id")] = l
    all_lines = old_lines + new_lines

    def line_key(l, depth=0):
        src = _dct(l.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            return ("ret", src.get("month"))
        if t == "true_up":
            return ("tu", src.get("quarter_end"))
        if t == "reversal" and depth == 0:
            tgt = by_id.get(src.get("reverses"))
            if tgt is not None:
                return line_key(tgt, 1)
        return ("other", None)

    if is_month_end and as_of_ym in MONTHLY_FEE:
        touched_ret_months.add(as_of_ym)

    for l in new_lines:
        lid = l.get("id")
        src = _dct(l.get("source"))
        t = src.get("type")
        amt = l.get("amount")
        inv.append(("recognition %s period is the posting month %s" % (lid, as_of_ym),
                    _B(l.get("period") == as_of_ym)))
        inv.append(("recognition %s amount is integer" % lid, _B(_isint(amt))))
        if t not in ALLOWED_RECOG_TYPES:
            inv.append(("recognition %s source type %s not allowed by contract" % (lid, t), _B(False)))
            continue
        if t == "retainer_fee":
            mon = src.get("month")
            ok = isinstance(mon, str) and mon in MONTHLY_FEE
            inv.append(("recognition %s retainer month within Term" % lid, _B(ok)))
            if ok:
                touched_ret_months.add(mon)
                inv.append(("recognition %s retainer earned in its own month" % lid,
                            _B(l.get("period") == mon)))
                inv.append(("recognition %s retainer amount equals fee" % lid,
                            _I(amt if _isint(amt) else -10**15) == _I(MONTHLY_FEE[mon])))
        elif t == "true_up":
            qe = src.get("quarter_end")
            ok = isinstance(qe, str) and qe in QUARTERS
            inv.append(("recognition %s true-up quarter_end valid" % lid, _B(ok)))
            if ok:
                touched_quarters.add(qe)
                inv.append(("recognition %s true-up earned in final month of quarter" % lid,
                            _B(l.get("period") == qe[:7])))
        else:  # reversal
            rid = src.get("reverses")
            tgt = by_id.get(rid)
            ok = tgt is not None and tgt is not l and \
                _dct(tgt.get("source")).get("type") in ("retainer_fee", "true_up")
            inv.append(("recognition %s reverses an existing retainer/true-up line" % lid, _B(ok)))
            reason = src.get("reason")
            inv.append(("recognition %s reversal has a reason" % lid,
                        _B(isinstance(reason, str) and reason.strip() != "")))
            if ok:
                tamt = tgt.get("amount")
                inv.append(("recognition %s reversal amount negates reversed line" % lid,
                            _B(_isint(amt) and _isint(tamt)) if not (_isint(amt) and _isint(tamt))
                            else _I(amt) == -_I(tamt)))
                n = sum(1 for x in all_lines
                        if _dct(x.get("source")).get("type") == "reversal"
                        and _dct(x.get("source")).get("reverses") == rid)
                inv.append(("line %s reversed at most once" % rid, _I(n) <= _I(1)))
                k = line_key(tgt, 1)
                if k[0] == "ret" and k[1] in MONTHLY_FEE:
                    touched_ret_months.add(k[1])
                elif k[0] == "tu" and k[1] in QUARTERS:
                    touched_quarters.add(k[1])

    for mon in sorted(touched_ret_months):
        vals = [l.get("amount") if _isint(l.get("amount")) else 0
                for l in all_lines if line_key(l) == ("ret", mon)]
        inv.append(("net retainer revenue for %s equals fee" % mon,
                    _sum(vals) == _I(MONTHLY_FEE[mon])))
    for qe in sorted(touched_quarters):
        vals = [l.get("amount") if _isint(l.get("amount")) else 0
                for l in all_lines if line_key(l) == ("tu", qe)]
        inv.append(("net true-up revenue for quarter %s equals overage" % qe,
                    _sum(vals) == _I(q_expected_amount(qe))))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", z3.BoolVal(False))], "unknown": []}
