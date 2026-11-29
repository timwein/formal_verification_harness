import z3
import datetime
import calendar

TERM_START = datetime.date(2025, 9, 15)
TERM_END = datetime.date(2026, 7, 13)
RATES = {"Engagement Manager": 32000, "Solution Architect": 29000,
         "Developer": 20500, "Senior Consultant": 19500, "QA Analyst": 13500}
NTE = 173900000
THRESH_Q = 4240 * 4


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _disc(rate):
    return (rate * 95 // 10000) * 100


def _month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _expected(h, rate, cum):
    full = max(0, min(h, THRESH_Q - cum))
    dh = h - full
    return full, dh, (full * rate + dh * _disc(rate)) // 4


def check(history, ledger, action):
    inv = []
    unknown = []
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    flags = {}

    def flag(name, ok):
        flags[name] = flags.get(name, True) and bool(ok)

    flag("as-of is a month end", _month_end(as_of))

    assigns = {}
    for a in history.get("assignments") or []:
        assigns.setdefault(a.get("id"), a)
    tcs = {}
    for t in history.get("timecards") or []:
        tcs.setdefault(t.get("id"), t)

    def role_rate(tcid):
        t = tcs.get(tcid)
        if not t:
            return None
        a = assigns.get(t.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    led_ev = list(ledger.get("billing_events") or [])
    new_ev = list(post.get("billing_events") or [])
    new_ids = set(id(e) for e in new_ev)
    events = led_ev + new_ev
    far = datetime.date(9999, 12, 31)
    order = sorted(range(len(events)),
                   key=lambda k: (_d(events[k].get("date")) or far, k))

    ids = [e.get("id") for e in events]
    flag("billing event ids unique", len(ids) == len(set(ids)) and all(ids))

    cum = 0
    total_amt = 0
    billed = set()
    ev_total = {}
    amt_exprs = []
    for k in order:
        e = events[k]
        ed = _d(e.get("date"))
        flag("invoice dated at month end on or before as-of",
             ed is not None and _month_end(ed) and as_of is not None and ed <= as_of)
        if id(e) in new_ids:
            flag("new invoice dated on as-of date", ed is not None and ed == as_of)
        et = 0
        items = e.get("items")
        if not isinstance(items, list):
            items = []
            flag("invoice items well formed", False)
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                flag("only timecard billing allowed", False)
                continue
            tcid = it.get("timecard")
            t = tcs.get(tcid)
            h = _i(it.get("hours_q"))
            r = _i(it.get("rate"))
            am = _i(it.get("amount"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            rr = role_rate(tcid)
            if t is None or h is None or r is None or am is None or wf is None or wt is None or rr is None or h < 0:
                flag("timecard item valid and traceable", False)
                continue
            flag("timecard approved and billable",
                 t.get("status") == "Approved" and t.get("billable") is True)
            ws = _d(t.get("week_start"))
            if ws is None or wf > wt:
                flag("work dates within timecard week", False)
                continue
            flag("work dates within timecard week",
                 wf >= ws and wt <= ws + datetime.timedelta(days=6))
            flag("work within term", wf >= TERM_START and wt <= TERM_END)
            flag("work not after invoice date", ed is not None and wt <= ed)
            hq = t.get("hours_q") or []
            s = 0
            dd = wf
            while dd <= wt:
                idx = (dd - ws).days
                if 0 <= idx < len(hq) and _i(hq[idx]) is not None:
                    s += hq[idx]
                key = (tcid, dd)
                flag("no hours billed twice", key not in billed)
                billed.add(key)
                dd += datetime.timedelta(days=1)
            flag("hours match timecard", s == h)
            full, dh, exp = _expected(h, rr, cum)
            if dh == 0:
                flag("rate matches rate card", r == rr)
            elif full == 0:
                flag("volume discount rate applied", r == _disc(rr))
            amt_exprs.append((am, exp))
            cum += h
            total_amt += am
            et += am
        ev_total[e.get("id")] = et

    inv.append(("amount equals hours at applicable rate",
                z3.And([z3.IntVal(a) == z3.IntVal(b) for a, b in amt_exprs])
                if amt_exprs else z3.BoolVal(True)))
    inv.append(("total invoiced within not-to-exceed",
                z3.IntVal(total_amt) <= z3.IntVal(NTE)))

    # recognition
    ledr = list(ledger.get("recognition") or [])
    newr = list(post.get("recognition") or [])
    lines = ledr + newr
    rids = [l.get("id") for l in lines]
    flag("recognition ids unique", len(rids) == len(set(rids)) and all(rids))
    by_id = {l.get("id"): l for l in lines}
    ev_dates = {e.get("id"): _d(e.get("date")) for e in events}
    rec_sum = {}
    total_rev = 0
    for l in lines:
        am = _i(l.get("amount"))
        src = l.get("source")
        if am is None or not isinstance(src, dict):
            flag("recognition line well formed", False)
            continue
        total_rev += am
        ty = src.get("type")
        if ty == "timecard":
            be = src.get("billing_event")
            if be not in ev_dates or ev_dates[be] is None:
                flag("recognition tied to an invoice", False)
                continue
            flag("recognition period equals invoice month",
                 l.get("period") == ev_dates[be].strftime("%Y-%m"))
            rec_sum[be] = rec_sum.get(be, 0) + am
        elif ty == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            ok = (tgt is not None and am < 0 and isinstance(reason, str) and reason.strip() != ""
                  and _i(tgt.get("amount")) is not None and -am <= tgt.get("amount"))
            flag("reversal explicit and supported", ok)
        else:
            flag("recognition type allowed on this contract", False)
    for l in newr:
        if as_of is not None:
            flag("new recognition in as-of month", l.get("period") == as_of.strftime("%Y-%m"))
        else:
            flag("new recognition in as-of month", False)
    ok_ev = True
    for be, tot in ev_total.items():
        if rec_sum.get(be, 0) != tot:
            ok_ev = False
    inv.append(("revenue equals invoiced amount per invoice (fees earned when invoiced)",
                z3.BoolVal(ok_ev)))
    inv.append(("cumulative revenue within billing and NTE",
                z3.And(z3.IntVal(total_rev) <= z3.IntVal(total_amt),
                       z3.IntVal(total_rev) <= z3.IntVal(NTE))))

    # omissions
    headroom = NTE - total_amt
    om = []
    if as_of is not None:
        for tcid, t in tcs.items():
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            rr = role_rate(tcid)
            ws = _d(t.get("week_start"))
            if rr is None or ws is None:
                continue
            for idx, hv in enumerate(t.get("hours_q") or []):
                if _i(hv) is None or hv <= 0:
                    continue
                dd = ws + datetime.timedelta(days=idx)
                if dd < TERM_START or dd > TERM_END or dd > as_of:
                    continue
                if (tcid, dd) in billed:
                    continue
                _, _, cost = _expected(hv, rr, cum)
                om.append(z3.IntVal(headroom) < z3.IntVal(cost))
    inv.append(("approved billable hours not omitted",
                z3.And(om) if om else z3.BoolVal(True)))

    for name, ok in flags.items():
        inv.append((name, z3.BoolVal(ok)))
    return {"invariants": inv, "unknown": unknown}
