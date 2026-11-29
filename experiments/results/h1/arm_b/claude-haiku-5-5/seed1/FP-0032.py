import z3

# ---- Contract figures (integer cents / yyyymmdd) ----
FEE_BASE = 282000            # SOW total fixed fee
M4_FEE_ADD = 45000           # CO1: added to total fixed fee
CO1_EFF = 20260622           # Change Order 1 effective date
CO2_EFF = 20260729           # Change Order 2 effective date (M3 target date and term only)
MILESTONES = ("M1", "M2", "M3", "M4")


def _date(s):
    try:
        y, m, d = str(s).split("-")
        y, m, d = int(y), int(m), int(d)
        if not (1 <= m <= 12 and 1 <= d <= 31):
            return None
        return y * 10000 + m * 100 + d
    except Exception:
        return None


def _period(s):
    try:
        y, m = str(s).split("-")
        y, m = int(y), int(m)
        if not (1 <= m <= 12):
            return None
        return y * 100 + m
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _schedule(m, d):
    """Milestone amount in force on date d (yyyymmdd); None if not a milestone then."""
    if d is None:
        return None
    if m == "M1":
        return 113500 if d >= CO1_EFF else 106000
    if m == "M2":
        return 106000
    if m == "M3":
        return 62500 if d >= CO1_EFF else 70000
    if m == "M4":
        return 45000 if d >= CO1_EFF else None
    return None


def _fee(d):
    if d is None:
        return FEE_BASE
    return FEE_BASE + (M4_FEE_ADD if d >= CO1_EFF else 0)


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _b(x):
    if isinstance(x, bool):
        return z3.BoolVal(x)
    return x


def _all(xs):
    xs = [_b(x) for x in xs]
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _zsum(xs):
    xs = [z3.IntVal(x) for x in xs]
    if not xs:
        return z3.IntVal(0)
    if len(xs) == 1:
        return xs[0]
    return z3.Sum(xs)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    as_of_m = as_of // 100 if as_of is not None else None
    post = _dict(action.get("post"))

    l_bes = _list(ledger.get("billing_events"))
    l_rec = _list(ledger.get("recognition"))
    p_bes = _list(post.get("billing_events"))
    p_rec = _list(post.get("recognition"))

    unknown = []

    # ---- acceptances on or before as_of: earliest date per milestone ----
    approved = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        d = _date(a.get("actual_date"))
        m = a.get("milestone")
        if d is None or as_of is None or d > as_of:
            continue
        if m not in approved or d < approved[m]:
            approved[m] = d

    # ---- judgment matters: a pending claim needs a person ----
    dets = [x for x in _list(history.get("determinations")) if isinstance(x, dict)]
    for c in _list(history.get("claims")):
        if not isinstance(c, dict):
            continue
        cd = _date(c.get("claimed_date"))
        if cd is None or as_of is None or cd > as_of:
            continue
        j = c.get("judgment")
        decided = any(
            x.get("judgment") == j and _date(x.get("date")) is not None
            and _date(x.get("date")) <= as_of for x in dets)
        if not decided:
            unknown.append(f"claim under {j} for {c.get('milestone')} has no determination on or before as_of")
    for x in dets:
        xd = _date(x.get("date"))
        if x.get("granted") is True and _is_int(x.get("amount")) and x.get("amount") > 0 \
                and xd is not None and as_of is not None and xd <= as_of:
            unknown.append(f"granted determination under {x.get('judgment')} carries an amount; "
                           "the SOW has no pricing mechanism for it")

    # ---- flatten ledger and post ----
    well = []          # python bools: well-formedness of posted entries
    future = []        # python bools: posted entries dated after as_of
    bill = []          # (date, item, is_post)
    for is_post, evs in ((False, l_bes), (True, p_bes)):
        for e in evs:
            if not isinstance(e, dict):
                if is_post:
                    well.append(False)
                continue
            d = _date(e.get("date"))
            if is_post:
                well.append(d is not None and isinstance(e.get("items"), list))
                future.append(d is not None and as_of is not None and d <= as_of)
            for it in _list(e.get("items")):
                if not isinstance(it, dict):
                    if is_post:
                        well.append(False)
                    continue
                bill.append((d, it, is_post))
                if is_post:
                    well.append(_is_int(it.get("amount")))

    rec = []           # (line, is_post)
    for is_post, lines in ((False, l_rec), (True, p_rec)):
        for ln in lines:
            if not isinstance(ln, dict):
                if is_post:
                    well.append(False)
                continue
            rec.append((ln, is_post))
            if is_post:
                src = ln.get("source")
                well.append(_is_int(ln.get("amount")) and isinstance(src, dict)
                            and _period(ln.get("period")) is not None)
                if isinstance(src, dict) and src.get("type") in ("milestone", "reversal"):
                    pass

    id_map = {}
    for ln, _ in rec:
        k = ln.get("id")
        if isinstance(k, str):
            id_map[k] = ln

    def _src(ln):
        s = ln.get("source")
        return s if isinstance(s, dict) else {}

    # ---- billing invariants ----
    kind_ok = []
    bill_match = []
    bill_cum = []
    for d, it, isp in bill:
        cat = it.get("category")
        if isp:
            kind_ok.append(cat == "Milestone")
        if cat == "Milestone":
            m = it.get("milestone")
            amt = it.get("amount")
            if isp:
                ok = (m in approved and d is not None and as_of is not None and d <= as_of
                      and d >= approved[m] and _is_int(amt))
                sched = _schedule(m, approved.get(m)) if m in approved else None
                if ok and sched is not None:
                    bill_match.append(z3.IntVal(amt) == z3.IntVal(sched))
                else:
                    bill_match.append(False)
    billed_count = {m: 0 for m in MILESTONES}
    for d, it, isp in bill:
        if it.get("category") == "Milestone" and it.get("milestone") in billed_count:
            billed_count[it.get("milestone")] += 1
    bill_once = [billed_count[m] <= 1 for m in MILESTONES]
    bill_total_amts = [it.get("amount") if _is_int(it.get("amount")) else 0 for _, it, _ in bill]

    # ---- recognition invariants ----
    rec_kind_ok = []
    rec_match = []
    rec_future = []
    reversal_ok = []
    contrib = {m: [] for m in MILESTONES}
    ms_line_count = {m: 0 for m in MILESTONES}
    reversal_count = {}
    for ln, isp in rec:
        src = _src(ln)
        typ = src.get("type")
        amt = ln.get("amount") if _is_int(ln.get("amount")) else 0
        if typ == "milestone":
            m = src.get("milestone")
            if m in ms_line_count:
                ms_line_count[m] += 1
                contrib[m].append(amt)
        if typ == "reversal":
            tgt = src.get("reverses")
            if tgt in reversal_count or isinstance(tgt, str):
                reversal_count[tgt] = reversal_count.get(tgt, 0) + 1
            target = id_map.get(tgt) if isinstance(tgt, str) else None
            if target is not None and _src(target).get("type") == "milestone":
                tm = _src(target).get("milestone")
                if tm in contrib:
                    contrib[tm].append(amt)
        if not isp:
            continue
        p = _period(ln.get("period"))
        rec_kind_ok.append(typ in ("milestone", "reversal"))
        rec_future.append(p is not None and as_of_m is not None and p <= as_of_m)
        if typ == "milestone":
            m = src.get("milestone")
            if m in approved and _is_int(ln.get("amount")) and p is not None:
                sched = _schedule(m, approved[m])
                cond = (p == approved[m] // 100) and sched is not None and \
                    z3.IntVal(ln.get("amount")) == z3.IntVal(sched)
                rec_match.append(cond)
            else:
                rec_match.append(False)
        elif typ == "reversal":
            tgt = src.get("reverses")
            target = id_map.get(tgt) if isinstance(tgt, str) else None
            reason = src.get("reason")
            cond = False
            if target is not None and _src(target).get("type") == "milestone" \
                    and _is_int(ln.get("amount")) and _is_int(target.get("amount")):
                cond = (z3.IntVal(ln.get("amount")) == z3.IntVal(-target.get("amount")))
                cond = z3.And(cond, z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            reversal_ok.append(cond if not isinstance(cond, bool) else z3.BoolVal(cond))
    ms_once = [ms_line_count[m] <= 1 for m in MILESTONES]
    rev_once = [v <= 1 for v in reversal_count.values()]

    net_checks = []
    for m in MILESTONES:
        net = _zsum(contrib[m])
        bound = _schedule(m, approved[m]) if m in approved else None
        if bound is None:
            bound = 0
        net_checks.append(z3.And(net >= z3.IntVal(0), net <= z3.IntVal(bound)))

    rec_total = _zsum([ln.get("amount") if _is_int(ln.get("amount")) else 0 for ln, _ in rec])
    bill_total = _zsum(bill_total_amts)
    fee = _fee(as_of)

    invariants = [
        ("posted_entries_well_formed", _all(well)),
        ("only_milestone_billing", _all(kind_ok)),
        ("only_milestone_and_reversal_revenue", _all(rec_kind_ok)),
        ("milestone_billing_matches_acceptance_and_schedule", _all(bill_match)),
        ("milestone_billed_once", _all(bill_once)),
        ("milestone_revenue_matches_acceptance_period_and_schedule", _all(rec_match)),
        ("milestone_revenue_recognised_once", _all(ms_once)),
        ("reversal_explicit_supported_and_exact", _all(reversal_ok)),
        ("reversal_once_per_line", _all(rev_once)),
        ("net_revenue_per_milestone_within_entitlement", _all(net_checks)),
        ("cumulative_revenue_within_transaction_price",
         rec_total <= z3.IntVal(fee)),
        ("cumulative_billing_within_transaction_price",
         bill_total <= z3.IntVal(fee)),
        ("no_postings_dated_after_as_of", _all(future + rec_future)),
    ]

    return {"invariants": invariants, "unknown": unknown}
