import z3
import datetime
import calendar

# ---- Contract constants: Statement of Work, Pinecrest Mutual / Halcyon Wharf ----
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)
SUPPORT_START = datetime.date(2026, 11, 2)
FIXED_FEE = 15100000            # $151,000 in cents
HOLDBACK = 2265000              # $22,650 in cents
NTE = 12500000                  # $125,000 not-to-exceed for hourly fees, in cents
MILESTONES = {                  # amounts in cents
    "M1": 1600000,
    "M2": 4800000,
    "M3": 3200000,
    "M4": 3235000,
}
RATES = {                       # cents per hour
    "Consultant": 18500,
    "QA Analyst": 13500,
}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}


def _date(s):
    return datetime.date.fromisoformat(s)


def _month_end(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _is_month_end(d):
    return d == _month_end(d)


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def _sum(terms):
    return z3.Sum(terms) if terms else z3.IntVal(0)


def _tc_days(tc):
    ws = _date(tc["week_start"])
    hq = tc["hours_q"]
    return [(ws + datetime.timedelta(days=i), int(hq[i])) for i in range(7)]


def _check(history, ledger, action):
    unknown = []
    as_of = _date(action["as_of"])
    post = action.get("post") or {}
    new_bes = post.get("billing_events") or []
    new_rec = post.get("recognition") or []
    all_bes = ([(b, False) for b in (ledger.get("billing_events") or [])]
               + [(b, True) for b in new_bes])
    all_rec = ([(r, False) for r in (ledger.get("recognition") or [])]
               + [(r, True) for r in new_rec])

    # Milestone acceptances on or before as_of
    approvals = {}
    for a in history.get("approvals") or []:
        d = _date(a["actual_date"])
        if d <= as_of:
            m = a["milestone"]
            if m not in approvals or d < approvals[m]:
                approvals[m] = d
    final_acc = None
    if all(m in approvals for m in MILESTONES):
        final_acc = max(approvals[m] for m in MILESTONES)

    tcs = {t["id"]: t for t in (history.get("timecards") or [])}
    assign_role = {a["id"]: a.get("role") for a in (history.get("assignments") or [])}

    def tc_rate(tc):
        if tc is None:
            return None
        return RATES.get(assign_role.get(tc.get("assignment")))

    # ---- as_of ----
    c_asof = [z3.BoolVal(_is_month_end(as_of)),
              z3.BoolVal(as_of <= TERM_END),
              z3.BoolVal(as_of >= TERM_START)]

    # ---- billing events ----
    be_date = {}
    be_tc_sum = {}
    be_tc_count = {}
    ms_count = {m: 0 for m in MILESTONES}
    hold_count = 0
    c_bes = []
    c_tc = []
    c_overlap = []
    c_ms = []
    c_hold = []
    c_misc = []
    b_terms = []
    tc_claimed = {}

    for be, is_new in all_bes:
        bd = _date(be["date"])
        bid = be["id"]
        be_date[bid] = bd
        be_tc_sum[bid] = 0
        be_tc_count[bid] = 0
        c_bes.append(z3.BoolVal(bd <= as_of))
        c_bes.append(z3.BoolVal(_is_month_end(bd)))
        if is_new:
            c_bes.append(z3.BoolVal(bd == as_of))
        for it in be.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                amt = int(it["amount"])
                b_terms.append(z3.IntVal(amt))
                be_tc_sum[bid] += amt
                be_tc_count[bid] += 1
                tc = tcs.get(it.get("timecard"))
                rate = tc_rate(tc)
                wf = _date(it["work_from"])
                wt = _date(it["work_to"])
                ok = (tc is not None and rate is not None
                      and tc.get("status") == "Approved" and tc.get("billable") is True)
                ok = ok and SUPPORT_START <= wf <= wt and wt <= bd and wt <= as_of
                ok = ok and int(it["rate"]) == (rate if rate is not None else -1)
                hq = it["hours_q"]
                item_h = sum(int(x) for x in hq) if isinstance(hq, list) else int(hq)
                exp_h = 0
                if tc is not None:
                    exp_h = sum(h for day, h in _tc_days(tc) if wf <= day <= wt)
                ok = ok and item_h == exp_h and exp_h > 0
                money_ok = z3.IntVal(4 * amt) == z3.IntVal(exp_h * (rate or 0))
                c_tc.append(z3.And(z3.BoolVal(ok), money_ok))
                # double billing of the same timecard days
                if tc is not None:
                    lst = tc_claimed.setdefault(tc["id"], [])
                    overlap = any(not (wt < a or b < wf) for a, b in lst)
                    lst.append((wf, wt))
                    c_overlap.append(z3.BoolVal(not overlap))
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = int(it["amount"])
                if m in ms_count:
                    ms_count[m] += 1
                ok = (m in MILESTONES and m in approvals and bd >= approvals[m])
                exp_amt = MILESTONES.get(m, -1)
                c_ms.append(z3.And(z3.BoolVal(ok), z3.IntVal(amt) == z3.IntVal(exp_amt)))
            elif cat == "Miscellaneous Adjustment":
                comp = it.get("component")
                amt = int(it["amount"])
                if comp == "holdback_release":
                    hold_count += 1
                    ok = final_acc is not None and bd >= final_acc
                    c_hold.append(z3.And(z3.BoolVal(ok),
                                         z3.IntVal(amt) == z3.IntVal(HOLDBACK)))
                else:
                    # retainer_fee, true_up, deposit, minimum_topup, descope_wip
                    # and anything else are not provided for by this contract
                    c_misc.append(z3.BoolVal(comp in ALLOWED_MISC_COMPONENTS and False))
            else:
                c_misc.append(z3.BoolVal(False))

    # every accepted milestone billed exactly once; holdback once on final acceptance
    c_ms_once = [z3.BoolVal(ms_count[m] == (1 if m in approvals else 0)) for m in MILESTONES]
    c_hold_once = [z3.BoolVal(hold_count == (1 if final_acc is not None else 0))]

    # ---- hourly fees: eligible hours and NTE ----
    e_terms = []
    for tc in tcs.values():
        if tc.get("status") == "Approved" and tc.get("billable") is True:
            rate = tc_rate(tc)
            if rate is None:
                unknown.append("approved billable timecard whose role has no contract rate")
                continue
            for day, h in _tc_days(tc):
                if h and SUPPORT_START <= day <= as_of:
                    # amount = hours_q * rate / 4, rate in cents per hour
                    e_terms.append(z3.IntVal(h) * z3.IntVal(rate // 4))
    E_z = _sum(e_terms)
    B_z = _sum(b_terms)
    NTE_z = z3.IntVal(NTE)
    c_cap = [B_z <= NTE_z,
             B_z == z3.If(E_z < NTE_z, E_z, NTE_z)]

    # ---- recognition lines ----
    rec_by_id = {}
    for r, _ in all_rec:
        rec_by_id.setdefault(r.get("id"), r)
    gross = {}
    rev_terms = {}
    rev_count = {}
    c_rec = []
    c_rev = []
    reversal_new = False
    nonrev_lines = []
    all_rev_amounts = []

    for r, is_new in all_rec:
        src = r.get("source") or {}
        typ = src.get("type")
        amt = int(r["amount"])
        per = r.get("period")
        if typ == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id)
            reason = src.get("reason")
            ok = (tgt is not None and tgt is not r
                  and (tgt.get("source") or {}).get("type") != "reversal"
                  and isinstance(reason, str) and reason.strip() != "")
            tv = int(tgt["amount"]) if tgt is not None else 0
            c_rev.append(z3.And(z3.BoolVal(ok), z3.IntVal(amt) + z3.IntVal(tv) == z3.IntVal(0)))
            rev_terms.setdefault(tgt_id, []).append(z3.IntVal(amt))
            rev_count[tgt_id] = rev_count.get(tgt_id, 0) + 1
            all_rev_amounts.append(z3.IntVal(amt))
            if is_new:
                reversal_new = True
            continue

        key = None
        ok = False
        expected = 0
        if typ == "milestone":
            m = src.get("milestone")
            key = ("M", m)
            ok = (m in MILESTONES and m in approvals
                  and per == _period(approvals[m]))
            expected = MILESTONES.get(m, 0)
        elif typ == "holdback":
            key = ("H",)
            ok = final_acc is not None and per == _period(final_acc)
            expected = HOLDBACK
        elif typ == "timecard":
            be = src.get("billing_event")
            key = ("T", be)
            ok = (be in be_date and be_tc_count.get(be, 0) > 0
                  and per == _period(be_date[be]))
            expected = be_tc_sum.get(be, 0)
        else:
            # retainer_fee, true_up, minimum_topup, descope_wip, or unknown
            ok = False
        c_rec.append(z3.And(z3.BoolVal(ok), z3.IntVal(amt) == z3.IntVal(expected)))
        if key is not None:
            gross.setdefault(key, []).append(z3.IntVal(amt))
        nonrev_lines.append((r.get("id"), z3.IntVal(amt)))
        all_rec_amount = amt  # noqa: F841

    # reversal targets reversed at most once
    c_rev_once = [z3.BoolVal(cnt <= 1) for cnt in rev_count.values()]

    # gross recognition exactly once per earned item
    c_gross = []
    for m in MILESTONES:
        req = 1 if m in approvals else 0
        terms = gross.get(("M", m), [])
        c_gross.append(z3.And(z3.BoolVal(len(terms) == req),
                              _sum(terms) == z3.IntVal(req * MILESTONES[m])))
    h_terms = gross.get(("H",), [])
    h_req = 1 if final_acc is not None else 0
    c_gross.append(z3.And(z3.BoolVal(len(h_terms) == h_req),
                          _sum(h_terms) == z3.IntVal(h_req * HOLDBACK)))
    for bid in be_date:
        req = 1 if be_tc_count.get(bid, 0) > 0 else 0
        terms = gross.get(("T", bid), [])
        c_gross.append(z3.And(z3.BoolVal(len(terms) == req),
                              _sum(terms) == z3.IntVal(req * be_tc_sum.get(bid, 0))))

    # net per line non-negative after reversals; total within transaction price
    c_net = []
    total_terms = []
    for lid, amt_z in nonrev_lines:
        net = amt_z + _sum(rev_terms.get(lid, []))
        c_net.append(net >= z3.IntVal(0))
        total_terms.append(amt_z)
    total_terms.extend(all_rev_amounts)
    c_net.append(_sum(total_terms) <= z3.IntVal(FIXED_FEE + NTE))

    if reversal_new:
        unknown.append("reversal of recognised revenue needs a supporting reason reviewed by a person")

    invariants = [
        ("as_of is a month end within the term", c_asof),
        ("billing events dated at month end and not after as_of", c_bes),
        ("timecard items approved, billable, support-period, contract rate and amount",
         c_tc),
        ("no timecard hours billed twice", c_overlap),
        ("hourly billing equals eligible hours capped at not-to-exceed amount", c_cap),
        ("milestone billing items match contract amounts and acceptance", c_ms),
        ("each accepted milestone billed exactly once", c_ms_once),
        ("holdback billed exactly once on final acceptance", c_hold + c_hold_once),
        ("miscellaneous billing components permitted by contract", c_misc),
        ("recognition lines have contract sources, periods and amounts", c_rec),
        ("reversals reverse an existing line exactly and once", c_rev + c_rev_once),
        ("each earned item recognised exactly once", c_gross),
        ("net recognition non-negative and within transaction price", c_net),
    ]

    out = []
    for name, lst in invariants:
        if lst:
            out.append((name, z3.And(*lst)))
        else:
            out.append((name, z3.BoolVal(True)))
    return {"invariants": out, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well-formed posting and data", z3.BoolVal(False))],
                "unknown": []}
