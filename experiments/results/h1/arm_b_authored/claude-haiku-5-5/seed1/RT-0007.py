import datetime
import calendar
from collections import Counter

import z3

# ---- Contract constants (Retainer Services Agreement, Exhibit A and Sections 4-6) ----
RETAINER_FEE_CENTS = 1680000           # $16,800 per calendar month (Exhibit A)
INCLUDED_HOURS_Q = 320                 # 80 hours per month, in quarter-hours
CARRY_CAP_Q = 160                      # 40 hours carry-forward cap, in quarter-hours
OVERAGE_RATE_CENTS_PER_HOUR = 25000    # $250 per hour (Exhibit A)
RATE_CENTS_PER_QHOUR = OVERAGE_RATE_CENTS_PER_HOUR // 4   # 6250, exact

TERM_MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
QUARTER_MONTHS = [TERM_MONTHS[0:3], TERM_MONTHS[3:6]]
ALLOWED_BILL_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")
PENDING_STATUSES = ("Saved", "Submitted")


def _ok_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _amt(x):
    return x if _ok_int(x) else 0


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _month_key(d):
    return "%04d-%02d" % (d.year, d.month)


def _b(x):
    return z3.BoolVal(bool(x))


def _sumz(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(int(v))
    return t


def _conj(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(exprs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    unknown = []

    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action date is valid", z3.BoolVal(False))],
                "unknown": ["action date missing or malformed"]}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    wf = [True]

    def dict_list(container, key):
        v = container.get(key) if isinstance(container, dict) else None
        if v is None:
            return []
        if not isinstance(v, list):
            wf[0] = False
            return []
        out = []
        for x in v:
            if isinstance(x, dict):
                out.append(x)
            else:
                wf[0] = False
        return out

    # ---- Combined ledger: what was posted plus what is proposed ----
    bill_items = []  # (event date value, item)
    for ev in dict_list(ledger, "billing_events") + dict_list(post, "billing_events"):
        if not isinstance(ev.get("date"), str) or _parse_date(ev.get("date")) is None:
            wf[0] = False
        for it in dict_list(ev, "items"):
            bill_items.append((ev.get("date"), it))
            if "amount" in it and not _ok_int(it.get("amount")):
                wf[0] = False
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up":
                if not (_ok_int(it.get("hours_q")) and _ok_int(it.get("rate"))):
                    wf[0] = False

    rec = dict_list(ledger, "recognition") + dict_list(post, "recognition")
    for ln in rec:
        if not _ok_int(ln.get("amount")):
            wf[0] = False

    rec_by_id = {}
    for ln in rec:
        if isinstance(ln.get("id"), str):
            rec_by_id.setdefault(ln["id"], ln)

    # ---- Due periods (only facts dated on or before as_of) ----
    month_end = {m: _month_end(m) for m in TERM_MONTHS}
    due = [m for m in TERM_MONTHS if month_end[m] <= as_of]
    quarter_end_dates = [month_end[QUARTER_MONTHS[i][-1]] for i in range(2)]
    quarter_end_strs = [d.isoformat() for d in quarter_end_dates]
    qdue = [i for i in range(2) if quarter_end_dates[i] <= as_of]

    # ---- Usage from timecards ----
    usage = {m: 0 for m in TERM_MONTHS}
    pending_flag = False
    nonbillable_flag = False
    malformed_tc = False
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            malformed_tc = True
            continue
        ws = _parse_date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if (ws is None or not isinstance(hq, list) or len(hq) != 7
                or not all(_ok_int(h) and h >= 0 for h in hq)):
            malformed_tc = True
            continue
        status = tc.get("status")
        billable = tc.get("billable")
        for i, h in enumerate(hq):
            d = ws + datetime.timedelta(days=i)
            if d > as_of:
                continue
            mk = _month_key(d)
            if mk not in usage:
                continue
            if h == 0:
                continue
            if status == "Approved" and billable is True:
                usage[mk] += h
            elif status == "Approved" and billable is not True:
                if mk in due:
                    nonbillable_flag = True
            elif status in PENDING_STATUSES:
                if mk in due:
                    pending_flag = True

    if pending_flag:
        unknown.append("timecards in a due month are not yet approved and may change the overage")
    if nonbillable_flag:
        unknown.append("approved non-billable time in a due month: whether it counts as used hours is not decided")
    if malformed_tc:
        unknown.append("malformed timecard in history")

    # ---- Expected overage (Sections 5 and 6), in quarter-hours ----
    over = {}
    bal = 0
    for m in due:
        avail = INCLUDED_HOURS_Q + bal
        u = usage[m]
        over[m] = max(0, u - avail)
        bal = min(CARRY_CAP_Q, max(0, avail - u))
    qover = [sum(over[m] for m in QUARTER_MONTHS[i]) if i in qdue else 0 for i in range(2)]
    exp_tu_amount = [qover[i] * RATE_CENTS_PER_QHOUR for i in range(2)]

    invs = []
    invs.append(("records are well formed", _b(wf[0])))

    # ---- Billing ----
    bill_scope = [it.get("category") == "Miscellaneous Adjustment"
                  and it.get("component") in ALLOWED_BILL_COMPONENTS
                  for _, it in bill_items]
    invs.append(("billing items limited to retainer fees and quarterly true-ups",
                 _conj(_b(f) for f in bill_scope)))

    ret_items = [(d, it) for d, it in bill_items
                 if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee"]
    ret_dates_ok = []
    for d, it in ret_items:
        m = it.get("month")
        ok = (m in TERM_MONTHS) and d == month_end[m].isoformat()
        ret_dates_ok.append(ok)
    invs.append(("retainer invoices dated on the last day of their month",
                 _conj(_b(f) for f in ret_dates_ok)))

    ret_by_m = {m: [_amt(it.get("amount")) for _, it in ret_items if it.get("month") == m]
                for m in TERM_MONTHS}
    ret_all = [_amt(it.get("amount")) for _, it in ret_items]
    exprs = [_sumz(ret_by_m[m]) == z3.IntVal(RETAINER_FEE_CENTS if m in due else 0) for m in TERM_MONTHS]
    exprs.append(_sumz(ret_all) == z3.IntVal(RETAINER_FEE_CENTS * len(due)))
    invs.append(("retainer billed once per due month at the fee", _conj(exprs)))

    tu_items = [(d, it) for d, it in bill_items
                if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up"]
    tu_item_ok = []
    for d, it in tu_items:
        qe = it.get("quarter_end")
        hq = it.get("hours_q")
        ok = (qe in quarter_end_strs and d == qe and it.get("rate") == OVERAGE_RATE_CENTS_PER_HOUR
              and _ok_int(hq) and hq >= 0 and _amt(it.get("amount")) * 4 == hq * OVERAGE_RATE_CENTS_PER_HOUR)
        tu_item_ok.append(ok)
    invs.append(("true-up invoices dated at quarter end with contract rate and exact amount",
                 _conj(_b(f) for f in tu_item_ok)))

    exprs = []
    for i in range(2):
        qe = quarter_end_strs[i]
        amts = [_amt(it.get("amount")) for _, it in tu_items if it.get("quarter_end") == qe]
        hrs = [_amt(it.get("hours_q")) for _, it in tu_items if it.get("quarter_end") == qe]
        exprs.append(_sumz(amts) == z3.IntVal(exp_tu_amount[i]))
        exprs.append(_sumz(hrs) == z3.IntVal(qover[i]))
    exprs.append(_sumz([_amt(it.get("amount")) for _, it in tu_items]) == z3.IntVal(sum(exp_tu_amount)))
    invs.append(("quarterly overage billed once, at computed hours and amount", _conj(exprs)))

    # ---- Recognition ----
    def line_key(ln):
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            return ("retainer", src.get("month"))
        if t == "true_up":
            return ("true_up", src.get("quarter_end"))
        if t == "reversal":
            tgt = rec_by_id.get(src.get("reverses"))
            if tgt is None:
                return None
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            if tsrc.get("type") == "retainer_fee":
                return ("retainer", tsrc.get("month"))
            if tsrc.get("type") == "true_up":
                return ("true_up", tsrc.get("quarter_end"))
            return None
        return None

    def src_of(ln):
        return ln.get("source") if isinstance(ln.get("source"), dict) else {}

    scope_ok = [src_of(ln).get("type") in ALLOWED_REC_TYPES for ln in rec]
    invs.append(("recognition sources limited to retainer fee, quarterly true-up and reversal",
                 _conj(_b(f) for f in scope_ok)))

    timing_ok = []
    for ln in rec:
        src = src_of(ln)
        t = src.get("type")
        if t == "retainer_fee":
            m = src.get("month")
            timing_ok.append(m in TERM_MONTHS and ln.get("period") == m)
        elif t == "true_up":
            qe = src.get("quarter_end")
            timing_ok.append(qe in quarter_end_strs and ln.get("period") == qe[:7])
        else:
            timing_ok.append(t == "reversal")
    invs.append(("recognition period is the month earned", _conj(_b(f) for f in timing_ok)))

    rev_count = Counter(src_of(ln).get("reverses") for ln in rec if src_of(ln).get("type") == "reversal")
    rev_ok = []
    for ln in rec:
        src = src_of(ln)
        if src.get("type") != "reversal":
            continue
        tgt = rec_by_id.get(src.get("reverses"))
        ok = (tgt is not None
              and src_of(tgt).get("type") in ("retainer_fee", "true_up")
              and rev_count[src.get("reverses")] == 1
              and _ok_int(ln.get("amount")) and _ok_int(tgt.get("amount"))
              and ln["amount"] == -tgt["amount"]
              and isinstance(src.get("reason"), str) and src["reason"].strip() != "")
        rev_ok.append(ok)
    invs.append(("reversals undo one earlier line exactly and state a reason", _conj(_b(f) for f in rev_ok)))

    net = {}
    for ln in rec:
        k = line_key(ln)
        if k is None:
            continue
        net[k] = net.get(k, 0) + _amt(ln.get("amount"))

    exprs = [z3.IntVal(net.get(("retainer", m), 0)) == z3.IntVal(RETAINER_FEE_CENTS if m in due else 0)
             for m in TERM_MONTHS]
    total_ret = sum(v for k, v in net.items() if k[0] == "retainer")
    exprs.append(z3.IntVal(total_ret) == z3.IntVal(RETAINER_FEE_CENTS * len(due)))
    invs.append(("retainer recognised once per due month at the fee", _conj(exprs)))

    exprs = []
    for i in range(2):
        exprs.append(z3.IntVal(net.get(("true_up", quarter_end_strs[i]), 0)) == z3.IntVal(exp_tu_amount[i]))
    total_tu = sum(v for k, v in net.items() if k[0] == "true_up")
    exprs.append(z3.IntVal(total_tu) == z3.IntVal(sum(exp_tu_amount)))
    invs.append(("quarterly overage recognised at computed amount in final month of quarter", _conj(exprs)))

    total_net = sum(net.values())
    invs.append(("recognised revenue does not exceed the transaction price",
                 z3.IntVal(total_net) <= z3.IntVal(RETAINER_FEE_CENTS * len(TERM_MONTHS) + sum(exp_tu_amount))))

    return {"invariants": invs, "unknown": unknown}
