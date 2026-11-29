import z3
import datetime
import calendar
import collections

# ---------------------------------------------------------------------------
# Contract constants: Halcyon Wharf Partners / Marlowe & Tate Retail Group
# Finance Transformation Program SOW dated 2026-03-12, plus Change Order No. 1
# ---------------------------------------------------------------------------
MILESTONES = {"M1": 7300000, "M2": 6050000, "M3": 3650000}   # cents
FIXED_FEE = 17000000                                          # $170,000
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"                       # Client's judgment

RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}  # cents/hour

TERM_START = datetime.date(2026, 3, 30)
SUPPORT_START = datetime.date(2026, 7, 6)
TERM_END_ORIGINAL = datetime.date(2027, 1, 11)
NTE_ORIGINAL = 37700000                                       # $377,000

CO1_EFFECTIVE = datetime.date(2026, 9, 9)
TERM_END_CO1 = datetime.date(2027, 3, 5)
NTE_CO1 = 51300000                                            # $513,000

ALLOWED_BILLING_CATEGORIES = ("Timecard", "Milestone")
ALLOWED_RECOGNITION_SOURCES = ("milestone", "timecard", "reversal")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _d(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _lst(x):
    return x if isinstance(x, list) else []


def _I(x):
    return z3.IntVal(x)


def _S(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(x) for x in xs])


def _last_day(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _check(history, ledger, action):
    C = collections.OrderedDict()
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, e):
        C.setdefault(name, []).append(e)

    def ok(b):
        return T if b else F

    def finish():
        invs = []
        for n, l in C.items():
            invs.append((n, l[0] if len(l) == 1 else z3.And(*l)))
        if not invs:
            invs.append(("no checks", T))
        seen = []
        for u in unknown:
            if u not in seen:
                seen.append(u)
        return {"invariants": invs, "unknown": seen}

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("valid as_of date", F)
        return finish()
    period = "%04d-%02d" % (as_of.year, as_of.month)
    term_end = TERM_END_CO1 if as_of >= CO1_EFFECTIVE else TERM_END_ORIGINAL
    nte = NTE_CO1 if as_of >= CO1_EFFECTIVE else NTE_ORIGINAL

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    # ------------------------------------------------------------------
    # Milestone acceptance (only facts dated on or before as_of)
    # ------------------------------------------------------------------
    acc = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            acc[m] = min(acc.get(m, d), d)

    jids = set()
    for c in _lst(history.get("claims")):
        if not isinstance(c, dict):
            continue
        d = _d(c.get("claimed_date"))
        j = c.get("judgment")
        if (c.get("milestone") == SUBSTANTIAL_COMPLETION_MILESTONE and d is not None
                and d <= as_of and isinstance(j, str)):
            jids.add(j)
    decided = set()
    for dt in _lst(history.get("determinations")):
        if not isinstance(dt, dict):
            continue
        j = dt.get("judgment")
        d = _d(dt.get("date"))
        if j in jids and d is not None and d <= as_of:
            decided.add(j)
            if dt.get("granted") is True:
                m = SUBSTANTIAL_COMPLETION_MILESTONE
                acc[m] = min(acc.get(m, d), d)
    m2_pending = (SUBSTANTIAL_COMPLETION_MILESTONE not in acc
                  and any(j not in decided for j in jids))
    PENDING_MSG = ("Milestone M2 billed/recognised on a substantial-completion claim "
                   "with no recorded Client determination")

    # ------------------------------------------------------------------
    # Assignments and timecards
    # ------------------------------------------------------------------
    roles = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in roles:
            roles[a["id"]] = a.get("role")

    tcs = {}
    for t in _lst(history.get("timecards")):
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid in tcs:
            continue
        ws = _d(t.get("week_start"))
        hq = t.get("hours_q")
        if ws is None or not isinstance(hq, list) or len(hq) != 7:
            continue
        if not all(_isint(h) and h >= 0 for h in hq):
            continue
        if ws > as_of:
            continue
        tcs[tid] = (ws, list(hq), t.get("status"), t.get("billable"),
                    roles.get(t.get("assignment")))

    def eligible(tc):
        ws, hq, st, bl, role = tc
        out = []
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            good = (st == "Approved" and bl is True and role in RATES
                    and day >= TERM_START and SUPPORT_START <= day <= min(term_end, as_of))
            out.append(hq[i] if good else 0)
        return out

    rem = {tid: eligible(tc) for tid, tc in tcs.items()}

    def consume(it):
        tid = it.get("timecard")
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        h = it.get("hours_q")
        if not isinstance(tid, str) or tid not in rem or wf is None or wt is None or not _isint(h):
            return None, []
        ws = tcs[tid][0]
        idx = [i for i in range(7) if wf <= ws + datetime.timedelta(days=i) <= wt]
        avail = sum(rem[tid][i] for i in idx)
        take = max(0, min(h, avail))
        for i in idx:
            x = min(rem[tid][i], take)
            rem[tid][i] -= x
            take -= x
        return avail, idx

    led_bes = [b for b in _lst(ledger.get("billing_events")) if isinstance(b, dict)]
    post_bes_raw = _lst(post.get("billing_events"))
    post_bes = [b for b in post_bes_raw if isinstance(b, dict)]
    if len(post_bes) != len(post_bes_raw):
        add("well-formed billing events", F)
    led_rec = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    post_rec_raw = _lst(post.get("recognition"))
    post_rec = [r for r in post_rec_raw if isinstance(r, dict)]
    if len(post_rec) != len(post_rec_raw):
        add("well-formed recognition lines", F)

    def items_of(be):
        return _lst(be.get("items"))

    # ------------------------------------------------------------------
    # Billing-event ids unique
    # ------------------------------------------------------------------
    led_be_ids = set(b.get("id") for b in led_bes)
    seen_ids = set()
    for b in post_bes:
        bid = b.get("id")
        good = isinstance(bid, str) and bid not in led_be_ids and bid not in seen_ids
        add("unique billing event ids", ok(good))
        seen_ids.add(bid)

    # Ledger time consumes timecard hours first
    for b in led_bes:
        for it in items_of(b):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                consume(it)

    tm_amounts = []
    for b in led_bes:
        for it in items_of(b):
            if isinstance(it, dict) and it.get("category") == "Timecard" and _isint(it.get("amount")):
                tm_amounts.append(it["amount"])

    milestone_bill_count = collections.Counter()
    for b in led_bes:
        for it in items_of(b):
            if isinstance(it, dict) and it.get("category") == "Milestone":
                milestone_bill_count[it.get("milestone")] += 1

    # ------------------------------------------------------------------
    # Proposed billing events
    # ------------------------------------------------------------------
    for b in post_bes:
        bdate = _d(b.get("date"))
        add("invoice dated in the action month",
            ok(bdate is not None and bdate <= as_of
               and bdate.year == as_of.year and bdate.month == as_of.month))
        if not isinstance(b.get("items"), list):
            add("well-formed billing events", F)
        for it in items_of(b):
            if not isinstance(it, dict):
                add("allowed billing categories", F)
                continue
            cat = it.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                add("allowed billing categories", F)
                continue
            amt = it.get("amount")
            if cat == "Milestone":
                m = it.get("milestone")
                milestone_bill_count[m] += 1
                if m not in MILESTONES:
                    add("milestone is in the contract", F)
                    continue
                add("milestone amount", (_I(amt) == _I(MILESTONES[m])) if _isint(amt) else F)
                if m in acc:
                    add("milestone accepted before invoicing",
                        ok(bdate is not None and acc[m] <= bdate))
                elif m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_pending:
                    unknown.append(PENDING_MSG)
                else:
                    add("milestone accepted before invoicing", F)
            else:  # Timecard
                tid = it.get("timecard")
                h = it.get("hours_q")
                rate = it.get("rate")
                avail, idx = consume(it)
                if _isint(amt):
                    tm_amounts.append(amt)
                if not isinstance(tid, str) or tid not in tcs:
                    add("timecard exists", F)
                    continue
                ws, hq, st, bl, role = tcs[tid]
                add("timecard approved and billable", ok(st == "Approved" and bl is True))
                if role in RATES and _isint(rate):
                    add("rate for role", _I(rate) == _I(RATES[role]))
                else:
                    add("rate for role", F)
                if _isint(amt) and _isint(h) and _isint(rate):
                    add("timecard amount = hours x rate",
                        z3.And(_I(h) > 0, _I(4 * amt) == _I(h * rate)))
                else:
                    add("timecard amount = hours x rate", F)
                wf = _d(it.get("work_from"))
                wt = _d(it.get("work_to"))
                good_range = (wf is not None and wt is not None and wf <= wt and len(idx) > 0)
                add("work range within timecard week", ok(good_range))
                if avail is not None and _isint(h):
                    add("hours billable in support window and not already invoiced",
                        _I(h) <= _I(avail))
                else:
                    add("hours billable in support window and not already invoiced", F)
                add("time invoiced on the last day of the month",
                    ok(bdate is not None and _last_day(bdate)))

    # ------------------------------------------------------------------
    # Not-to-exceed and invoicing omissions
    # ------------------------------------------------------------------
    tm_total = sum(tm_amounts)
    add("not-to-exceed amount", _S(tm_amounts) <= _I(nte))
    headroom = nte - tm_total
    for tid, r in rem.items():
        role = tcs[tid][4]
        if role not in RATES:
            continue
        for x in r:
            if x > 0:
                add("all approved billable hours invoiced",
                    _I(4 * headroom) < _I(x * RATES[role]))

    for m in MILESTONES:
        if milestone_bill_count.get(m, 0) > 0:
            add("milestone invoiced once", _I(milestone_bill_count[m]) <= _I(1))
        if m in acc:
            add("accepted milestones invoiced", _I(milestone_bill_count.get(m, 0)) >= _I(1))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    be_map = {}
    for b in led_bes + post_bes:
        bid = b.get("id")
        if isinstance(bid, str) and bid not in be_map:
            be_map[bid] = b
    time_total = {}
    for bid, b in be_map.items():
        tot = 0
        for it in items_of(b):
            if isinstance(it, dict) and it.get("category") == "Timecard" and _isint(it.get("amount")):
                tot += it["amount"]
        time_total[bid] = tot

    led_rec_ids = set(r.get("id") for r in led_rec)
    all_rec = led_rec + post_rec
    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def key_of(r):
        s = src(r)
        t = s.get("type")
        if t == "milestone":
            return ("m", s.get("milestone"))
        if t == "timecard":
            return ("be", s.get("billing_event"))
        if t == "reversal":
            tgt = rec_by_id.get(s.get("reverses"))
            if tgt is not None and src(tgt).get("type") != "reversal":
                return key_of(tgt)
            return None
        return ("other", t)

    seen_rids = set()
    for r in post_rec:
        rid = r.get("id")
        add("unique recognition ids",
            ok(isinstance(rid, str) and rid not in led_rec_ids and rid not in seen_rids))
        seen_rids.add(rid)
        add("recognition in the action month", ok(r.get("period") == period))
        amt = r.get("amount")
        if not _isint(amt):
            add("recognition amount is integer cents", F)
            continue
        s = src(r)
        t = s.get("type")
        if t not in ALLOWED_RECOGNITION_SOURCES:
            add("allowed recognition sources", F)
            continue
        if t == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES:
                add("milestone is in the contract", F)
                continue
            add("milestone revenue amount", _I(amt) == _I(MILESTONES[m]))
            if m in acc:
                add("milestone revenue after acceptance", ok(acc[m] <= as_of))
            elif m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_pending:
                unknown.append(PENDING_MSG)
            else:
                add("milestone revenue after acceptance", F)
        elif t == "timecard":
            bid = s.get("billing_event")
            if not isinstance(bid, str) or bid not in be_map:
                add("time revenue references an invoice", F)
                continue
            bd = _d(be_map[bid].get("date"))
            add("time revenue not before invoice", ok(bd is not None and bd <= as_of))
            add("time revenue equals invoiced time",
                z3.And(_I(time_total[bid]) > 0, _I(amt) == _I(time_total[bid])))
        else:  # reversal
            tgt_id = s.get("reverses")
            tgt = rec_by_id.get(tgt_id) if tgt_id != rid else None
            reason = s.get("reason")
            if tgt is None or src(tgt).get("type") == "reversal" or not _isint(tgt.get("amount")):
                add("reversal references a recognised line", F)
                continue
            add("reversal amount undoes the line", _I(amt) == _I(-tgt["amount"]))
            add("reversal has a reason", ok(isinstance(reason, str) and reason.strip() != ""))

    rev_count = collections.Counter()
    for r in all_rec:
        s = src(r)
        if s.get("type") == "reversal":
            rev_count[s.get("reverses")] += 1
    for tgt, n in rev_count.items():
        if n > 1:
            add("line reversed at most once", _I(n) <= _I(1))

    net = collections.defaultdict(list)
    all_amounts = []
    for r in all_rec:
        amt = r.get("amount")
        if not _isint(amt):
            continue
        all_amounts.append(amt)
        k = key_of(r)
        if k is not None:
            net[k].append(amt)

    for m, val in MILESTONES.items():
        n = _S(net.get(("m", m), []))
        add("milestone revenue within milestone amount", z3.And(n >= 0, n <= _I(val)))
        if m in acc:
            add("accepted milestones recognised", n == _I(val))

    for bid, tot in time_total.items():
        if tot > 0:
            add("invoiced time recognised", _S(net.get(("be", bid), [])) == _I(tot))
    for k, vals in net.items():
        if k[0] == "be" and time_total.get(k[1], 0) == 0:
            add("time revenue equals invoiced time", _S(vals) == _I(0))

    add("cumulative revenue within transaction price",
        _S(all_amounts) <= _I(FIXED_FEE + nte))

    return finish()


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("checker could not evaluate posting", z3.BoolVal(False))],
                "unknown": []}
