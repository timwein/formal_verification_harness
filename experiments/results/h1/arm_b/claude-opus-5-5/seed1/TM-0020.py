import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Legacy Data Remediation SOW (T&M)
# Alder & Finch Consulting, LLP  /  City of Easton Falls
# Agreement date 2025-10-03. No change orders on record.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
ROLE_RATES = {                      # cents per hour
    "Engagement Manager": 31500,
    "Consultant": 19000,
}
NTE_CENTS = 26600000                # $266,000 cap on hourly fees
CHANGE_ORDERS = []                  # none signed


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _B(b):
    return z3.BoolVal(bool(b))


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("action posted at a month end", _B(as_of.day == last_day)))
    period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---- history (only facts dated on or before as_of) ----
    roles = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if "id" in a and a.get("id") not in roles:
            roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        ws = _d(t.get("week_start"))
        if ws is None or ws > as_of:
            continue
        tid = t.get("id")
        if tid is None or tid in tcs:
            continue
        hq = t.get("hours_q")
        if not (isinstance(hq, list) and len(hq) == 7 and all(_isint(h) and h >= 0 for h in hq)):
            hq = None
        tcs[tid] = {"ws": ws, "hq": hq, "status": t.get("status"),
                    "billable": t.get("billable") is True,
                    "role": roles.get(t.get("assignment"))}

    def eligible(tc):
        return (tc["status"] == "Approved" and tc["billable"] and tc["hq"] is not None
                and tc["role"] in ROLE_RATES)

    # eligible value of approved billable work dated within term and <= as_of
    elig_total = 0
    for tid, tc in tcs.items():
        if not eligible(tc):
            continue
        rate = ROLE_RATES[tc["role"]]
        for i in range(7):
            day = tc["ws"] + datetime.timedelta(days=i)
            if TERM_START <= day <= TERM_END and day <= as_of:
                elig_total += tc["hq"][i] * rate // 4

    # ---- billing events ----
    led_be = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    post_be = [_dct(b) for b in _lst(post.get("billing_events"))]

    led_ids = [b.get("id") for b in led_be]
    post_ids = [b.get("id") for b in post_be]
    all_ids = led_ids + post_ids
    inv.append(("billing event ids present and unique",
                _B(all(i is not None for i in post_ids) and
                   all(all_ids.count(i) == 1 for i in post_ids))))

    # collect all timecard items with ranges for duplicate detection
    all_items = []  # (is_post, key, tid, wf, wt)
    billed_total_terms = []
    event_totals = {}

    def item_amount(it):
        a = it.get("amount")
        return a if _isint(a) else 0

    for b in led_be:
        tot = 0
        for k, it in enumerate(_lst(b.get("items"))):
            it = _dct(it)
            if it.get("category") != "Timecard":
                continue
            amt = item_amount(it)
            tot += amt
            billed_total_terms.append(z3.IntVal(amt))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if wf and wt:
                all_items.append((False, (b.get("id"), k), it.get("timecard"), wf, wt))
        if b.get("id") is not None:
            event_totals[b.get("id")] = tot

    for b in post_be:
        bid = b.get("id")
        items = _lst(b.get("items"))
        inv.append(("%s: dated on as_of %s" % (bid, as_of.isoformat()),
                    _B(_d(b.get("date")) == as_of)))
        inv.append(("%s: has at least one item" % bid, _B(len(items) > 0)))
        tot = 0
        for k, it in enumerate(items):
            it = _dct(it)
            nm = "%s item %d" % (bid, k)
            cat = it.get("category")
            inv.append((nm + ": only Timecard items are billable under this SOW",
                        _B(cat == "Timecard")))
            if cat != "Timecard":
                continue
            tid = it.get("timecard")
            tc = tcs.get(tid)
            inv.append((nm + ": timecard exists, Approved and billable",
                        _B(tc is not None and eligible(tc))))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            hq, rate, amt = it.get("hours_q"), it.get("rate"), it.get("amount")
            ok_nums = _isint(hq) and _isint(rate) and _isint(amt) and hq > 0 and amt > 0
            inv.append((nm + ": hours, rate, amount are positive integers", _B(ok_nums)))
            dates_ok = (wf is not None and wt is not None and wf <= wt and
                        wf >= TERM_START and wt <= TERM_END and wt <= as_of and
                        tc is not None and wf >= tc["ws"] and
                        wt <= tc["ws"] + datetime.timedelta(days=6))
            inv.append((nm + ": work dates within term, timecard week and as_of", _B(dates_ok)))
            if tc is not None and tc["role"] in ROLE_RATES and _isint(rate):
                inv.append((nm + ": rate equals role rate",
                            z3.IntVal(rate) == z3.IntVal(ROLE_RATES[tc["role"]])))
            else:
                inv.append((nm + ": rate equals role rate", z3.BoolVal(False)))
            if ok_nums:
                inv.append((nm + ": amount = hours x rate",
                            z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)))
                avail = 0
                if dates_ok and tc["hq"] is not None:
                    for i in range(7):
                        day = tc["ws"] + datetime.timedelta(days=i)
                        if wf <= day <= wt:
                            avail += tc["hq"][i]
                inv.append((nm + ": hours not above timecard hours in range",
                            z3.IntVal(hq) <= z3.IntVal(avail)))
            amt0 = amt if _isint(amt) else 0
            tot += amt0
            billed_total_terms.append(z3.IntVal(amt0))
            if wf and wt:
                all_items.append((True, (bid, k), tid, wf, wt))
        if bid is not None:
            event_totals[bid] = tot

    # duplicate billing: post items must not overlap any other item of same timecard
    dup_ok = True
    for i, (ip, key, tid, wf, wt) in enumerate(all_items):
        if not ip:
            continue
        for j, (jp, key2, tid2, wf2, wt2) in enumerate(all_items):
            if i == j or tid2 != tid:
                continue
            if wf <= wt2 and wf2 <= wt:
                dup_ok = False
    inv.append(("no timecard day invoiced twice", _B(dup_ok)))

    billed_total = z3.Sum(billed_total_terms) if billed_total_terms else z3.IntVal(0)
    nte = z3.IntVal(NTE_CENTS)
    inv.append(("cumulative hourly fees within not-to-exceed $266,000", billed_total <= nte))
    elig = z3.IntVal(elig_total)
    inv.append(("all approved billable hours invoiced at month end (up to NTE)",
                billed_total == z3.If(elig > nte, nte, elig)))

    # ---- recognition ----
    led_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
    post_rec = [_dct(r) for r in _lst(post.get("recognition"))]
    rec_ids = [r.get("id") for r in led_rec] + [r.get("id") for r in post_rec]
    inv.append(("recognition ids present and unique",
                _B(all(r.get("id") is not None and rec_ids.count(r.get("id")) == 1
                       for r in post_rec))))

    led_rec_by_id = {}
    for r in led_rec:
        if r.get("id") is not None:
            led_rec_by_id[r.get("id")] = r
    recognized = {}   # billing_event -> list of IntVal

    def src_event(r, depth=0):
        s = _dct(r.get("source"))
        if s.get("type") == "timecard":
            return s.get("billing_event")
        if s.get("type") == "reversal" and depth < 20:
            o = led_rec_by_id.get(s.get("reverses"))
            if o is not None:
                return src_event(o, depth + 1)
        return None

    already_reversed = set()
    for r in led_rec:
        s = _dct(r.get("source"))
        if s.get("type") == "reversal":
            already_reversed.add(s.get("reverses"))
        ev = src_event(r)
        if ev is not None and _isint(r.get("amount")):
            recognized.setdefault(ev, []).append(z3.IntVal(r.get("amount")))

    touched = set()
    for r in post_rec:
        rid = r.get("id")
        s = _dct(r.get("source"))
        st = s.get("type")
        amt = r.get("amount")
        inv.append(("%s: period is %s" % (rid, period), _B(r.get("period") == period)))
        inv.append(("%s: amount is an integer" % rid, _B(_isint(amt))))
        if st == "timecard":
            ev = s.get("billing_event")
            inv.append(("%s: references an invoiced billing event" % rid,
                        _B(ev in event_totals)))
            if ev in event_totals and _isint(amt):
                recognized.setdefault(ev, []).append(z3.IntVal(amt))
                touched.add(ev)
        elif st == "reversal":
            orig = led_rec_by_id.get(s.get("reverses"))
            ok = (orig is not None and _isint(amt) and _isint(orig.get("amount")) and
                  amt == -orig.get("amount") and amt < 0 and
                  isinstance(s.get("reason"), str) and s.get("reason").strip() != "" and
                  s.get("reverses") not in already_reversed)
            inv.append(("%s: reversal explicit, of an existing unreversed line" % rid, _B(ok)))
            already_reversed.add(s.get("reverses"))
            if ok:
                unknown.append("%s: revenue reversal needs a person to confirm support" % rid)
                ev = src_event(orig)
                if ev is not None:
                    recognized.setdefault(ev, []).append(z3.IntVal(amt))
                    touched.add(ev)
        else:
            inv.append(("%s: recognition source type allowed under this SOW" % rid,
                        z3.BoolVal(False)))

    def rsum(ev):
        l = recognized.get(ev, [])
        return z3.Sum(l) if l else z3.IntVal(0)

    for b in post_be:
        bid = b.get("id")
        if bid in event_totals:
            inv.append(("%s: revenue recognised equals amount invoiced (earned when invoiced)" % bid,
                        rsum(bid) == z3.IntVal(event_totals[bid])))
    post_id_set = set(post_ids)
    for ev in touched:
        if ev in post_id_set:
            continue
        inv.append(("%s: revenue recognised within amount invoiced" % ev,
                    z3.And(rsum(ev) >= 0, rsum(ev) <= z3.IntVal(event_totals.get(ev, 0)))))
    all_rec = [x for l in recognized.values() for x in l]
    tot_rec = z3.Sum(all_rec) if all_rec else z3.IntVal(0)
    inv.append(("cumulative revenue within not-to-exceed", tot_rec <= nte))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well formed", z3.BoolVal(False))], "unknown": []}
