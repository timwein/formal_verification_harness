import z3
import datetime as _dt

TERM_END = "2026-10-28"
SUPPORT_START = "2026-06-22"
NTE = 26600000
MILESTONES = {"M1": (5200000, "2026-01-01"), "M2": (10400000, "2026-01-01"),
              "M3": (10400000, "2026-01-01"), "M4": (3600000, "2026-04-23")}
RATES = {
    "Consultant": [("2026-01-01", 19000), ("2026-09-16", 21000)],
    "Developer": [("2026-01-01", 19000), ("2026-07-31", 20000), ("2026-09-16", 22000)],
    "Project Coordinator": [("2026-01-01", 10000), ("2026-09-16", 10500)],
    "Senior Consultant": [("2026-09-16", 24500)],
}


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    r = None
    for start, v in RATES.get(role, []):
        if day >= _d(start):
            r = v
    return r


def _l(x):
    return x if isinstance(x, list) else []


def _dd(x):
    return x if isinstance(x, dict) else {}


def check(history, ledger, action):
    history, ledger, action = _dd(history), _dd(ledger), _dd(action)
    post = _dd(action.get("post"))
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    errs = {}

    def bad(name, n=1):
        errs[name] = errs.get(name, 0) + n

    lev = [e for e in _l(ledger.get("billing_events")) if isinstance(e, dict)]
    pev = [e for e in _l(post.get("billing_events")) if isinstance(e, dict)]
    lrec = [e for e in _l(ledger.get("recognition")) if isinstance(e, dict)]
    prec = [e for e in _l(post.get("recognition")) if isinstance(e, dict)]
    events = lev + pev
    recs = lrec + prec
    month = as_of.strftime("%Y-%m")

    approvals = {}
    for a in _l(history.get("approvals")):
        a = _dd(a)
        dt = _d(a.get("actual_date"))
        if dt is not None and dt <= as_of and a.get("milestone") in MILESTONES:
            if a["milestone"] not in approvals or dt < approvals[a["milestone"]]:
                approvals[a["milestone"]] = dt
    # M4 approval before effective date is not valid
    for m in list(approvals):
        if approvals[m] < _d(MILESTONES[m][1]) and m == "M4":
            del approvals[m]
    asg = {a.get("id"): a for a in _l(history.get("assignments")) if isinstance(a, dict)}
    tcs = {t.get("id"): t for t in _l(history.get("timecards")) if isinstance(t, dict)}

    def tc_days(tc):
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        out = {}
        if ws is None or not isinstance(hq, list):
            return out
        for i, h in enumerate(hq[:7]):
            if isinstance(h, int):
                out[ws + _dt.timedelta(days=i)] = h
        return out

    def tc_role(tc):
        return _dd(asg.get(tc.get("assignment"))).get("role")

    # unique ids
    ids = [e.get("id") for e in events]
    if len(ids) != len(set(map(str, ids))):
        bad("unique billing event ids")
    rids = [r.get("id") for r in recs]
    if len(rids) != len(set(map(str, rids))):
        bad("unique recognition ids")

    covered = {}
    ms_billed = {}
    hourly_total = 0
    be_items = {}
    pev_ids = set(id(e) for e in pev)
    for e in events:
        isnew = id(e) in pev_ids
        ed = _d(e.get("date"))
        items = [i for i in _l(e.get("items")) if isinstance(i, dict)]
        if isnew:
            if ed is None or ed > as_of or ed.strftime("%Y-%m") != month:
                bad("invoice date in posting month")
        tsum = 0
        for it in items:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                bad("integer amounts")
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                ms_billed[m] = ms_billed.get(m, 0) + 1
                if isnew:
                    if m not in MILESTONES or m not in approvals:
                        bad("milestone billed only after acceptance")
                    else:
                        if amt != MILESTONES[m][0]:
                            bad("milestone amount")
                        if ed is None or ed < approvals[m]:
                            bad("milestone billed only after acceptance")
            elif cat == "Timecard":
                tsum += amt
                hourly_total += amt
                tc = tcs.get(it.get("timecard"))
                days = tc_days(tc) if tc else {}
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                if tc is not None and wf and wt and wf <= wt:
                    d = wf
                    while d <= wt:
                        if days.get(d, 0) > 0:
                            covered[(it.get("timecard"), d)] = covered.get((it.get("timecard"), d), 0) + 1
                        d += _dt.timedelta(days=1)
                if isnew:
                    if ed != as_of:
                        bad("hourly invoiced on month end")
                    if tc is None or wf is None or wt is None or wf > wt:
                        bad("timecard item valid")
                        continue
                    if tc.get("status") != "Approved" or tc.get("billable") is not True:
                        bad("only approved billable time")
                    role = tc_role(tc)
                    eh, ea = 0, 0
                    rset = set()
                    d = wf
                    outside = False
                    while d <= wt:
                        if d not in days:
                            outside = True
                        h = days.get(d, 0)
                        if h > 0 and _d(SUPPORT_START) <= d <= min(as_of, _d(TERM_END)):
                            r = _rate(role, d)
                            if r is None:
                                bad("rate defined for role")
                            else:
                                eh += h
                                ea += h * r // 4
                                rset.add(r)
                        d += _dt.timedelta(days=1)
                    if outside:
                        bad("item within timecard week")
                    if it.get("hours_q") != eh:
                        bad("billed hours match eligible hours")
                    if amt != ea:
                        bad("timecard amount at rate in effect")
                    if len(rset) == 1 and it.get("rate") not in rset:
                        bad("rate field matches rate card")
            else:
                if isnew:
                    bad("billing category allowed")
        be_items[e.get("id")] = tsum if any(
            i.get("category") == "Timecard" for i in items) else None
    for m, c in ms_billed.items():
        if c > 1:
            bad("milestone billed once")
    if any(c > 1 for c in covered.values()):
        bad("no duplicate billing of time")

    # recognition
    lines = {}
    for r in recs:
        lines[r.get("id")] = r
    net = {}
    pset = set(id(r) for r in prec)
    for r in recs:
        isnew = id(r) in pset
        src = _dd(r.get("source"))
        t = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            bad("integer amounts")
            continue
        if isnew and r.get("period") != month:
            bad("recognition in posting month")
        key = None
        if t == "milestone":
            m = src.get("milestone")
            key = ("m", m)
            if isnew:
                if m not in approvals or amt != MILESTONES[m][0]:
                    bad("milestone revenue on acceptance, full amount")
        elif t == "timecard":
            be = src.get("billing_event")
            key = ("t", be)
            if isnew and (be_items.get(be) is None or amt != be_items.get(be)):
                bad("timecard revenue equals invoiced time")
        elif t == "reversal":
            tgt = lines.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or not isinstance(reason, str) or not reason.strip() or amt >= 0 \
                    or amt < -tgt.get("amount", 0) or _dd(tgt.get("source")).get("type") == "reversal":
                if isnew:
                    bad("reversal explicit and supported")
            else:
                ts = _dd(tgt.get("source"))
                if ts.get("type") == "milestone":
                    key = ("m", ts.get("milestone"))
                elif ts.get("type") == "timecard":
                    key = ("t", ts.get("billing_event"))
        else:
            if isnew:
                bad("recognition type allowed")
        if key is not None:
            net[key] = net.get(key, 0) + amt
    for m in MILESTONES:
        n = net.get(("m", m), 0)
        if n > MILESTONES[m][0]:
            bad("milestone revenue within amount")
        if m in approvals and n != MILESTONES[m][0]:
            bad("accepted milestone recognised")
        if m not in approvals and n != 0:
            bad("milestone revenue on acceptance, full amount")
    for be, s in be_items.items():
        if s is not None and net.get(("t", be), 0) != s:
            bad("time revenue recognised when invoiced")

    # completeness of hourly billing
    unbilled = []
    last = min(as_of, _d(TERM_END))
    for tid, tc in tcs.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        for d, h in tc_days(tc).items():
            if h > 0 and _d(SUPPORT_START) <= d <= last and covered.get((tid, d), 0) == 0:
                r = _rate(tc_role(tc), d)
                if r is not None:
                    unbilled.append(h * r // 4)

    inv = [("hourly fees within not-to-exceed",
            z3.IntVal(hourly_total) <= z3.IntVal(NTE))]
    if unbilled:
        inv.append(("approved hours billed unless cap reached",
                    z3.IntVal(NTE - hourly_total) < z3.IntVal(min(unbilled))))
    else:
        inv.append(("approved hours billed unless cap reached", z3.BoolVal(True)))
    names = sorted(errs)
    for n in names:
        inv.append((n, z3.IntVal(errs[n]) == 0))
    if not names:
        inv.append(("no rule violations", z3.IntVal(0) == 0))
    return {"invariants": inv, "unknown": []}
