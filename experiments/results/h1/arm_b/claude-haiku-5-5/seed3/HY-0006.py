import z3
import datetime

# ---- Contract figures (integer cents / hours in quarter-hours) ----
FIXED_FEE_CENTS = 17000000                       # $170,000
MILESTONES = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"          # client judgment, no decision recorded
SUPPORT_START = datetime.date(2026, 7, 6)
CO1_EFFECTIVE = datetime.date(2026, 9, 9)
TERM_END_ORIGINAL = datetime.date(2027, 1, 11)
TERM_END_CO1 = datetime.date(2027, 3, 5)
NTE_ORIGINAL_CENTS = 37700000                    # $377,000
NTE_CO1_CENTS = 51300000                         # $513,000
ROLE_RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}  # cents/hour
ALLOWED_ITEM_CATEGORIES = {"Timecard", "Milestone"}
ALLOWED_SOURCE_TYPES = {"milestone", "timecard", "reversal"}
ELIGIBLE_STATUS = "Approved"


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _key(x):
    return x if isinstance(x, str) else None


def _conj(items):
    items = list(items)
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def _sum_ints(vals):
    vals = [int(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _month_str(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return (d + datetime.timedelta(days=1)).day == 1


def _days(a, b):
    n = (b - a).days
    return [a + datetime.timedelta(days=i) for i in range(n + 1)]


def _term_end(as_of):
    return TERM_END_CO1 if as_of >= CO1_EFFECTIVE else TERM_END_ORIGINAL


def _nte(as_of):
    return NTE_CO1_CENTS if as_of >= CO1_EFFECTIVE else NTE_ORIGINAL_CENTS


def _hours_on(tc, days):
    ws = _date(tc.get("week_start"))
    hl = tc.get("hours_q")
    if ws is None or not isinstance(hl, list) or len(hl) != 7:
        return None
    total = 0
    for d in days:
        i = (d - ws).days
        if i < 0 or i > 6:
            return None
        v = _int(hl[i])
        if v is None:
            return None
        total += v
    return total


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}


def _check(history, ledger, action):
    unknown = []
    invs = []

    as_of_raw = _date(action.get("as_of"))
    as_of_ok = as_of_raw is not None
    as_of = as_of_raw if as_of_ok else datetime.date(1900, 1, 1)
    post = action.get("post") or {}
    new_bes = [b for b in (post.get("billing_events") or []) if isinstance(b, dict)]
    new_recs = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    led_bes = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)]
    led_recs = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]

    timecards = {}
    for tc in history.get("timecards") or []:
        if isinstance(tc, dict) and _key(tc.get("id")):
            timecards[tc["id"]] = tc
    assignments = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict) and _key(a.get("id")):
            assignments[a["id"]] = a
    approvals = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        ms = _key(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if ms is None or d is None or d > as_of:
            continue
        if ms not in approvals or d < approvals[ms]:
            approvals[ms] = d

    # ---- Posting-level checks ----
    invs.append(("as_of_valid_month_end", z3.BoolVal(as_of_ok and _is_month_end(as_of))))

    bes_date_ok = []
    for b in new_bes:
        bes_date_ok.append(z3.BoolVal(_date(b.get("date")) == as_of))
    invs.append(("billing_events_dated_at_posting_month_end", _conj(bes_date_ok)))

    # identifiers unique
    all_be_ids = [b.get("id") for b in led_bes + new_bes]
    all_rec_ids = [r.get("id") for r in led_recs + new_recs]
    uniq = len(set(map(str, all_be_ids))) == len(all_be_ids) and \
        len(set(map(str, all_rec_ids))) == len(all_rec_ids)
    invs.append(("identifiers_unique", z3.BoolVal(uniq)))

    # allowed kinds
    kind_conds = []
    for b in new_bes:
        for it in b.get("items") or []:
            if isinstance(it, dict):
                kind_conds.append(z3.BoolVal(it.get("category") in ALLOWED_ITEM_CATEGORIES))
            else:
                kind_conds.append(z3.BoolVal(False))
    for r in new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        kind_conds.append(z3.BoolVal(src.get("type") in ALLOWED_SOURCE_TYPES))
    invs.append(("entry_kind_allowed_by_contract", _conj(kind_conds)))

    # ---- Ledger-derived state ----
    led_billed_ms = set()
    billed_days = {}
    led_tc_amounts = []
    led_be_tc_billed = {}
    for b in led_bes:
        for it in b.get("items") or []:
            if not isinstance(it, dict):
                continue
            if it.get("category") == "Milestone":
                led_billed_ms.add(_key(it.get("milestone")))
            elif it.get("category") == "Timecard":
                amt = _int(it.get("amount"))
                led_tc_amounts.append(amt if amt is not None else 0)
                tcid = _key(it.get("timecard"))
                wf = _date(it.get("work_from"))
                wt = _date(it.get("work_to"))
                if tcid and wf and wt and wf <= wt:
                    billed_days.setdefault(tcid, set()).update(_days(wf, wt))

    reversed_ids = set()
    for r in led_recs + new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal" and _key(src.get("reverses")):
            reversed_ids.add(src.get("reverses"))
    led_active_ms = set()
    led_active_be_tc = set()
    for r in led_recs:
        if r.get("id") in reversed_ids:
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "milestone":
            led_active_ms.add(_key(src.get("milestone")))
        elif src.get("type") == "timecard":
            led_active_be_tc.add(_key(src.get("billing_event")))

    # ---- Milestone billing ----
    ms_conds = []
    seen_ms = set()
    for b in new_bes:
        for it in b.get("items") or []:
            if not isinstance(it, dict) or it.get("category") != "Milestone":
                continue
            ms = _key(it.get("milestone"))
            amt = _int(it.get("amount"))
            acc = approvals.get(ms) if ms else None
            c = [z3.BoolVal(ms in MILESTONES),
                 z3.BoolVal(ms not in led_billed_ms and ms not in seen_ms)]
            seen_ms.add(ms)
            if amt is None or ms not in MILESTONES:
                c.append(z3.BoolVal(False))
            else:
                c.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[ms]))
            c.append(z3.BoolVal(acc is not None or ms == SUBSTANTIAL_COMPLETION_MILESTONE))
            ms_conds.append(_conj(c))
            if acc is None and ms == SUBSTANTIAL_COMPLETION_MILESTONE:
                unknown.append("M2 billed without written acceptance; substantial completion "
                               "requires Client's determination and none is recorded")
    invs.append(("milestone_billed_on_acceptance_at_contract_amount_once", _conj(ms_conds)))

    # ---- Timecard billing ----
    tc_conds = []
    new_tc_amounts = []
    for b in new_bes:
        for it in b.get("items") or []:
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            tcid = _key(it.get("timecard"))
            tc = timecards.get(tcid) if tcid else None
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            hrs = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            new_tc_amounts.append(amt if amt is not None else 0)
            c = []
            if tc is None:
                tc_conds.append(z3.BoolVal(False))
                continue
            c.append(z3.BoolVal(tc.get("status") == ELIGIBLE_STATUS and tc.get("billable") is True))
            a = assignments.get(_key(tc.get("assignment")))
            role = a.get("role") if a else None
            c.append(z3.BoolVal(role in ROLE_RATES and rate is not None and rate == ROLE_RATES[role]))
            ws = _date(tc.get("week_start"))
            valid_range = wf is not None and wt is not None and wf <= wt and ws is not None
            c.append(z3.BoolVal(valid_range))
            if valid_range:
                c.append(z3.BoolVal(wf >= SUPPORT_START))
                c.append(z3.BoolVal(wt <= as_of))
                c.append(z3.BoolVal(wt <= _term_end(as_of)))
                c.append(z3.BoolVal(ws <= wf and wt <= ws + datetime.timedelta(days=6)))
                exp = _hours_on(tc, _days(wf, wt))
                if exp is None or hrs is None:
                    c.append(z3.BoolVal(False))
                else:
                    c.append(z3.IntVal(hrs) == z3.IntVal(exp))
                    if rate is not None:
                        c.append(z3.IntVal(4 * (amt if amt is not None else -1)) ==
                                 z3.IntVal(hrs * rate))
                    else:
                        c.append(z3.BoolVal(False))
                days = set(_days(wf, wt))
                prev = billed_days.get(tcid, set())
                c.append(z3.BoolVal(not (days & prev)))
                billed_days.setdefault(tcid, set()).update(days)
            else:
                c.append(z3.BoolVal(False))
            tc_conds.append(_conj(c))
    invs.append(("timecard_billing_eligible_exact_and_not_duplicated", _conj(tc_conds)))

    total_tc = led_tc_amounts + new_tc_amounts
    invs.append(("hourly_fees_within_not_to_exceed", _sum_ints(total_tc) <= z3.IntVal(_nte(as_of))))

    # ---- Recognition: milestones ----
    rec_conds = []
    seen_rec_ms = set()
    for r in new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "milestone":
            continue
        ms = _key(src.get("milestone"))
        amt = _int(r.get("amount"))
        acc = approvals.get(ms) if ms else None
        expected_period = _month_str(acc) if acc else _month_str(as_of)
        c = [z3.BoolVal(ms in MILESTONES),
             z3.BoolVal(ms not in led_active_ms and ms not in seen_rec_ms),
             z3.BoolVal(r.get("period") == expected_period),
             z3.BoolVal(acc is not None or ms == SUBSTANTIAL_COMPLETION_MILESTONE)]
        seen_rec_ms.add(ms)
        if amt is None or ms not in MILESTONES:
            c.append(z3.BoolVal(False))
        else:
            c.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[ms]))
        rec_conds.append(_conj(c))
        if acc is None and ms == SUBSTANTIAL_COMPLETION_MILESTONE:
            unknown.append("M2 revenue recognised without written acceptance; substantial "
                           "completion requires Client's determination and none is recorded")

    # ---- Recognition: timecard billing events ----
    all_bes = {}
    for b in led_bes + new_bes:
        if _key(b.get("id")):
            all_bes[b["id"]] = b
    seen_rec_be = set()
    for r in new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "timecard":
            continue
        beid = _key(src.get("billing_event"))
        be = all_bes.get(beid) if beid else None
        c = []
        if be is None:
            rec_conds.append(z3.BoolVal(False))
            continue
        tc_items = [it for it in (be.get("items") or [])
                    if isinstance(it, dict) and it.get("category") == "Timecard"]
        c.append(z3.BoolVal(len(tc_items) > 0))
        c.append(z3.BoolVal(beid not in led_active_be_tc and beid not in seen_rec_be))
        seen_rec_be.add(beid)
        bd = _date(be.get("date"))
        c.append(z3.BoolVal(bd is not None and r.get("period") == _month_str(bd)))
        amts = [_int(it.get("amount")) for it in tc_items]
        if any(a is None for a in amts) or not amts:
            c.append(z3.BoolVal(False))
        else:
            amt = _int(r.get("amount"))
            if amt is None:
                c.append(z3.BoolVal(False))
            else:
                c.append(z3.IntVal(amt) == _sum_ints(amts))
        rec_conds.append(_conj(c))

    # ---- Recognition: reversals ----
    led_rec_by_id = {}
    for r in led_recs:
        if _key(r.get("id")):
            led_rec_by_id[r["id"]] = r
    reversed_in_ledger = set()
    for r in led_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal" and _key(src.get("reverses")):
            reversed_in_ledger.add(src.get("reverses"))
    seen_rev = set()
    for r in new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        target = _key(src.get("reverses"))
        orig = led_rec_by_id.get(target) if target else None
        c = []
        if orig is None:
            rec_conds.append(z3.BoolVal(False))
            continue
        osrc = orig.get("source") if isinstance(orig.get("source"), dict) else {}
        c.append(z3.BoolVal(osrc.get("type") != "reversal"))
        c.append(z3.BoolVal(target not in reversed_in_ledger and target not in seen_rev))
        seen_rev.add(target)
        c.append(z3.BoolVal(isinstance(src.get("reason"), str) and src.get("reason").strip() != ""))
        c.append(z3.BoolVal(r.get("period") == _month_str(as_of)))
        oamt = _int(orig.get("amount"))
        amt = _int(r.get("amount"))
        if oamt is None or amt is None:
            c.append(z3.BoolVal(False))
        else:
            c.append(z3.IntVal(amt) == z3.IntVal(-oamt))
        rec_conds.append(_conj(c))

    invs.append(("recognition_lines_match_source_once", _conj(rec_conds)))

    # ---- Cumulative limits ----
    all_recs = led_recs + new_recs
    all_amounts = []
    milestone_amounts = []
    for r in all_recs:
        amt = _int(r.get("amount"))
        all_amounts.append(amt if amt is not None else 0)
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "milestone" and amt is not None:
            milestone_amounts.append(amt)
    invs.append(("milestone_revenue_within_fixed_fee",
                 _sum_ints(milestone_amounts) <= z3.IntVal(FIXED_FEE_CENTS)))
    invs.append(("total_revenue_within_transaction_price",
                 _sum_ints(all_amounts) <= z3.IntVal(FIXED_FEE_CENTS + _nte(as_of))))

    invs.append(("recognition_matches_expected_source_and_period", _conj([])) if False else
                ("recognition_matches_expected_source_and_period", _conj(rec_conds)))

    # De-duplicate unknown reasons while preserving order
    seen_u = set()
    uniq_unknown = []
    for u in unknown:
        if u not in seen_u:
            seen_u.add(u)
            uniq_unknown.append(u)

    return {"invariants": invs, "unknown": uniq_unknown}
