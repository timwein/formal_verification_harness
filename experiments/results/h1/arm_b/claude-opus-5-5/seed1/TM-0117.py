import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program SOW (T&M)
# Meridian Ridge Solutions, LLC -> Pinecrest Mutual Insurance Company
# Agreement date 2026-03-30. No change orders are recorded for this contract.
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Pinecrest Mutual Insurance Company"
AGREEMENT_DATE = datetime.date(2026, 3, 30)
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)

RATES = {                       # cents per hour
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}
NTE = 48_400_000                # $484,000 cap on hourly fees, including top-ups
MONTHLY_MINIMUM = 8_250_000     # $82,500 per month during the Term
MIN_MONTHS = {"2026-04", "2026-05", "2026-06", "2026-07", "2026-08"}

TOPUP = "minimum_topup"
ALLOWED_REC_TYPES = {"timecard", "minimum_topup", "reversal"}


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _B(b):
    return z3.BoolVal(bool(b))


def _I(x):
    return z3.IntVal(int(x))


def _items_sum(be, kind):
    """Sum of timecard item amounts (kind='timecard') or minimum top-up amounts."""
    tot = 0
    for it in _list(_dict(be).get("items")):
        it = _dict(it)
        a = _int(it.get("amount"))
        if a is None:
            continue
        if kind == "timecard" and it.get("category") == "Timecard":
            tot += a
        elif kind == TOPUP and it.get("category") == "Miscellaneous Adjustment" \
                and it.get("component") == TOPUP:
            tot += a
    return tot


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _pd(action.get("as_of"))
    inv.append(("action date is valid", _B(as_of is not None)))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    month = as_of.strftime("%Y-%m")
    is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]

    post = _dict(action.get("post"))
    post_bes = _list(post.get("billing_events"))
    post_recs = _list(post.get("recognition"))
    led_bes = _list(ledger.get("billing_events"))
    led_recs = _list(ledger.get("recognition"))

    # ---------------- history: eligible (approved, billable, in-term) time -------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if a.get("id") is not None and a.get("id") not in assignments:
            assignments[a.get("id")] = a

    tc_info = {}      # id -> dict(week_start, rate, elig{date:hours_q})
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        ws = _pd(tc.get("week_start"))
        if tid is None or ws is None or ws > as_of or tid in tc_info:
            continue
        asg = assignments.get(tc.get("assignment"))
        role = _dict(asg).get("role") if asg else None
        rate = RATES.get(role) if isinstance(role, str) else None
        hrs = _list(tc.get("hours_q"))
        elig = {}
        ok = (tc.get("status") == "Approved" and tc.get("billable") is True and rate is not None)
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            h = _int(hrs[i]) if i < len(hrs) else None
            if h is None or h < 0:
                h = 0
            if ok and TERM_START <= d <= TERM_END and d <= as_of:
                elig[d] = h
            else:
                elig[d] = 0
        tc_info[tid] = {"week_start": ws, "rate": rate, "elig": elig,
                        "elig_total": sum(elig.values())}

    # ---------------- ledger aggregates ----------------
    prior_billed_q = {}
    prior_hourly = 0
    prior_topup = 0
    led_be_ids = set()
    for be in led_bes:
        be = _dict(be)
        led_be_ids.add(be.get("id"))
        prior_hourly += _items_sum(be, "timecard")
        prior_topup += _items_sum(be, TOPUP)
        for it in _list(be.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                q = _int(it.get("hours_q"))
                if q is not None:
                    prior_billed_q[it.get("timecard")] = prior_billed_q.get(it.get("timecard"), 0) + q

    # ---------------- billing events in the posting ----------------
    seen_ids = set()
    post_billed_q = {}
    post_hourly = 0
    post_topup = 0
    for bi, be in enumerate(post_bes):
        be = _dict(be)
        bid = be.get("id")
        tag = str(bid) if bid is not None else "#%d" % bi
        inv.append(("billing event %s id is new and unique" % tag,
                    _B(bid is not None and bid not in led_be_ids and bid not in seen_ids)))
        seen_ids.add(bid)
        inv.append(("billing event %s dated on the posting month end" % tag,
                    _B(_pd(be.get("date")) == as_of and is_month_end)))
        items = be.get("items")
        inv.append(("billing event %s items well formed" % tag, _B(isinstance(items, list))))
        for ii, it in enumerate(_list(items)):
            it = _dict(it)
            itag = "%s item %d" % (tag, ii)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if cat == "Timecard":
                tid = it.get("timecard")
                info = tc_info.get(tid)
                q = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                inv.append(("%s: timecard exists with a contract role" % itag,
                            _B(info is not None and info["rate"] is not None)))
                inv.append(("%s: positive integer hours and amount" % itag,
                            _B(q is not None and q > 0 and amt is not None and amt > 0)))
                if info is not None and info["rate"] is not None:
                    inv.append(("%s: rate matches role rate" % itag,
                                _I(rate if rate is not None else -1) == _I(info["rate"])))
                if q is not None and rate is not None and amt is not None:
                    inv.append(("%s: amount = hours x rate" % itag,
                                _I(amt) * 4 == _I(q) * _I(rate)))
                else:
                    inv.append(("%s: amount = hours x rate" % itag, _B(False)))
                range_ok = (info is not None and wf is not None and wt is not None and wf <= wt
                            and wf >= info["week_start"]
                            and wt <= info["week_start"] + datetime.timedelta(days=6))
                inv.append(("%s: work dates within the timecard week" % itag, _B(range_ok)))
                if range_ok and q is not None:
                    avail = sum(h for d, h in info["elig"].items() if wf <= d <= wt)
                    inv.append(("%s: hours are approved, billable, in-term and worked by as_of" % itag,
                                _I(q) <= _I(avail)))
                if q is not None and amt is not None:
                    post_billed_q[tid] = post_billed_q.get(tid, 0) + q
                    post_hourly += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == TOPUP:
                inv.append(("%s: minimum top-up amount positive" % itag,
                            _B(amt is not None and amt > 0)))
                if amt is not None:
                    post_topup += amt
            else:
                inv.append(("%s: item category/component allowed by contract" % itag, _B(False)))

    # no timecard billed beyond its eligible hours (duplicates / re-billing)
    for tid in sorted(set(post_billed_q), key=str):
        info = tc_info.get(tid)
        elig_total = info["elig_total"] if info else 0
        inv.append(("timecard %s not billed more than once / beyond approved hours" % tid,
                    _I(prior_billed_q.get(tid, 0)) + _I(post_billed_q[tid]) <= _I(elig_total)))

    # ---------------- NTE ----------------
    total_fees = prior_hourly + prior_topup + post_hourly + post_topup
    inv.append(("cumulative hourly fees and top-ups within Not-to-Exceed",
                _I(prior_hourly) + _I(prior_topup) + _I(post_hourly) + _I(post_topup) <= _I(NTE)))

    # ---------------- completeness: all approved billable time invoiced at month end ----------
    if is_month_end:
        uninv = 0
        for tid, info in tc_info.items():
            if info["rate"] is None:
                continue
            rem_q = info["elig_total"] - prior_billed_q.get(tid, 0)
            if rem_q > 0:
                uninv += rem_q * info["rate"] // 4
        rem_nte = max(0, NTE - prior_hourly - prior_topup)
        min_q = None
        for tid, info in tc_info.items():
            if info["rate"] is None:
                continue
            left = info["elig_total"] - prior_billed_q.get(tid, 0) - post_billed_q.get(tid, 0)
            if left > 0:
                v = info["rate"] // 4
                min_q = v if min_q is None else min(min_q, v)
        cap_ok = (_I(rem_nte) - _I(post_hourly) < _I(min_q)) if min_q is not None else _B(False)
        inv.append(("all approved billable uninvoiced hours invoiced (up to Not-to-Exceed)",
                    z3.And(_I(post_hourly) <= _I(rem_nte),
                           z3.Or(_I(post_hourly) == _I(uninv), cap_ok))))

        # ---------------- monthly minimum ----------------
        hourly_m = 0
        topup_m = 0
        for be in list(led_bes) + list(post_bes):
            be = _dict(be)
            d = _pd(be.get("date"))
            if d is not None and d.strftime("%Y-%m") == month:
                hourly_m += _items_sum(be, "timecard")
                topup_m += _items_sum(be, TOPUP)
        if month in MIN_MONTHS:
            other = total_fees - topup_m
            expected = min(max(0, MONTHLY_MINIMUM - hourly_m), max(0, NTE - other))
        else:
            expected = 0
        inv.append(("monthly minimum top-up for %s equals shortfall limited by Not-to-Exceed" % month,
                    _I(topup_m) == _I(expected)))

    # ---------------- recognition ----------------
    all_bes = {}
    for be in list(led_bes) + list(post_bes):
        be = _dict(be)
        if be.get("id") is not None and be.get("id") not in all_bes:
            all_bes[be.get("id")] = be
    lines = {}
    for r in led_recs:
        r = _dict(r)
        if r.get("id") is not None and r.get("id") not in lines:
            lines[r.get("id")] = r
    led_rec_ids = set(lines)

    reversed_count = {}
    for r in led_recs:
        s = _dict(_dict(r).get("source"))
        if s.get("type") == "reversal":
            reversed_count[s.get("reverses")] = reversed_count.get(s.get("reverses"), 0) + 1

    touched = set(_dict(b).get("id") for b in post_bes if _dict(b).get("id") is not None)
    seen_r = set()
    for ri, r in enumerate(post_recs):
        r = _dict(r)
        rid = r.get("id")
        tag = str(rid) if rid is not None else "#%d" % ri
        inv.append(("recognition %s id is new and unique" % tag,
                    _B(rid is not None and rid not in led_rec_ids and rid not in seen_r)))
        seen_r.add(rid)
        if rid is not None and rid not in lines:
            lines[rid] = r
        inv.append(("recognition %s in the posting month" % tag, _B(r.get("period") == month)))
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        inv.append(("recognition %s source type allowed by contract" % tag,
                    _B(st in ALLOWED_REC_TYPES)))
        inv.append(("recognition %s amount is an integer" % tag, _B(amt is not None)))
        if st in ("timecard", TOPUP):
            beid = src.get("billing_event")
            be = all_bes.get(beid)
            bd = _pd(_dict(be).get("date")) if be else None
            inv.append(("recognition %s references a billing event of the same month" % tag,
                        _B(be is not None and bd is not None and bd.strftime("%Y-%m") == month)))
            inv.append(("recognition %s amount positive" % tag, _B(amt is not None and amt > 0)))
            if beid is not None:
                touched.add(beid)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = lines.get(tgt_id) if tgt_id != rid else None
            tsrc = _dict(_dict(tgt).get("source"))
            tamt = _int(_dict(tgt).get("amount"))
            ok = (tgt is not None and tsrc.get("type") in ("timecard", TOPUP)
                  and amt is not None and tamt is not None and amt == -tamt
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            reversed_count[tgt_id] = reversed_count.get(tgt_id, 0) + 1
            inv.append(("reversal %s undoes exactly one earlier line with a reason" % tag, _B(ok)))
            inv.append(("reversal %s target not reversed twice" % tag,
                        _B(reversed_count.get(tgt_id, 0) <= 1)))
            if tsrc.get("billing_event") is not None:
                touched.add(tsrc.get("billing_event"))

    # net recognition per billing event equals amount invoiced (fees earned when invoiced)
    net = {}
    for lid, r in lines.items():
        r = _dict(r)
        src = _dict(r.get("source"))
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        if src.get("type") in ("timecard", TOPUP):
            k = (src.get("billing_event"), src.get("type"))
            net[k] = net.get(k, 0) + amt
        elif src.get("type") == "reversal":
            t = _dict(lines.get(src.get("reverses")))
            ts = _dict(t.get("source"))
            if ts.get("type") in ("timecard", TOPUP):
                k = (ts.get("billing_event"), ts.get("type"))
                net[k] = net.get(k, 0) + amt
    for beid in sorted(touched, key=str):
        be = all_bes.get(beid)
        if be is None:
            inv.append(("billing event %s exists for its recognition" % beid, _B(False)))
            continue
        inv.append(("revenue for %s time equals hourly fees invoiced" % beid,
                    _I(net.get((beid, "timecard"), 0)) == _I(_items_sum(be, "timecard"))))
        inv.append(("revenue for %s top-up equals top-up invoiced" % beid,
                    _I(net.get((beid, TOPUP), 0)) == _I(_items_sum(be, TOPUP))))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input is well formed", z3.BoolVal(False))], "unknown": []}
