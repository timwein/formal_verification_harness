import z3
import datetime
import calendar

# ---- Contract constants (Statement of Work, Legacy Data Remediation) ----
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES_CENTS = {"Engagement Manager": 31500, "Consultant": 19000}  # $315, $190 per hour
NTE_CENTS = 26600000  # $266,000 not-to-exceed for hourly fees; no signed Change Order recorded raising it
ALLOWED_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION = {"timecard", "reversal"}
ELIGIBLE_STATUS = "Approved"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        return int(x)
    except Exception:
        return None


def _AND(lst):
    lst = list(lst) + [z3.BoolVal(True)]
    return z3.And(lst)


def _S(lst):
    if not lst:
        return z3.IntVal(0)
    return z3.Sum(lst)


def _hours_in(tc, d1, d2):
    """Sum of timecard hours on days in [d1, d2]; None if malformed."""
    wk = _d(tc.get("week_start"))
    hq = tc.get("hours_q")
    if wk is None or not isinstance(hq, list) or len(hq) != 7 or d1 is None or d2 is None:
        return None
    total = 0
    for i, h in enumerate(hq):
        hi = _int(h)
        if hi is None:
            return None
        day = wk + datetime.timedelta(days=i)
        if d1 <= day <= d2:
            total += hi
    return total


def _all_hours(tc):
    hq = tc.get("hours_q")
    if not isinstance(hq, list) or len(hq) != 7:
        return None
    out = []
    for h in hq:
        hi = _int(h)
        if hi is None:
            return None
        out.append(hi)
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    inv = []
    unk = []

    as_of = _d(action.get("as_of"))
    post = action.get("post") or {}
    post_be = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    post_rt = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    led_be = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    led_rt = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]

    tcs = {}
    for t in history.get("timecards") or []:
        if isinstance(t, dict):
            tcs[t.get("id")] = t
    asg = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict):
            asg[a.get("id")] = a

    all_be = led_be + post_be
    all_rt = led_rt + post_rt
    be_by_id = {}
    for e in all_be:
        be_by_id.setdefault(e.get("id"), e)
    rt_by_id = {}
    for r in all_rt:
        rt_by_id.setdefault(r.get("id"), r)

    # ---- Billing event structure ----
    if as_of is None:
        inv.append(("as_of is a valid date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unk}

    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("as_of is a calendar month end",
                z3.BoolVal(as_of.day == last_day)))

    ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique",
                z3.BoolVal(len(ids) == len(set(ids)))))

    for idx, ev in enumerate(post_be):
        evd = _d(ev.get("date"))
        inv.append((f"billing event {ev.get('id')} dated on as_of month end",
                    z3.BoolVal(evd == as_of)))
        for jdx, it in enumerate(ev.get("items") or []):
            if not isinstance(it, dict):
                inv.append((f"billing item {ev.get('id')}.{jdx} well formed", z3.BoolVal(False)))
                continue
            cat = it.get("category")
            if cat not in ALLOWED_CATEGORIES:
                inv.append((f"billing item {ev.get('id')}.{jdx} category {cat} authorised under SOW",
                            z3.BoolVal(False)))
                continue
            tcid = it.get("timecard")
            tc = tcs.get(tcid)
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            label = f"timecard item {ev.get('id')}.{jdx} ({tcid})"
            if tc is None or wf is None or wt is None or hq is None or rate is None or amt is None:
                inv.append((f"{label} well formed and timecard exists", z3.BoolVal(False)))
                continue
            a = asg.get(tc.get("assignment"))
            role = a.get("role") if a else None
            r = RATES_CENTS.get(role)
            a_start = _d(a.get("start_date")) if a else None
            a_end = _d(a.get("end_date")) if a else None
            wk = _d(tc.get("week_start"))
            exp_h = _hours_in(tc, wf, wt)

            status_ok = (tc.get("status") == ELIGIBLE_STATUS and tc.get("billable") is True)
            inv.append((f"{label} approved and billable", z3.BoolVal(status_ok)))

            rate_ok = (r is not None and rate == r)
            inv.append((f"{label} rate matches role", z3.BoolVal(rate_ok)))

            if exp_h is None:
                inv.append((f"{label} hours match timecard for work range", z3.BoolVal(False)))
            else:
                inv.append((f"{label} hours match timecard for work range",
                            z3.IntVal(hq) == z3.IntVal(exp_h)))

            in_window = (
                wf <= wt and wf >= TERM_START and wt <= TERM_END and wt <= as_of
                and wk is not None and wk <= wf and wt <= wk + datetime.timedelta(days=6)
                and a_start is not None and a_end is not None
                and a_start <= wf and wt <= a_end
            )
            inv.append((f"{label} work range within term, assignment, week and as_of",
                        z3.BoolVal(in_window)))

            if r is not None and (hq * rate) % 4 == 0:
                exp_amt = (hq * rate) // 4
                inv.append((f"{label} amount equals hours times rate",
                            z3.IntVal(amt) == z3.IntVal(exp_amt)))
            else:
                inv.append((f"{label} amount equals hours times rate", z3.BoolVal(False)))

    # ---- Each timecard billed at most once across ledger and post ----
    billed_count = {}
    for e in all_be:
        for it in e.get("items") or []:
            if isinstance(it, dict) and it.get("category") == "Timecard":
                billed_count[it.get("timecard")] = billed_count.get(it.get("timecard"), 0) + 1
    for tcid in {it.get("timecard") for e in post_be for it in (e.get("items") or [])
                 if isinstance(it, dict) and it.get("category") == "Timecard"}:
        inv.append((f"timecard {tcid} billed at most once",
                    z3.IntVal(billed_count.get(tcid, 0)) <= z3.IntVal(1)))

    # ---- Hourly fee total within not-to-exceed ----
    billed_amounts = []
    for e in all_be:
        for it in e.get("items") or []:
            if isinstance(it, dict) and it.get("category") == "Timecard":
                v = _int(it.get("amount"))
                billed_amounts.append(z3.IntVal(v if v is not None else 0))
    total_billed = _S(billed_amounts)
    inv.append(("hourly fees within not-to-exceed amount",
                total_billed <= z3.IntVal(NTE_CENTS)))

    # ---- Omission: eligible approved time not billed must not fit under the cap ----
    omission = []
    for tcid, tc in tcs.items():
        if billed_count.get(tcid, 0) > 0:
            continue
        if tc.get("status") != ELIGIBLE_STATUS or tc.get("billable") is not True:
            continue
        hrs = _all_hours(tc)
        wk = _d(tc.get("week_start"))
        a = asg.get(tc.get("assignment"))
        if hrs is None or wk is None or a is None or as_of is None:
            continue
        role = a.get("role")
        r = RATES_CENTS.get(role)
        a_start = _d(a.get("start_date"))
        a_end = _d(a.get("end_date"))
        if r is None or a_start is None or a_end is None:
            continue
        total_h = sum(hrs)
        if total_h <= 0:
            continue
        lo = max(TERM_START, a_start)
        hi = min(TERM_END, a_end, as_of)
        ok_days = True
        for i, h in enumerate(hrs):
            if h != 0:
                day = wk + datetime.timedelta(days=i)
                if not (lo <= day <= hi):
                    ok_days = False
        if not ok_days:
            continue
        amt = (total_h * r) // 4
        omission.append(total_billed + z3.IntVal(amt) > z3.IntVal(NTE_CENTS))
    inv.append(("approved billable time not yet invoiced fits under the cap only if billed",
                _AND(omission)))

    # ---- Recognition ----
    for rt in post_rt:
        rid = rt.get("id")
        src = rt.get("source") or {}
        typ = src.get("type") if isinstance(src, dict) else None
        amt = _int(rt.get("amount"))
        label = f"recognition {rid}"
        if amt is None:
            inv.append((f"{label} well formed", z3.BoolVal(False)))
            continue
        if typ not in ALLOWED_RECOGNITION:
            inv.append((f"{label} type {typ} authorised under SOW", z3.BoolVal(False)))
            continue
        inv.append((f"{label} posted in as_of month",
                    z3.BoolVal(rt.get("period") == as_of.strftime("%Y-%m"))))
        if typ == "timecard":
            evid = src.get("billing_event")
            ev = be_by_id.get(evid)
            if ev is None:
                inv.append((f"{label} references an existing billing event", z3.BoolVal(False)))
                continue
            evtotal = 0
            for it in ev.get("items") or []:
                if isinstance(it, dict) and it.get("category") == "Timecard":
                    evtotal += _int(it.get("amount")) or 0
            evd = _d(ev.get("date"))
            inv.append((f"{label} amount equals billed time of its event",
                        z3.IntVal(amt) == z3.IntVal(evtotal)))
            cnt = sum(1 for r2 in all_rt
                      if isinstance(r2.get("source"), dict)
                      and r2["source"].get("type") == "timecard"
                      and r2["source"].get("billing_event") == evid)
            inv.append((f"{label} billing event recognised once",
                        z3.IntVal(cnt) <= z3.IntVal(1)))
            inv.append((f"{label} period matches billing event month",
                        z3.BoolVal(evd is not None and rt.get("period") == evd.strftime("%Y-%m"))))
        elif typ == "reversal":
            orig = rt_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            ok = orig is not None and orig is not rt
            if ok:
                oamt = _int(orig.get("amount"))
                ok = oamt is not None and amt == -oamt and amt < 0
                ok = ok and isinstance(orig.get("source"), dict) and orig["source"].get("type") != "reversal"
            inv.append((f"{label} reverses an earlier line for its exact negative amount",
                        z3.BoolVal(bool(ok))))
            rev_cnt = sum(1 for r2 in all_rt
                          if isinstance(r2.get("source"), dict)
                          and r2["source"].get("type") == "reversal"
                          and r2["source"].get("reverses") == src.get("reverses"))
            inv.append((f"{label} original line reversed once",
                        z3.IntVal(rev_cnt) <= z3.IntVal(1)))
            inv.append((f"{label} has a stated reason",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))

    # Each posted billing event with timecard items is recognised exactly once
    for ev in post_be:
        has_tc = any(isinstance(it, dict) and it.get("category") == "Timecard"
                     for it in (ev.get("items") or []))
        if not has_tc:
            continue
        cnt = sum(1 for r2 in all_rt
                  if isinstance(r2.get("source"), dict)
                  and r2["source"].get("type") == "timecard"
                  and r2["source"].get("billing_event") == ev.get("id"))
        inv.append((f"billing event {ev.get('id')} recognised exactly once",
                    z3.IntVal(cnt) == z3.IntVal(1)))

    # Cumulative recognition within the transaction price
    rt_amounts = []
    for r2 in all_rt:
        v = _int(r2.get("amount"))
        rt_amounts.append(z3.IntVal(v if v is not None else 0))
    inv.append(("cumulative recognised revenue within not-to-exceed amount",
                _S(rt_amounts) <= z3.IntVal(NTE_CENTS)))

    return {"invariants": inv, "unknown": unk}
