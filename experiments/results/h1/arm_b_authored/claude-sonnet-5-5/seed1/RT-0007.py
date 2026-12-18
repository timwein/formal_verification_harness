import z3
import datetime
import calendar

RETAINER = 1680000
INCLUDED_Q = 320
CAP_Q = 160
RATE = 25000
MONTHS = ["2026-%02d" % m for m in range(1, 7)]
QUARTERS = {"2026-03-31": ["2026-01", "2026-02", "2026-03"],
            "2026-06-30": ["2026-04", "2026-05", "2026-06"]}


def _mend(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def _i(x):
    return z3.IntVal(int(x))


def _num(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    inv = []
    ok_struct = True
    # billing
    ret_items = {}
    tu_items = {}
    bad_items = 0
    bad_dates = 0
    ids = []
    for ev in bes:
        ids.append(ev.get("id"))
        d = str(ev.get("date", ""))
        if d > as_of:
            bad_dates += 1
        for it in ev.get("items") or []:
            cat = it.get("category")
            comp = it.get("component")
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                m = it.get("month")
                if m not in MONTHS:
                    bad_items += 1
                    continue
                if d != _mend(m):
                    bad_dates += 1
                ret_items.setdefault(m, []).append(_num(it.get("amount")))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                q = it.get("quarter_end")
                if q not in QUARTERS:
                    bad_items += 1
                    continue
                if d != q:
                    bad_dates += 1
                h = _num(it.get("hours_q"))
                r = _num(it.get("rate"))
                a = _num(it.get("amount"))
                if r != RATE or a * 4 != h * r:
                    bad_items += 1
                tu_items.setdefault(q, []).append(h)
            else:
                bad_items += 1
    # usage
    used = {m: 0 for m in MONTHS}
    tcs = history.get("timecards") or []
    for tc in tcs:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        try:
            ws = datetime.date.fromisoformat(tc.get("week_start"))
        except Exception:
            continue
        hq = tc.get("hours_q") or []
        for k in range(min(7, len(hq))):
            day = ws + datetime.timedelta(days=k)
            if day.isoformat() > as_of:
                continue
            ym = day.isoformat()[:7]
            if ym in used:
                used[ym] += _num(hq[k])
    over = {}
    cf = 0
    for m in MONTHS:
        avail = INCLUDED_Q + cf
        over[m] = max(0, used[m] - avail)
        cf = min(CAP_Q, max(0, avail - used[m]))
    qover = {q: sum(over[m] for m in ms) for q, ms in QUARTERS.items()}

    # recognition
    lines = {}
    for r in recs:
        lines[r.get("id")] = r
    rec_ret = {}
    rec_tu = {}
    bad_rec = 0
    bad_period = 0
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        a = _num(r.get("amount"))
        p = r.get("period")
        if t == "retainer_fee":
            m = s.get("month")
            if m not in MONTHS or a < 0:
                bad_rec += 1
                continue
            if p != m:
                bad_period += 1
            rec_ret[m] = rec_ret.get(m, 0) + a
        elif t == "true_up":
            q = s.get("quarter_end")
            if q not in QUARTERS or a < 0:
                bad_rec += 1
                continue
            if p != QUARTERS[q][-1]:
                bad_period += 1
            rec_tu[q] = rec_tu.get(q, 0) + a
        elif t == "reversal":
            tgt = lines.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or a >= 0 or not reason or not isinstance(reason, str):
                bad_rec += 1
                continue
            ts = tgt.get("source") or {}
            if ts.get("type") == "retainer_fee" and ts.get("month") in MONTHS:
                rec_ret[ts["month"]] = rec_ret.get(ts["month"], 0) + a
            elif ts.get("type") == "true_up" and ts.get("quarter_end") in QUARTERS:
                rec_tu[ts["quarter_end"]] = rec_tu.get(ts["quarter_end"], 0) + a
            else:
                bad_rec += 1
        else:
            bad_rec += 1
    # period of any line must not be after as_of
    for r in recs:
        if str(r.get("period", "")) > as_of[:7]:
            bad_period += 1

    # invariants
    conds = []
    for m in MONTHS:
        due = _mend(m) <= as_of
        lst = ret_items.get(m, [])
        conds.append(z3.And(_i(len(lst)) == _i(1 if due else 0),
                            _i(sum(lst)) == _i(RETAINER if due else 0)))
    inv.append(("retainer billed once per month at fee", z3.And(*conds)))
    conds = []
    for m in MONTHS:
        due = _mend(m) <= as_of
        conds.append(_i(rec_ret.get(m, 0)) == _i(RETAINER if due else 0))
    inv.append(("retainer revenue earned in its month", z3.And(*conds)))

    conds = []
    for q in QUARTERS:
        due = q <= as_of
        lst = tu_items.get(q, [])
        exp = qover[q] if due else 0
        conds.append(z3.And(_i(sum(lst)) == _i(exp),
                            _i(1 if len(lst) <= 1 else 0) == _i(1)))
    inv.append(("true-up hours equal quarterly overage", z3.And(*conds)))
    conds = []
    for q in QUARTERS:
        due = q <= as_of
        exp = qover[q] * RATE // 4 if due else 0
        conds.append(_i(rec_tu.get(q, 0)) == _i(exp))
    inv.append(("true-up revenue equals overage amount", z3.And(*conds)))

    inv.append(("only allowed billing items", _i(bad_items) == _i(0)))
    inv.append(("billing dates correct", _i(bad_dates) == _i(0)))
    inv.append(("only allowed recognition lines", _i(bad_rec) == _i(0)))
    inv.append(("recognition periods correct", _i(bad_period) == _i(0)))
    ev_ids = [x for x in ids]
    rc_ids = [r.get("id") for r in recs]
    dup = (len(ev_ids) - len(set(map(str, ev_ids)))) + (len(rc_ids) - len(set(map(str, rc_ids))))
    inv.append(("no duplicate ids", _i(dup) == _i(0)))
    return {"invariants": inv, "unknown": []}
