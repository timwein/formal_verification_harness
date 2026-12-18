import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program, Meridian Ridge Solutions LLC
# for Pinecrest Mutual Insurance Company. Time and materials SOW dated
# 2026-03-30. No change orders are recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)

RATES = {                       # cents per hour
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}
NTE = 48_400_000                # $484,000 on hourly fees, including minimum top-ups
MONTHLY_MIN = 8_250_000         # $82,500 per month during the Term
MAX_QUARTER_AMOUNT = max(RATES.values()) // 4   # largest value of one billable quarter-hour

# Months that fall at least partly within the Term
MIN_MONTHS = {"2026-04", "2026-05", "2026-06", "2026-07", "2026-08"}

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


def _iv(x):
    return z3.IntVal(int(x))


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    try:
        history = history if isinstance(history, dict) else {}
        ledger = ledger if isinstance(ledger, dict) else {}
        action = action if isinstance(action, dict) else {}

        as_of = _pd(action.get("as_of"))
        if as_of is None:
            add("action has a valid as_of date", False)
            return {"invariants": inv, "unknown": []}
        as_of_month = _month(as_of)
        month_end = _is_month_end(as_of)

        post = action.get("post") if isinstance(action.get("post"), dict) else {}

        def lst(d, k):
            v = d.get(k) if isinstance(d, dict) else None
            return v if isinstance(v, list) else []

        L_ev = [e for e in lst(ledger, "billing_events") if isinstance(e, dict)]
        P_ev_raw = lst(post, "billing_events")
        P_ev = [e for e in P_ev_raw if isinstance(e, dict)]
        L_rec = [r for r in lst(ledger, "recognition") if isinstance(r, dict)]
        P_rec_raw = lst(post, "recognition")
        P_rec = [r for r in P_rec_raw if isinstance(r, dict)]
        if len(P_ev) != len(P_ev_raw) or len(P_rec) != len(P_rec_raw):
            add("posted records are well formed", False)

        # ---------------- history (only facts known at as_of) ----------------
        assignments = {}
        for a in lst(history, "assignments"):
            if isinstance(a, dict) and isinstance(a.get("id"), str):
                assignments[a["id"]] = a
        timecards = {}
        for t in lst(history, "timecards"):
            if not isinstance(t, dict) or not isinstance(t.get("id"), str):
                continue
            ws = _pd(t.get("week_start"))
            if ws is None or ws > as_of:
                continue
            timecards[t["id"]] = t

        def tc_rate(t):
            a = assignments.get(t.get("assignment"))
            if not isinstance(a, dict):
                return None
            role = a.get("role")
            return RATES.get(role) if isinstance(role, str) else None

        def tc_ok(t):
            return (t.get("status") == "Approved" and t.get("billable") is True
                    and tc_rate(t) is not None)

        def tc_hours(t):
            h = t.get("hours_q")
            out = []
            for i in range(7):
                v = _int(h[i]) if isinstance(h, list) and i < len(h) else None
                out.append(v if v is not None and v > 0 else 0)
            return out

        def eligible_day(d):
            return TERM_START <= d <= TERM_END and d <= as_of

        # ---------------- item helpers ----------------
        def items(e):
            it = e.get("items")
            return it if isinstance(it, list) else []

        def is_tc_item(it):
            return isinstance(it, dict) and it.get("category") == "Timecard"

        def is_topup_item(it):
            return (isinstance(it, dict) and it.get("category") == "Miscellaneous Adjustment"
                    and it.get("component") == "minimum_topup")

        def amt(it):
            v = _int(it.get("amount")) if isinstance(it, dict) else None
            return v if v is not None else 0

        def ev_date(e):
            return _pd(e.get("date"))

        def ev_tc_total(e):
            return sum(amt(i) for i in items(e) if is_tc_item(i))

        def ev_topup_total(e):
            return sum(amt(i) for i in items(e) if is_topup_item(i))

        all_ev = L_ev + P_ev
        ev_by_id = {}
        for e in all_ev:
            if isinstance(e.get("id"), str):
                ev_by_id.setdefault(e["id"], e)

        # ---------------- billing event structure ----------------
        L_ev_ids = [e.get("id") for e in L_ev]
        seen = set()
        for k, e in enumerate(P_ev):
            eid = e.get("id")
            tag = eid if isinstance(eid, str) else "#%d" % k
            ok_id = isinstance(eid, str) and eid not in L_ev_ids and eid not in seen
            if isinstance(eid, str):
                seen.add(eid)
            add("billing event %s has a unique id" % tag, ok_id)
            d = ev_date(e)
            add("billing event %s dated on the as_of month end (invoices on last day of month)" % tag,
                d is not None and d == as_of and month_end)
            if not isinstance(e.get("items"), list):
                add("billing event %s has an item list" % tag, False)
            for j, it in enumerate(items(e)):
                allowed = is_tc_item(it) or is_topup_item(it)
                add("billing event %s item %d is a kind this contract allows" % (tag, j), allowed)
                if isinstance(it, dict) and allowed:
                    add("billing event %s item %d has an integer amount" % (tag, j),
                        _int(it.get("amount")) is not None)

        # ---------------- timecard items in the post ----------------
        for e in P_ev:
            tag = e.get("id") if isinstance(e.get("id"), str) else "?"
            for j, it in enumerate(items(e)):
                if not is_tc_item(it):
                    continue
                name = "%s item %d" % (tag, j)
                t = timecards.get(it.get("timecard"))
                add("%s: timecard exists, is approved and billable" % name,
                    t is not None and tc_ok(t))
                if t is None or not tc_ok(t):
                    continue
                rate = tc_rate(t)
                r = _int(it.get("rate"))
                h = _int(it.get("hours_q"))
                a = _int(it.get("amount"))
                add("%s: rate equals the role rate" % name,
                    r is not None and _iv(r) == _iv(rate))
                add("%s: amount equals hours times rate" % name,
                    h is not None and r is not None and a is not None
                    and _iv(a) * 4 == _iv(h) * _iv(r))
                ws = _pd(t.get("week_start"))
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                rng_ok = (wf is not None and wt is not None and ws is not None
                          and ws <= wf <= wt <= ws + datetime.timedelta(days=6)
                          and wt <= as_of)
                add("%s: work range lies within the timecard week and on or before as_of" % name, rng_ok)
                if not rng_ok or h is None:
                    continue
                hrs = tc_hours(t)
                avail = 0
                for i in range(7):
                    d = ws + datetime.timedelta(days=i)
                    if wf <= d <= wt and eligible_day(d):
                        avail += hrs[i]
                add("%s: hours do not exceed approved hours worked within the Term" % name,
                    z3.And(_iv(h) >= 0, _iv(h) <= _iv(avail)))

        # ---------------- no time billed twice ----------------
        def tc_items_with_range(evs, src):
            out = []
            for e in evs:
                for it in items(e):
                    if is_tc_item(it):
                        wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
                        if wf is not None and wt is not None:
                            out.append((it.get("timecard"), wf, wt, src))
            return out

        L_rng = tc_items_with_range(L_ev, "L")
        P_rng = tc_items_with_range(P_ev, "P")
        dup = False
        for i, p in enumerate(P_rng):
            for q in L_rng + P_rng[i + 1:]:
                if p[0] == q[0] and p[1] <= q[2] and q[1] <= p[2]:
                    dup = True
        add("no timecard day is invoiced twice", not dup)

        # ---------------- not-to-exceed ----------------
        all_tc = sum(ev_tc_total(e) for e in all_ev)
        all_topup = sum(ev_topup_total(e) for e in all_ev)
        add("hourly fees and minimum top-ups stay within the $484,000 not-to-exceed",
            _iv(all_tc) + _iv(all_topup) <= _iv(NTE))

        # ---------------- completeness of hourly invoicing ----------------
        if month_end:
            covered = set()
            for (tcid, wf, wt, _s) in L_rng:
                d = wf
                n = 0
                while d <= wt and n < 400:
                    covered.add((tcid, d))
                    d += datetime.timedelta(days=1)
                    n += 1
            eligible_amt = 0
            for tcid, t in timecards.items():
                if not tc_ok(t):
                    continue
                ws = _pd(t.get("week_start"))
                rate = tc_rate(t)
                hrs = tc_hours(t)
                for i in range(7):
                    d = ws + datetime.timedelta(days=i)
                    if eligible_day(d) and (tcid, d) not in covered:
                        eligible_amt += hrs[i] * rate // 4
            L_used = sum(ev_tc_total(e) + ev_topup_total(e) for e in L_ev)
            rem = NTE - L_used
            post_tc = sum(ev_tc_total(e) for e in P_ev)
            E, R, P = _iv(eligible_amt), _iv(rem), _iv(post_tc)
            add("all approved billable hours not yet invoiced are invoiced, up to the not-to-exceed",
                z3.If(E <= R, P == E,
                      z3.And(P <= R, P + _iv(MAX_QUARTER_AMOUNT) > R)))

            # ---------------- monthly minimum ----------------
            def in_month(e):
                d = ev_date(e)
                return d is not None and _month(d) == as_of_month
            month_hourly = sum(ev_tc_total(e) for e in all_ev if in_month(e))
            month_topup = sum(ev_topup_total(e) for e in all_ev if in_month(e))
            other_topup = sum(ev_topup_total(e) for e in all_ev if not in_month(e))
            rem_after = NTE - all_tc - other_topup
            if as_of_month in MIN_MONTHS:
                required = max(0, min(MONTHLY_MIN - month_hourly, rem_after))
            else:
                required = 0
            add("monthly minimum top-up for %s equals the shortfall, limited by the not-to-exceed" % as_of_month,
                _iv(month_topup) == _iv(required))
            n_top = sum(1 for e in all_ev if in_month(e) for it in items(e) if is_topup_item(it))
            add("at most one minimum top-up for %s" % as_of_month, n_top <= 1)
        else:
            if P_ev or P_rec:
                add("postings are made only at a month end", False)

        # topups in post must not be for months that are not the as_of month
        for e in P_ev:
            d = ev_date(e)
            if ev_topup_total(e) != 0 or any(is_topup_item(i) for i in items(e)):
                add("minimum top-up is invoiced in the month it relates to",
                    d is not None and _month(d) == as_of_month)

        # ---------------- recognition ----------------
        all_rec = L_rec + P_rec
        rec_by_id = {}
        for r in all_rec:
            if isinstance(r.get("id"), str):
                rec_by_id.setdefault(r["id"], r)
        L_rec_ids = [r.get("id") for r in L_rec]

        def src(r):
            s = r.get("source")
            return s if isinstance(s, dict) else {}

        rev_count = {}
        for r in all_rec:
            s = src(r)
            if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
                rev_count[s["reverses"]] = rev_count.get(s["reverses"], 0) + 1

        touched = set()
        seen_r = set()
        for k, r in enumerate(P_rec):
            rid = r.get("id")
            tag = rid if isinstance(rid, str) else "#%d" % k
            add("recognition line %s has a unique id" % tag,
                isinstance(rid, str) and rid not in L_rec_ids and rid not in seen_r)
            if isinstance(rid, str):
                seen_r.add(rid)
            a = _int(r.get("amount"))
            add("recognition line %s has an integer amount" % tag, a is not None)
            add("recognition line %s is in the as_of period" % tag,
                r.get("period") == as_of_month and month_end)
            s = src(r)
            st = s.get("type")
            add("recognition line %s has a source type this contract allows" % tag,
                st in ALLOWED_REC_TYPES)
            if st in ("timecard", "minimum_topup"):
                e = ev_by_id.get(s.get("billing_event"))
                d = ev_date(e) if e is not None else None
                add("recognition line %s is in the month its billing event was invoiced" % tag,
                    d is not None and _month(d) == r.get("period"))
                if e is not None:
                    touched.add(e.get("id"))
            elif st == "reversal":
                tgt_id = s.get("reverses")
                tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
                ok = (tgt is not None and tgt is not r
                      and src(tgt).get("type") in ("timecard", "minimum_topup")
                      and rev_count.get(tgt_id, 0) == 1
                      and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
                add("reversal %s undoes exactly one existing line once, with a reason" % tag, ok)
                if ok:
                    ta = _int(tgt.get("amount"))
                    add("reversal %s amount is the negative of the line it reverses" % tag,
                        a is not None and ta is not None and _iv(a) == -_iv(ta))
                    te = src(tgt).get("billing_event")
                    if isinstance(te, str):
                        touched.add(te)

        for e in P_ev:
            if isinstance(e.get("id"), str):
                touched.add(e["id"])

        def net_rec(eid, typ):
            total = 0
            for r in all_rec:
                s = src(r)
                a = _int(r.get("amount")) or 0
                if s.get("type") == typ and s.get("billing_event") == eid:
                    total += a
                elif s.get("type") == "reversal":
                    tgt = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
                    if tgt is not None and src(tgt).get("type") == typ and src(tgt).get("billing_event") == eid:
                        total += a
            return total

        for eid in sorted(t for t in touched if isinstance(t, str)):
            e = ev_by_id.get(eid)
            if e is None:
                add("recognition refers to an existing billing event %s" % eid, False)
                continue
            add("hourly revenue recognised for %s equals hourly fees invoiced (earned when invoiced)" % eid,
                _iv(net_rec(eid, "timecard")) == _iv(ev_tc_total(e)))
            add("top-up revenue recognised for %s equals the top-up invoiced" % eid,
                _iv(net_rec(eid, "minimum_topup")) == _iv(ev_topup_total(e)))

        total_rec = sum((_int(r.get("amount")) or 0) for r in all_rec)
        add("cumulative revenue does not exceed the not-to-exceed transaction price",
            z3.And(_iv(total_rec) >= 0, _iv(total_rec) <= _iv(NTE)))

    except Exception:
        inv.append(("input is well formed", z3.BoolVal(False)))

    return {"invariants": inv, "unknown": []}
