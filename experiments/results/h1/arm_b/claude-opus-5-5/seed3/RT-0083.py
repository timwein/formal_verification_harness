import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Revenue Operations Advisory
# Provider: Tessera Systems Integration, LLC
# Client:   Pinecrest Mutual Insurance Company
# Agreement date: 2025-10-28. No change orders are recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
MONTHLY_FEE = 410000          # $4,100 in cents
INCLUDED_Q = 80               # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 40              # carried-forward balance never exceeds 10 hours
OVERAGE_RATE = 21500          # $215 per hour, in cents


def _term_months():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


TERM_MONTHS = _term_months()


def _mkey(ym):
    return "%04d-%02d" % ym


def _quarters():
    qs = []
    for i in range(0, len(TERM_MONTHS), 3):
        months = TERM_MONTHS[i:i + 3]
        ly, lm = months[-1]
        qe = datetime.date(ly, lm, calendar.monthrange(ly, lm)[1])
        if qe > TERM_END:
            qe = TERM_END
        qs.append((qe, months))
    return qs


QUARTERS = _quarters()
QUARTER_END_SET = set(q[0] for q in QUARTERS)


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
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
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _B(b):
    return z3.BoolVal(bool(b))


def _I(x):
    return z3.IntVal(int(x))


def _build(history, ledger, action, inv, unknown):
    hist = history if isinstance(history, dict) else {}
    led = ledger if isinstance(ledger, dict) else {}
    act = action if isinstance(action, dict) else {}

    as_of = _pdate(act.get("as_of"))
    if as_of is None:
        inv.append(("action as_of is a valid date", _B(False)))
        return
    asm = (as_of.year, as_of.month)
    post = act.get("post") if isinstance(act.get("post"), dict) else {}

    # ------------------------------------------------------------------
    # Hours used per month (approved, billable time, dated on/before as_of)
    # ------------------------------------------------------------------
    assign_ids = set()
    for a in _lst(hist.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assign_ids.add(a.get("id"))
    usage = dict((ym, 0) for ym in TERM_MONTHS)
    seen_tc = set()
    for tc in _lst(hist.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        try:
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        except Exception:
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        if tc.get("assignment") not in assign_ids:
            continue
        ws = _pdate(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            continue
        ok = True
        for h in hrs:
            if _int(h) is None or h < 0:
                ok = False
        if not ok:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d <= as_of and (d.year, d.month) in usage:
                usage[(d.year, d.month)] += hrs[i]

    overage = {}
    carry = 0
    for ym in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = usage[ym]
        overage[ym] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    q_over = {}
    for qe, months in QUARTERS:
        q_over[qe] = sum(overage[m] for m in months)

    due_months = [ym for ym in TERM_MONTHS if ym <= asm]
    due_quarters = [qe for qe, _ in QUARTERS if qe <= as_of]

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    old_be = _lst(led.get("billing_events"))
    new_be = _lst(post.get("billing_events"))
    all_be = old_be + new_be

    be_ids = []
    ret_bill_count = dict((ym, 0) for ym in TERM_MONTHS)
    tu_bill = dict((qe, [0, 0, 0]) for qe in QUARTER_END_SET)  # count, hours, amount

    for ev in all_be:
        if not isinstance(ev, dict):
            inv.append(("billing event is well formed", _B(False)))
            continue
        eid = ev.get("id")
        be_ids.append(eid if isinstance(eid, str) else None)
        edate = _pdate(ev.get("date"))
        items = ev.get("items")
        name_e = "billing event %s" % (eid if isinstance(eid, str) else "?")
        if edate is None or not isinstance(items, list):
            inv.append((name_e + " has valid date and items", _B(False)))
            continue
        inv.append((name_e + " dated on or before as_of",
                    _B(edate <= as_of)))
        for it in items:
            if not isinstance(it, dict):
                inv.append((name_e + " item is well formed", _B(False)))
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                ym = _pmonth(it.get("month"))
                struct = (ym is not None and ym in ret_bill_count and ym <= asm
                          and amt is not None)
                if not struct:
                    inv.append((name_e + " retainer fee month is a billable term month",
                                _B(False)))
                    continue
                ret_bill_count[ym] += 1
                first = datetime.date(ym[0], ym[1], 1)
                inv.append((name_e + " retainer fee %s amount is $4,100" % _mkey(ym),
                            _I(amt) == _I(MONTHLY_FEE)))
                inv.append((name_e + " retainer fee %s invoiced on first day of month" % _mkey(ym),
                            _I(edate.toordinal()) == _I(first.toordinal())))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = _pdate(it.get("quarter_end"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                struct = (qe is not None and qe in QUARTER_END_SET and qe <= as_of
                          and hq is not None and hq >= 0 and rate is not None
                          and amt is not None)
                if not struct:
                    inv.append((name_e + " true-up refers to a completed contract quarter",
                                _B(False)))
                    continue
                tu_bill[qe][0] += 1
                tu_bill[qe][1] += hq
                tu_bill[qe][2] += amt
                inv.append((name_e + " true-up rate is $215/hour",
                            _I(rate) == _I(OVERAGE_RATE)))
                inv.append((name_e + " true-up amount equals hours x rate",
                            _I(amt) * 4 == _I(hq) * _I(rate)))
                inv.append((name_e + " true-up invoiced on last day of quarter",
                            _I(edate.toordinal()) == _I(qe.toordinal())))
            else:
                inv.append((name_e + " item kind not allowed by contract (%s/%s)"
                            % (str(cat), str(comp)), _B(False)))

    clean_be = [i for i in be_ids if i is not None]
    inv.append(("billing event ids are present and unique",
                _B(len(clean_be) == len(be_ids) and len(set(clean_be)) == len(clean_be))))

    for ym in due_months:
        inv.append(("retainer fee billed exactly once for %s" % _mkey(ym),
                    _I(ret_bill_count[ym]) == _I(1)))
    for qe in due_quarters:
        c, h, a = tu_bill[qe]
        ov = q_over[qe]
        inv.append(("true-up billed correctly for quarter ending %s" % qe.isoformat(),
                    z3.And(_I(c) <= _I(1),
                           _I(h) == _I(ov),
                           _I(a) * 4 == _I(ov) * _I(OVERAGE_RATE),
                           z3.Implies(_I(ov) > 0, _I(c) == _I(1)))))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    old_rt = _lst(led.get("recognition"))
    new_rt = _lst(post.get("recognition"))
    all_rt = old_rt + new_rt

    lines = []
    rt_ids = []
    for ln in all_rt:
        if not isinstance(ln, dict):
            inv.append(("recognition line is well formed", _B(False)))
            continue
        lid = ln.get("id")
        rt_ids.append(lid if isinstance(lid, str) else None)
        lines.append(ln)
    clean_rt = [i for i in rt_ids if i is not None]
    inv.append(("recognition line ids are present and unique",
                _B(len(clean_rt) == len(rt_ids) and len(set(clean_rt)) == len(clean_rt))))

    by_id = {}
    for ln in lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = ln

    def _stype(ln):
        s = ln.get("source")
        return s.get("type") if isinstance(s, dict) else None

    reversed_ids = set()
    rev_targets = []
    for ln in lines:
        if _stype(ln) == "reversal":
            t = ln["source"].get("reverses")
            if isinstance(t, str):
                rev_targets.append(t)
                reversed_ids.add(t)

    ret_rec_count = dict((ym, 0) for ym in TERM_MONTHS)
    tu_rec = dict((qe, [0, 0]) for qe in QUARTER_END_SET)

    for ln in lines:
        lid = ln.get("id")
        name_l = "recognition %s" % (lid if isinstance(lid, str) else "?")
        per = _pmonth(ln.get("period"))
        amt = _int(ln.get("amount"))
        st = _stype(ln)
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if per is None or amt is None:
            inv.append((name_l + " has valid period and amount", _B(False)))
            continue
        inv.append((name_l + " period not after as_of month", _B(per <= asm)))
        effective = isinstance(lid, str) and lid not in reversed_ids
        if st == "retainer_fee":
            ym = _pmonth(src.get("month"))
            if ym is None or ym not in ret_rec_count or ym > asm:
                inv.append((name_l + " retainer month is an earned term month", _B(False)))
                continue
            if not effective:
                continue
            ret_rec_count[ym] += 1
            inv.append((name_l + " retainer fee recognised in its own month",
                        _B(per == ym)))
            inv.append((name_l + " retainer fee recognised at $4,100",
                        _I(amt) == _I(MONTHLY_FEE)))
        elif st == "true_up":
            qe = _pdate(src.get("quarter_end"))
            if qe is None or qe not in QUARTER_END_SET or qe > as_of:
                inv.append((name_l + " true-up refers to a completed contract quarter",
                            _B(False)))
                continue
            if not effective:
                continue
            tu_rec[qe][0] += 1
            tu_rec[qe][1] += amt
            inv.append((name_l + " true-up recognised in final month of quarter",
                        _B(per == (qe.year, qe.month))))
        elif st == "reversal":
            t = src.get("reverses")
            reason = src.get("reason")
            tgt = by_id.get(t) if isinstance(t, str) else None
            ok = (tgt is not None and _stype(tgt) in ("retainer_fee", "true_up")
                  and _int(tgt.get("amount")) is not None
                  and isinstance(reason, str) and reason.strip() != ""
                  and rev_targets.count(t) == 1 and t != lid)
            if not ok:
                inv.append((name_l + " reversal is explicit, supported and unique",
                            _B(False)))
                continue
            inv.append((name_l + " reversal undoes the full original amount",
                        _I(amt) == -_I(tgt.get("amount"))))
        else:
            inv.append((name_l + " source type not allowed by contract (%s)" % str(st),
                        _B(False)))

    for ym in due_months:
        inv.append(("retainer fee recognised exactly once for %s" % _mkey(ym),
                    _I(ret_rec_count[ym]) == _I(1)))
    for qe in due_quarters:
        c, a = tu_rec[qe]
        ov = q_over[qe]
        inv.append(("true-up recognised correctly for quarter ending %s" % qe.isoformat(),
                    z3.And(_I(c) <= _I(1),
                           _I(a) * 4 == _I(ov) * _I(OVERAGE_RATE),
                           z3.Implies(_I(ov) > 0, _I(c) == _I(1)))))


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        _build(history, ledger, action, inv, unknown)
    except Exception:
        inv.append(("input is well formed", z3.BoolVal(False)))
    if not inv:
        inv.append(("no applicable rules", z3.BoolVal(True)))
    return {"invariants": inv, "unknown": unknown}
