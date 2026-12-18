import datetime
import calendar
import z3

# ---- Contract figures (Retainer Services Agreement, Ironbridge / Larkspur) ----
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
RETAINER_CENTS = 680000          # $6,800 per calendar month
INCLUDED_QH = 120                # 30 hours = 120 quarter-hours per month, no carry-forward
RATE_CENTS = 26500               # $265 per hour, in cents
TU_CENTS_PER_QH = RATE_CENTS // 4  # 6625 cents per quarter-hour, exact

ALLOWED_BILLING_COMPONENTS = {"retainer_fee", "true_up"}
ALLOWED_RECOG_TYPES = {"retainer_fee", "true_up", "reversal"}


def _month_key(y, m):
    return "%04d-%02d" % (y, m)


def _month_end(key):
    y = int(key[:4])
    m = int(key[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _build_months():
    out = []
    y, m = 2026, 4
    while (y, m) <= (2027, 3):
        out.append(_month_key(y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


MONTHS = _build_months()
RET_MONTHS = set(MONTHS)
QUARTERS = []
for _i in range(0, len(MONTHS), 3):
    _ms = MONTHS[_i:_i + 3]
    QUARTERS.append({"months": _ms, "end": _month_end(_ms[-1])})


def _pd(s):
    if isinstance(s, datetime.date):
        return s
    if isinstance(s, str):
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            return None
    return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _qidx(qe):
    if qe is None:
        return None
    for i, q in enumerate(QUARTERS):
        if q["end"] == qe:
            return i
    return None


def _zsum(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(v)
    return t


def _line_key(ln):
    src = ln.get("source")
    if not isinstance(src, dict):
        return None
    t = src.get("type")
    if t == "retainer_fee":
        mk = src.get("month")
        return ("ret", mk) if mk in RET_MONTHS else None
    if t == "true_up":
        idx = _qidx(_pd(src.get("quarter_end")))
        return ("tu", idx) if idx is not None else None
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    unknown = []

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of date is readable", z3.BoolVal(False))],
                "unknown": []}

    # ---- Hours used from timecards (quarter-hours), only facts dated <= as_of ----
    used = {k: 0 for k in MONTHS}
    pending = {k: 0 for k in MONTHS}
    for tc in (history.get("timecards") or []):
        if not isinstance(tc, dict):
            continue
        ws = _pd(tc.get("week_start"))
        hq = tc.get("hours_q") if isinstance(tc.get("hours_q"), list) else []
        status = tc.get("status")
        billable = tc.get("billable")
        if ws is None:
            continue
        for i, h in enumerate(hq[:7]):
            hv = _int(h)
            if hv is None or hv <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            k = _month_key(d.year, d.month)
            if status == "Approved" and billable is True:
                used[k] += hv
            elif status in ("Saved", "Submitted"):
                pending[k] += hv

    overage_q = []
    for q in QUARTERS:
        total = 0
        for mk in q["months"]:
            total += max(0, used[mk] - INCLUDED_QH)
        overage_q.append(total)

    for idx, q in enumerate(QUARTERS):
        if q["end"] <= as_of and sum(pending[mk] for mk in q["months"]) > 0:
            unknown.append("Q%d has timecards still Saved or Submitted through as_of; "
                           "its true-up may change" % (idx + 1))

    # ---- Gather ledger + proposed entries ----
    all_events = []
    for ev in (ledger.get("billing_events") or []) + (post.get("billing_events") or []):
        all_events.append(ev)
    all_lines = []
    for ln in (ledger.get("recognition") or []) + (post.get("recognition") or []):
        all_lines.append(ln)

    # ---- Billing analysis ----
    disallowed_bill = False
    date_ok = True
    ret_ok = True
    tu_ok = True
    ret_billed = {k: [] for k in MONTHS}
    tu_amt = [[] for _ in QUARTERS]
    tu_hrs = [[] for _ in QUARTERS]

    for ev in all_events:
        if not isinstance(ev, dict):
            disallowed_bill = True
            continue
        ed = _pd(ev.get("date"))
        if ed is None or ed > as_of:
            date_ok = False
        items = ev.get("items") if isinstance(ev.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                disallowed_bill = True
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                disallowed_bill = True
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                mk = it.get("month")
                amt = _int(it.get("amount"))
                if mk not in ret_billed or amt is None or ed is None or ed != _month_end(mk):
                    ret_ok = False
                    if mk in ret_billed and amt is not None:
                        ret_billed[mk].append(amt)
                else:
                    ret_billed[mk].append(amt)
            elif comp == "true_up":
                qe = _pd(it.get("quarter_end"))
                idx = _qidx(qe)
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                if idx is None or hq is None or rate is None or amt is None or ed is None:
                    tu_ok = False
                    continue
                if ed != qe or rate != RATE_CENTS or (hq * rate) % 4 != 0 or amt != (hq * rate) // 4:
                    tu_ok = False
                tu_amt[idx].append(amt)
                tu_hrs[idx].append(hq)
            else:
                disallowed_bill = True

    # ---- Recognition analysis ----
    disallowed_rec = False
    rec_ok = True
    line_by_id = {}
    for ln in all_lines:
        if isinstance(ln, dict) and ln.get("id") is not None:
            line_by_id[ln.get("id")] = ln

    net = {}
    for k in [("ret", mk) for mk in MONTHS] + [("tu", i) for i in range(len(QUARTERS))]:
        net[k] = []

    for ln in all_lines:
        if not isinstance(ln, dict):
            disallowed_rec = True
            continue
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = src.get("type")
        amt = _int(ln.get("amount"))
        period = ln.get("period")
        if t not in ALLOWED_RECOG_TYPES:
            disallowed_rec = True
            continue
        if amt is None:
            rec_ok = False
            continue
        if t == "reversal":
            target = line_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            tkey = _line_key(target) if isinstance(target, dict) else None
            if (tkey is None or target.get("source", {}).get("type") == "reversal"
                    or not isinstance(reason, str) or not reason.strip() or amt >= 0):
                rec_ok = False
                continue
            net[tkey].append(amt)
        else:
            key = _line_key(ln)
            if key is None:
                rec_ok = False
                continue
            if key[0] == "ret":
                if period != key[1] or period > _month_key(as_of.year, as_of.month):
                    rec_ok = False
            else:
                qm = QUARTERS[key[1]]["months"][-1]
                if period != qm or period > _month_key(as_of.year, as_of.month):
                    rec_ok = False
            net[key].append(amt)

    # ---- Expected figures ----
    overage_amt = [overage_q[i] * TU_CENTS_PER_QH for i in range(len(QUARTERS))]

    invariants = []
    invariants.append(("billing uses only retainer fee and true-up items",
                       z3.BoolVal(not disallowed_bill)))
    invariants.append(("recognition uses only retainer, true-up and reversal lines",
                       z3.BoolVal(not disallowed_rec)))
    invariants.append(("billing events dated on or before as_of", z3.BoolVal(date_ok)))
    invariants.append(("retainer invoices dated last day of their month at the monthly fee",
                       z3.BoolVal(ret_ok)))
    invariants.append(("true-up invoices dated quarter end at $265/h, exact amounts",
                       z3.BoolVal(tu_ok)))
    invariants.append(("recognition lines well formed (period, reason, reversal target, sign)",
                       z3.BoolVal(rec_ok)))

    for mk in MONTHS:
        exp = RETAINER_CENTS if _month_end(mk) <= as_of else 0
        invariants.append(("retainer billed once for %s" % mk,
                           _zsum(ret_billed[mk]) == z3.IntVal(exp)))

    for idx, q in enumerate(QUARTERS):
        due = q["end"] <= as_of
        exp_amt = overage_amt[idx] if due else 0
        exp_hrs = overage_q[idx] if due else 0
        invariants.append(("true-up billed amount for Q%d" % (idx + 1),
                           _zsum(tu_amt[idx]) == z3.IntVal(exp_amt)))
        invariants.append(("true-up billed hours for Q%d" % (idx + 1),
                           _zsum(tu_hrs[idx]) == z3.IntVal(exp_hrs)))

    for mk in MONTHS:
        exp = RETAINER_CENTS if _month_end(mk) <= as_of else 0
        invariants.append(("retainer recognised net for %s" % mk,
                           _zsum(net[("ret", mk)]) == z3.IntVal(exp)))

    for idx, q in enumerate(QUARTERS):
        exp = overage_amt[idx] if q["end"] <= as_of else 0
        invariants.append(("true-up recognised net for Q%d" % (idx + 1),
                           _zsum(net[("tu", idx)]) == z3.IntVal(exp)))

    return {"invariants": invariants, "unknown": unknown}
