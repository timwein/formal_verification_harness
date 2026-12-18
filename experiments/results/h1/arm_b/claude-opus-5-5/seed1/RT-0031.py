import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Brightwater / Coppermine
# Platform Administration Services, dated 2026-01-16, with CO1 and CO2.
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2026, 7, 31)

MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

# Monthly fee in cents: $17,600; CO2 (effective 2026-06-01) makes it $18,800
FEE = {"2026-02": 1760000, "2026-03": 1760000, "2026-04": 1760000,
       "2026-05": 1760000, "2026-06": 1880000, "2026-07": 1880000}

INCLUDED_Q = 80 * 4  # 80 included hours per month

# Carry-forward cap: 40 h; CO1 (effective 2026-05-01) raises it to 80 h.
# The cap applies to the balance at the end of each month.
CAP_Q = {"2026-02": 160, "2026-03": 160, "2026-04": 160,
         "2026-05": 320, "2026-06": 320, "2026-07": 320}

# Overage rate per hour in cents: $225; CO2 (effective 2026-06-01) makes it $240.
# Overage arising in a month is priced at the rate in effect for that month.
OVER_RATE = {"2026-02": 22500, "2026-03": 22500, "2026-04": 22500,
             "2026-05": 22500, "2026-06": 24000, "2026-07": 24000}

# Contract Quarters: (quarter_end, months)
QUARTERS = [("2026-04-30", ["2026-02", "2026-03", "2026-04"]),
            ("2026-07-31", ["2026-05", "2026-06", "2026-07"])]


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(mkey):
    try:
        y, m = int(mkey[0:4]), int(mkey[5:7])
        return datetime.date(y, m, calendar.monthrange(y, m)[1])
    except Exception:
        return None


def _mkey(d):
    return "%04d-%02d" % (d.year, d.month)


def _sum(vals):
    s = z3.IntVal(0)
    for v in vals:
        s = s + z3.IntVal(v)
    return s


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    as_of_m = _mkey(as_of)

    post = _dict(action.get("post"))
    led_events = [e for e in _list(ledger.get("billing_events"))]
    new_events = [e for e in _list(post.get("billing_events"))]
    led_rec = [r for r in _list(ledger.get("recognition"))]
    new_rec = [r for r in _list(post.get("recognition"))]
    all_events = led_events + new_events
    all_rec = led_rec + new_rec

    # ------------------------------------------------------------------
    # Hours used per month (approved, billable time within the term, up to as_of)
    # ------------------------------------------------------------------
    used = {m: 0 for m in MONTHS}
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None or h < 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                used[_mkey(d)] += h

    # Monthly overage with carry-forward
    over = {}
    carry = 0
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        if u > avail:
            over[m] = u - avail
            bal = 0
        else:
            over[m] = 0
            bal = avail - u
        carry = min(bal, CAP_Q[m])

    # Expected overage per quarter, by rate
    exp_q = {}
    for qend, ms in QUARTERS:
        byrate = {}
        for m in ms:
            r = OVER_RATE[m]
            byrate[r] = byrate.get(r, 0) + over[m]
        exp_q[qend] = byrate

    # ------------------------------------------------------------------
    # Unique ids
    # ------------------------------------------------------------------
    ev_ids = [e.get("id") if isinstance(e, dict) else None for e in all_events]
    rec_ids = [r.get("id") if isinstance(r, dict) else None for r in all_rec]
    ok_ids = (all(isinstance(i, str) for i in ev_ids) and len(set(ev_ids)) == len(ev_ids)
              and all(isinstance(i, str) for i in rec_ids) and len(set(rec_ids)) == len(rec_ids))
    inv.append(("unique billing event and recognition ids", z3.BoolVal(ok_ids)))

    # ------------------------------------------------------------------
    # Billing items
    # ------------------------------------------------------------------
    items = []  # (event_date, item)
    ok_kinds = True
    ok_ev_dates = True
    for e in all_events:
        if not isinstance(e, dict):
            ok_kinds = False
            continue
        ed = _date(e.get("date"))
        if ed is None or ed > as_of:
            ok_ev_dates = False
        its = e.get("items")
        if not isinstance(its, list):
            ok_kinds = False
            continue
        for it in its:
            if not isinstance(it, dict):
                ok_kinds = False
                continue
            if it.get("category") != "Miscellaneous Adjustment" or \
                    it.get("component") not in ("retainer_fee", "true_up"):
                ok_kinds = False
                continue
            if _int(it.get("amount")) is None:
                ok_kinds = False
                continue
            items.append((ed, it))
    inv.append(("only retainer fee and quarterly true-up items are billable", z3.BoolVal(ok_kinds)))
    inv.append(("billing events dated on or before as_of", z3.BoolVal(ok_ev_dates)))

    # Retainer billing
    ok_ret_month = True
    ret_items = {m: [] for m in MONTHS}
    tu_items = {q: [] for q, _ in QUARTERS}
    ok_tu_valid = True
    for ed, it in items:
        if it.get("component") == "retainer_fee":
            m = it.get("month")
            if m not in ret_items:
                ok_ret_month = False
            else:
                ret_items[m].append((ed, it))
        else:
            q = it.get("quarter_end")
            h = _int(it.get("hours_q"))
            r = _int(it.get("rate"))
            if q not in tu_items or h is None or r is None or h < 0:
                ok_tu_valid = False
            else:
                tu_items[q].append((ed, it))
    inv.append(("retainer items name a month of the term", z3.BoolVal(ok_ret_month)))
    inv.append(("true-up items name a contract quarter end, hours and rate", z3.BoolVal(ok_tu_valid)))

    for m in MONTHS:
        me = _month_end(m)
        lst = ret_items[m]
        if me <= as_of:
            dates_ok = all(ed == me for ed, _ in lst)
            amts = [_int(it.get("amount")) for _, it in lst]
            inv.append(("retainer fee for %s billed once at %d on %s" % (m, FEE[m], me.isoformat()),
                        z3.And(z3.IntVal(len(lst)) == z3.IntVal(1),
                               _sum(amts) == z3.IntVal(FEE[m]),
                               z3.BoolVal(dates_ok))))
        else:
            inv.append(("retainer fee for %s not billed before month end" % m,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    for qend, ms in QUARTERS:
        qd = _date(qend)
        lst = tu_items[qend]
        if qd <= as_of:
            allowed = set(OVER_RATE[m] for m in ms)
            conds = []
            dates_ok = all(ed == qd for ed, _ in lst)
            rates_ok = all(_int(it.get("rate")) in allowed for _, it in lst)
            conds.append(z3.BoolVal(dates_ok))
            conds.append(z3.BoolVal(rates_ok))
            for _, it in lst:
                a = _int(it.get("amount"))
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                conds.append(z3.IntVal(4) * z3.IntVal(a) == z3.IntVal(h) * z3.IntVal(r))
            rates = set(exp_q[qend].keys()) | set(_int(it.get("rate")) for _, it in lst)
            for r in rates:
                hs = [_int(it.get("hours_q")) for _, it in lst if _int(it.get("rate")) == r]
                conds.append(_sum(hs) == z3.IntVal(exp_q[qend].get(r, 0)))
            inv.append(("true-up for quarter ending %s billed for overage hours at month rates" % qend,
                        z3.And(*conds)))
        else:
            inv.append(("true-up for quarter ending %s not billed before quarter end" % qend,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    idmap = {}
    for r in all_rec:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            idmap.setdefault(r["id"], r)

    def key_of(r):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in FEE:
            return ("ret", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in tu_items:
            return ("tu", src.get("quarter_end"))
        return None

    ok_types = True
    ok_rev = True
    nonrev = {}
    revs = {}
    reversed_ids = set()
    for r in all_rec:
        if not isinstance(r, dict):
            ok_types = False
            continue
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _int(r.get("amount"))
        per = r.get("period")
        if amt is None or not isinstance(per, str):
            ok_types = False
            continue
        if t == "reversal":
            tgt = src.get("reverses")
            orig = idmap.get(tgt) if isinstance(tgt, str) else None
            reason = src.get("reason")
            pe = _month_end(per)
            if (orig is None or orig is r or _dict(orig.get("source")).get("type") == "reversal"
                    or _int(orig.get("amount")) is None or amt != -_int(orig.get("amount"))
                    or not isinstance(reason, str) or not reason.strip()
                    or tgt in reversed_ids or pe is None or pe > _month_end(as_of_m)
                    or key_of(orig) is None):
                ok_rev = False
                continue
            reversed_ids.add(tgt)
            revs.setdefault(key_of(orig), []).append(r)
        else:
            k = key_of(r)
            if k is None or amt < 0:
                ok_types = False
                continue
            nonrev.setdefault(k, []).append(r)
    inv.append(("only retainer fee, true-up and reversal revenue lines", z3.BoolVal(ok_types)))
    inv.append(("reversals undo an existing line exactly once with a reason", z3.BoolVal(ok_rev)))

    for m in MONTHS:
        me = _month_end(m)
        nr = nonrev.get(("ret", m), [])
        rv = revs.get(("ret", m), [])
        per_ok = all(r.get("period") == m for r in nr)
        each = [z3.IntVal(_int(r.get("amount"))) == z3.IntVal(FEE[m]) for r in nr]
        net = _sum([_int(r.get("amount")) for r in nr] + [_int(r.get("amount")) for r in rv])
        if me <= as_of:
            inv.append(("retainer revenue for %s is %d recognised in %s" % (m, FEE[m], m),
                        z3.And(z3.BoolVal(per_ok), z3.And(*each) if each else z3.BoolVal(True),
                               z3.IntVal(len(nr) - len(rv)) == z3.IntVal(1),
                               net == z3.IntVal(FEE[m]))))
        else:
            inv.append(("no retainer revenue for %s before it is earned" % m,
                        z3.IntVal(len(nr) + len(rv)) == z3.IntVal(0)))

    for qend, ms in QUARTERS:
        qd = _date(qend)
        final_m = ms[-1]
        nr = nonrev.get(("tu", qend), [])
        rv = revs.get(("tu", qend), [])
        per_ok = all(r.get("period") == final_m for r in nr)
        expected = sum(r * h for r, h in exp_q[qend].items()) // 4
        net = _sum([_int(r.get("amount")) for r in nr] + [_int(r.get("amount")) for r in rv])
        if qd <= as_of:
            inv.append(("true-up revenue for quarter ending %s is %d recognised in %s" % (qend, expected, final_m),
                        z3.And(z3.BoolVal(per_ok), net == z3.IntVal(expected))))
        else:
            inv.append(("no true-up revenue for quarter ending %s before it is earned" % qend,
                        z3.IntVal(len(nr) + len(rv)) == z3.IntVal(0)))

    return {"invariants": inv, "unknown": []}
