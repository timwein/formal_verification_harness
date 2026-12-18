import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign
# Quorum Peak Technologies, Inc. (Provider) / Bellamy Foods Corporation (Client)
# SOW (Time and Materials) dated 2025-07-18, Change Order No. 1 effective 2025-09-29
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "Bellamy Foods Corporation"
AGREEMENT_DATE = datetime.date(2025, 7, 18)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)

ROLE_RATES = {                      # cents per hour
    "Engagement Manager": 29000,
    "Consultant": 19000,
    "Senior Consultant": 19000,
}

# Not-to-exceed on hourly fees (cents), applied by invoice date
NTE_ORIGINAL = 47700000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)
NTE_CO1 = 64900000

ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


def _nte(d):
    if d is not None and d >= CO1_EFFECTIVE:
        return NTE_CO1
    return NTE_ORIGINAL


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    try:
        history = _dict(history)
        ledger = _dict(ledger)
        action = _dict(action)
        post = _dict(action.get("post"))

        as_of = _date(action.get("as_of"))
        add("as_of is a valid date", as_of is not None)
        if as_of is None:
            return {"invariants": inv, "unknown": unknown}
        last_day = calendar.monthrange(as_of.year, as_of.month)[1]
        add("action posted at a month end", as_of.day == last_day)
        period = "%04d-%02d" % (as_of.year, as_of.month)

        # ---------------- history (only facts on or before as_of) -------------
        assignments = {}
        for a in _list(history.get("assignments")):
            a = _dict(a)
            if "id" in a:
                assignments[a.get("id")] = a

        timecards = {}
        for t in _list(history.get("timecards")):
            t = _dict(t)
            ws = _date(t.get("week_start"))
            if ws is None or ws > as_of:
                continue
            timecards[t.get("id")] = t

        def tc_role(t):
            a = assignments.get(t.get("assignment"))
            if a is None:
                return None
            return a.get("role")

        def tc_hours(t):
            h = t.get("hours_q")
            if not isinstance(h, list) or len(h) != 7 or not all(_isint(x) and x >= 0 for x in h):
                return None
            return h

        # ---------------- ledger + post data -----------------------------------
        old_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
        new_bes = [_dict(b) for b in _list(post.get("billing_events"))]
        old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
        new_rec = [_dict(r) for r in _list(post.get("recognition"))]

        # unique ids
        be_ids = [b.get("id") for b in old_bes + new_bes]
        add("billing event ids unique", len(be_ids) == len(set(map(repr, be_ids))))
        rec_ids = [r.get("id") for r in old_rec + new_rec]
        add("recognition ids unique", len(rec_ids) == len(set(map(repr, rec_ids))))

        # ---------------- billing items ----------------------------------------
        # collect timecard items: (is_new, be_id, item)
        all_items = []
        for is_new, bes in ((False, old_bes), (True, new_bes)):
            for b in bes:
                for it in _list(b.get("items")):
                    all_items.append((is_new, b.get("id"), _dict(it)))

        for b in new_bes:
            bid = b.get("id")
            add("billing event %s dated on as_of" % bid, _date(b.get("date")) == as_of)
            add("billing event %s has items list" % bid, isinstance(b.get("items"), list))

        be_tc_total = {}
        cum_billed_terms = []
        for is_new, bid, it in all_items:
            amt = it.get("amount")
            amt_i = amt if _isint(amt) else 0
            cum_billed_terms.append(z3.IntVal(amt_i))
            if it.get("category") == "Timecard":
                be_tc_total[repr(bid)] = be_tc_total.get(repr(bid), 0) + amt_i
            if not is_new:
                continue
            cat = it.get("category")
            tag = "%s/%s" % (bid, it.get("timecard", cat))
            add("billing category allowed (%s)" % tag, cat in ALLOWED_BILLING_CATEGORIES)
            if cat != "Timecard":
                continue
            t = timecards.get(it.get("timecard"))
            add("timecard exists by as_of (%s)" % tag, t is not None)
            if t is None:
                continue
            add("timecard approved (%s)" % tag, t.get("status") == "Approved")
            add("timecard billable (%s)" % tag, t.get("billable") is True)
            role = tc_role(t)
            add("timecard role has a contract rate (%s)" % tag, role in ROLE_RATES)
            hrs = tc_hours(t)
            add("timecard hours well-formed (%s)" % tag, hrs is not None)
            ws = _date(t.get("week_start"))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            ok_range = wf is not None and wt is not None and ws is not None and wf <= wt \
                and wf >= ws and wt <= ws + datetime.timedelta(days=6)
            add("work range within timecard week (%s)" % tag, ok_range)
            add("work within Term (%s)" % tag,
                wf is not None and wt is not None and wf >= TERM_START and wt <= TERM_END)
            add("work performed by as_of (%s)" % tag, wt is not None and wt <= as_of)
            hq = it.get("hours_q")
            rate = it.get("rate")
            add("hours/rate/amount are integers (%s)" % tag,
                _isint(hq) and _isint(rate) and _isint(amt))
            if not (_isint(hq) and _isint(rate) and _isint(amt)):
                continue
            add("hours positive (%s)" % tag, z3.IntVal(hq) > 0)
            if ok_range and hrs is not None:
                s = sum(hrs[(wf - ws).days + k] for k in range((wt - wf).days + 1))
                add("hours match timecard (%s)" % tag, z3.IntVal(hq) == z3.IntVal(s))
            if role in ROLE_RATES:
                add("rate matches role rate (%s)" % tag,
                    z3.IntVal(rate) == z3.IntVal(ROLE_RATES[role]))
            add("amount = hours x rate (%s)" % tag,
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))

        # ---------------- duplicates: no overlapping billed ranges --------------
        ranges = {}
        for is_new, bid, it in all_items:
            if it.get("category") != "Timecard":
                continue
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if wf is None or wt is None:
                continue
            ranges.setdefault(repr(it.get("timecard")), []).append((is_new, wf, wt, bid))
        for tcid, lst in ranges.items():
            for i in range(len(lst)):
                for j in range(i + 1, len(lst)):
                    a, b = lst[i], lst[j]
                    if not (a[0] or b[0]):
                        continue
                    overlap = a[1] <= b[2] and b[1] <= a[2]
                    add("no duplicate billing of timecard %s days" % tcid, not overlap)

        # ---------------- NTE ---------------------------------------------------
        cap = _nte(as_of)
        billed_after = sum(t.as_long() for t in cum_billed_terms) if cum_billed_terms else 0
        add("cumulative hourly fees within Not-to-Exceed",
            z3.Sum(cum_billed_terms + [z3.IntVal(0)]) <= z3.IntVal(cap))

        # ---------------- completeness: unbilled approved hours ------------------
        covered = {}
        for tcid, lst in ranges.items():
            s = set()
            for _, wf, wt, _b in lst:
                d = wf
                while d <= wt:
                    s.add(d)
                    d += datetime.timedelta(days=1)
            covered[tcid] = s
        min_rate_remaining = None
        for tid, t in timecards.items():
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            role = tc_role(t)
            hrs = tc_hours(t)
            ws = _date(t.get("week_start"))
            if role not in ROLE_RATES or hrs is None or ws is None:
                continue
            cov = covered.get(repr(tid), set())
            for k in range(7):
                d = ws + datetime.timedelta(days=k)
                if d > as_of or d < TERM_START or d > TERM_END or hrs[k] <= 0:
                    continue
                if d in cov:
                    continue
                r = ROLE_RATES[role]
                if min_rate_remaining is None or r < min_rate_remaining:
                    min_rate_remaining = r
        if min_rate_remaining is not None:
            # unbilled approved hours remain: allowed only if the NTE blocks even one quarter-hour
            add("all approved billable hours invoiced (subject to NTE)",
                z3.IntVal(cap) - z3.IntVal(billed_after) < z3.IntVal(min_rate_remaining // 4))

        # ---------------- recognition ------------------------------------------
        all_rec = old_rec + new_rec
        rec_by_id = {}
        for r in all_rec:
            rec_by_id[repr(r.get("id"))] = r
        old_rec_ids = set(repr(r.get("id")) for r in old_rec)
        all_be_ids = set(repr(b) for b in be_ids)

        touched = set(repr(b.get("id")) for b in new_bes)
        for r in new_rec:
            rid = r.get("id")
            src = _dict(r.get("source"))
            st = src.get("type")
            add("recognition source allowed (%s)" % rid, st in ALLOWED_RECOGNITION_SOURCES)
            add("recognition period is action month (%s)" % rid, r.get("period") == period)
            amt = r.get("amount")
            add("recognition amount integer (%s)" % rid, _isint(amt))
            if not _isint(amt):
                continue
            if st == "timecard":
                beid = repr(src.get("billing_event"))
                add("recognition references billing event (%s)" % rid, beid in all_be_ids)
                add("recognition amount positive (%s)" % rid, z3.IntVal(amt) > 0)
                touched.add(beid)
            elif st == "reversal":
                tgt_id = repr(src.get("reverses"))
                tgt = rec_by_id.get(tgt_id)
                add("reversal targets prior line (%s)" % rid, tgt_id in old_rec_ids)
                reason = src.get("reason")
                add("reversal has reason (%s)" % rid, isinstance(reason, str) and reason.strip() != "")
                add("reversal amount negative (%s)" % rid, z3.IntVal(amt) < 0)
                if tgt is None:
                    continue
                tsrc = _dict(tgt.get("source"))
                add("reversal targets a timecard revenue line (%s)" % rid, tsrc.get("type") == "timecard")
                tamt = tgt.get("amount") if _isint(tgt.get("amount")) else 0
                rev_sum = 0
                for r2 in all_rec:
                    s2 = _dict(r2.get("source"))
                    if s2.get("type") == "reversal" and repr(s2.get("reverses")) == tgt_id \
                            and _isint(r2.get("amount")):
                        rev_sum += r2.get("amount")
                add("reversals do not exceed original (%s)" % rid,
                    z3.IntVal(rev_sum) + z3.IntVal(tamt) >= 0)
                if tsrc.get("type") == "timecard":
                    touched.add(repr(tsrc.get("billing_event")))

        # net recognised per billing event
        net = {}
        for r in all_rec:
            src = _dict(r.get("source"))
            amt = r.get("amount")
            if not _isint(amt):
                continue
            if src.get("type") == "timecard":
                k = repr(src.get("billing_event"))
                net[k] = net.get(k, 0) + amt
            elif src.get("type") == "reversal":
                tgt = rec_by_id.get(repr(src.get("reverses")))
                if tgt is not None and _dict(tgt.get("source")).get("type") == "timecard":
                    k = repr(_dict(tgt.get("source")).get("billing_event"))
                    net[k] = net.get(k, 0) + amt
        for k in sorted(touched):
            add("revenue equals invoiced fees for billing event %s" % k,
                z3.IntVal(net.get(k, 0)) == z3.IntVal(be_tc_total.get(k, 0)))

        total_rev = sum(r.get("amount") for r in all_rec if _isint(r.get("amount")))
        add("cumulative revenue within transaction price",
            z3.IntVal(total_rev) <= z3.IntVal(cap))
        add("cumulative revenue not above cumulative billing",
            z3.IntVal(total_rev) <= z3.IntVal(billed_after))

    except Exception:
        inv.append(("input well-formed", z3.BoolVal(False)))

    return {"invariants": inv, "unknown": unknown}
