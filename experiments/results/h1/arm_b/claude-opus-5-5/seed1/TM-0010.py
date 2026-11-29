import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Legacy Data Remediation (T&M SOW dated 2025-07-23)
# Provider: Ironbridge Professional Services, LLC
# Client:   Granite Basin Water District
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 8, 11)
TERM_END = datetime.date(2025, 12, 16)
NTE_CENTS = 28100000  # $281,000 not-to-exceed for hourly services

CO1_EFFECTIVE = datetime.date(2025, 10, 12)  # Developer $195
CO2_EFFECTIVE = datetime.date(2025, 11, 2)   # SA $285, Developer $220 (expressly overrides CO1)

ROLE_SA = "Solution Architect"
ROLE_DEV = "Developer"

ALLOWED_ITEM_CATEGORIES = ("Timecard",)
ALLOWED_REC_SOURCES = ("timecard", "reversal")


def _rate_for(role, d):
    """Rate in cents/hour for a role on a work date, applying change orders from effective dates."""
    if d is None:
        return None
    if role == ROLE_SA:
        if d >= CO2_EFFECTIVE:
            return 28500
        return 25500
    if role == ROLE_DEV:
        if d >= CO2_EFFECTIVE:
            return 22000   # CO2 expressly overrides CO1
        if d >= CO1_EFFECTIVE:
            return 19500
        return 18500
    return None


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ti(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dicts(x):
    return [e for e in _lst(x) if isinstance(e, dict)]


def _and(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    if len(conds) == 1:
        return conds[0]
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post")
    post = post if isinstance(post, dict) else {}

    F = z3.BoolVal(False)
    T = z3.BoolVal(True)
    I = z3.IntVal

    as_of_s = action.get("as_of")
    as_of = _pd(as_of_s)
    period = as_of.strftime("%Y-%m") if as_of else None

    inv = []

    def add(name, conds):
        inv.append((name, _and(conds)))

    # ----------------------------------------------------------- raw lists
    raw_post_be = _lst(post.get("billing_events"))
    raw_post_rec = _lst(post.get("recognition"))
    L_be = _dicts(ledger.get("billing_events"))
    P_be = _dicts(raw_post_be)
    L_rec = _dicts(ledger.get("recognition"))
    P_rec = _dicts(raw_post_rec)

    # well-formedness of posted records
    wf = []
    if len(P_be) != len(raw_post_be) or len(P_rec) != len(raw_post_rec):
        wf.append(F)
    add("well_formed_records", wf)

    # ----------------------------------------------------------- as_of
    me = []
    if as_of is None:
        me.append(F)
    else:
        last = calendar.monthrange(as_of.year, as_of.month)[1]
        me.append(I(as_of.day) == I(last))
    add("posting_at_month_end", me)

    # ----------------------------------------------------------- history
    roles = {}
    for a in _dicts(history.get("assignments")):
        if isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    tcs = {}
    for tc in _dicts(history.get("timecards")):
        ws = _pd(tc.get("week_start"))
        if ws is None or as_of is None or ws > as_of:
            continue
        if not isinstance(tc.get("id"), str):
            continue
        tcs[tc["id"]] = tc

    def tc_days(tc):
        """list of (date, hours_q) for a timecard, or None."""
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        out = []
        for i in range(7):
            h = _ti(hrs[i])
            if h is None or h < 0:
                return None
            out.append((ws + datetime.timedelta(days=i), h))
        return out

    def tc_role(tc):
        return roles.get(tc.get("assignment"))

    # ----------------------------------------------------------- unique ids
    uq = []
    l_be_ids = [b.get("id") for b in L_be]
    p_be_ids = [b.get("id") for b in P_be]
    for bid in p_be_ids:
        if not isinstance(bid, str) or bid in l_be_ids or p_be_ids.count(bid) > 1:
            uq.append(F)
    l_rec_ids = [r.get("id") for r in L_rec]
    p_rec_ids = [r.get("id") for r in P_rec]
    for rid in p_rec_ids:
        if not isinstance(rid, str) or rid in l_rec_ids or p_rec_ids.count(rid) > 1:
            uq.append(F)
    add("unique_ids", uq)

    # ----------------------------------------------------------- billing date
    bd = []
    for b in P_be:
        if as_of_s is None or not isinstance(b.get("date"), str) or b.get("date") != as_of_s:
            bd.append(F)
        if not isinstance(b.get("items"), list):
            bd.append(F)
    add("invoice_dated_on_posting_month_end", bd)

    # ----------------------------------------------------------- collect items
    all_items = []  # (item, posted, be_id)
    for b in L_be:
        for it in _dicts(b.get("items")):
            all_items.append((it, False, b.get("id")))
    for b in P_be:
        raw_items = _lst(b.get("items"))
        for it in raw_items:
            if not isinstance(it, dict):
                all_items.append(({"category": None}, True, b.get("id")))
            else:
                all_items.append((it, True, b.get("id")))

    # cumulative billed for hourly services (Timecard items)
    billed_amounts = []
    for it, posted, _ in all_items:
        if it.get("category") == "Timecard":
            a = _ti(it.get("amount"))
            if a is not None:
                billed_amounts.append(a)
    total_billed_py = sum(billed_amounts)
    total_billed = z3.Sum(*[I(a) for a in billed_amounts]) if billed_amounts else I(0)

    # ----------------------------------------------------------- per-item checks
    cat_c, tc_c, range_c, term_c, future_c, rate_c, amt_c, hrs_c = [], [], [], [], [], [], [], []
    coverage = {}  # (tcid, date) -> count of items covering a worked day
    posted_keys = set()

    for it, posted, be_id in all_items:
        cat = it.get("category")
        if posted and cat not in ALLOWED_ITEM_CATEGORIES:
            cat_c.append(F)
            continue
        if cat != "Timecard":
            continue
        tcid = it.get("timecard")
        tc = tcs.get(tcid) if isinstance(tcid, str) else None
        days = tc_days(tc) if tc is not None else None
        wfr = _pd(it.get("work_from"))
        wto = _pd(it.get("work_to"))

        # coverage for duplicate / completeness detection
        if days is not None and wfr is not None and wto is not None:
            for d, h in days:
                if wfr <= d <= wto and h > 0:
                    coverage[(tcid, d)] = coverage.get((tcid, d), 0) + 1
                    if posted:
                        posted_keys.add((tcid, d))

        if not posted:
            continue

        # timecard validity
        if tc is None or days is None:
            tc_c.append(F)
            continue
        role = tc_role(tc)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            tc_c.append(F)
        if role not in (ROLE_SA, ROLE_DEV):
            tc_c.append(F)
            continue

        ws = days[0][0]
        we = days[6][0]
        if wfr is None or wto is None or wfr > wto or wfr < ws or wto > we:
            range_c.append(F)
            continue

        worked = [(d, h) for d, h in days if wfr <= d <= wto and h > 0]
        for d, h in worked:
            if d < TERM_START or d > TERM_END:
                term_c.append(F)
            if as_of is None or d > as_of:
                future_c.append(F)

        ih = _ti(it.get("hours_q"))
        ir = _ti(it.get("rate"))
        ia = _ti(it.get("amount"))
        if ih is None or ir is None or ia is None:
            amt_c.append(F)
            continue

        for d, h in worked:
            r = _rate_for(role, d)
            if r is None:
                rate_c.append(F)
            else:
                rate_c.append(I(ir) == I(r))
        if not worked:
            rate_c.append(F)

        amt_c.append(I(ih) * I(ir) == I(4) * I(ia))
        amt_c.append(I(ia) > I(0))

        H = sum(h for _, h in worked)
        hrs_c.append(I(ih) > I(0))
        # full hours, or partial only where the NTE is reached exactly
        hrs_c.append(z3.Or(I(ih) == I(H),
                           z3.And(I(ih) < I(H), total_billed == I(NTE_CENTS))))

    add("only_hourly_timecard_items", cat_c)
    add("timecard_approved_billable_known_role", tc_c)
    add("work_range_within_timecard_week", range_c)
    add("work_within_term", term_c)
    add("no_billing_of_future_work", future_c)
    add("rate_matches_role_and_work_date", rate_c)
    add("amount_equals_hours_times_rate", amt_c)
    add("hours_match_timecard", hrs_c)

    # ----------------------------------------------------------- duplicates
    dup = []
    for key in posted_keys:
        dup.append(I(coverage.get(key, 0)) <= I(1))
    add("no_double_billing", dup)

    # ----------------------------------------------------------- NTE
    add("not_to_exceed", [total_billed <= I(NTE_CENTS)])

    # ----------------------------------------------------------- completeness
    comp = []
    if as_of is not None:
        unbilled = []
        for tcid, tc in tcs.items():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            role = tc_role(tc)
            days = tc_days(tc)
            if days is None or role not in (ROLE_SA, ROLE_DEV):
                continue
            for d, h in days:
                if h <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                    continue
                if coverage.get((tcid, d), 0) > 0:
                    continue
                r = _rate_for(role, d)
                unbilled.append(h * r // 4)
        if unbilled:
            comp.append(z3.Or(z3.Sum(*[I(u) for u in unbilled]) == I(0),
                              I(NTE_CENTS) - total_billed < I(min(unbilled))))
    add("all_approved_hours_invoiced", comp)

    # ----------------------------------------------------------- recognition
    all_rec = L_rec + P_rec
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str):
            rec_by_id.setdefault(r["id"], r)
    all_be = {}
    for b in L_be + P_be:
        if isinstance(b.get("id"), str):
            all_be.setdefault(b["id"], b)

    src_c, per_c, rev_c = [], [], []
    touched_be = set(i for i in p_be_ids if isinstance(i, str))

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    reversal_counts = {}
    for r in all_rec:
        s = src(r)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            reversal_counts[s["reverses"]] = reversal_counts.get(s["reverses"], 0) + 1

    for r in P_rec:
        s = src(r)
        st = s.get("type")
        amt = _ti(r.get("amount"))
        if r.get("period") != period or period is None:
            per_c.append(F)
        if st not in ALLOWED_REC_SOURCES or amt is None:
            src_c.append(F)
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            if not isinstance(beid, str) or beid not in all_be:
                src_c.append(F)
            else:
                touched_be.add(beid)
            src_c.append(I(amt) > I(0))
        else:
            orig_id = s.get("reverses")
            orig = rec_by_id.get(orig_id) if isinstance(orig_id, str) else None
            if orig is None or src(orig).get("type") == "reversal":
                rev_c.append(F)
                continue
            oa = _ti(orig.get("amount"))
            if oa is None:
                rev_c.append(F)
                continue
            rev_c.append(I(amt) == I(-oa))
            rev_c.append(I(reversal_counts.get(orig_id, 0)) <= I(1))
            if not isinstance(s.get("reason"), str) or not s.get("reason"):
                rev_c.append(F)
            ob = src(orig).get("billing_event")
            if isinstance(ob, str):
                touched_be.add(ob)

    add("recognition_source_allowed", src_c)
    add("recognition_in_posting_period", per_c)
    add("reversal_valid", rev_c)

    # revenue equals amount invoiced, per billing event (fees earned when invoiced)
    match = []
    for beid in sorted(touched_be):
        b = all_be.get(beid)
        if b is None:
            match.append(F)
            continue
        billed = []
        for it in _dicts(b.get("items")):
            if it.get("category") == "Timecard":
                a = _ti(it.get("amount"))
                if a is not None:
                    billed.append(a)
        recog = []
        for r in all_rec:
            s = src(r)
            a = _ti(r.get("amount"))
            if a is None:
                continue
            if s.get("type") == "timecard" and s.get("billing_event") == beid:
                recog.append(a)
            elif s.get("type") == "reversal":
                o = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
                if o is not None and src(o).get("type") == "timecard" and src(o).get("billing_event") == beid:
                    recog.append(a)
        bsum = z3.Sum(*[I(x) for x in billed]) if billed else I(0)
        rsum = z3.Sum(*[I(x) for x in recog]) if recog else I(0)
        match.append(rsum == bsum)
    add("revenue_equals_invoiced", match)

    # cumulative revenue cannot exceed cumulative billed / NTE
    all_rec_amts = [_ti(r.get("amount")) for r in all_rec if _ti(r.get("amount")) is not None]
    rec_total = z3.Sum(*[I(x) for x in all_rec_amts]) if all_rec_amts else I(0)
    add("cumulative_revenue_within_cap", [rec_total <= I(NTE_CENTS), rec_total <= total_billed])

    return {"invariants": inv, "unknown": []}
