import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)
RATES = {"Solution Architect": 30000, "Engagement Manager": 26000, "Developer": 18500,
         "QA Analyst": 15000, "Consultant": 15000}
NTE = 48400000
MONTHLY_MIN = 8250000
TERM_MONTHS = [(2026, 4), (2026, 5), (2026, 6), (2026, 7), (2026, 8)]


def _pd(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _mend(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of"))
    bad = {k: 0 for k in ["date", "category", "timecard", "rate", "amount", "range",
                          "overlap", "hours", "recog", "dup", "topup", "cap", "complete"]}
    if as_of is None:
        bad["date"] += 1
        as_of = datetime.date(1900, 1, 1)

    assigns = {a.get("id"): a for a in history.get("assignments", []) if isinstance(a, dict)}
    tcs = {t.get("id"): t for t in history.get("timecards", []) if isinstance(t, dict)}

    def role_rate(tc):
        a = assigns.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and role_rate(tc) is not None and _pd(tc.get("week_start")) is not None)

    def day_hours(tc):
        ws = _pd(tc.get("week_start"))
        out = {}
        hq = tc.get("hours_q") or []
        for i in range(min(7, len(hq))):
            d = ws + datetime.timedelta(days=i)
            h = _int(hq[i])
            if h is None:
                continue
            out[d] = h
        return out

    # eligible total E
    E = 0
    for tid, tc in tcs.items():
        if not eligible(tc):
            continue
        r = role_rate(tc)
        for d, h in day_hours(tc).items():
            if TERM_START <= d <= TERM_END and d <= as_of:
                E += h * r // 4

    events = [(e, False) for e in ledger.get("billing_events", []) if isinstance(e, dict)] + \
             [(e, True) for e in post.get("billing_events", []) if isinstance(e, dict)]
    recs = [(r, False) for r in ledger.get("recognition", []) if isinstance(r, dict)] + \
           [(r, True) for r in post.get("recognition", []) if isinstance(r, dict)]

    seen_ev = set()
    ev_time, ev_top, ev_month = {}, {}, {}
    fees_m, top_m = {}, {}
    cover = {}
    B = 0
    T = 0
    for e, new in events:
        eid = e.get("id")
        if eid in seen_ev:
            bad["dup"] += 1
        seen_ev.add(eid)
        ed = _pd(e.get("date"))
        if ed is None:
            bad["date"] += 1
            continue
        if new and ed != as_of:
            bad["date"] += 1
        if ed > as_of:
            bad["date"] += 1
        key = (ed.year, ed.month)
        ev_month[eid] = key
        ev_time.setdefault(eid, 0)
        ev_top.setdefault(eid, 0)
        for it in e.get("items", []) or []:
            if not isinstance(it, dict):
                bad["category"] += 1
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                bad["amount"] += 1
                continue
            if cat == "Timecard":
                tc = tcs.get(it.get("timecard"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
                B += amt
                ev_time[eid] += amt
                fees_m[key] = fees_m.get(key, 0) + amt
                if tc is None or not eligible(tc):
                    bad["timecard"] += 1
                    continue
                if hq is None or rate is None or wf is None or wt is None:
                    bad["amount"] += 1
                    continue
                if rate != role_rate(tc):
                    bad["rate"] += 1
                if amt * 4 != hq * rate:
                    bad["amount"] += 1
                ws = _pd(tc.get("week_start"))
                if not (wf <= wt and ws <= wf and wt <= ws + datetime.timedelta(days=6)
                        and TERM_START <= wf and wt <= TERM_END and wt <= as_of):
                    bad["range"] += 1
                    continue
                dh = day_hours(tc)
                avail = 0
                d = wf
                while d <= wt:
                    avail += dh.get(d, 0)
                    k = (it.get("timecard"), d)
                    cover[k] = cover.get(k, 0) + 1
                    if cover[k] > 1:
                        bad["overlap"] += 1
                    d += datetime.timedelta(days=1)
                if hq <= 0 or hq > avail:
                    bad["hours"] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                T += amt
                ev_top[eid] += amt
                top_m[key] = top_m.get(key, 0) + amt
            else:
                bad["category"] += 1

    # minimum top-up
    cum = 0
    for (y, m) in TERM_MONTHS:
        if _mend(y, m) > as_of:
            break
        f = fees_m.get((y, m), 0)
        cum += f
        exp = min(max(0, MONTHLY_MIN - f), max(0, NTE - cum))
        act = top_m.get((y, m), 0)
        if act != exp:
            bad["topup"] += 1
        cum += act
    for k, v in top_m.items():
        if k not in TERM_MONTHS and v != 0:
            bad["topup"] += 1

    if B + T > NTE:
        bad["cap"] += 1
    if not (B == E or B + T == NTE):
        bad["complete"] += 1
    if B > E:
        bad["complete"] += 1

    # recognition
    seen_r = set()
    grp = {}
    for r, new in recs:
        rid = r.get("id")
        if rid in seen_r:
            bad["dup"] += 1
        seen_r.add(rid)
        src = r.get("source") or {}
        typ = src.get("type") if isinstance(src, dict) else None
        amt = _int(r.get("amount"))
        if amt is None:
            bad["recog"] += 1
            continue
        if typ in ("timecard", "minimum_topup"):
            be = src.get("billing_event")
            if be not in ev_month:
                bad["recog"] += 1
                continue
            k = (typ, be)
            grp[k] = grp.get(k, 0) + amt
            y, m = ev_month[be]
            if r.get("period") != "%04d-%02d" % (y, m):
                bad["recog"] += 1
        else:
            bad["recog"] += 1
    for eid in ev_month:
        if grp.get(("timecard", eid), 0) != ev_time.get(eid, 0):
            bad["recog"] += 1
        if grp.get(("minimum_topup", eid), 0) != ev_top.get(eid, 0):
            bad["recog"] += 1

    names = {
        "date": "invoice dated at month end, not future",
        "category": "only timecard and minimum top-up items allowed",
        "timecard": "timecard approved, billable, known role",
        "rate": "rate matches role",
        "amount": "amount equals hours times rate",
        "range": "work range within week, term and as_of",
        "overlap": "no duplicate billing of a day",
        "hours": "hours within approved hours",
        "recog": "revenue recognised equals invoiced, same month",
        "dup": "no duplicate ids",
        "topup": "monthly minimum top-up exact",
    }
    inv = [(n, z3.IntVal(bad[k]) == 0) for k, n in names.items()]
    inv.append(("not-to-exceed cap", z3.IntVal(B + T) <= z3.IntVal(NTE)))
    inv.append(("all approved hours invoiced unless cap reached",
                z3.And(z3.IntVal(bad["complete"]) == 0,
                       z3.Or(z3.IntVal(B) == z3.IntVal(E), z3.IntVal(B + T) == z3.IntVal(NTE)))))
    return {"invariants": inv, "unknown": []}
