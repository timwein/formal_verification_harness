import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program SOW (Time and Materials)
# Provider: Meridian Ridge Solutions, LLC; Client: Pinecrest Mutual Insurance Company
# Agreement Date: 2026-03-30. No Change Orders are recorded.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 30)
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)

# Hourly rates in cents per hour, by role
RATES = {
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}

NTE_CENTS = 48_400_000         # $484,000 Not-to-Exceed for hourly fees (incl. minimum top-ups)
MONTHLY_MIN_CENTS = 8_250_000  # $82,500 monthly minimum of hourly fees

CHANGE_ORDERS = []             # none signed

ALLOWED_REC_TYPES = ("timecard", "minimum_topup", "reversal")


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s[:10]) if len(s) >= 10 else None
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    if isinstance(x, list):
        return [e for e in x if isinstance(e, dict)]
    return []


def _iv(x):
    return z3.IntVal(int(x))


def _sum(vals):
    vals = [v for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([_iv(v) for v in vals])


def _term_months():
    out = set()
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.add("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, expr):
        inv.append((name, expr))

    try:
        history = history if isinstance(history, dict) else {}
        ledger = ledger if isinstance(ledger, dict) else {}
        action = action if isinstance(action, dict) else {}

        as_of = _d(action.get("as_of"))
        if as_of is None:
            add("action has a valid as_of date", F)
            return {"invariants": inv, "unknown": unknown}
        month_key = as_of.strftime("%Y-%m")
        last_day = calendar.monthrange(as_of.year, as_of.month)[1]
        add("posting is made at a month end",
            _iv(as_of.day) == _iv(last_day))

        post = action.get("post") if isinstance(action.get("post"), dict) else {}
        L_be = _lst(ledger.get("billing_events"))
        P_be = _lst(post.get("billing_events"))
        L_rec = _lst(ledger.get("recognition"))
        P_rec = _lst(post.get("recognition"))

        # ---------------- history (only facts on or before as_of) ----------
        assignments = {}
        for a in _lst(history.get("assignments")):
            if isinstance(a.get("id"), str):
                assignments[a["id"]] = a
        timecards = {}
        for tc in _lst(history.get("timecards")):
            ws = _d(tc.get("week_start"))
            if isinstance(tc.get("id"), str) and ws is not None and ws <= as_of:
                timecards[tc["id"]] = tc

        def tc_rate(tc):
            a = assignments.get(tc.get("assignment"))
            if a is None:
                return None
            return RATES.get(a.get("role"))

        def tc_days(tc):
            ws = _d(tc.get("week_start"))
            hq = tc.get("hours_q")
            out = {}
            if ws is None or not isinstance(hq, list):
                return out
            for i, h in enumerate(hq[:7]):
                hv = _i(h)
                if hv is None or hv < 0:
                    hv = 0
                out[ws + datetime.timedelta(days=i)] = hv
            return out

        def eligible(day):
            return TERM_START <= day <= TERM_END and day <= as_of

        def tc_ok(tc):
            return tc.get("status") == "Approved" and tc.get("billable") is True

        # ---------------- billing events: structure -------------------------
        ledger_be_ids = set(b.get("id") for b in L_be)
        seen = set()
        for k, be in enumerate(P_be):
            bid = be.get("id")
            name = "billing event %s" % (bid if isinstance(bid, str) else "#%d" % k)
            add(name + ": has a unique id",
                z3.BoolVal(isinstance(bid, str) and bid not in ledger_be_ids and bid not in seen))
            seen.add(bid)
            bd = _d(be.get("date"))
            add(name + ": dated on the posting date (month-end invoicing)",
                z3.BoolVal(bd is not None and bd == as_of))
            add(name + ": items list present", z3.BoolVal(isinstance(be.get("items"), list)))

        # gather all items
        all_items = []  # (be, item, in_post)
        for be in L_be:
            for it in _lst(be.get("items")):
                all_items.append((be, it, False))
        for be in P_be:
            for it in _lst(be.get("items")):
                all_items.append((be, it, True))

        def is_topup(it):
            return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup"

        def amt(it):
            v = _i(it.get("amount"))
            return v if v is not None else 0

        total_billed_after = sum(amt(it) for (_, it, _) in all_items)
        remaining_after = NTE_CENTS - total_billed_after

        # ---------------- NTE ----------------------------------------------
        add("cumulative hourly fees and minimum top-ups within Not-to-Exceed $484,000",
            _sum([amt(it) for (_, it, _) in all_items]) <= _iv(NTE_CENTS))

        # ---------------- item level checks (post) -------------------------
        # day coverage for duplicate detection
        coverage = {}  # tc id -> list of (wf, wt, in_post, label)
        for (be, it, inpost) in all_items:
            if it.get("category") == "Timecard":
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                if wf and wt:
                    coverage.setdefault(it.get("timecard"), []).append(
                        (wf, wt, inpost, "%s" % be.get("id")))

        for k, (be, it, inpost) in enumerate(all_items):
            if not inpost:
                continue
            label = "item %s/%d" % (be.get("id"), k)
            cat = it.get("category")
            a_amt = _i(it.get("amount"))
            if cat == "Timecard":
                add(label + ": amount is an integer > 0",
                    z3.BoolVal(a_amt is not None) and (_iv(a_amt if a_amt is not None else 0) > 0))
                tcid = it.get("timecard")
                tc = timecards.get(tcid)
                add(label + ": timecard exists (dated on or before as_of)", z3.BoolVal(tc is not None))
                if tc is None:
                    continue
                add(label + ": timecard is Approved and billable", z3.BoolVal(tc_ok(tc)))
                ws = _d(tc.get("week_start"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                valid_range = (wf is not None and wt is not None and wf <= wt and
                               wf >= ws and wt <= ws + datetime.timedelta(days=6))
                add(label + ": work range valid and within the timecard week", z3.BoolVal(valid_range))
                add(label + ": work dated within the Term (2026-04-06 to 2026-08-11)",
                    z3.BoolVal(wf is not None and wt is not None and wf >= TERM_START and wt <= TERM_END))
                add(label + ": work dated on or before the posting date",
                    z3.BoolVal(wt is not None and wt <= as_of))
                rate_exp = tc_rate(tc)
                rate = _i(it.get("rate"))
                hq = _i(it.get("hours_q"))
                add(label + ": role has a contract rate", z3.BoolVal(rate_exp is not None))
                add(label + ": rate equals contract rate for role",
                    z3.BoolVal(rate is not None and rate_exp is not None) and
                    (_iv(rate if rate is not None else -1) == _iv(rate_exp if rate_exp is not None else -2)))
                add(label + ": amount = hours_q * rate / 4",
                    z3.BoolVal(rate is not None and hq is not None and a_amt is not None) and
                    (_iv(a_amt or 0) * 4 == _iv(hq or 0) * _iv(rate or 0)))
                if valid_range and hq is not None:
                    days = tc_days(tc)
                    rh = [h for (d, h) in days.items() if wf <= d <= wt and eligible(d)]
                    rate_for_cap = rate_exp if rate_exp is not None else 1
                    add(label + ": hours_q equals timecard hours in range (or capped at NTE)",
                        z3.And(_iv(hq) > 0,
                               z3.Or(_iv(hq) == _sum(rh),
                                     z3.And(_iv(hq) < _sum(rh),
                                            (_iv(NTE_CENTS) - _sum([amt(i2) for (_, i2, _) in all_items])) * 4
                                            < _iv(rate_for_cap)))))
                # duplicates
                if wf and wt:
                    overlap = False
                    for (of, ot, oin, olab) in coverage.get(tcid, []):
                        pass
                    cnt = 0
                    for (of, ot, oin, olab) in coverage.get(tcid, []):
                        if of <= wt and wf <= ot:
                            cnt += 1
                    overlap = cnt > 1
                    add(label + ": timecard hours not invoiced twice", z3.BoolVal(not overlap))
            elif is_topup(it):
                add(label + ": minimum top-up amount is an integer > 0",
                    z3.BoolVal(a_amt is not None) and (_iv(a_amt if a_amt is not None else 0) > 0))
            else:
                add(label + ": item category/component allowed by this contract "
                            "(only Timecard and minimum_topup)", F)

        # ---------------- completeness: all approved billable hours invoiced -
        billed_q = {}
        for (_, it, _) in all_items:
            if it.get("category") == "Timecard":
                hq = _i(it.get("hours_q")) or 0
                billed_q[it.get("timecard")] = billed_q.get(it.get("timecard"), 0) + hq
        unbilled_amts = []
        for tcid, tc in timecards.items():
            if not tc_ok(tc):
                continue
            r = tc_rate(tc)
            if r is None:
                continue
            elig = sum(h for (d, h) in tc_days(tc).items() if eligible(d))
            ub = max(0, elig - billed_q.get(tcid, 0))
            if ub > 0:
                unbilled_amts.append(ub * r // 4)
        if unbilled_amts:
            add("all approved billable hours to date are invoiced (unless the NTE prevents it)",
                _iv(NTE_CENTS - total_billed_after) < _iv(max(unbilled_amts)))
        else:
            add("all approved billable hours to date are invoiced (unless the NTE prevents it)", T)

        # ---------------- monthly minimum ----------------------------------
        def be_month(be):
            bd = _d(be.get("date"))
            return bd.strftime("%Y-%m") if bd else None

        hourly_month = [amt(it) for (be, it, _) in all_items
                        if be_month(be) == month_key and it.get("category") == "Timecard"]
        topup_month = [amt(it) for (be, it, _) in all_items
                       if be_month(be) == month_key and is_topup(it)]
        if month_key in _term_months():
            other = total_billed_after - sum(topup_month)
            hm = sum(hourly_month)
            required = min(max(0, MONTHLY_MIN_CENTS - hm), max(0, NTE_CENTS - other))
            add("monthly minimum top-up for %s equals shortfall below $82,500, capped at NTE remaining"
                % month_key,
                _sum(topup_month) == _iv(required))
        else:
            add("no minimum top-up outside the Term months", _sum(topup_month) == _iv(0))

        # ---------------- recognition ---------------------------------------
        be_by_id = {}
        for be in L_be + P_be:
            if isinstance(be.get("id"), str):
                be_by_id.setdefault(be["id"], be)
        all_rec = L_rec + P_rec
        rec_by_id = {}
        for r in all_rec:
            if isinstance(r.get("id"), str):
                rec_by_id.setdefault(r["id"], r)
        ledger_rec_ids = set(r.get("id") for r in L_rec)

        def src(r):
            s = r.get("source")
            return s if isinstance(s, dict) else {}

        # events with corrections (reversals in post)
        corrected_events = set()
        for r in P_rec:
            s = src(r)
            if s.get("type") == "reversal":
                orig = rec_by_id.get(s.get("reverses"))
                if orig is not None:
                    corrected_events.add(src(orig).get("billing_event"))

        reversed_count = {}
        for r in all_rec:
            s = src(r)
            if s.get("type") == "reversal":
                reversed_count[s.get("reverses")] = reversed_count.get(s.get("reverses"), 0) + 1

        seen_r = set()
        touched = set(be.get("id") for be in P_be)
        for k, r in enumerate(P_rec):
            rid = r.get("id")
            name = "recognition %s" % (rid if isinstance(rid, str) else "#%d" % k)
            add(name + ": unique id",
                z3.BoolVal(isinstance(rid, str) and rid not in ledger_rec_ids and rid not in seen_r))
            seen_r.add(rid)
            add(name + ": period is the posting month", z3.BoolVal(r.get("period") == month_key))
            a = _i(r.get("amount"))
            add(name + ": amount is an integer", z3.BoolVal(a is not None))
            a = a if a is not None else 0
            s = src(r)
            t = s.get("type")
            if t not in ALLOWED_REC_TYPES:
                add(name + ": source type allowed by this contract", F)
                continue
            if t in ("timecard", "minimum_topup"):
                beid = s.get("billing_event")
                be = be_by_id.get(beid)
                add(name + ": references an existing billing event", z3.BoolVal(be is not None))
                add(name + ": amount positive", _iv(a) > 0)
                if be is not None:
                    touched.add(beid)
                    bd = _d(be.get("date"))
                    add(name + ": revenue recognised in the month invoiced",
                        z3.BoolVal(bd is not None and bd <= as_of and
                                   (bd.strftime("%Y-%m") == r.get("period") or beid in corrected_events)))
            else:  # reversal
                orig = rec_by_id.get(s.get("reverses"))
                ok = (orig is not None and src(orig).get("type") != "reversal"
                      and orig is not r)
                add(name + ": reverses an existing recognition line", z3.BoolVal(ok))
                add(name + ": reversal has a stated reason",
                    z3.BoolVal(isinstance(s.get("reason"), str) and s.get("reason").strip() != ""))
                add(name + ": line not reversed more than once",
                    z3.BoolVal(reversed_count.get(s.get("reverses"), 0) <= 1))
                if ok:
                    oa = _i(orig.get("amount")) or 0
                    add(name + ": reversal amount exactly negates the original", _iv(a) == _iv(-oa))
                    touched.add(src(orig).get("billing_event"))

        # net recognition per touched billing event equals invoiced amounts
        def net_rec(beid, typ):
            vals = []
            for r in all_rec:
                s = src(r)
                a = _i(r.get("amount")) or 0
                if s.get("type") == typ and s.get("billing_event") == beid:
                    vals.append(a)
                elif s.get("type") == "reversal":
                    orig = rec_by_id.get(s.get("reverses"))
                    if orig is not None and src(orig).get("type") == typ and \
                            src(orig).get("billing_event") == beid:
                        vals.append(a)
            return vals

        for beid in sorted(x for x in touched if isinstance(x, str)):
            be = be_by_id.get(beid)
            if be is None:
                continue
            items = _lst(be.get("items"))
            tc_amt = [amt(it) for it in items if it.get("category") == "Timecard"]
            tu_amt = [amt(it) for it in items if is_topup(it)]
            add("billing event %s: timecard revenue recognised equals hourly fees invoiced" % beid,
                _sum(net_rec(beid, "timecard")) == _sum(tc_amt))
            add("billing event %s: minimum top-up revenue recognised equals top-up invoiced" % beid,
                _sum(net_rec(beid, "minimum_topup")) == _sum(tu_amt))

        add("cumulative revenue does not exceed the Not-to-Exceed amount",
            _sum([(_i(r.get("amount")) or 0) for r in all_rec]) <= _iv(NTE_CENTS))
        add("cumulative revenue does not exceed cumulative billing",
            _sum([(_i(r.get("amount")) or 0) for r in all_rec]) <=
            _sum([amt(it) for (_, it, _) in all_items]))

    except Exception:
        inv.append(("posting could be evaluated against the contract", z3.BoolVal(False)))

    return {"invariants": inv, "unknown": unknown}
