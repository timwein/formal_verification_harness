import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Fractional Solution
# Architecture. Brightwater Advisory Partners, Inc. -> Wexford Hollow
# University. Agreement dated 2025-12-23. Change Orders 1 and 2.
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Wexford Hollow University"
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2027, 12, 31)

BASE_FEE_DOLLARS = 25600            # monthly fee
BASE_INCLUDED_Q = 160 * 4           # 160 included hours per month
BASE_CARRY_CAP_Q = 40 * 4           # carried-forward balance cap
OVERAGE_RATE = 17500                # $175 per hour, in cents
ANNUAL_INCREASE_PCT = 3             # compounding, nearest whole dollar
ANNIVERSARIES = [datetime.date(2027, 1, 1)]

CO1_EFFECTIVE = datetime.date(2026, 10, 1)
CO1_FEE_DOLLARS = 19200
CO1_INCLUDED_Q = 120 * 4

CO2_EFFECTIVE = datetime.date(2027, 11, 1)
CO2_CARRY_CAP_Q = 60 * 4

QUARTER_LEN = 3

RETAINER = "retainer_fee"
TRUE_UP = "true_up"
MISC = "Miscellaneous Adjustment"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if 1 <= m <= 12 and 1 <= y <= 9999:
        return (y, m)
    return None


def _mkey(ym):
    return "%04d-%02d" % ym


def _mend(ym):
    y, m = ym
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _B(x):
    return z3.BoolVal(bool(x))


def _I(x):
    return z3.IntVal(int(x))


def _zsum(lst):
    return z3.Sum([z3.IntVal(0)] + [_I(v) for v in lst])


def _zand(lst):
    return z3.And([z3.BoolVal(True)] + list(lst))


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
TERM_MONTH_KEYS = set(_mkey(ym) for ym in TERM_MONTHS)
QUARTERS = []
for _i in range(0, len(TERM_MONTHS), QUARTER_LEN):
    _ms = TERM_MONTHS[_i:_i + QUARTER_LEN]
    QUARTERS.append((_ms, _mend(_ms[-1])))
QUARTER_ENDS = set(q[1].isoformat() for q in QUARTERS)


def _fee_cents(ym):
    start = datetime.date(ym[0], ym[1], 1)
    dollars = BASE_FEE_DOLLARS
    events = [(CO1_EFFECTIVE, "co1")] + [(a, "ann") for a in ANNIVERSARIES]
    events.sort(key=lambda e: e[0])
    for d, kind in events:
        if d <= start:
            if kind == "co1":
                dollars = CO1_FEE_DOLLARS
            else:
                dollars = (dollars * (100 + ANNUAL_INCREASE_PCT) + 50) // 100
    return dollars * 100


def _included_q(ym):
    start = datetime.date(ym[0], ym[1], 1)
    return CO1_INCLUDED_Q if start >= CO1_EFFECTIVE else BASE_INCLUDED_Q


def _cap_q(ym):
    return CO2_CARRY_CAP_Q if _mend(ym) >= CO2_EFFECTIVE else BASE_CARRY_CAP_Q


def _monthly_hours(history, as_of):
    tot = {ym: 0 for ym in TERM_MONTHS}
    tcs = history.get("timecards") if isinstance(history, dict) else None
    if not isinstance(tcs, list):
        return tot
    seen = set()
    for tc in tcs:
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen:
                continue
            seen.add(tid)
        if tc.get("status") != "Approved":
            continue
        if tc.get("billable", True) is False:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            if not _isint(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                tot[(d.year, d.month)] += h
    return tot


def _quarter_overages(hours):
    res = {}
    for ms, qend in QUARTERS:
        bal = 0
        over = 0
        for ym in ms:
            inc = _included_q(ym)
            used = hours.get(ym, 0)
            over += max(0, used - (inc + bal))
            bal = min(_cap_q(ym), max(0, bal + inc - used))
        res[qend.isoformat()] = over
    return res


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs well-formed", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    inv = []
    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        return {"invariants": [("action well-formed", _B(False))], "unknown": []}
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action as_of valid", _B(False))], "unknown": []}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    wf = []          # well-formedness
    kinds = []       # allowed kinds
    dates = []       # billing timing
    pricing = []     # true-up pricing
    rperiod = []     # recognition period / timing
    rkinds = []      # allowed recognition sources
    revs = []        # reversal validity

    # ---------------- billing events ----------------
    old_events = ledger.get("billing_events")
    old_events = old_events if isinstance(old_events, list) else []
    new_events = post.get("billing_events", [])
    if not isinstance(new_events, list):
        wf.append(_B(False))
        new_events = []

    all_items = []   # (event_date_str, item, is_new)
    ev_ids = set()
    for ev in old_events:
        if not isinstance(ev, dict):
            continue
        if isinstance(ev.get("id"), str):
            ev_ids.add(ev.get("id"))
        items = ev.get("items")
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict):
                    all_items.append((ev.get("date"), it, False))

    for ev in new_events:
        if not isinstance(ev, dict):
            wf.append(_B(False))
            continue
        eid = ev.get("id")
        if not isinstance(eid, str) or eid in ev_ids:
            wf.append(_B(False))
        else:
            ev_ids.add(eid)
        dates.append(_B(ev.get("date") == as_of.isoformat()))
        items = ev.get("items")
        if not isinstance(items, list) or len(items) == 0:
            wf.append(_B(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                wf.append(_B(False))
                continue
            all_items.append((ev.get("date"), it, True))
            cat = it.get("category")
            comp = it.get("component")
            if cat != MISC or comp not in (RETAINER, TRUE_UP):
                kinds.append(_B(False))
                continue
            amt = it.get("amount")
            if not _isint(amt):
                wf.append(_B(False))
                continue
            if comp == RETAINER:
                ym = _month(it.get("month"))
                if ym is None or _mkey(ym) not in TERM_MONTH_KEYS:
                    kinds.append(_B(False))
                    continue
                dates.append(_B(ev.get("date") == _mend(ym).isoformat()))
            else:
                qe = it.get("quarter_end")
                if not isinstance(qe, str) or qe not in QUARTER_ENDS:
                    kinds.append(_B(False))
                    continue
                dates.append(_B(ev.get("date") == qe))
                hq = it.get("hours_q")
                rate = it.get("rate")
                if not _isint(hq) or not _isint(rate) or hq < 0:
                    wf.append(_B(False))
                    continue
                pricing.append(z3.And(_I(rate) == _I(OVERAGE_RATE),
                                      _I(4) * _I(amt) == _I(hq) * _I(rate)))

    # aggregate billing
    ret_bill = {k: [] for k in TERM_MONTH_KEYS}
    tu_bill = {k: [] for k in QUARTER_ENDS}
    tu_hours = {k: [] for k in QUARTER_ENDS}
    for edate, it, _new in all_items:
        if it.get("category") != MISC:
            continue
        amt = it.get("amount")
        if not _isint(amt):
            continue
        if it.get("component") == RETAINER:
            ym = _month(it.get("month"))
            if ym is not None and _mkey(ym) in ret_bill:
                ret_bill[_mkey(ym)].append(amt)
        elif it.get("component") == TRUE_UP:
            qe = it.get("quarter_end")
            if isinstance(qe, str) and qe in tu_bill:
                tu_bill[qe].append(amt)
                hq = it.get("hours_q")
                tu_hours[qe].append(hq if _isint(hq) else 0)

    # ---------------- recognition ----------------
    old_rec = ledger.get("recognition")
    old_rec = old_rec if isinstance(old_rec, list) else []
    new_rec = post.get("recognition", [])
    if not isinstance(new_rec, list):
        wf.append(_B(False))
        new_rec = []

    lines = []
    for ln in old_rec:
        if isinstance(ln, dict):
            lines.append((ln, False))
    rec_ids = set()
    for ln in old_rec:
        if isinstance(ln, dict) and isinstance(ln.get("id"), str):
            rec_ids.add(ln.get("id"))
    for ln in new_rec:
        if not isinstance(ln, dict):
            wf.append(_B(False))
            continue
        lid = ln.get("id")
        if not isinstance(lid, str) or lid in rec_ids:
            wf.append(_B(False))
        else:
            rec_ids.add(lid)
        lines.append((ln, True))

    by_id = {}
    for ln, _n in lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = ln

    def _src(ln):
        s = ln.get("source")
        return s if isinstance(s, dict) else {}

    def _key(ln):
        s = _src(ln)
        t = s.get("type")
        if t == RETAINER:
            ym = _month(s.get("month"))
            if ym is not None and _mkey(ym) in TERM_MONTH_KEYS:
                return ("R", _mkey(ym))
        elif t == TRUE_UP:
            qe = s.get("quarter_end")
            if isinstance(qe, str) and qe in QUARTER_ENDS:
                return ("T", qe)
        return None

    rev_count = {}
    for ln, _n in lines:
        s = _src(ln)
        if s.get("type") == "reversal":
            r = s.get("reverses")
            if isinstance(r, str):
                rev_count[r] = rev_count.get(r, 0) + 1

    for ln, is_new in lines:
        if not is_new:
            continue
        amt = ln.get("amount")
        if not _isint(amt):
            wf.append(_B(False))
            continue
        rperiod.append(_B(ln.get("period") == period))
        s = _src(ln)
        t = s.get("type")
        if t == "reversal":
            r = s.get("reverses")
            tgt = by_id.get(r) if isinstance(r, str) else None
            ok = (tgt is not None and tgt is not ln
                  and _src(tgt).get("type") != "reversal"
                  and _isint(tgt.get("amount"))
                  and rev_count.get(r, 0) == 1
                  and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
            if not ok:
                revs.append(_B(False))
            else:
                revs.append(z3.And(_I(amt) < _I(0), _I(amt) == -_I(tgt.get("amount"))))
            continue
        k = _key(ln)
        if k is None:
            rkinds.append(_B(False))
            continue
        revs.append(_I(amt) >= _I(0))
        if k[0] == "R":
            rperiod.append(_B(k[1] == ln.get("period")))
        else:
            rperiod.append(_B(k[1][:7] == ln.get("period")))

    net = {}
    active = {}
    for ln, _n in lines:
        amt = ln.get("amount")
        if not _isint(amt):
            continue
        s = _src(ln)
        if s.get("type") == "reversal":
            r = s.get("reverses")
            tgt = by_id.get(r) if isinstance(r, str) else None
            if tgt is None or _src(tgt).get("type") == "reversal":
                continue
            k = _key(tgt)
            if k is not None:
                net.setdefault(k, []).append(amt)
            continue
        k = _key(ln)
        if k is None:
            continue
        net.setdefault(k, []).append(amt)
        lid = ln.get("id")
        if not (isinstance(lid, str) and rev_count.get(lid, 0) > 0):
            active[k] = active.get(k, 0) + 1

    # ---------------- cumulative contract invariants ----------------
    ret_billing = []
    ret_dup = []
    ret_rev = []
    for ym in TERM_MONTHS:
        mk = _mkey(ym)
        due = _mend(ym) <= as_of
        amts = ret_bill[mk]
        rk = ("R", mk)
        if due:
            fee = _fee_cents(ym)
            ret_billing.append(_zsum(amts) == _I(fee))
            ret_dup.append(_I(len(amts)) == _I(1))
            ret_rev.append(z3.And(_zsum(net.get(rk, [])) == _I(fee),
                                  _I(active.get(rk, 0)) == _I(1)))
        else:
            ret_billing.append(_I(len(amts)) == _I(0))
            ret_rev.append(z3.And(_zsum(net.get(rk, [])) == _I(0),
                                  _I(active.get(rk, 0)) == _I(0)))

    hours = _monthly_hours(history, as_of)
    overs = _quarter_overages(hours)
    tu_billing = []
    tu_rev = []
    for ms, qend in QUARTERS:
        qk = qend.isoformat()
        due = qend <= as_of
        tk = ("T", qk)
        amts = tu_bill[qk]
        hq = tu_hours[qk]
        if due:
            oq = overs[qk]
            oamt = oq * OVERAGE_RATE // 4
            cnt_ok = (_I(len(amts)) == _I(1)) if oq > 0 else (_I(len(amts)) <= _I(1))
            tu_billing.append(z3.And(cnt_ok,
                                     _zsum(hq) == _I(oq),
                                     _zsum(amts) == _I(oamt)))
            act_ok = (_I(active.get(tk, 0)) == _I(1)) if oq > 0 else (_I(active.get(tk, 0)) <= _I(1))
            tu_rev.append(z3.And(act_ok, _zsum(net.get(tk, [])) == _I(oamt)))
        else:
            tu_billing.append(_I(len(amts)) == _I(0))
            tu_rev.append(z3.And(_zsum(net.get(tk, [])) == _I(0),
                                 _I(active.get(tk, 0)) == _I(0)))

    inv.append(("posting entries well-formed with unique ids", _zand(wf)))
    inv.append(("only retainer fee and quarterly true-up billing items within the term", _zand(kinds)))
    inv.append(("billing dated on the contractual invoice date", _zand(dates)))
    inv.append(("true-up priced at $175 per hour", _zand(pricing)))
    inv.append(("recognition posted in the period earned", _zand(rperiod)))
    inv.append(("only retainer fee and true-up revenue sources", _zand(rkinds)))
    inv.append(("reversals explicit, complete and non-negative lines", _zand(revs)))
    inv.append(("monthly retainer fee billed at contract fee, not early", _zand(ret_billing)))
    inv.append(("retainer fee billed exactly once per month", _zand(ret_dup)))
    inv.append(("retainer fee recognised once in month earned", _zand(ret_rev)))
    inv.append(("quarterly overage billed at quarter end", _zand(tu_billing)))
    inv.append(("quarterly overage recognised in final month of quarter", _zand(tu_rev)))

    return {"invariants": inv, "unknown": []}
