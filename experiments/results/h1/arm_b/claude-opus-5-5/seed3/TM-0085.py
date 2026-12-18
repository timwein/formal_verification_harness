import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign (T&M SOW dated 2025-09-01)
# Tessera Systems Integration, LLC -> Tidewater Plains Credit Union
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)

# Change Order No. 1: signed 2025-11-24, effective 2025-11-25.
# The new rates apply to work performed on or after the effective date.
CO1_EFFECTIVE = datetime.date(2025, 11, 25)

RATES_ORIGINAL = {
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}
RATES_CO1 = {
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}

NTE_CENTS = 56_700_000  # not-to-exceed amount for hourly Services

ALLOWED_ITEM_CATEGORIES = ("Timecard",)
ALLOWED_REC_TYPES = ("timecard", "reversal")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _d(s):
    try:
        if isinstance(s, str) and len(s) == 10:
            return datetime.date.fromisoformat(s)
    except Exception:
        pass
    return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _pidx(s):
    try:
        if isinstance(s, str) and len(s) == 7 and s[4] == "-":
            y = int(s[:4])
            m = int(s[5:])
            if 1 <= m <= 12:
                return y * 12 + (m - 1)
    except Exception:
        pass
    return None


def _rate(role, day):
    table = RATES_CO1 if day >= CO1_EFFECTIVE else RATES_ORIGINAL
    if not isinstance(role, str):
        return None
    return table.get(role)


def _iv(x):
    return z3.IntVal(int(x))


def _sum(vals):
    vals = [v for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([_iv(v) for v in vals])


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


# ---------------------------------------------------------------------------
# main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        invariants.append((name, cond))

    try:
        history = _dct(history)
        ledger = _dct(ledger)
        action = _dct(action)

        as_of = _d(action.get("as_of"))
        if as_of is None:
            add("action has a valid as_of date", z3.BoolVal(False))
            return {"invariants": invariants, "unknown": unknown}

        as_of_ord = as_of.toordinal()
        as_of_pidx = as_of.year * 12 + (as_of.month - 1)
        last_day = calendar.monthrange(as_of.year, as_of.month)[1]
        add("posting is made on the last day of a month",
            _iv(as_of.day) == _iv(last_day))

        post = _dct(action.get("post"))

        # ---------------- history (only facts dated on/before as_of) -------
        assignments = {}
        for a in _lst(history.get("assignments")):
            if isinstance(a, dict) and isinstance(a.get("id"), str):
                assignments.setdefault(a["id"], a)

        tc_info = {}
        for tc in _lst(history.get("timecards")):
            if not isinstance(tc, dict):
                continue
            tid = tc.get("id")
            if not isinstance(tid, str) or tid in tc_info:
                continue
            ws = _d(tc.get("week_start"))
            if ws is None or ws > as_of:
                continue
            hrs = tc.get("hours_q")
            if not isinstance(hrs, list) or len(hrs) != 7 or any(_i(h) is None or h < 0 for h in hrs):
                continue
            asg = assignments.get(tc.get("assignment"))
            role = asg.get("role") if isinstance(asg, dict) else None
            eligible = (tc.get("status") == "Approved" and tc.get("billable") is True
                        and isinstance(role, str) and role in RATES_ORIGINAL)
            days = [(ws + datetime.timedelta(days=k), hrs[k]) for k in range(7)]
            tc_info[tid] = {"ws": ws, "hours": hrs, "role": role,
                            "eligible": eligible, "days": days}

        # ---------------- billing events -----------------------------------
        ledger_bes = [b for b in _lst(ledger.get("billing_events"))]
        post_bes = [b for b in _lst(post.get("billing_events"))]

        all_be_ids = []
        be_time_amount = {}
        be_date = {}
        items = []  # flattened items with metadata

        def collect(be, is_new, idx):
            if not isinstance(be, dict):
                if is_new:
                    add("new billing event %d is well formed" % idx, z3.BoolVal(False))
                return
            bid = be.get("id")
            if not isinstance(bid, str):
                if is_new:
                    add("new billing event %d has an id" % idx, z3.BoolVal(False))
                bid = "?be%d%s" % (idx, "n" if is_new else "l")
            all_be_ids.append(bid)
            bdate = _d(be.get("date"))
            if bid not in be_date:
                be_date[bid] = bdate
            its = be.get("items")
            if not isinstance(its, list):
                if is_new:
                    add("%s has an item list" % bid, z3.BoolVal(False))
                its = []
            tot = 0
            for k, it in enumerate(its):
                rec = {"be": bid, "new": is_new, "k": k, "raw": it}
                if isinstance(it, dict):
                    rec["cat"] = it.get("category")
                    rec["tc"] = it.get("timecard")
                    rec["wf"] = _d(it.get("work_from"))
                    rec["wt"] = _d(it.get("work_to"))
                    rec["hq"] = _i(it.get("hours_q"))
                    rec["rate"] = _i(it.get("rate"))
                    rec["amount"] = _i(it.get("amount"))
                else:
                    rec.update({"cat": None, "tc": None, "wf": None, "wt": None,
                                "hq": None, "rate": None, "amount": None})
                items.append(rec)
                if rec["cat"] == "Timecard" and rec["amount"] is not None:
                    tot += rec["amount"]
            be_time_amount[bid] = be_time_amount.get(bid, 0) + tot
            if is_new:
                add("%s is dated on the posting date (month-end invoice)" % bid,
                    _iv(bdate.toordinal() if bdate else -1) == _iv(as_of_ord))

        for n, be in enumerate(ledger_bes):
            collect(be, False, n)
        new_be_ids = []
        for n, be in enumerate(post_bes):
            collect(be, True, n)
            if isinstance(be, dict) and isinstance(be.get("id"), str):
                new_be_ids.append(be["id"])

        # unique billing event ids
        dup_be = len(all_be_ids) != len(set(all_be_ids))
        add("billing event ids are unique",
            _iv(len(set(all_be_ids))) == _iv(len(all_be_ids)))

        # ---------------- per-item checks for new items --------------------
        def item_range(rec):
            """Return (ws, a, b) day indexes within the timecard week, or None."""
            info = tc_info.get(rec["tc"]) if isinstance(rec["tc"], str) else None
            if info is None or rec["wf"] is None or rec["wt"] is None:
                return None
            a = (rec["wf"] - info["ws"]).days
            b = (rec["wt"] - info["ws"]).days
            if not (0 <= a <= b <= 6):
                return None
            return (info, a, b)

        for rec in items:
            if not rec["new"]:
                continue
            tag = "%s item %d" % (rec["be"], rec["k"])
            add("%s is a Timecard item (only hourly fees are billable)" % tag,
                z3.BoolVal(rec["cat"] in ALLOWED_ITEM_CATEGORIES))
            if rec["cat"] != "Timecard":
                continue
            info = tc_info.get(rec["tc"]) if isinstance(rec["tc"], str) else None
            add("%s bills a known, approved, billable timecard" % tag,
                z3.BoolVal(bool(info is not None and info["eligible"])))
            rng = item_range(rec)
            add("%s work range lies within the timecard week" % tag,
                z3.BoolVal(rng is not None))
            hq, rate, amt = rec["hq"], rec["rate"], rec["amount"]
            add("%s has integer non-negative hours, rate and amount" % tag,
                z3.BoolVal(hq is not None and rate is not None and amt is not None and hq >= 0))
            if rng is None or hq is None or rate is None or amt is None:
                continue
            info, a, b = rng
            worked = [(info["days"][j][0], info["days"][j][1]) for j in range(a, b + 1)]
            range_q = sum(h for _, h in worked)
            add("%s hours do not exceed hours worked in the range" % tag,
                _iv(hq) <= _iv(range_q))
            day_conds = []
            rate_conds = []
            for day, h in worked:
                if h > 0:
                    o = day.toordinal()
                    day_conds.append(z3.And(_iv(o) >= _iv(TERM_START.toordinal()),
                                            _iv(o) <= _iv(TERM_END.toordinal()),
                                            _iv(o) <= _iv(as_of_ord)))
                    r = _rate(info["role"], day)
                    rate_conds.append(_iv(rate) == _iv(r) if r is not None else z3.BoolVal(False))
            add("%s bills only work within the Term and on/before the posting date" % tag,
                _all(day_conds))
            add("%s rate is the contract rate for the role on the work date" % tag,
                _all(rate_conds))
            add("%s amount equals hours x rate" % tag,
                _iv(amt) * 4 == _iv(hq) * _iv(rate))

        # ---------------- no double billing per timecard -------------------
        touched_tcs = set()
        for rec in items:
            if rec["new"] and rec["cat"] == "Timecard" and isinstance(rec["tc"], str):
                touched_tcs.add(rec["tc"])
        valid_ranges = {}  # tc -> list of (a, b, hq)
        for rec in items:
            if rec["cat"] != "Timecard" or rec["hq"] is None:
                continue
            rng = item_range(rec)
            if rng is None:
                continue
            valid_ranges.setdefault(rec["tc"], []).append((rng[1], rng[2], rec["hq"]))
        for tid in sorted(touched_tcs):
            info = tc_info.get(tid)
            if info is None:
                continue
            conds = []
            rlist = valid_ranges.get(tid, [])
            for a in range(7):
                for b in range(a, 7):
                    inside = [hq for (x, y, hq) in rlist if a <= x and y <= b]
                    if not inside:
                        continue
                    conds.append(_sum(inside) <= _iv(sum(info["hours"][a:b + 1])))
            add("timecard %s hours are not billed more than once" % tid, _all(conds))

        # ---------------- not-to-exceed -------------------------------------
        all_time_amounts = [rec["amount"] for rec in items
                            if rec["cat"] == "Timecard" and rec["amount"] is not None]
        total_billed = sum(all_time_amounts)
        add("cumulative hourly fees invoiced do not exceed the NTE",
            _sum(all_time_amounts) <= _iv(NTE_CENTS))

        # ---------------- completeness (no omitted hours) ------------------
        remaining = NTE_CENTS - total_billed
        billed_q_by_tc = {}
        for rec in items:
            if rec["cat"] == "Timecard" and isinstance(rec["tc"], str) and rec["hq"] is not None:
                billed_q_by_tc.setdefault(rec["tc"], []).append(rec["hq"])
        for tid in sorted(tc_info):
            info = tc_info[tid]
            if not info["eligible"]:
                continue
            elig_days = [(day, h) for day, h in info["days"]
                         if h > 0 and TERM_START <= day <= TERM_END and day <= as_of]
            elig_q = sum(h for _, h in elig_days)
            if elig_q == 0:
                continue
            rates = [_rate(info["role"], day) for day, _ in elig_days]
            rates = [r for r in rates if r is not None]
            if not rates:
                continue
            min_qh = min(rates) // 4
            billed = billed_q_by_tc.get(tid, [])
            add("approved billable hours on %s through the posting date are invoiced (unless NTE reached)" % tid,
                z3.Or(_sum(billed) >= _iv(elig_q), _iv(remaining) < _iv(min_qh)))

        # ---------------- recognition --------------------------------------
        ledger_rec = _lst(ledger.get("recognition"))
        post_rec = _lst(post.get("recognition"))
        all_rec = []
        for r in ledger_rec:
            all_rec.append((r, False))
        for r in post_rec:
            all_rec.append((r, True))

        rec_ids = []
        rec_by_id = {}
        for r, _new in all_rec:
            if isinstance(r, dict) and isinstance(r.get("id"), str):
                rec_ids.append(r["id"])
                rec_by_id.setdefault(r["id"], r)
        add("recognition line ids are unique",
            _iv(len(set(rec_ids))) == _iv(len(rec_ids)))

        def rtype(r):
            s = r.get("source") if isinstance(r, dict) else None
            return s.get("type") if isinstance(s, dict) else None

        def rsrc(r):
            s = r.get("source") if isinstance(r, dict) else None
            return s if isinstance(s, dict) else {}

        def ramt(r):
            return _i(r.get("amount")) if isinstance(r, dict) else None

        # reversal totals per target
        rev_by_target = {}
        for r, _new in all_rec:
            if rtype(r) == "reversal":
                t = rsrc(r).get("reverses")
                a = ramt(r)
                if isinstance(t, str) and a is not None:
                    rev_by_target.setdefault(t, []).append(a)

        touched_bes = set(new_be_ids)
        for n, r in enumerate(post_rec):
            rid = r.get("id") if isinstance(r, dict) and isinstance(r.get("id"), str) else "new line %d" % n
            t = rtype(r)
            amt = ramt(r)
            pidx = _pidx(r.get("period")) if isinstance(r, dict) else None
            add("recognition %s has an allowed source type" % rid,
                z3.BoolVal(t in ALLOWED_REC_TYPES))
            add("recognition %s has an integer amount" % rid, z3.BoolVal(amt is not None))
            add("recognition %s is in the posting month" % rid,
                _iv(pidx if pidx is not None else -1) == _iv(as_of_pidx))
            if amt is None:
                continue
            if t == "timecard":
                be_id = rsrc(r).get("billing_event")
                exists = isinstance(be_id, str) and be_id in be_time_amount
                add("recognition %s references an existing billing event" % rid,
                    z3.BoolVal(exists))
                add("recognition %s amount is positive" % rid, _iv(amt) > _iv(0))
                if exists:
                    touched_bes.add(be_id)
                    bd = be_date.get(be_id)
                    bp = bd.year * 12 + (bd.month - 1) if bd else -1
                    add("recognition %s is in the month the fees were invoiced" % rid,
                        _iv(pidx if pidx is not None else -2) == _iv(bp))
            elif t == "reversal":
                src = rsrc(r)
                tgt_id = src.get("reverses")
                tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
                ok_tgt = (tgt is not None and tgt is not r and rtype(tgt) == "timecard"
                          and ramt(tgt) is not None)
                add("reversal %s references an existing timecard recognition line" % rid,
                    z3.BoolVal(ok_tgt))
                reason = src.get("reason")
                add("reversal %s states a reason" % rid,
                    z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
                add("reversal %s amount is negative" % rid, _iv(amt) < _iv(0))
                if ok_tgt:
                    add("reversals of %s do not exceed the original line" % tgt_id,
                        _iv(ramt(tgt)) + _sum(rev_by_target.get(tgt_id, [])) >= _iv(0))
                    tbe = rsrc(tgt).get("billing_event")
                    if isinstance(tbe, str):
                        touched_bes.add(tbe)

        # net recognition per touched billing event equals invoiced time fees
        for be_id in sorted(touched_bes):
            if be_id not in be_time_amount:
                continue
            parts = []
            for r, _new in all_rec:
                if rtype(r) == "timecard" and rsrc(r).get("billing_event") == be_id and ramt(r) is not None:
                    parts.append(ramt(r))
                    tid = r.get("id")
                    if isinstance(tid, str):
                        parts.extend(rev_by_target.get(tid, []))
            add("revenue recognised for %s equals its invoiced hourly fees" % be_id,
                _sum(parts) == _iv(be_time_amount[be_id]))

        # cumulative revenue cannot exceed the transaction price ceiling
        all_amts = [ramt(r) for r, _ in all_rec if ramt(r) is not None]
        add("cumulative recognised revenue does not exceed the NTE",
            _sum(all_amts) <= _iv(NTE_CENTS))

    except Exception:
        invariants.append(("posting could be evaluated", z3.BoolVal(False)))

    return {"invariants": invariants, "unknown": unknown}
