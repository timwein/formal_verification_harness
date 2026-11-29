import z3
import datetime
import calendar

FEE = 1680000
INCL_Q = 320
CAP_Q = 160
RATE = 25000
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2026, 6, 30)
MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
QUARTERS = {"2026-03-31": ["2026-01", "2026-02", "2026-03"],
            "2026-06-30": ["2026-04", "2026-05", "2026-06"]}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _mend(m):
    y, mo = int(m[:4]), int(m[5:7])
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _sum(vals):
    return z3.Sum([z3.IntVal(v) for v in vals]) if vals else z3.IntVal(0)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    valid_months = [m for m in MONTHS if _mend(m) <= as_of]
    due_q = [q for q in QUARTERS if _d(q) <= as_of]

    # usage
    used = {m: 0 for m in MONTHS}
    for tc in history.get("timecards") or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q") or []
        if ws is None:
            continue
        for i, h in enumerate(hq[:7]):
            if not _isint(h):
                continue
            d = ws + datetime.timedelta(days=i)
            if d <= as_of and TERM_START <= d <= TERM_END:
                used[d.strftime("%Y-%m")] += h
    overage = {}
    carry = 0
    mo_over = {}
    for m in MONTHS:
        avail = INCL_Q + carry
        u = used[m]
        mo_over[m] = max(0, u - avail)
        carry = min(CAP_Q, max(0, avail - u))
    for q, ms in QUARTERS.items():
        overage[q] = sum(mo_over[m] for m in ms)

    inv = []
    ok_items = []
    ret_amts = {m: [] for m in MONTHS}
    tu_hours = {q: [] for q in QUARTERS}
    tu_amts = {q: [] for q in QUARTERS}
    bad_ret_date = []
    bad_tu = []
    ids = []
    for be in bes:
        ids.append(be.get("id"))
        bdate = _d(be.get("date"))
        for it in be.get("items") or []:
            if it.get("category") != "Miscellaneous Adjustment":
                ok_items.append(False)
                continue
            comp = it.get("component")
            amt = it.get("amount")
            if not _isint(amt):
                ok_items.append(False)
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in valid_months:
                    ok_items.append(False)
                    continue
                ok_items.append(True)
                ret_amts[m].append(amt)
                if bdate != _mend(m):
                    bad_ret_date.append(False)
            elif comp == "true_up":
                q = it.get("quarter_end")
                h = it.get("hours_q")
                r = it.get("rate")
                if q not in due_q or not _isint(h) or not _isint(r):
                    ok_items.append(False)
                    continue
                ok_items.append(True)
                tu_hours[q].append(h)
                tu_amts[q].append(amt)
                bad_tu.append(z3.And(z3.IntVal(r) == RATE,
                                     z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r)))
                if bdate != _d(q):
                    bad_tu.append(z3.BoolVal(False))
            else:
                ok_items.append(False)
    inv.append(("only allowed billing items in valid periods",
                z3.BoolVal(all(ok_items))))
    inv.append(("unique billing event ids",
                z3.BoolVal(len(ids) == len(set(ids)) and None not in ids)))
    inv.append(("retainer invoiced on month end", z3.BoolVal(not bad_ret_date)))
    for m in valid_months:
        inv.append(("retainer fee billed once " + m,
                    _sum(ret_amts[m]) == z3.IntVal(FEE)))
    for q in due_q:
        inv.append(("true-up hours " + q, _sum(tu_hours[q]) == z3.IntVal(overage[q])))
        inv.append(("true-up amount " + q,
                    _sum(tu_amts[q]) * 4 == z3.IntVal(overage[q] * RATE)))
    inv.append(("true-up item rate and arithmetic",
                z3.And(bad_tu) if bad_tu else z3.BoolVal(True)))

    # recognition
    rids = [r.get("id") for r in recs]
    inv.append(("unique recognition ids",
                z3.BoolVal(len(rids) == len(set(rids)) and None not in rids)))
    keyof = {}
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        if t == "retainer_fee":
            keyof[r.get("id")] = ("r", s.get("month"))
        elif t == "true_up":
            keyof[r.get("id")] = ("t", s.get("quarter_end"))
    net = {}
    ok = []
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        amt = r.get("amount")
        if not _isint(amt):
            ok.append(False)
            continue
        per = r.get("period")
        if t == "retainer_fee":
            m = s.get("month")
            if m not in valid_months or per != m:
                ok.append(False)
                continue
            net.setdefault(("r", m), []).append(amt)
        elif t == "true_up":
            q = s.get("quarter_end")
            if q not in due_q or per != QUARTERS[q][-1]:
                ok.append(False)
                continue
            net.setdefault(("t", q), []).append(amt)
        elif t == "reversal":
            tgt = keyof.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or amt >= 0 or not reason or not isinstance(reason, str):
                ok.append(False)
                continue
            net.setdefault(tgt, []).append(amt)
        else:
            ok.append(False)
    inv.append(("only allowed recognition lines", z3.BoolVal(all(ok))))
    for m in valid_months:
        inv.append(("retainer revenue " + m,
                    _sum(net.get(("r", m), [])) == z3.IntVal(FEE)))
    for q in due_q:
        inv.append(("true-up revenue " + q,
                    _sum(net.get(("t", q), [])) * 4 == z3.IntVal(overage[q] * RATE)))
    return {"invariants": inv, "unknown": []}
