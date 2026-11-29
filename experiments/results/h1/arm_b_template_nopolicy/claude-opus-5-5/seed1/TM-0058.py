import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign
# Quorum Peak Technologies, Inc. -> City of Easton Falls (T&M SOW, 2026-03-13)
# No Change Orders have been provided, so these terms apply for the whole life.
# ---------------------------------------------------------------------------
CONTRACT = "Quote-to-Cash Process Redesign"
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "City of Easton Falls"
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)

RATES = {                      # cents per hour
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
NTE_CENTS = 89900000           # $899,000 not-to-exceed for hourly services
MIN_QUARTER_STEP = max(RATES.values()) // 4   # smallest billable increment at top rate

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _ld(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _is_month_end(dt):
    return (dt + datetime.timedelta(days=1)).day == 1


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)
    IV = z3.IntVal

    def add(name, expr):
        inv.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", F)
        return {"invariants": inv, "unknown": unknown}
    as_of_period = as_of.strftime("%Y-%m")

    add("posting is made at a month end", T if _is_month_end(as_of) else F)
    add("posting not before the term begins",
        IV(as_of.toordinal()) >= IV(datetime.date(TERM_START.year, TERM_START.month, 1).toordinal()))

    post = _dict(action.get("post"))
    post_bes = [b for b in _ld(post.get("billing_events"))]
    post_recs = [r for r in _ld(post.get("recognition"))]
    led_bes = [b for b in _ld(ledger.get("billing_events")) if isinstance(b, dict)]
    led_recs = [r for r in _ld(ledger.get("recognition")) if isinstance(r, dict)]

    # ---------------- history (facts dated on or before as_of) -------------
    roles = {}
    for a in _ld(history.get("assignments")):
        if isinstance(a, dict) and a.get("id") is not None:
            roles[a.get("id")] = a.get("role")

    tcs = {}
    for t in _ld(history.get("timecards")):
        if not isinstance(t, dict):
            continue
        ws = _d(t.get("week_start"))
        if ws is None or ws > as_of:
            continue
        tcs[t.get("id")] = t

    def tc_day_hours(t, day):
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            return 0
        k = (day - ws).days
        if 0 <= k < len(hrs) and k < 7:
            v = _i(hrs[k])
            return v if v is not None else 0
        return 0

    def tc_rate(t):
        return RATES.get(roles.get(t.get("assignment")))

    def tc_eligible(t):
        return (t.get("status") == "Approved" and t.get("billable") is True
                and tc_rate(t) is not None)

    # ---------------- ledger coverage --------------------------------------
    def item_days(it):
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        if wf is None or wt is None or wf > wt or (wt - wf).days > 400:
            return set()
        return {wf + datetime.timedelta(days=k) for k in range((wt - wf).days + 1)}

    def amt(it):
        v = _i(_dict(it).get("amount"))
        return v if v is not None else 0

    led_cov = {}
    led_billed = 0
    for b in led_bes:
        for it in _ld(b.get("items")):
            if not isinstance(it, dict):
                continue
            led_billed += amt(it)
            if it.get("category") == "Timecard":
                led_cov.setdefault(it.get("timecard"), set()).update(item_days(it))

    # eligible, unbilled work through as_of
    eligible_days = []   # (tc_id, day, hours_q, rate)
    for tid, t in tcs.items():
        if not tc_eligible(t):
            continue
        ws = _d(t.get("week_start"))
        for k in range(7):
            day = ws + datetime.timedelta(days=k)
            if day > as_of or day < TERM_START or day > TERM_END:
                continue
            h = tc_day_hours(t, day)
            if h > 0:
                eligible_days.append((tid, day, h, tc_rate(t)))
    unbilled = [e for e in eligible_days if e[1] not in led_cov.get(e[0], set())]
    unbilled_amt = sum(h * r // 4 for (_, _, h, r) in unbilled)
    cap_binding = led_billed + unbilled_amt > NTE_CENTS

    # ---------------- billing events in post -------------------------------
    led_be_ids = {b.get("id") for b in led_bes}
    seen_be = set()
    post_cov_items = []   # (tc, days)
    post_billed = 0
    post_be_time = {}
    for bi, b in enumerate(post_bes):
        tag = f"BE[{bi}]"
        if not isinstance(b, dict):
            add(f"{tag} well-formed billing event", F)
            continue
        bid = b.get("id")
        tag = f"BE {bid}"
        add(f"{tag} id is new and unique",
            T if (bid is not None and bid not in led_be_ids and bid not in seen_be) else F)
        seen_be.add(bid)
        bd = _d(b.get("date"))
        add(f"{tag} invoiced on the action month end",
            (IV(bd.toordinal()) == IV(as_of.toordinal())) if bd else F)
        items = _ld(b.get("items"))
        add(f"{tag} has at least one item", T if items else F)
        ttot = 0
        for ii, it in enumerate(items):
            itag = f"{tag} item {ii}"
            if not isinstance(it, dict):
                add(f"{itag} well-formed", F)
                continue
            a = _i(it.get("amount"))
            post_billed += a if a is not None else 0
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                add(f"{itag} category {cat} not allowed under T&M SOW", F)
                continue
            ttot += a if a is not None else 0
            tid = it.get("timecard")
            t = tcs.get(tid)
            if t is None:
                add(f"{itag} timecard {tid} exists and dated by as_of", F)
                continue
            add(f"{itag} timecard approved", T if t.get("status") == "Approved" else F)
            add(f"{itag} timecard billable", T if t.get("billable") is True else F)
            rate_c = tc_rate(t)
            r = _i(it.get("rate"))
            h = _i(it.get("hours_q"))
            if rate_c is None:
                add(f"{itag} role has a contract rate", F)
            else:
                add(f"{itag} rate equals role rate",
                    (IV(r) == IV(rate_c)) if r is not None else F)
            if a is None or h is None or r is None:
                add(f"{itag} numeric fields present", F)
                continue
            add(f"{itag} amount = hours x rate", IV(a) * 4 == IV(h) * IV(r))
            add(f"{itag} positive hours", IV(h) > 0)
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            ws = _d(t.get("week_start"))
            if wf is None or wt is None or ws is None:
                add(f"{itag} work dates valid", F)
                continue
            add(f"{itag} work range ordered", IV(wf.toordinal()) <= IV(wt.toordinal()))
            add(f"{itag} work within timecard week",
                z3.And(IV(wf.toordinal()) >= IV(ws.toordinal()),
                       IV(wt.toordinal()) <= IV(ws.toordinal() + 6)))
            add(f"{itag} work within term",
                z3.And(IV(wf.toordinal()) >= IV(TERM_START.toordinal()),
                       IV(wt.toordinal()) <= IV(TERM_END.toordinal())))
            add(f"{itag} work not after invoice date",
                IV(wt.toordinal()) <= IV(as_of.toordinal()))
            days = item_days(it)
            rsum = sum(tc_day_hours(t, dd) for dd in days)
            if cap_binding:
                add(f"{itag} hours do not exceed timecard hours", IV(h) <= IV(rsum))
            else:
                add(f"{itag} hours equal timecard hours in range", IV(h) == IV(rsum))
            dup_led = len(days & led_cov.get(tid, set()))
            dup_post = sum(len(days & ds) for (pt, ds) in post_cov_items if pt == tid)
            add(f"{itag} not previously invoiced", IV(dup_led) == 0)
            add(f"{itag} not duplicated in this posting", IV(dup_post) == 0)
            post_cov_items.append((tid, days))
        post_be_time[bid] = ttot

    cum_billed = led_billed + post_billed
    add("cumulative hourly fees within not-to-exceed",
        IV(cum_billed) <= IV(NTE_CENTS))

    # completeness: all approved billable hours through month end invoiced
    post_cov = {}
    for tid, ds in post_cov_items:
        post_cov.setdefault(tid, set()).update(ds)
    if not cap_binding:
        missing = [e for e in unbilled if e[1] not in post_cov.get(e[0], set())]
        add("all approved billable hours through month end are invoiced",
            IV(len(missing)) == 0)
    else:
        add("invoicing reaches the not-to-exceed when hours exceed it",
            IV(NTE_CENTS) - IV(cum_billed) < IV(MIN_QUARTER_STEP))

    # ---------------- recognition ------------------------------------------
    all_be_time = {}
    all_be_date = {}
    for b in led_bes:
        all_be_time[b.get("id")] = sum(amt(it) for it in _ld(b.get("items"))
                                       if isinstance(it, dict) and it.get("category") == "Timecard")
        all_be_date[b.get("id")] = _d(b.get("date"))
    for b in post_bes:
        if isinstance(b, dict):
            all_be_time[b.get("id")] = post_be_time.get(b.get("id"), 0)
            all_be_date[b.get("id")] = _d(b.get("date"))

    rec_by_id = {}
    for r in led_recs:
        rec_by_id[r.get("id")] = r
    led_rec_ids = set(rec_by_id.keys())
    reversed_targets = {}
    for r in led_recs:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal":
            reversed_targets[s.get("reverses")] = reversed_targets.get(s.get("reverses"), 0) + 1

    touched = set(b.get("id") for b in post_bes if isinstance(b, dict) and post_be_time.get(b.get("id"), 0) != 0)
    seen_rec = set()
    for ri, r in enumerate(post_recs):
        if not isinstance(r, dict):
            add(f"REC[{ri}] well-formed", F)
            continue
        rid = r.get("id")
        tag = f"REC {rid}"
        add(f"{tag} id is new and unique",
            T if (rid is not None and rid not in led_rec_ids and rid not in seen_rec) else F)
        seen_rec.add(rid)
        add(f"{tag} recognised in the action month",
            T if r.get("period") == as_of_period else F)
        a = _i(r.get("amount"))
        if a is None:
            add(f"{tag} amount is an integer", F)
            continue
        s = _dict(r.get("source"))
        st = s.get("type")
        if st not in ALLOWED_REC_SOURCES:
            add(f"{tag} source type {st} not allowed under T&M SOW", F)
            rec_by_id[rid] = r
            continue
        if st == "timecard":
            be = s.get("billing_event")
            if be not in all_be_time:
                add(f"{tag} billing event exists", F)
            else:
                bdt = all_be_date.get(be)
                add(f"{tag} billing event dated by as_of",
                    (IV(bdt.toordinal()) <= IV(as_of.toordinal())) if bdt else F)
                add(f"{tag} amount equals invoiced time", IV(a) == IV(all_be_time[be]))
                add(f"{tag} positive amount", IV(a) > 0)
                touched.add(be)
        else:
            tgt_id = s.get("reverses")
            tgt = rec_by_id.get(tgt_id)
            reason = s.get("reason")
            add(f"{tag} reversal has a reason",
                T if isinstance(reason, str) and reason.strip() else F)
            if tgt is None:
                add(f"{tag} reversed line exists", F)
            else:
                ts = _dict(tgt.get("source"))
                ta = _i(tgt.get("amount"))
                add(f"{tag} does not reverse a reversal", T if ts.get("type") != "reversal" else F)
                add(f"{tag} reverses the full original amount",
                    (IV(a) == -IV(ta)) if ta is not None else F)
                add(f"{tag} line not already reversed",
                    IV(reversed_targets.get(tgt_id, 0)) == 0)
                if ts.get("type") == "timecard":
                    touched.add(ts.get("billing_event"))
            reversed_targets[tgt_id] = reversed_targets.get(tgt_id, 0) + 1
        rec_by_id[rid] = r

    # net recognition per billing event = invoiced time (right-to-invoice expedient)
    all_recs = led_recs + [r for r in post_recs if isinstance(r, dict)]
    all_rec_map = {r.get("id"): r for r in all_recs}

    def rec_event(r):
        s = _dict(r.get("source"))
        if s.get("type") == "timecard":
            return s.get("billing_event")
        if s.get("type") == "reversal":
            t = all_rec_map.get(s.get("reverses"))
            if t is not None and _dict(t.get("source")).get("type") == "timecard":
                return _dict(t.get("source")).get("billing_event")
        return None

    for be in sorted(touched, key=lambda x: str(x)):
        net = sum((_i(r.get("amount")) or 0) for r in all_recs if rec_event(r) == be)
        add(f"net revenue for {be} equals its invoiced time",
            IV(net) == IV(all_be_time.get(be, 0)))

    cum_rev = sum((_i(r.get("amount")) or 0) for r in all_recs)
    add("cumulative revenue within not-to-exceed", IV(cum_rev) <= IV(NTE_CENTS))
    add("cumulative revenue not above cumulative billing", IV(cum_rev) <= IV(cum_billed))

    return {"invariants": inv, "unknown": unknown}
