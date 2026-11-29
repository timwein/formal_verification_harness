import z3
import datetime as _dt

SUPPORT_START = _dt.date(2026, 8, 31)
TERM_END = _dt.date(2027, 1, 1)
MILESTONES = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
RATES = {"Consultant": 16500, "Project Coordinator": 11000}
NTE = 31200000
FIXED_FEE = 30900000


def _d(s):
    return _dt.date.fromisoformat(s)


def _I(x):
    return z3.IntVal(int(x))


def _eq(a, b):
    return _I(a) == _I(b)


def _le(a, b):
    return _I(a) <= _I(b)


def _B(f):
    return z3.BoolVal(bool(f))


def _and(lst):
    return z3.And(*(list(lst) + [z3.BoolVal(True)]))


def _month_end(d):
    n = _dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return n - _dt.timedelta(days=1)


def check(history, ledger, action):
    inv = {}
    names = ["categories allowed", "milestone invoice", "milestone revenue",
             "hourly invoice valid", "hourly invoice complete", "not-to-exceed",
             "hourly revenue", "reversals supported", "recognition timing and sources",
             "unique ids", "cumulative revenue cap", "invoice dates"]
    for n in names:
        inv[n] = []

    def add(n, e):
        inv[n].append(e)

    try:
        as_of = _d(action["as_of"])
    except Exception:
        return {"invariants": [("as_of valid", z3.BoolVal(False))], "unknown": []}
    aom = as_of.strftime("%Y-%m")
    post = action.get("post") or {}
    led_be = list((ledger or {}).get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    led_rc = list((ledger or {}).get("recognition") or [])
    new_rc = list(post.get("recognition") or [])
    events = [(e, False) for e in led_be] + [(e, True) for e in new_be]
    recs = [(r, False) for r in led_rc] + [(r, True) for r in new_rc]

    approvals = {}
    for a in (history or {}).get("approvals") or []:
        try:
            dd = _d(a["actual_date"])
            if dd <= as_of:
                m = a["milestone"]
                if m not in approvals or dd < approvals[m]:
                    approvals[m] = dd
        except Exception:
            pass
    assign = {}
    for a in (history or {}).get("assignments") or []:
        try:
            assign[a["id"]] = a["role"]
        except Exception:
            pass
    cards = {}
    for c in (history or {}).get("timecards") or []:
        try:
            cards[c["id"]] = c
        except Exception:
            pass

    # ids
    for lst, key in ((events, "id"), (recs, "id")):
        seen = set()
        for x, _n in lst:
            i = x.get(key) if isinstance(x, dict) else None
            add("unique ids", _B(i is not None and i not in seen))
            seen.add(i)

    # ---- billing events
    ms_billed = {}
    cover = {}
    hourly_total = 0
    be_info = {}  # id -> (date, sum of timecard items)
    for e, isnew in events:
        try:
            ed = _d(e["date"])
            items = e.get("items") or []
        except Exception:
            add("invoice dates", z3.BoolVal(False))
            continue
        add("invoice dates", _B(ed <= as_of and ed <= TERM_END))
        if isnew:
            add("invoice dates", _B(ed.strftime("%Y-%m") == aom))
        tc_sum = 0
        has_tc = False
        for it in items:
            try:
                cat = it.get("category")
                if cat == "Milestone":
                    m = it["milestone"]
                    amt = int(it["amount"])
                    ms_billed[m] = ms_billed.get(m, 0) + 1
                    if m not in MILESTONES:
                        add("milestone invoice", z3.BoolVal(False))
                        continue
                    add("milestone invoice", _eq(amt, MILESTONES[m]))
                    add("milestone invoice", _B(m in approvals and approvals[m] <= ed))
                elif cat == "Timecard":
                    has_tc = True
                    amt = int(it["amount"])
                    hq = int(it["hours_q"])
                    rate = int(it["rate"])
                    tc_sum += amt
                    hourly_total += amt
                    c = cards.get(it["timecard"])
                    if c is None:
                        add("hourly invoice valid", z3.BoolVal(False))
                        continue
                    role = assign.get(c["assignment"])
                    rr = RATES.get(role)
                    add("hourly invoice valid", _B(rr is not None))
                    if rr is None:
                        continue
                    wf = _d(it["work_from"])
                    wt = _d(it["work_to"])
                    ws = _d(c["week_start"])
                    add("hourly invoice valid", _B(c.get("status") == "Approved" and c.get("billable") is True))
                    add("hourly invoice valid", _B(wf <= wt and wf >= ws and wt <= ws + _dt.timedelta(days=6)))
                    add("hourly invoice valid", _B(wf >= SUPPORT_START and wt <= ed and wt <= TERM_END))
                    tot = 0
                    d = wf
                    while d <= wt and (d - wf).days < 8:
                        idx = (d - ws).days
                        if 0 <= idx < 7:
                            tot += int(c["hours_q"][idx])
                        cover[(it["timecard"], d)] = cover.get((it["timecard"], d), 0) + 1
                        d += _dt.timedelta(days=1)
                    add("hourly invoice valid", _eq(hq, tot))
                    add("hourly invoice valid", _eq(rate, rr))
                    add("hourly invoice valid", _eq(hq * rate, 4 * amt))
                else:
                    add("categories allowed", z3.BoolVal(False))
            except Exception:
                add("categories allowed", z3.BoolVal(False))
        be_info[e.get("id")] = (ed, tc_sum, has_tc)
    for m, n in ms_billed.items():
        add("milestone invoice", _le(n, 1))
    for k, n in cover.items():
        add("hourly invoice valid", _le(n, 1))
    add("not-to-exceed", _le(hourly_total, NTE))

    # ---- completeness of hourly invoicing
    elig_total = 0
    elig_days = []
    for cid, c in cards.items():
        try:
            ws = _d(c["week_start"])
            if ws > as_of or c.get("status") != "Approved" or c.get("billable") is not True:
                continue
            rr = RATES.get(assign.get(c["assignment"]))
            if rr is None:
                continue
            for i in range(7):
                d = ws + _dt.timedelta(days=i)
                h = int(c["hours_q"][i])
                if SUPPORT_START <= d <= as_of and d <= TERM_END and h > 0:
                    elig_total += h * rr // 4
                    elig_days.append((cid, d))
        except Exception:
            pass
    if elig_total <= NTE:
        for k in elig_days:
            add("hourly invoice complete", _B(cover.get(k, 0) >= 1))

    # ---- recognition
    line_by_id = {}
    for r, _n in recs:
        try:
            line_by_id[r["id"]] = r
        except Exception:
            pass

    def key_of(r):
        s = r["source"]
        t = s["type"]
        if t == "reversal":
            tgt = line_by_id.get(s["reverses"])
            if tgt is None:
                return None
            return key_of(tgt) if tgt["source"]["type"] != "reversal" else None
        if t == "milestone":
            return ("milestone", s["milestone"])
        if t == "timecard":
            return ("timecard", s["billing_event"])
        return ("other", t)

    net = {}
    total_net = 0
    for r, isnew in recs:
        try:
            amt = int(r["amount"])
            s = r["source"]
            t = s["type"]
            total_net += amt
            if isnew:
                add("recognition timing and sources", _B(r["period"] == aom))
            if t not in ("milestone", "timecard", "reversal"):
                add("recognition timing and sources", z3.BoolVal(False))
                continue
            if t == "reversal":
                tgt = line_by_id.get(s.get("reverses"))
                add("reversals supported", _B(tgt is not None and tgt["source"]["type"] != "reversal"))
                add("reversals supported", _B(isinstance(s.get("reason"), str) and s.get("reason").strip() != ""))
                add("reversals supported", _B(amt < 0))
                if tgt is not None:
                    add("reversals supported", _B(tgt["period"] <= r["period"]))
            else:
                add("recognition timing and sources", _B(amt > 0))
            k = key_of(r)
            if k is None:
                add("reversals supported", z3.BoolVal(False))
                continue
            net[k] = net.get(k, 0) + amt
            if t == "milestone":
                m = s["milestone"]
                ok = m in MILESTONES and m in approvals and r["period"] >= approvals[m].strftime("%Y-%m")
                add("milestone revenue", _B(ok))
            if t == "timecard":
                info = be_info.get(s["billing_event"])
                add("hourly revenue", _B(info is not None and info[2]))
                if info is not None:
                    add("hourly revenue", _B(r["period"] == info[0].strftime("%Y-%m")))
        except Exception:
            add("recognition timing and sources", z3.BoolVal(False))

    for m, amt in MILESTONES.items():
        got = net.get(("milestone", m), 0)
        want = amt if m in approvals else 0
        add("milestone revenue", _eq(got, want))
    for k in list(net.keys()):
        if k[0] == "milestone" and k[1] not in MILESTONES:
            add("milestone revenue", z3.BoolVal(False))
    for bid, (ed, s, has) in be_info.items():
        if has:
            add("hourly revenue", _eq(net.get(("timecard", bid), 0), s))
    for k, v in net.items():
        if k[0] == "timecard" and (k[1] not in be_info or not be_info[k[1]][2]):
            add("hourly revenue", z3.BoolVal(False))
    add("cumulative revenue cap", _le(total_net, FIXED_FEE + NTE))
    add("cumulative revenue cap", _B(total_net >= 0))
    hr = sum(v for k, v in net.items() if k[0] == "timecard")
    add("not-to-exceed", _le(hr, NTE))

    return {"invariants": [(n, _and(inv[n])) for n in names], "unknown": []}
