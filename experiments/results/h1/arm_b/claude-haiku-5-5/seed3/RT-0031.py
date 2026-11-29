import z3
import datetime
import calendar
from collections import defaultdict

# ---- Contract constants -------------------------------------------------
TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = [
    ("2026-04-30", ["2026-02", "2026-03", "2026-04"]),
    ("2026-07-31", ["2026-05", "2026-06", "2026-07"]),
]
QE_LIST = [q[0] for q in QUARTERS]

INCLUDED_QH = 320            # 80 hours per month, in quarter-hours
CAP_QH_BEFORE_CO1 = 160      # 40 hours carry-forward cap (original agreement)
CAP_QH_FROM_CO1 = 320        # 80 hours carry-forward cap (Change Order 1)
CO1_EFFECTIVE = "2026-05-01"

FEE_BEFORE_CO2 = 1760000     # $17,600 monthly fee, cents
FEE_FROM_CO2 = 1880000       # $18,800 monthly fee, cents (Change Order 2)
CO2_EFFECTIVE = "2026-06-01"

RATE_BEFORE_CO2 = 22500      # $225 per hour overage, cents per hour
RATE_FROM_CO2 = 24000        # $240 per hour overage (Change Order 2)

# ---- Helpers --------------------------------------------------------------


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _period_ok(p):
    if not isinstance(p, str):
        return False
    try:
        datetime.date.fromisoformat(p + "-01")
        return True
    except ValueError:
        return False


def _last_day(m):
    y = int(m[:4])
    mo = int(m[5:7])
    return "%s-%02d" % (m, calendar.monthrange(y, mo)[1])


def _fee(m):
    return FEE_FROM_CO2 if m >= CO2_EFFECTIVE[:7] else FEE_BEFORE_CO2


def _cap(m):
    return CAP_QH_FROM_CO1 if m >= CO1_EFFECTIVE[:7] else CAP_QH_BEFORE_CO1


def _rate(invoice_date):
    return RATE_FROM_CO2 if invoice_date >= CO2_EFFECTIVE else RATE_BEFORE_CO2


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _collect(seq, out):
    """Append dict entries of seq to out; return count of malformed entries."""
    if seq is None:
        return 0
    if not isinstance(seq, list):
        return 1
    n_bad = 0
    for x in seq:
        if isinstance(x, dict):
            out.append(x)
        else:
            n_bad += 1
    return n_bad


def _src(ln):
    s = ln.get("source")
    return s if isinstance(s, dict) else {}


def _valid_key(k):
    if k is None:
        return False
    if k[0] == "ret":
        return k[1] in TERM_MONTHS
    if k[0] == "tu":
        return k[1] in QE_LIST
    return False


def _key_of_type(src):
    t = src.get("type")
    if t == "retainer_fee":
        return ("ret", src.get("month"))
    if t == "true_up":
        return ("tu", src.get("quarter_end"))
    return None


def _used_quarter_hours(history, as_of_d):
    used = defaultdict(int)
    tcs = history.get("timecards")
    if not isinstance(tcs, list):
        return used
    seen = set()
    for tc in tcs:
        if not isinstance(tc, dict):
            continue
        k = repr(tc.get("id"))
        if k in seen:
            continue
        seen.add(k)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            if not _is_int(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of_d:
                continue
            mk = d.strftime("%Y-%m")
            if mk in TERM_MONTHS:
                used[mk] += h
    return used


def _schedule(used, last_month):
    """Monthly overage in quarter-hours, using carry-forward with caps."""
    over = {}
    carry = 0
    for m in TERM_MONTHS:
        if m > last_month:
            break
        avail = INCLUDED_QH + carry
        u = used.get(m, 0)
        over[m] = max(0, u - avail)
        carry = min(_cap(m), max(0, avail - u))
    return over


# ---- Main entry point -----------------------------------------------------


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of_d = _date(action.get("as_of"))
    if as_of_d is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}
    as_of_s = as_of_d.isoformat()
    as_of_m = as_of_d.strftime("%Y-%m")
    last_month = min(as_of_m, TERM_MONTHS[-1])

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # ---- Gather entries (ledger + proposed) ------------------------------
    bill_events = []
    bad_bill = _collect(ledger.get("billing_events"), bill_events)
    bad_bill += _collect(post.get("billing_events"), bill_events)

    rec_lines = []
    bad_rec = _collect(ledger.get("recognition"), rec_lines)
    bad_rec += _collect(post.get("recognition"), rec_lines)

    bad_date = 0
    dup_ids = 0

    # Duplicate ids
    ev_ids = [repr(ev.get("id")) for ev in bill_events]
    dup_ids += len(ev_ids) - len(set(ev_ids))
    ln_ids = [repr(ln.get("id")) for ln in rec_lines]
    dup_ids += len(ln_ids) - len(set(ln_ids))

    # ---- Billing classification -----------------------------------------
    ret_recs = defaultdict(list)   # month -> [(amount, event_date)]
    tu_recs = defaultdict(list)    # quarter_end -> [(hours_q, rate, amount, event_date)]

    for ev in bill_events:
        d = ev.get("date")
        if _date(d) is None or d > as_of_s:
            bad_date += 1
        d_str = d if isinstance(d, str) else ""
        items = ev.get("items", [])
        if items is None:
            items = []
        if not isinstance(items, list):
            bad_bill += 1
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_bill += 1
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad_bill += 1
                continue
            comp = it.get("component")
            amt = it.get("amount")
            if not _is_int(amt):
                bad_bill += 1
                continue
            if comp == "retainer_fee":
                mon = it.get("month")
                if mon in TERM_MONTHS:
                    ret_recs[mon].append((amt, d_str))
                else:
                    bad_bill += 1
            elif comp == "true_up":
                qe = it.get("quarter_end")
                hrs = it.get("hours_q")
                rt = it.get("rate")
                if qe in QE_LIST and _is_int(hrs) and _is_int(rt):
                    tu_recs[qe].append((hrs, rt, amt, d_str))
                else:
                    bad_bill += 1
            else:
                bad_bill += 1

    # ---- Schedule from history --------------------------------------------
    used = _used_quarter_hours(history, as_of_d)
    over = _schedule(used, last_month)

    exp_qh = {}
    exp_amt = {}
    for qe, months in QUARTERS:
        if qe <= as_of_s:
            qh = sum(over.get(m, 0) for m in months)
            exp_qh[qe] = qh
            exp_amt[qe] = qh * (_rate(qe) // 4)   # rates are multiples of 4 cents/qh
        else:
            exp_qh[qe] = 0
            exp_amt[qe] = 0

    exp_fee = {m: (_fee(m) if m <= last_month else 0) for m in TERM_MONTHS}
    exp_count = {m: (1 if m <= last_month else 0) for m in TERM_MONTHS}

    # ---- Recognition classification ---------------------------------------
    idmap = {}
    for ln in rec_lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in idmap:
            idmap[lid] = ln

    nonrev = defaultdict(list)   # key -> [(amount, period)]
    net = defaultdict(int)       # key -> net recognised amount

    for ln in rec_lines:
        src = _src(ln)
        t = src.get("type")
        amt = ln.get("amount")
        per = ln.get("period")
        if not _is_int(amt):
            bad_rec += 1
            continue
        if not _period_ok(per) or per > as_of_m:
            bad_date += 1
        if t in ("retainer_fee", "true_up"):
            key = _key_of_type(src)
            if not _valid_key(key):
                bad_rec += 1
                continue
            net[key] += amt
            nonrev[key].append((amt, per))
        elif t == "reversal":
            rv = src.get("reverses")
            orig = idmap.get(rv) if isinstance(rv, str) else None
            reason = src.get("reason")
            ok = (orig is not None and orig is not ln
                  and _src(orig).get("type") in ("retainer_fee", "true_up")
                  and _is_int(orig.get("amount"))
                  and amt == -orig.get("amount")
                  and isinstance(reason, str) and reason.strip() != "")
            key = _key_of_type(_src(orig)) if orig is not None else None
            if not ok or not _valid_key(key):
                bad_rec += 1
                continue
            net[key] += amt
        else:
            bad_rec += 1

    # ---- Build invariants ------------------------------------------------
    invariants = []
    invariants.append(("billing items are only retainer fees and true-ups",
                       _eq(bad_bill, 0)))
    invariants.append(("recognition lines are only retainer, true-up or valid reversals",
                       _eq(bad_rec, 0)))
    invariants.append(("all dates valid and not after as_of",
                       _eq(bad_date, 0)))
    invariants.append(("no duplicate billing event or recognition ids",
                       _eq(dup_ids, 0)))

    # Retainer billing per month
    for m in TERM_MONTHS:
        recs = ret_recs.get(m, [])
        total = sum(a for a, _ in recs)
        datebad = sum(1 for _, d in recs if d != _last_day(m))
        invariants.append((
            "retainer fee billed once for %s at contract fee on month end" % m,
            z3.And(_eq(len(recs), exp_count[m]),
                   _eq(total, exp_fee[m]),
                   _eq(datebad, 0)),
        ))

    # Retainer recognition per month
    for m in TERM_MONTHS:
        nr = nonrev.get(("ret", m), [])
        periodbad = sum(1 for _, p in nr if p != m)
        invariants.append((
            "retainer fee recognised once for %s in that month" % m,
            z3.And(_eq(len(nr), exp_count[m]),
                   _eq(net.get(("ret", m), 0), exp_fee[m]),
                   _eq(periodbad, 0)),
        ))

    # True-up billing per quarter
    for qe, months in QUARTERS:
        recs = tu_recs.get(qe, [])
        exp_rate = _rate(qe)
        h_exp = exp_qh[qe]
        nz = [r for r in recs if r[0] != 0]
        consistency_bad = sum(1 for r in recs if r[2] != r[0] * (exp_rate // 4))
        rate_bad = sum(1 for r in nz if r[1] != exp_rate)
        datebad = sum(1 for r in nz if r[3] != qe)
        invariants.append((
            "quarterly true-up billed for quarter ending %s" % qe,
            z3.And(_eq(len(nz), 1 if h_exp > 0 else 0),
                   _eq(sum(r[0] for r in recs), h_exp),
                   _eq(sum(r[2] for r in recs), exp_amt[qe]),
                   _eq(consistency_bad, 0),
                   _eq(rate_bad, 0),
                   _eq(datebad, 0)),
        ))

    # True-up recognition per quarter
    for qe, months in QUARTERS:
        nr = [r for r in nonrev.get(("tu", qe), []) if r[0] != 0]
        periodbad = sum(1 for _, p in nr if p != qe[:7])
        invariants.append((
            "quarterly true-up recognised in final month of quarter ending %s" % qe,
            z3.And(_eq(len(nr), 1 if exp_qh[qe] > 0 else 0),
                   _eq(net.get(("tu", qe), 0), exp_amt[qe]),
                   _eq(periodbad, 0)),
        ))

    return {"invariants": invariants, "unknown": []}
