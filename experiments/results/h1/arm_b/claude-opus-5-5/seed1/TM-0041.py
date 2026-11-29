import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Reporting and Analytics Uplift"
# Alder & Finch Consulting, LLP -> Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)

BASE_RATES = {                      # cents per hour
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}

# Change Order No. 1: signed 2026-05-04, effective 2026-05-13
CO1_EFFECTIVE = datetime.date(2026, 5, 13)
CO1_RATES = {"Engagement Manager": 31500}

NTE_CAP = 45400000                  # $454,000 in cents; never raised by a Change Order

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _rate_on(role, d):
    if d is None:
        return None
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role in CO1_RATES and d >= CO1_EFFECTIVE:
        return CO1_RATES[role]
    return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _and(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    inv = []

    inv.append(("action dated at a month end", z3.BoolVal(_is_month_end(as_of))))
    if as_of is None:
        return {"invariants": inv, "unknown": []}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    # --- history -----------------------------------------------------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if "id" in a and a["id"] not in assignments:
            assignments[a["id"]] = a

    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        ws = _date(t.get("week_start"))
        if ws is None or ws > as_of:
            continue                       # only facts on or before as_of
        if "id" in t and t["id"] not in timecards:
            timecards[t["id"]] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if a else None

    def tc_days(tc):
        """list of (date, hours_q) for the week, only valid ints"""
        ws = _date(tc.get("week_start"))
        hrs = _list(tc.get("hours_q"))
        out = []
        if ws is None:
            return out
        for i in range(min(7, len(hrs))):
            h = _int(hrs[i])
            out.append((ws + datetime.timedelta(days=i), h if h is not None else 0))
        return out

    def tc_eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and tc_role(tc) is not None)

    # --- ledger + post billing --------------------------------------------
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_events = [_dict(e) for e in _list(post.get("billing_events"))]
    all_events = led_events + post_events

    # flat list of timecard items: (event, item, posted?)
    tc_items = []
    for e in led_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                tc_items.append((e, it, False))
    for e in post_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                tc_items.append((e, it, True))

    total_billed = 0
    for (_, it, _) in tc_items:
        a = _int(it.get("amount"))
        if a is not None:
            total_billed += a
    TB = z3.IntVal(total_billed)
    CAP = z3.IntVal(NTE_CAP)

    # --- billing invariants on posted events -------------------------------
    ev_ids_led = [e.get("id") for e in led_events]
    ev_ids_post = [e.get("id") for e in post_events]
    inv.append(("billing event ids unique",
                z3.BoolVal(all(i is not None for i in ev_ids_post) and
                           len(set(ev_ids_post)) == len(ev_ids_post) and
                           not (set(ev_ids_post) & set(ev_ids_led)))))

    inv.append(("invoice dated on as_of month end",
                _and(z3.BoolVal(_date(e.get("date")) == as_of and _is_month_end(as_of))
                     for e in post_events)))

    cat_ok = []
    for e in post_events:
        items = _list(e.get("items"))
        cat_ok.append(z3.BoolVal(len(items) > 0))
        for it in items:
            cat_ok.append(z3.BoolVal(_dict(it).get("category") in ALLOWED_ITEM_CATEGORIES))
    inv.append(("only hourly timecard items allowed (T&M)", _and(cat_ok)))

    elig_c, dates_c, rate_c, amt_c, hrs_c = [], [], [], [], []
    for (e, it, posted) in tc_items:
        if not posted:
            continue
        tc = timecards.get(it.get("timecard"))
        elig_c.append(z3.BoolVal(tc is not None and tc_eligible(tc)))
        wf, wt = _date(it.get("work_from")), _date(it.get("work_to"))
        ed = _date(e.get("date"))
        h = _int(it.get("hours_q"))
        r = _int(it.get("rate"))
        a = _int(it.get("amount"))
        if tc is None or wf is None or wt is None:
            dates_c.append(z3.BoolVal(False))
            rate_c.append(z3.BoolVal(False))
            hrs_c.append(z3.BoolVal(False))
        else:
            ws = _date(tc.get("week_start"))
            we = ws + datetime.timedelta(days=6)
            ok = (wf <= wt and ws <= wf and wt <= we and wf >= TERM_START
                  and wt <= TERM_END and wt <= as_of and (ed is None or wt <= ed))
            dates_c.append(z3.BoolVal(ok))
            role = tc_role(tc)
            rng = [(d, hq) for (d, hq) in tc_days(tc) if wf <= d <= wt]
            worked = [(d, hq) for (d, hq) in rng if hq > 0]
            rs = []
            for (d, hq) in worked:
                rr = _rate_on(role, d)
                rs.append(z3.BoolVal(rr is not None and r is not None and rr == r))
            if not worked:
                rs.append(z3.BoolVal(False))
            rate_c.append(_and(rs))
            rng_sum = sum(hq for (_, hq) in rng)
            if h is None:
                hrs_c.append(z3.BoolVal(False))
            else:
                H, S = z3.IntVal(h), z3.IntVal(rng_sum)
                hrs_c.append(z3.Or(H == S,
                                   z3.And(H > 0, H < S, TB == CAP)))
        if h is None or r is None or a is None:
            amt_c.append(z3.BoolVal(False))
        else:
            amt_c.append(z3.And(z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r),
                                z3.IntVal(a) > 0))
    inv.append(("timecard approved, billable and on a valid assignment", _and(elig_c)))
    inv.append(("work dates within timecard week, term and invoice date", _and(dates_c)))
    inv.append(("rate equals role rate on work date", _and(rate_c)))
    inv.append(("amount equals hours times rate", _and(amt_c)))
    inv.append(("hours match approved timecard hours", _and(hrs_c)))

    # duplicates: a worked day of a timecard billed at most once
    dup_ok = True
    seen = {}  # (tc, date) -> count, with posted flag
    for (e, it, posted) in tc_items:
        tc = timecards.get(it.get("timecard"))
        wf, wt = _date(it.get("work_from")), _date(it.get("work_to"))
        if tc is None or wf is None or wt is None:
            continue
        for (d, hq) in tc_days(tc):
            if hq > 0 and wf <= d <= wt:
                key = (tc.get("id"), d)
                seen.setdefault(key, []).append(posted)
    for key, flags in seen.items():
        if len(flags) > 1 and any(flags):
            dup_ok = False
    inv.append(("no hours billed twice", z3.BoolVal(dup_ok)))

    inv.append(("not-to-exceed amount respected", TB <= CAP))

    # omission: all approved billable hours up to as_of billed, unless NTE blocks
    covered = set(seen.keys())
    uncovered_amounts = []
    for tc in timecards.values():
        if not tc_eligible(tc):
            continue
        role = tc_role(tc)
        for (d, hq) in tc_days(tc):
            if hq <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                continue
            rr = _rate_on(role, d)
            if rr is None:
                continue
            if (tc.get("id"), d) not in covered:
                uncovered_amounts.append(hq * rr // 4)
    if uncovered_amounts:
        inv.append(("all approved billable hours invoiced (unless NTE reached)",
                    (CAP - TB) < z3.IntVal(min(uncovered_amounts))))
    else:
        inv.append(("all approved billable hours invoiced (unless NTE reached)",
                    z3.BoolVal(True)))

    # --- recognition --------------------------------------------------------
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_rec = led_rec + post_rec
    rec_by_id = {}
    for r in all_rec:
        if "id" in r and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r

    rid_led = [r.get("id") for r in led_rec]
    rid_post = [r.get("id") for r in post_rec]
    inv.append(("recognition ids unique",
                z3.BoolVal(all(i is not None for i in rid_post) and
                           len(set(rid_post)) == len(rid_post) and
                           not (set(rid_post) & set(rid_led)))))

    ev_by_id = {}
    for e in all_events:
        if "id" in e and e["id"] not in ev_by_id:
            ev_by_id[e["id"]] = e

    def ev_total(e):
        s = 0
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                s += a if a is not None else 0
        return s

    type_c, period_c, src_c, rev_c = [], [], [], []
    check_events = set(i for i in ev_ids_post if i is not None)
    for r in post_rec:
        src = _dict(r.get("source"))
        t = src.get("type")
        type_c.append(z3.BoolVal(t in ALLOWED_REC_TYPES))
        period_c.append(z3.BoolVal(r.get("period") == as_of_period))
        amt = _int(r.get("amount"))
        if t == "timecard":
            be = ev_by_id.get(src.get("billing_event"))
            ok = be is not None and amt is not None and amt > 0
            if be is not None:
                ed = _date(be.get("date"))
                ok = ok and ed is not None and r.get("period") == "%04d-%02d" % (ed.year, ed.month)
                check_events.add(be.get("id"))
            src_c.append(z3.BoolVal(ok))
        elif t == "reversal":
            tgt = rec_by_id.get(src.get("reverses"))
            ok = (tgt is not None and tgt is not r and amt is not None
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            if ok:
                tsrc = _dict(tgt.get("source"))
                ta = _int(tgt.get("amount"))
                ok = tsrc.get("type") != "reversal" and ta is not None and amt == -ta
                n_rev = sum(1 for x in all_rec
                            if _dict(x.get("source")).get("type") == "reversal"
                            and _dict(x.get("source")).get("reverses") == tgt.get("id"))
                ok = ok and n_rev == 1
                if tsrc.get("type") == "timecard" and tsrc.get("billing_event") is not None:
                    check_events.add(tsrc.get("billing_event"))
            rev_c.append(z3.BoolVal(bool(ok)))
    inv.append(("only invoiced-time revenue (fees earned when invoiced)", _and(type_c)))
    inv.append(("revenue posted in the as_of month", _and(period_c)))
    inv.append(("revenue line refers to an invoice of its month", _and(src_c)))
    inv.append(("reversal explicit and matches the line it reverses", _and(rev_c)))

    # net revenue per invoice equals invoiced time
    net_c = []
    for eid in check_events:
        e = ev_by_id.get(eid)
        if e is None:
            net_c.append(z3.BoolVal(False))
            continue
        lines = [x for x in all_rec
                 if _dict(x.get("source")).get("type") == "timecard"
                 and _dict(x.get("source")).get("billing_event") == eid]
        line_ids = set(x.get("id") for x in lines)
        revs = [x for x in all_rec
                if _dict(x.get("source")).get("type") == "reversal"
                and _dict(x.get("source")).get("reverses") in line_ids]
        terms = [z3.IntVal(_int(x.get("amount")) or 0) for x in lines + revs]
        net = z3.Sum(terms) if terms else z3.IntVal(0)
        net_c.append(net == z3.IntVal(ev_total(e)))
    inv.append(("revenue equals invoiced time for each invoice", _and(net_c)))

    total_rev = sum((_int(x.get("amount")) or 0) for x in all_rec)
    inv.append(("cumulative revenue within billing and NTE",
                z3.And(z3.IntVal(total_rev) <= TB, z3.IntVal(total_rev) <= CAP)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed posting", z3.BoolVal(False))],
                "unknown": []}
