import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign
# Quorum Peak Technologies, Inc. (Provider) / Bellamy Foods Corporation (Client)
# SOW (Time and Materials) dated 2025-07-18, with Change Order No. 1
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "Bellamy Foods Corporation"
AGREEMENT_DATE = datetime.date(2025, 7, 18)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)

# Hourly rates by role, in cents per hour
RATES = {
    "Engagement Manager": 29000,
    "Consultant": 19000,
    "Senior Consultant": 19000,
}

# Not-to-exceed amount on hourly fees, in cents, by effective date
NTE_SCHEDULE = [
    (datetime.date(2025, 7, 18), 47700000),   # original SOW: $477,000
    (datetime.date(2025, 9, 29), 64900000),   # Change Order No. 1: $649,000
]

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOG_SOURCES = {"timecard", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _nte_at(day):
    cap = None
    for eff, amt in NTE_SCHEDULE:
        if day >= eff:
            cap = amt
    return cap if cap is not None else 0


def _is_month_end(day):
    return day.day == calendar.monthrange(day.year, day.month)[1]


def _V(x):
    return z3.IntVal(int(x))


def _build(history, ledger, action, inv):
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        inv.append(("action as_of is a valid date", F))
        return
    inv.append(("action posted at a month end", T if _is_month_end(as_of) else F))
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    post = action.get("post") or {}
    led_bes = list(ledger.get("billing_events") or [])
    led_rec = list(ledger.get("recognition") or [])
    post_bes = list(post.get("billing_events") or [])
    post_rec = list(post.get("recognition") or [])

    # ---------------- history (only facts on/before as_of) ----------------
    assignments = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict) and a.get("id") is not None:
            assignments[a.get("id")] = a

    timecards = {}
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict) or tc.get("id") is None:
            continue
        ws = _d(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        timecards[tc.get("id")] = tc

    def tc_rate(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        return RATES.get(a.get("role"))

    # capacity of billable quarter-hours per (timecard, day)
    capacity = {}
    day_rate = {}
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        rate = tc_rate(tc)
        if rate is None:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if not isinstance(hrs, list):
            continue
        for i in range(min(7, len(hrs))):
            h = _int(hrs[i])
            if h is None or h <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day < TERM_START or day > TERM_END or day > as_of:
                continue
            capacity[(tid, day)] = h
            day_rate[(tid, day)] = rate

    eligible_value_q = {k: capacity[k] * day_rate[k] for k in capacity}  # value*4

    # ---------------- unique ids ----------------
    be_ids_led = [b.get("id") for b in led_bes if isinstance(b, dict)]
    be_ids_post = [b.get("id") for b in post_bes if isinstance(b, dict)]
    seen = set(x for x in be_ids_led)
    ok = True
    for x in be_ids_post:
        if x is None or x in seen:
            ok = False
        seen.add(x)
    inv.append(("billing event ids unique", T if ok else F))

    rec_ids_led = [r.get("id") for r in led_rec if isinstance(r, dict)]
    seen = set(rec_ids_led)
    ok = True
    for r in post_rec:
        x = r.get("id") if isinstance(r, dict) else None
        if x is None or x in seen:
            ok = False
        seen.add(x)
    inv.append(("recognition line ids unique", T if ok else F))

    # ---------------- billing items: allocation & validation ----------------
    remaining = dict(capacity)
    be_tc_amount = {}
    be_date = {}
    total_billed = 0

    def process_event(be, is_post, idx):
        nonlocal total_billed
        if not isinstance(be, dict):
            if is_post:
                inv.append(("billing event %d well-formed" % idx, F))
            return
        bid = be.get("id")
        bdate = _d(be.get("date"))
        be_date[bid] = bdate
        amt_sum = 0
        if is_post:
            inv.append(("%s dated on the posting date (month-end invoice)" % bid,
                        T if (bdate is not None and bdate == as_of) else F))
        items = be.get("items")
        if not isinstance(items, list):
            items = []
            if is_post:
                inv.append(("%s has item list" % bid, F))
        for j, it in enumerate(items):
            name = "%s item %d" % (bid, j + 1)
            if not isinstance(it, dict):
                if is_post:
                    inv.append((name + " well-formed", F))
                continue
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                if is_post:
                    inv.append((name + ": only hourly Timecard items are billable", F))
                continue
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amount = _int(it.get("amount"))
            if amount is not None:
                amt_sum += amount
            tid = it.get("timecard")
            tc = timecards.get(tid)
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            if not is_post:
                # consume capacity for previously billed time
                if hq is not None and hq > 0 and wf and wt and tc is not None:
                    need = hq
                    d = wf
                    while d <= wt and need > 0:
                        k = (tid, d)
                        take = min(need, remaining.get(k, 0))
                        if take > 0:
                            remaining[k] -= take
                            need -= take
                        d += datetime.timedelta(days=1)
                continue
            # --- post item validation ---
            if hq is None or rate is None or amount is None or wf is None or wt is None:
                inv.append((name + ": fields well-formed", F))
                continue
            inv.append((name + ": positive hours", _V(hq) > _V(0)))
            inv.append((name + ": amount = hours x rate",
                        _V(hq) * _V(rate) == _V(4) * _V(amount)))
            if tc is None:
                inv.append((name + ": timecard exists", F))
                continue
            inv.append((name + ": timecard approved",
                        T if tc.get("status") == "Approved" else F))
            inv.append((name + ": timecard billable",
                        T if tc.get("billable") is True else F))
            crate = tc_rate(tc)
            if crate is None:
                inv.append((name + ": role has a contract rate", F))
            else:
                inv.append((name + ": rate matches role rate", _V(rate) == _V(crate)))
            ws = _d(tc.get("week_start"))
            in_week = (ws is not None and wf <= wt and wf >= ws
                       and wt <= ws + datetime.timedelta(days=6))
            inv.append((name + ": work range within timecard week", T if in_week else F))
            inv.append((name + ": work within Term",
                        T if (wf >= TERM_START and wt <= TERM_END) else F))
            inv.append((name + ": work performed on or before posting",
                        T if wt <= as_of else F))
            # allocate against remaining (detects duplicates / overbilling)
            need = hq
            if in_week:
                d = wf
                while d <= wt and need > 0:
                    k = (tid, d)
                    take = min(need, remaining.get(k, 0))
                    if take > 0:
                        remaining[k] -= take
                        need -= take
                    d += datetime.timedelta(days=1)
            inv.append((name + ": hours approved and not already invoiced",
                        _V(need) == _V(0)))
        be_tc_amount[bid] = amt_sum
        total_billed += amt_sum

    for i, be in enumerate(led_bes):
        process_event(be, False, i)
    led_total = total_billed
    running = led_total
    for i, be in enumerate(post_bes):
        before = total_billed
        process_event(be, True, i)
        bid = be.get("id") if isinstance(be, dict) else "event %d" % i
        bdate = _d(be.get("date")) if isinstance(be, dict) else None
        cap = _nte_at(bdate if bdate else as_of)
        inv.append(("%s cumulative hourly fees within not-to-exceed" % bid,
                    _V(total_billed) <= _V(cap)))

    # ---------------- completeness (all approved billable hours invoiced) ----
    cap_now = _nte_at(as_of)
    unbilled_hours = sum(v for v in remaining.values() if v > 0)
    tol = 0
    for k, v in remaining.items():
        if v > 0:
            val = (v * day_rate[k]) // 4
            if val > tol:
                tol = val
    inv.append(("all approved billable hours invoiced up to not-to-exceed",
                z3.Or(_V(unbilled_hours) == _V(0),
                      _V(cap_now) - _V(total_billed) < _V(tol))))

    # ---------------- recognition ----------------
    all_rec = {}
    for r in led_rec:
        if isinstance(r, dict):
            all_rec[r.get("id")] = r
    touched_events = set(b.get("id") for b in post_bes if isinstance(b, dict))
    reversed_total = {}
    for r in led_rec:
        if isinstance(r, dict) and isinstance(r.get("source"), dict) \
                and r["source"].get("type") == "reversal":
            t = r["source"].get("reverses")
            a = _int(r.get("amount")) or 0
            reversed_total[t] = reversed_total.get(t, 0) + a

    for i, r in enumerate(post_rec):
        if not isinstance(r, dict):
            inv.append(("recognition line %d well-formed" % i, F))
            continue
        rid = r.get("id")
        name = "recognition %s" % rid
        amt = _int(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        inv.append((name + ": in posting month",
                    T if r.get("period") == as_of_period else F))
        if amt is None:
            inv.append((name + ": amount is integer cents", F))
            all_rec[rid] = r
            continue
        if st not in ALLOWED_RECOG_SOURCES:
            inv.append((name + ": source type allowed on this contract", F))
            all_rec[rid] = r
            continue
        if st == "timecard":
            beid = src.get("billing_event")
            bdt = be_date.get(beid, None) if beid in be_date else None
            exists = beid in be_date and bdt is not None and bdt <= as_of
            inv.append((name + ": billing event exists and invoiced", T if exists else F))
            inv.append((name + ": positive amount", _V(amt) > _V(0)))
            if beid in be_date:
                touched_events.add(beid)
        else:
            tgt = src.get("reverses")
            tr = all_rec.get(tgt)
            reason = src.get("reason")
            inv.append((name + ": reversal is negative", _V(amt) < _V(0)))
            inv.append((name + ": reversal has a reason",
                        T if (isinstance(reason, str) and reason.strip()) else F))
            if tr is None or not isinstance(tr.get("source"), dict) \
                    or tr["source"].get("type") == "reversal":
                inv.append((name + ": reverses an existing recognition line", F))
            else:
                ta = _int(tr.get("amount")) or 0
                reversed_total[tgt] = reversed_total.get(tgt, 0) + amt
                inv.append((name + ": reversal not larger than reversed line",
                            _V(ta) + _V(reversed_total[tgt]) >= _V(0)))
                tsrc = tr["source"]
                if tsrc.get("type") == "timecard" and tsrc.get("billing_event") in be_date:
                    touched_events.add(tsrc.get("billing_event"))
        all_rec[rid] = r

    # net revenue per billing event equals invoiced time (earned when invoiced)
    net = {}
    for rid, r in all_rec.items():
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        a = _int(r.get("amount"))
        if a is None:
            continue
        if src.get("type") == "timecard":
            e = src.get("billing_event")
            net[e] = net.get(e, 0) + a
        elif src.get("type") == "reversal":
            tr = all_rec.get(src.get("reverses"))
            if tr and isinstance(tr.get("source"), dict) \
                    and tr["source"].get("type") == "timecard":
                e = tr["source"].get("billing_event")
                net[e] = net.get(e, 0) + a
    for e in sorted(touched_events, key=lambda x: str(x)):
        inv.append(("revenue for %s equals invoiced hourly fees" % e,
                    _V(net.get(e, 0)) == _V(be_tc_amount.get(e, 0))))

    # cumulative revenue within transaction price (NTE)
    total_rev = sum(_int(r.get("amount")) or 0 for r in all_rec.values()
                    if isinstance(r, dict))
    inv.append(("cumulative revenue within not-to-exceed",
                _V(total_rev) <= _V(cap_now)))


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    try:
        history = history if isinstance(history, dict) else {}
        ledger = ledger if isinstance(ledger, dict) else {}
        action = action if isinstance(action, dict) else {}
        _build(history, ledger, action, inv)
    except Exception:
        inv.append(("input well-formed", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": []}
