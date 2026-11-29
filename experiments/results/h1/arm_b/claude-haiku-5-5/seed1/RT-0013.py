import z3
import datetime
import calendar

# ---- Contract constants (cents, quarter-hours, ISO strings) ----
TERM_START = "2026-02-01"
TERM_END = "2028-01-31"
FEE_INITIAL = 560000          # $5,600 per month
FEE_CO1 = 580000              # $5,800 per month from 2027-02-01 (Change Order No. 1)
CO1_EFFECTIVE_MONTH = "2027-02"
INCLUDED_Q_PER_MONTH = 160    # 40 hours
QUARTER_INCLUDED_Q = 480      # 3 months x 40 hours
CARRY_CAP_Q = 80              # 20 hours
OVERAGE_RATE = 16000          # $160/hour in cents
CENTS_PER_Q = OVERAGE_RATE // 4  # 4000 cents per quarter-hour


def _months():
    out = []
    y, m = 2026, 2
    for _ in range(24):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


MONTHS = _months()
MONTH_SET = set(MONTHS)


def _quarters():
    qs = []
    for i in range(8):
        ms = MONTHS[3 * i:3 * i + 3]
        y, m = int(ms[-1][:4]), int(ms[-1][5:7])
        end = "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])
        qs.append({"index": i, "months": ms, "end": end, "final": ms[-1]})
    return qs


QUARTERS = _quarters()
QUARTER_END_SET = {q["end"]: q for q in QUARTERS}


def _fee(month):
    return FEE_CO1 if month >= CO1_EFFECTIVE_MONTH else FEE_INITIAL


def _valid_date(s):
    if not isinstance(s, str):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except Exception:
        return False


def _day_add(ws, i):
    return (datetime.date.fromisoformat(ws) + datetime.timedelta(days=i)).isoformat()


def _quarter_index(day):
    ym = day[:7]
    if ym in MONTH_SET:
        return MONTHS.index(ym) // 3
    return None


def _S(xs):
    r = z3.IntVal(0)
    for x in xs:
        r = r + x
    return r


def _I(v):
    return z3.IntVal(int(v))


def _kind(ln):
    return (ln.get("source") or {}).get("type")


def _check(history, ledger, action):
    as_of = action["as_of"]
    if not _valid_date(as_of):
        raise ValueError("bad as_of")
    as_of_ym = as_of[:7]

    post = action.get("post", {}) or {}
    ledger_events = list(ledger.get("billing_events", []) or [])
    post_events = list(post.get("billing_events", []) or [])
    events = ledger_events + post_events

    old_lines = list(ledger.get("recognition", []) or [])
    new_lines = list(post.get("recognition", []) or [])
    lines = old_lines + new_lines
    new_line_ids = {id(x) for x in new_lines}
    lines_by_id = {}
    for ln in lines:
        lines_by_id[ln.get("id")] = ln

    items = []
    for ev in events:
        for it in ev.get("items", []) or []:
            items.append((ev, it))

    # ---- Quarter computation from timecards ----
    used = [0] * 8
    pending = [0] * 8
    for tc in history.get("timecards", []) or []:
        billable = tc.get("billable") is True
        status = tc.get("status")
        ws = tc.get("week_start")
        if not billable or status not in ("Approved", "Saved", "Submitted"):
            continue
        hq = tc.get("hours_q", []) or []
        for i in range(min(7, len(hq))):
            d = _day_add(ws, i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            qi = _quarter_index(d)
            if qi is None:
                continue
            h = int(hq[i])
            if status == "Approved":
                used[qi] += h
            else:
                pending[qi] += h

    completed = [False] * 8
    over = [0] * 8
    carry = 0
    for q in QUARTERS:
        i = q["index"]
        if q["end"] > as_of:
            break
        completed[i] = True
        u = used[i]
        over[i] = max(0, u - QUARTER_INCLUDED_Q - carry)
        carry = min(CARRY_CAP_Q, max(0, carry + QUARTER_INCLUDED_Q - u))

    unknown = []
    for q in QUARTERS:
        i = q["index"]
        if completed[i] and pending[i] > 0:
            unknown.append("pending (saved or submitted) billable timecard hours in quarter ending %s; "
                           "true-up may change" % q["end"])

    # ---- Expected figures ----
    exp_bill = {m: (_fee(m) if m <= as_of_ym else 0) for m in MONTHS}
    exp_tu_hours = {q["index"]: (over[q["index"]] if completed[q["index"]] else 0) for q in QUARTERS}
    exp_tu_amt = {i: exp_tu_hours[i] * CENTS_PER_Q for i in exp_tu_hours}

    # ---- Recognition keys (reversals take the key of the line they undo) ----
    def _key(ln, depth=0):
        t = _kind(ln)
        src = ln.get("source") or {}
        if t == "retainer_fee":
            return ("ret", src.get("month"))
        if t == "true_up":
            return ("tu", src.get("quarter_end"))
        if t == "reversal":
            orig = lines_by_id.get(src.get("reverses"))
            if orig is None or _kind(orig) == "reversal" or depth > 0:
                return None
            return _key(orig, depth + 1)
        return None

    net = {}
    for ln in lines:
        k = _key(ln)
        if k is None:
            continue
        net.setdefault(k, []).append(int(ln.get("amount", 0)))

    # ---- Python-side well-formedness flags ----
    ok_cat = True
    ok_item_kind = True
    for ev, it in items:
        if it.get("category") != "Miscellaneous Adjustment":
            ok_cat = False
        if it.get("component") not in ("retainer_fee", "true_up"):
            ok_cat = False
    ok_src = all(_kind(ln) in ("retainer_fee", "true_up", "reversal") for ln in lines)
    ok_event_dates = all(_valid_date(ev.get("date")) and ev.get("date") <= as_of for ev in events)

    # Retainer billing items
    ok_ret_bill = True
    ret_bill = {m: [] for m in MONTHS}
    for ev, it in items:
        if it.get("component") != "retainer_fee":
            continue
        m = it.get("month")
        if m not in MONTH_SET or ev.get("date") != m + "-01":
            ok_ret_bill = False
            continue
        ret_bill[m].append(int(it.get("amount", 0)))

    # Retainer recognition lines
    ok_ret_rec = True
    for ln in lines:
        if _kind(ln) != "retainer_fee":
            continue
        src = ln.get("source") or {}
        m = src.get("month")
        if m not in MONTH_SET or ln.get("period") != m:
            ok_ret_rec = False

    # True-up billing items
    ok_tu_bill = True
    tu_bill_h = {i: [] for i in range(8)}
    tu_bill_a = {i: [] for i in range(8)}
    for ev, it in items:
        if it.get("component") != "true_up":
            continue
        qe = it.get("quarter_end")
        q = QUARTER_END_SET.get(qe)
        if q is None or not completed[q["index"]] or ev.get("date") != qe:
            ok_tu_bill = False
            continue
        if it.get("rate") != OVERAGE_RATE:
            ok_tu_bill = False
            continue
        hq = int(it.get("hours_q", 0))
        amt = int(it.get("amount", 0))
        if 4 * amt != hq * OVERAGE_RATE:
            ok_tu_bill = False
        tu_bill_h[q["index"]].append(hq)
        tu_bill_a[q["index"]].append(amt)

    # True-up recognition lines
    ok_tu_rec = True
    for ln in lines:
        if _kind(ln) != "true_up":
            continue
        src = ln.get("source") or {}
        q = QUARTER_END_SET.get(src.get("quarter_end"))
        if q is None or ln.get("period") != q["final"]:
            ok_tu_rec = False

    # Reversals
    ok_rev = True
    reverse_count = {}
    for ln in lines:
        if _kind(ln) != "reversal":
            continue
        src = ln.get("source") or {}
        orig = lines_by_id.get(src.get("reverses"))
        if orig is None or _kind(orig) not in ("retainer_fee", "true_up"):
            ok_rev = False
        else:
            if int(ln.get("amount", 0)) != -int(orig.get("amount", 0)):
                ok_rev = False
        if not src.get("reason"):
            ok_rev = False
        if id(ln) in new_line_ids and ln.get("period") != as_of_ym:
            ok_rev = False
        rid = src.get("reverses")
        reverse_count[rid] = reverse_count.get(rid, 0) + 1
        if reverse_count[rid] > 1:
            ok_rev = False

    # Periods and keys
    ok_periods = True
    for ln in lines:
        p = ln.get("period")
        if not isinstance(p, str) or len(p) != 7 or p > as_of_ym:
            ok_periods = False
        if _kind(ln) == "true_up":
            src = ln.get("source") or {}
            if src.get("quarter_end") not in QUARTER_END_SET:
                ok_periods = False

    # ---- Build invariants ----
    invs = []

    invs.append(("only_contract_billing_items", z3.BoolVal(ok_cat)))
    invs.append(("only_contract_recognition_sources", z3.BoolVal(ok_src)))
    invs.append(("billing_dates_not_after_as_of", z3.BoolVal(ok_event_dates)))

    invs.append((
        "retainer_fee_billed_monthly_exact",
        z3.And([z3.BoolVal(ok_ret_bill)] +
               [_S([_I(a) for a in ret_bill[m]]) == _I(exp_bill[m]) for m in MONTHS]),
    ))

    invs.append((
        "retainer_fee_recognized_monthly_exact",
        z3.And([z3.BoolVal(ok_ret_rec)] +
               [_S([_I(a) for a in net.get(("ret", m), [])]) == _I(exp_bill[m]) for m in MONTHS]),
    ))

    invs.append((
        "true_up_billed_exact_overage",
        z3.And([z3.BoolVal(ok_tu_bill)] +
               [_S([_I(h) for h in tu_bill_h[q["index"]]]) == _I(exp_tu_hours[q["index"]])
                for q in QUARTERS] +
               [_S([_I(a) for a in tu_bill_a[q["index"]]]) == _I(exp_tu_amt[q["index"]])
                for q in QUARTERS]),
    ))

    invs.append((
        "true_up_recognized_in_final_month_exact",
        z3.And([z3.BoolVal(ok_tu_rec)] +
               [_S([_I(a) for a in net.get(("tu", q["end"]), [])]) == _I(exp_tu_amt[q["index"]])
                for q in QUARTERS]),
    ))

    invs.append(("reversals_wellformed", z3.BoolVal(ok_rev)))
    invs.append(("recognition_periods_valid_not_after_as_of", z3.BoolVal(ok_periods)))

    return {"invariants": invs, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}
