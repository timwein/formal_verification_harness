import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign
# Quorum Peak Technologies, Inc. / City of Easton Falls
# Time and Materials SOW, Agreement Date 2026-03-13 (no Change Orders recorded)
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "City of Easton Falls"
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)

# Cents per hour, by role
RATES = {
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
MAX_RATE = max(RATES.values())
# Largest charge for one quarter-hour, in cents
MAX_QUARTER_CHARGE = MAX_RATE // 4

# Not-to-exceed amount for hourly Services, in cents
NTE = 89900000

# Change orders: none in this contract
CHANGE_ORDERS = []

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    return datetime.date.fromisoformat(str(s))


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        raise ValueError("not an int")
    return x


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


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
        try:
            as_of = _d(action.get("as_of"))
        except Exception:
            add("well_formed action as_of", False)
            return {"invariants": inv, "unknown": unknown}
        as_of_month = as_of.strftime("%Y-%m")

        # Postings happen on the last day of a month
        add("action posted on a month end",
            z3.IntVal((as_of + datetime.timedelta(days=1)).day) == z3.IntVal(1))

        post = _dict(action.get("post"))
        new_bes = _list(post.get("billing_events"))
        new_recs = _list(post.get("recognition"))
        old_bes = _list(ledger.get("billing_events"))
        old_recs = _list(ledger.get("recognition"))

        # ----------------------------------------------------------------
        # History
        # ----------------------------------------------------------------
        roles = {}
        for a in _list(history.get("assignments")):
            a = _dict(a)
            if a.get("id") is not None and a.get("id") not in roles:
                roles[a.get("id")] = a.get("role")

        timecards = {}
        for tc in _list(history.get("timecards")):
            tc = _dict(tc)
            tid = tc.get("id")
            if tid is None or tid in timecards:
                continue
            try:
                ws = _d(tc.get("week_start"))
                hrs = [_i(h) for h in _list(tc.get("hours_q"))]
                if len(hrs) != 7:
                    raise ValueError
                role = roles.get(tc.get("assignment"))
                timecards[tid] = {
                    "ws": ws,
                    "hours": hrs,
                    "ok": tc.get("status") == "Approved" and tc.get("billable") is True
                          and ws <= as_of,
                    "role": role,
                    "rate": RATES.get(role),
                }
            except Exception:
                timecards[tid] = None

        def eligible_hours(tid, frm, to):
            tc = timecards.get(tid)
            if not tc or not tc["ok"] or tc["rate"] is None:
                return 0
            tot = 0
            for i in range(7):
                day = tc["ws"] + datetime.timedelta(days=i)
                if frm <= day <= to and TERM_START <= day <= TERM_END and day <= as_of:
                    tot += max(0, tc["hours"][i])
            return tot

        # ----------------------------------------------------------------
        # Billing events
        # ----------------------------------------------------------------
        old_be_ids = [_dict(b).get("id") for b in old_bes]
        seen_be = set(x for x in old_be_ids if x is not None)
        be_date = {}
        be_tc_total = {}
        for b in old_bes:
            b = _dict(b)
            bid = b.get("id")
            be_date[bid] = b.get("date")
            tot = 0
            for it in _list(b.get("items")):
                it = _dict(it)
                if it.get("category") == "Timecard":
                    try:
                        tot += _i(it.get("amount"))
                    except Exception:
                        pass
            be_tc_total[bid] = tot

        # all timecard items: (be_id, timecard, from, to, hours, amount, is_new)
        tc_items = []
        for b in old_bes:
            b = _dict(b)
            for it in _list(b.get("items")):
                it = _dict(it)
                if it.get("category") != "Timecard":
                    continue
                try:
                    tc_items.append((b.get("id"), it.get("timecard"), _d(it.get("work_from")),
                                     _d(it.get("work_to")), _i(it.get("hours_q")),
                                     _i(it.get("amount")), False))
                except Exception:
                    pass

        for bi, b in enumerate(new_bes):
            b = _dict(b)
            bid = b.get("id")
            label = str(bid if bid is not None else "#%d" % bi)
            add("billing event %s id is unique" % label, bid is not None and bid not in seen_be)
            if bid is not None:
                seen_be.add(bid)
            try:
                bdate = _d(b.get("date"))
                add("billing event %s dated on the action date %s" % (label, as_of),
                    z3.IntVal(bdate.toordinal()) == z3.IntVal(as_of.toordinal()))
            except Exception:
                add("billing event %s has a valid date" % label, False)
            be_date[bid] = b.get("date")
            tot = 0
            for ii, it in enumerate(_list(b.get("items"))):
                it = _dict(it)
                ilabel = "%s item %d" % (label, ii)
                cat = it.get("category")
                if cat not in ALLOWED_ITEM_CATEGORIES:
                    add("%s category %s not allowed (hourly T&M only)" % (ilabel, cat), False)
                    continue
                try:
                    tid = it.get("timecard")
                    frm = _d(it.get("work_from"))
                    to = _d(it.get("work_to"))
                    hq = _i(it.get("hours_q"))
                    rate = _i(it.get("rate"))
                    amt = _i(it.get("amount"))
                except Exception:
                    add("%s well formed" % ilabel, False)
                    continue
                tot += amt
                tc_items.append((bid, tid, frm, to, hq, amt, True))
                tc = timecards.get(tid)
                add("%s timecard %s exists" % (ilabel, tid), tc is not None)
                if tc is None:
                    continue
                add("%s timecard %s approved and billable" % (ilabel, tid), tc["ok"])
                add("%s role has a contract rate" % ilabel, tc["rate"] is not None)
                if tc["rate"] is not None:
                    add("%s rate equals %s rate" % (ilabel, tc["role"]),
                        z3.IntVal(rate) == z3.IntVal(tc["rate"]))
                add("%s amount = hours x rate" % ilabel,
                    z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                add("%s hours non-negative" % ilabel, z3.IntVal(hq) >= 0)
                add("%s work range ordered" % ilabel,
                    z3.IntVal(frm.toordinal()) <= z3.IntVal(to.toordinal()))
                add("%s work range within timecard week" % ilabel,
                    z3.And(z3.IntVal(frm.toordinal()) >= z3.IntVal(tc["ws"].toordinal()),
                           z3.IntVal(to.toordinal()) <= z3.IntVal(tc["ws"].toordinal() + 6)))
                add("%s work within term" % ilabel,
                    z3.And(z3.IntVal(frm.toordinal()) >= z3.IntVal(TERM_START.toordinal()),
                           z3.IntVal(to.toordinal()) <= z3.IntVal(TERM_END.toordinal())))
                add("%s work performed on or before invoice date" % ilabel,
                    z3.IntVal(to.toordinal()) <= z3.IntVal(as_of.toordinal()))
                add("%s hours not above approved hours worked in range" % ilabel,
                    z3.IntVal(hq) <= z3.IntVal(eligible_hours(tid, frm, to)))
            be_tc_total[bid] = tot

        # No double billing of the same timecard days
        for i in range(len(tc_items)):
            for j in range(i + 1, len(tc_items)):
                a, c = tc_items[i], tc_items[j]
                if not (a[6] or c[6]):
                    continue
                if a[1] != c[1]:
                    continue
                overlap = a[2] <= c[3] and c[2] <= a[3]
                add("timecard %s days not billed twice (%s / %s)" % (a[1], a[0], c[0]),
                    not overlap)

        # Not-to-exceed
        billed_total = _zsum([t[5] for t in tc_items])
        add("cumulative hourly fees within not-to-exceed $899,000",
            billed_total <= z3.IntVal(NTE))

        # Completeness: all approved billable hours worked to date are invoiced
        eligible_amount_total = 0
        per_tc_elig = {}
        for tid, tc in timecards.items():
            if not tc or not tc["ok"] or tc["rate"] is None:
                continue
            h = eligible_hours(tid, datetime.date.min, datetime.date.max)
            per_tc_elig[tid] = h
            eligible_amount_total += h * tc["rate"] // 4
        if eligible_amount_total <= NTE:
            for tid, h in per_tc_elig.items():
                billed_h = _zsum([t[4] for t in tc_items if t[1] == tid])
                add("all approved billable hours on timecard %s invoiced" % tid,
                    billed_h == z3.IntVal(h))
        else:
            add("hours invoiced up to the not-to-exceed amount",
                billed_total > z3.IntVal(NTE - MAX_QUARTER_CHARGE))

        # ----------------------------------------------------------------
        # Recognition: fees earned when invoiced
        # ----------------------------------------------------------------
        rec_by_id = {}
        for r in old_recs:
            r = _dict(r)
            if r.get("id") is not None:
                rec_by_id[r.get("id")] = r
        all_recs = [(_dict(r), False) for r in old_recs]

        for ri, r in enumerate(new_recs):
            r = _dict(r)
            rid = r.get("id")
            label = "recognition %s" % (rid if rid is not None else "#%d" % ri)
            add("%s id is unique" % label, rid is not None and rid not in rec_by_id)
            if rid is not None and rid not in rec_by_id:
                rec_by_id[rid] = r
            all_recs.append((r, True))
            add("%s period is the action month %s" % (label, as_of_month),
                r.get("period") == as_of_month)
            src = _dict(r.get("source"))
            st = src.get("type")
            try:
                amt = _i(r.get("amount"))
            except Exception:
                add("%s amount well formed" % label, False)
                continue
            if st not in ALLOWED_REC_SOURCES:
                add("%s source type %s not allowed on this contract" % (label, st), False)
                continue
            if st == "timecard":
                beid = src.get("billing_event")
                add("%s billing event %s exists" % (label, beid), beid in be_date)
                if beid in be_date:
                    add("%s recognised in the month invoiced" % label,
                        str(be_date.get(beid))[:7] == str(r.get("period")))
            else:
                orig_id = src.get("reverses")
                orig = rec_by_id.get(orig_id) if orig_id != rid else None
                add("%s reverses an existing line" % label, orig is not None)
                add("%s reversal has a reason" % label, bool(src.get("reason")))
                if orig is not None:
                    osrc = _dict(orig.get("source"))
                    add("%s does not reverse a reversal" % label, osrc.get("type") != "reversal")
                    try:
                        oamt = _i(orig.get("amount"))
                        add("%s amount negates reversed line" % label,
                            z3.IntVal(amt) == -z3.IntVal(oamt))
                    except Exception:
                        add("%s reversed line amount well formed" % label, False)

        # No line reversed more than once
        rev_count = {}
        for r, _ in all_recs:
            src = _dict(r.get("source"))
            if src.get("type") == "reversal":
                rev_count[src.get("reverses")] = rev_count.get(src.get("reverses"), 0) + 1
        for k, n in rev_count.items():
            add("line %s reversed at most once" % k, z3.IntVal(n) <= z3.IntVal(1))

        # Net revenue for each invoice equals its hourly fees
        def amt_of(r):
            try:
                return _i(r.get("amount"))
            except Exception:
                return 0

        for beid, total in be_tc_total.items():
            parts = []
            for r, _ in all_recs:
                src = _dict(r.get("source"))
                if src.get("type") == "timecard" and src.get("billing_event") == beid:
                    parts.append(amt_of(r))
                elif src.get("type") == "reversal":
                    orig = rec_by_id.get(src.get("reverses"))
                    if orig is not None:
                        osrc = _dict(orig.get("source"))
                        if osrc.get("type") == "timecard" and osrc.get("billing_event") == beid:
                            parts.append(amt_of(r))
            add("revenue for billing event %s equals its invoiced fees" % beid,
                _zsum(parts) == z3.IntVal(total))

        total_rev = _zsum([amt_of(r) for r, _ in all_recs])
        add("cumulative revenue within not-to-exceed", total_rev <= z3.IntVal(NTE))
        add("cumulative revenue not negative", total_rev >= 0)

    except Exception:
        add("well formed input", False)

    return {"invariants": inv, "unknown": unknown}
