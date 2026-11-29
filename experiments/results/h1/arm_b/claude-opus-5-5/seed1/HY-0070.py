import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Northlake Consulting Group / Harborview Regional Transit
# Subscription Billing Launch and Run Support (SOW dated 2026-02-24)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 3, 9)
TERM_END_ORIG = datetime.date(2026, 10, 23)
SUPPORT_START = datetime.date(2026, 7, 27)      # hourly support charged from here

CO1_EFF = datetime.date(2026, 6, 22)            # adds M5, fixed fee +26,000
CO2_EFF = datetime.date(2026, 9, 10)            # term to 2027-01-08, NTE 221,000
TERM_END_CO2 = datetime.date(2027, 1, 8)

FIXED_FEE_ORIG = 10800000
FIXED_FEE_CO1 = 10800000 + 2600000

NTE_ORIG = 17400000
NTE_CO2 = 22100000

# milestone -> (amount in cents, effective date of the milestone or None)
MILESTONES = {
    "M1": (1650000, None),
    "M2": (2500000, None),
    "M3": (3300000, None),
    "M4": (3350000, None),
    "M5": (2600000, CO1_EFF),
}

RATES = {
    "Engagement Manager": 26000,
    "Developer": 15500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
MAX_QUARTER_VALUE = max(RATES.values()) // 4

ALLOWED_RT_TYPES = ("milestone", "timecard", "reversal")

T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _iv(v):
    return z3.IntVal(v)


def _sum(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _b(c):
    return T if c else F


def _nte(d):
    return NTE_CO2 if d >= CO2_EFF else NTE_ORIG


def _term_end(d):
    return TERM_END_CO2 if d >= CO2_EFF else TERM_END_ORIG


def _fixed_fee(d):
    return FIXED_FEE_CO1 if d >= CO1_EFF else FIXED_FEE_ORIG


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs could be evaluated", F)], "unknown": []}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    inv = []
    unknown = []

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    term_end = _term_end(as_of)

    post = _dct(action.get("post"))
    raw_post_be = _lst(post.get("billing_events"))
    raw_post_rt = _lst(post.get("recognition"))
    inv.append(("post entries are well-formed records",
                _b(all(isinstance(e, dict) for e in raw_post_be + raw_post_rt))))
    post_be = [e for e in raw_post_be if isinstance(e, dict)]
    post_rt = [e for e in raw_post_rt if isinstance(e, dict)]
    led_be = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    led_rt = [e for e in _lst(ledger.get("recognition")) if isinstance(e, dict)]

    # ------------------------------------------------------------------ history
    approvals = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if not isinstance(m, str) or m not in MILESTONES or d is None or d > as_of:
            continue
        eff = MILESTONES[m][1]
        if eff is not None and d < eff:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    roles = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in roles:
            roles[a["id"]] = a.get("role")

    tcs = {}  # id -> dict(ws, elig[7], rate, ok)
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if not isinstance(tid, str) or tid in tcs:
            continue
        ws = _pd(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        role = roles.get(tc.get("assignment"))
        rate = RATES.get(role) if isinstance(role, str) else None
        hrs = tc.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7:
            hrs = [0] * 7
        ok = (tc.get("status") == "Approved" and tc.get("billable") is True
              and rate is not None)
        elig = []
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            h = _int(hrs[i])
            if ok and h is not None and h > 0 and SUPPORT_START <= d <= term_end and d <= as_of:
                elig.append(h)
            else:
                elig.append(0)
        tcs[tid] = {"ws": ws, "elig": elig, "rate": rate, "ok": ok}

    # ---------------------------------------------------------- billing events
    led_be_ids = set(e.get("id") for e in led_be if isinstance(e.get("id"), str))
    seen = set()
    for idx, be in enumerate(post_be):
        bid = be.get("id")
        name = str(bid) if isinstance(bid, str) else "#%d" % idx
        good_id = isinstance(bid, str) and bid not in led_be_ids and bid not in seen
        if isinstance(bid, str):
            seen.add(bid)
        inv.append(("billing event %s has a new unique id" % name, _b(good_id)))
        d = _pd(be.get("date"))
        inv.append(("billing event %s dated on the month-end invoice date" % name,
                    _b(d is not None and d == as_of and month_end)))
        inv.append(("billing event %s has items" % name,
                    _b(isinstance(be.get("items"), list) and len(be["items"]) > 0
                       and all(isinstance(i, dict) for i in be["items"]))))
        ev_date = d if d is not None else as_of
        for j, it in enumerate(_lst(be.get("items"))):
            if not isinstance(it, dict):
                continue
            iname = "%s item %d" % (name, j)
            cat = it.get("category")
            if cat == "Timecard":
                tid = it.get("timecard")
                info = tcs.get(tid) if isinstance(tid, str) else None
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                inv.append(("%s bills an approved billable timecard" % iname,
                            _b(info is not None and info["ok"])))
                if info is not None and rate is not None and info["rate"] is not None:
                    inv.append(("%s rate equals role rate" % iname,
                                _iv(rate) == _iv(info["rate"])))
                else:
                    inv.append(("%s rate equals role rate" % iname, F))
                rng_ok = (info is not None and wf is not None and wt is not None
                          and info["ws"] <= wf <= wt <= info["ws"] + datetime.timedelta(days=6)
                          and wf >= SUPPORT_START and wt <= term_end and wt <= as_of
                          and wt <= ev_date)
                inv.append(("%s work dates within support phase, term and timecard week" % iname,
                            _b(rng_ok)))
                if hq is not None and rate is not None and amt is not None:
                    inv.append(("%s amount equals hours times rate" % iname,
                                z3.And(_iv(hq) > 0, _iv(amt) * 4 == _iv(hq) * _iv(rate))))
                    if rng_ok:
                        a = (wf - info["ws"]).days
                        b = (wt - info["ws"]).days
                        inv.append(("%s hours not more than eligible hours in range" % iname,
                                    _iv(hq) <= _sum(info["elig"][a:b + 1])))
                else:
                    inv.append(("%s amount equals hours times rate" % iname, F))
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = _int(it.get("amount"))
                if isinstance(m, str) and m in MILESTONES and amt is not None:
                    mamt, eff = MILESTONES[m]
                    inv.append(("%s milestone %s in effect at invoice date" % (iname, m),
                                _b(eff is None or ev_date >= eff)))
                    inv.append(("%s milestone %s accepted in writing before invoicing" % (iname, m),
                                _b(m in approvals and approvals[m] <= ev_date)))
                    inv.append(("%s milestone %s amount" % (iname, m), _iv(amt) == _iv(mamt)))
                else:
                    inv.append(("%s is a contract milestone with an amount" % iname, F))
            else:
                inv.append(("%s category allowed by contract (no adjustments)" % iname, F))

    all_be = led_be + post_be

    # cumulative milestone billing
    for m, (mamt, _eff) in MILESTONES.items():
        amts = []
        for be in all_be:
            for it in _lst(be.get("items")):
                if isinstance(it, dict) and it.get("category") == "Milestone" and it.get("milestone") == m:
                    amts.append(_int(it.get("amount")))
        target = mamt if m in approvals else 0
        inv.append(("milestone %s billed exactly once when accepted, never otherwise" % m,
                    _sum(amts) == _iv(target)))

    # timecard hours: no duplicates / no overbilling (interval feasibility)
    tc_items = {}
    tsum = {}
    for be in all_be:
        bid = be.get("id")
        for it in _lst(be.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            amt = _int(it.get("amount"))
            if isinstance(bid, str):
                tsum.setdefault(bid, []).append(amt)
            tid = it.get("timecard")
            hq = _int(it.get("hours_q"))
            if not isinstance(tid, str) or hq is None:
                continue
            info = tcs.get(tid)
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            if info is None or wf is None or wt is None:
                tc_items.setdefault(tid, []).append((None, None, hq))
                continue
            a = (wf - info["ws"]).days
            b = (wt - info["ws"]).days
            if a < 0 or b > 6 or a > b:
                tc_items.setdefault(tid, []).append((None, None, hq))
            else:
                tc_items.setdefault(tid, []).append((a, b, hq))
    for tid, items in tc_items.items():
        info = tcs.get(tid)
        bad = [h for (a, b, h) in items if a is None]
        good = [(a, b, h) for (a, b, h) in items if a is not None]
        conds = []
        if bad:
            conds.append(_sum(bad) == _iv(0))
        elig = info["elig"] if info is not None else [0] * 7
        for a in range(7):
            for b in range(a, 7):
                inside = [h for (x, y, h) in good if x >= a and y <= b]
                if inside:
                    conds.append(_sum(inside) <= _sum(elig[a:b + 1]))
        if conds:
            inv.append(("timecard %s hours billed at most once and only eligible hours" % tid,
                        z3.And(conds)))

    # not-to-exceed, cumulatively at each invoice date
    def be_date(be):
        d = _pd(be.get("date"))
        return d if d is not None else as_of
    ordered = sorted(range(len(all_be)), key=lambda i: (be_date(all_be[i]), i))
    running = []
    nte_conds = []
    for i in ordered:
        be = all_be[i]
        for it in _lst(be.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                running.append(_int(it.get("amount")))
        nte_conds.append(_sum(running) <= _iv(_nte(be_date(be))))
    inv.append(("hourly fees within not-to-exceed in effect at each invoice",
                z3.And(nte_conds) if nte_conds else T))
    billed_hourly = list(running)

    # completeness of hourly invoicing
    elig_value = 0
    for tid, info in tcs.items():
        if info["rate"] is not None:
            elig_value += sum(info["elig"]) * info["rate"] // 4
    billed_expr = _sum(billed_hourly)
    nte_now = _nte(as_of)
    inv.append(("all approved billable support hours through month end invoiced (up to NTE)",
                z3.Or(billed_expr == _iv(elig_value),
                      z3.And(billed_expr < _iv(elig_value),
                             _iv(nte_now) - billed_expr < _iv(MAX_QUARTER_VALUE)))))

    # ------------------------------------------------------------- recognition
    all_rt = led_rt + post_rt
    led_rt_ids = set(r.get("id") for r in led_rt if isinstance(r.get("id"), str))
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r
    be_by_id = {}
    for be in all_be:
        bid = be.get("id")
        if isinstance(bid, str) and bid not in be_by_id:
            be_by_id[bid] = be

    def key_of(r, depth=0):
        src = _dct(r.get("source"))
        t = src.get("type")
        if t == "milestone":
            return ("M", src.get("milestone"))
        if t == "timecard":
            return ("T", src.get("billing_event"))
        if t == "reversal" and depth < 10:
            o = by_id.get(src.get("reverses"))
            if o is not None and o is not r:
                return key_of(o, depth + 1)
            return ("X", "bad-reversal")
        return ("X", str(t))

    reversed_targets = {}
    for r in all_rt:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            if isinstance(tgt, str):
                reversed_targets[tgt] = reversed_targets.get(tgt, 0) + 1

    seen = set()
    prior_ids = set(led_rt_ids)
    for idx, r in enumerate(post_rt):
        rid = r.get("id")
        name = str(rid) if isinstance(rid, str) else "#%d" % idx
        good_id = isinstance(rid, str) and rid not in led_rt_ids and rid not in seen
        if isinstance(rid, str):
            seen.add(rid)
        inv.append(("recognition %s has a new unique id" % name, _b(good_id)))
        inv.append(("recognition %s is in the action's month" % name,
                    _b(r.get("period") == period)))
        amt = _int(r.get("amount"))
        src = _dct(r.get("source"))
        t = src.get("type")
        if amt is None:
            inv.append(("recognition %s has an integer amount" % name, F))
        elif t == "milestone":
            m = src.get("milestone")
            if isinstance(m, str) and m in MILESTONES:
                inv.append(("recognition %s milestone %s accepted by month end" % (name, m),
                            _b(m in approvals)))
                inv.append(("recognition %s milestone %s amount" % (name, m),
                            _iv(amt) == _iv(MILESTONES[m][0])))
            else:
                inv.append(("recognition %s refers to a contract milestone" % name, F))
        elif t == "timecard":
            bid = src.get("billing_event")
            be = be_by_id.get(bid) if isinstance(bid, str) else None
            if be is not None and be_date(be) <= as_of and bid in tsum:
                inv.append(("recognition %s equals time invoiced on %s" % (name, bid),
                            z3.And(_iv(amt) > 0, _iv(amt) == _sum(tsum[bid]))))
            else:
                inv.append(("recognition %s refers to an invoice with time items" % name, F))
        elif t == "reversal":
            tgt = src.get("reverses")
            o = by_id.get(tgt) if isinstance(tgt, str) else None
            reason = src.get("reason")
            valid = (o is not None and o is not r and tgt in prior_ids
                     and _dct(o.get("source")).get("type") != "reversal"
                     and reversed_targets.get(tgt, 0) == 1
                     and isinstance(reason, str) and reason.strip() != "")
            oamt = _int(o.get("amount")) if o is not None else None
            if valid and oamt is not None:
                inv.append(("recognition %s explicitly reverses %s in full" % (name, tgt),
                            _iv(amt) == -_iv(oamt)))
            else:
                inv.append(("recognition %s is a supported reversal of an earlier line" % name, F))
        else:
            inv.append(("recognition %s source type allowed by contract" % name, F))
        if isinstance(rid, str):
            prior_ids.add(rid)

    net = {}
    for r in all_rt:
        net.setdefault(key_of(r), []).append(_int(r.get("amount")))

    for m, (mamt, _eff) in MILESTONES.items():
        target = mamt if m in approvals else 0
        inv.append(("milestone %s revenue recognised exactly when accepted" % m,
                    _sum(net.get(("M", m), [])) == _iv(target)))
    for bid, be in be_by_id.items():
        if be_date(be) > as_of:
            continue
        target = tsum.get(bid, [])
        inv.append(("revenue for time on invoice %s equals amount invoiced" % bid,
                    _sum(net.get(("T", bid), [])) == _sum(target)))
    for k, v in net.items():
        if k[0] == "T" and k[1] not in be_by_id:
            inv.append(("no revenue for unknown invoice %s" % str(k[1]), _sum(v) == _iv(0)))

    total_rev = _sum([_int(r.get("amount")) for r in all_rt])
    inv.append(("cumulative revenue within transaction price",
                total_rev <= _iv(_fixed_fee(as_of)) + _sum(billed_hourly)))

    return {"invariants": inv, "unknown": unknown}
