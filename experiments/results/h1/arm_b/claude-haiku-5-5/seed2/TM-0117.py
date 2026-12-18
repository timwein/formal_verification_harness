import z3
import datetime
import calendar

# ---- Contract constants (Statement of Work, Pinecrest / Meridian Ridge) ----
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 8, 11)
NTE_CENTS = 48400000            # $484,000
MIN_MONTH_CENTS = 8250000       # $82,500
RATES = {                       # cents per hour
    "Solution Architect": 30000,
    "Engagement Manager": 26000,
    "Developer": 18500,
    "QA Analyst": 15000,
    "Consultant": 15000,
}
ALLOWED_SOURCES = {"timecard", "minimum_topup", "reversal"}


def _date(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _amt(x):
    v = _int(x)
    return v if v is not None else 0


def _ints(x, n):
    if isinstance(x, list) and len(x) == n and all(_int(v) is not None for v in x):
        return list(x)
    return None


def _S(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _AND(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


def _items(ev):
    if not isinstance(ev, dict):
        return []
    it = ev.get("items")
    if not isinstance(it, list):
        return []
    return [i for i in it if isinstance(i, dict)]


def _check(history, ledger, action):
    A = _date(action.get("as_of"))
    if A is None:
        raise ValueError("bad as_of")
    month_end = datetime.date(A.year, A.month, calendar.monthrange(A.year, A.month)[1])
    mstr = "%04d-%02d" % (A.year, A.month)
    month_first = datetime.date(A.year, A.month, 1)
    month_overlaps_term = (month_first <= TERM_END and month_end >= TERM_START)

    post = action.get("post") or {}
    new_ev = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    new_rec = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    old_ev = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    old_rec = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    all_ev = old_ev + new_ev
    all_rec = old_rec + new_rec

    tcs = {}
    for t in history.get("timecards") or []:
        if isinstance(t, dict) and "id" in t:
            tcs[t["id"]] = t
    asgs = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict) and "id" in a:
            asgs[a["id"]] = a

    inv = []

    # 1. Posting dated at the month end of as_of, and each new event dated as_of.
    ok = (A == month_end) and all(_date(e.get("date")) == A for e in new_ev)
    inv.append(("posting_dated_at_month_end", z3.BoolVal(ok)))

    # 2. At most one invoice per calendar month across ledger and posting.
    in_month = 0
    for e in all_ev:
        d = _date(e.get("date"))
        if d is not None and d.year == A.year and d.month == A.month:
            in_month += 1
    inv.append(("one_invoice_per_month", z3.BoolVal(in_month <= 1)))

    # 3. Unique identifiers.
    ev_ids = [e.get("id") for e in all_ev]
    rec_ids = [r.get("id") for r in all_rec]
    uniq = (len(set(ev_ids)) == len(ev_ids) and None not in ev_ids and
            len(set(rec_ids)) == len(rec_ids) and None not in rec_ids)
    inv.append(("unique_ids", z3.BoolVal(uniq)))

    # 4. Only contract billing categories.
    allowed = True
    for e in new_ev:
        raw = e.get("items")
        if not isinstance(raw, list):
            allowed = False
            continue
        for it in raw:
            if not isinstance(it, dict):
                allowed = False
                continue
            cat = it.get("category")
            if cat == "Timecard":
                continue
            if (cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup"
                    and _int(it.get("amount")) is not None and "quarter_end" not in it):
                continue
            allowed = False
    inv.append(("billing_items_allowed", z3.BoolVal(allowed)))

    # 5. Each new timecard item is a valid, approved, in-term, correctly priced item.
    def tc_item_ok(it):
        t = tcs.get(it.get("timecard"))
        if t is None:
            return False
        a = asgs.get(t.get("assignment"))
        if a is None:
            return False
        role = a.get("role")
        if role not in RATES:
            return False
        rate = RATES[role]
        if it.get("rate") != rate:
            return False
        if t.get("status") != "Approved" or t.get("billable") is not True:
            return False
        ws = _date(t.get("week_start"))
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        if ws is None or wf is None or wt is None:
            return False
        if not (ws <= wf <= wt <= ws + datetime.timedelta(days=6)):
            return False
        if wf < TERM_START or wt > TERM_END or wt > A:
            return False
        th = _ints(t.get("hours_q"), 7)
        ih = _ints(it.get("hours_q"), 7)
        if th is None or ih is None:
            return False
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt:
                if ih[i] != th[i]:
                    return False
            else:
                if ih[i] != 0:
                    return False
            if d < TERM_START or d > TERM_END or d > A:
                if ih[i] != 0:
                    return False
        amount = _int(it.get("amount"))
        if amount is None:
            return False
        total_q = sum(ih)
        return 4 * amount == total_q * rate

    new_tc_items = [it for e in new_ev for it in _items(e) if it.get("category") == "Timecard"]
    new_tc_ok = all(tc_item_ok(it) for it in new_tc_items)
    inv.append(("timecard_items_valid", z3.BoolVal(new_tc_ok)))

    # 6. No hour billed twice: per timecard per day, billed hours within timecard hours.
    billed = {}
    for e in all_ev:
        for it in _items(e):
            if it.get("category") != "Timecard":
                continue
            ih = _ints(it.get("hours_q"), 7)
            if ih is None:
                continue
            tid = it.get("timecard")
            for i in range(7):
                if ih[i]:
                    billed.setdefault((tid, i), []).append(ih[i])
    dbl = []
    for (tid, i), vals in billed.items():
        t = tcs.get(tid)
        th = _ints(t.get("hours_q"), 7) if t is not None else None
        if th is None:
            dbl.append(z3.BoolVal(False))
        else:
            dbl.append(_S(vals) <= z3.IntVal(th[i]))
    inv.append(("no_double_billing_of_hours", _AND(dbl)))

    # 7. Expected hourly billing, derived from history and prior ledger.
    eligible = 0
    for t in tcs.values():
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        a = asgs.get(t.get("assignment"))
        if a is None or a.get("role") not in RATES:
            continue
        rate = RATES[a.get("role")]
        ws = _date(t.get("week_start"))
        th = _ints(t.get("hours_q"), 7)
        if ws is None or th is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= min(TERM_END, A):
                eligible += th[i] * rate // 4

    def item_amt(e, cat):
        return sum(_amt(it.get("amount")) for it in _items(e) if it.get("category") == cat)

    billed_tc_prior = sum(item_amt(e, "Timecard") for e in old_ev)
    prior_total = sum(item_amt(e, "Timecard") + item_amt(e, "Miscellaneous Adjustment")
                      for e in old_ev)
    req_tc = max(0, min(eligible - billed_tc_prior, NTE_CENTS - prior_total))

    new_tc_total = sum(_amt(it.get("amount")) for it in new_tc_items)
    inv.append(("hourly_billing_complete_and_capped",
                _S([_amt(it.get("amount")) for it in new_tc_items]) == z3.IntVal(req_tc)))

    # 8. Monthly minimum top-up, limited to remaining NTE.
    if month_overlaps_term:
        req_top = max(0, min(MIN_MONTH_CENTS - req_tc, NTE_CENTS - prior_total - req_tc))
    else:
        req_top = 0
    new_top_items = [it for e in new_ev for it in _items(e)
                     if it.get("category") == "Miscellaneous Adjustment"
                     and it.get("component") == "minimum_topup"]
    inv.append(("minimum_topup_correct",
                _S([_amt(it.get("amount")) for it in new_top_items]) == z3.IntVal(req_top)))

    # 9. Not-to-exceed across all invoiced amounts.
    all_billed_vals = []
    for e in all_ev:
        for it in _items(e):
            if it.get("category") in ("Timecard", "Miscellaneous Adjustment"):
                all_billed_vals.append(_amt(it.get("amount")))
    inv.append(("not_to_exceed", _S(all_billed_vals) <= z3.IntVal(NTE_CENTS)))

    # 10. Recognition sources allowed.
    src_ok = True
    for r in new_rec:
        src = r.get("source")
        if not isinstance(src, dict) or src.get("type") not in ALLOWED_SOURCES:
            src_ok = False
    inv.append(("recognition_sources_allowed", z3.BoolVal(src_ok)))

    # 11. Recognition matches billing: each new event recognised exactly once, for its amount.
    new_ids = {e.get("id") for e in new_ev}
    match_checks = []
    ref_ok = True
    for r in new_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") in ("timecard", "minimum_topup"):
            if src.get("billing_event") not in new_ids:
                ref_ok = False
            else:
                ev = next(e for e in new_ev if e.get("id") == src.get("billing_event"))
                want = "Timecard" if src.get("type") == "timecard" else "Miscellaneous Adjustment"
                if not any(it.get("category") == want and
                           (want == "Timecard" or it.get("component") == "minimum_topup")
                           for it in _items(ev)):
                    ref_ok = False
    for e in new_ev:
        eid = e.get("id")
        tc_total = item_amt(e, "Timecard")
        top_total = sum(_amt(it.get("amount")) for it in _items(e)
                        if it.get("category") == "Miscellaneous Adjustment"
                        and it.get("component") == "minimum_topup")
        tc_lines = [r for r in all_rec if isinstance(r.get("source"), dict)
                    and r["source"].get("type") == "timecard"
                    and r["source"].get("billing_event") == eid]
        top_lines = [r for r in all_rec if isinstance(r.get("source"), dict)
                     and r["source"].get("type") == "minimum_topup"
                     and r["source"].get("billing_event") == eid]
        match_checks.append(_S([_amt(r.get("amount")) for r in tc_lines]) == z3.IntVal(tc_total))
        match_checks.append(_S([_amt(r.get("amount")) for r in top_lines]) == z3.IntVal(top_total))
    inv.append(("recognition_matches_billing",
                z3.And(_AND(match_checks), z3.BoolVal(ref_ok))))

    # 12. Recognition period is the invoice month (month of as_of).
    per_ok = all(r.get("period") == mstr for r in new_rec)
    inv.append(("recognition_period_is_invoice_month", z3.BoolVal(per_ok)))

    # 13. Reversals reference an existing line, exact negative amount, with reason, once only.
    rev_ok = True
    for r in new_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            if _int(r.get("amount")) is None:
                rev_ok = False
            continue
        rid = src.get("reverses")
        targets = [x for x in all_rec if x.get("id") == rid and x is not r]
        if len(targets) != 1:
            rev_ok = False
            continue
        tgt = targets[0]
        tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
        if tsrc.get("type") == "reversal":
            rev_ok = False
        if _int(tgt.get("amount")) is None or _int(r.get("amount")) is None:
            rev_ok = False
            continue
        if r.get("amount") != -tgt.get("amount"):
            rev_ok = False
        reason = src.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            rev_ok = False
        n_rev = sum(1 for x in all_rec if isinstance(x.get("source"), dict)
                    and x["source"].get("type") == "reversal"
                    and x["source"].get("reverses") == rid)
        if n_rev != 1:
            rev_ok = False
    inv.append(("reversals_valid", z3.BoolVal(rev_ok)))

    # 14. Cumulative recognition never exceeds cumulative billing (and so NTE).
    rec_total = _S([_amt(r.get("amount")) for r in all_rec])
    inv.append(("recognition_not_above_billing", rec_total <= _S(all_billed_vals)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}
