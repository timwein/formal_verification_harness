import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Brightwater Advisory Partners / Pinecrest Mutual
# SOW dated 2025-10-15, plus Change Order No. 1 (effective 2026-06-19)
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 10, 15)
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 9, 21)
SUPPORT_START = datetime.date(2026, 3, 23)

FIXED_FEE = 4300000
MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
HOLDBACK = 215000  # 5% of fixed fee, earned on Final Acceptance (all milestones accepted)

RATES = {
    "Engagement Manager": 29500,
    "Solution Architect": 24500,
    "Developer": 20000,
    "Consultant": 17500,
    "QA Analyst": 14500,
}

# Not-to-exceed on hourly fees; CO1 replaces it from its effective date
NTE_SCHEDULE = [
    (AGREEMENT_DATE, 53500000),
    (datetime.date(2026, 6, 19), 76600000),
]

ALLOWED_REC_TYPES = {"milestone", "holdback", "timecard", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _nte(as_of):
    val = NTE_SCHEDULE[0][1]
    for eff, amt in NTE_SCHEDULE:
        if as_of >= eff:
            val = amt
    return val


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _B(b):
    return z3.BoolVal(bool(b))


def _I(v):
    return z3.IntVal(int(v))


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        history = _dict(history)
        ledger = _dict(ledger)
        action = _dict(action)
        as_of = _d(action.get("as_of"))
        if as_of is None:
            return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
        as_of_month = as_of.isoformat()[:7]
        post = _dict(action.get("post"))
        nte = _nte(as_of)
        last_work_day = min(as_of, TERM_END)

        # ---------------- history (facts dated on or before as_of) ----------------
        approvals = {}
        for a in _list(history.get("approvals")):
            a = _dict(a)
            m = a.get("milestone")
            dt = _d(a.get("actual_date"))
            if m in MILESTONES and dt is not None and dt <= as_of:
                if m not in approvals or dt < approvals[m]:
                    approvals[m] = dt
        final_acceptance = all(m in approvals for m in MILESTONES)

        assignments = {}
        for a in _list(history.get("assignments")):
            a = _dict(a)
            aid = a.get("id")
            if isinstance(aid, str) and aid not in assignments:
                assignments[aid] = a

        timecards = {}
        for t in _list(history.get("timecards")):
            t = _dict(t)
            tid = t.get("id")
            if isinstance(tid, str) and tid not in timecards:
                timecards[tid] = t

        def tc_days(tc):
            ws = _d(tc.get("week_start"))
            hrs = tc.get("hours_q")
            out = []
            if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
                return ws, None
            for i in range(7):
                h = hrs[i]
                if not _int(h) or h < 0:
                    return ws, None
                out.append((ws + datetime.timedelta(days=i), h))
            return ws, out

        def tc_role_rate(tc):
            a = assignments.get(tc.get("assignment"))
            if a is None:
                return None
            return RATES.get(a.get("role"))

        def eligible_day(d):
            return SUPPORT_START <= d <= last_work_day

        # ---------------- ledger + post ----------------
        old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
        new_events = [_dict(e) for e in _list(post.get("billing_events"))]
        old_lines = [_dict(r) for r in _list(ledger.get("recognition"))]
        new_lines = [_dict(r) for r in _list(post.get("recognition"))]
        all_events = old_events + new_events
        all_lines = old_lines + new_lines

        # ---- unique ids ----
        old_ev_ids = [e.get("id") for e in old_events]
        new_ev_ids = [e.get("id") for e in new_events]
        ev_ids_ok = all(isinstance(i, str) and i for i in new_ev_ids) and \
            len(set(new_ev_ids)) == len(new_ev_ids) and not (set(new_ev_ids) & set(old_ev_ids))
        inv.append(("billing event ids unique", _B(ev_ids_ok)))
        old_ln_ids = [r.get("id") for r in old_lines]
        new_ln_ids = [r.get("id") for r in new_lines]
        ln_ids_ok = all(isinstance(i, str) and i for i in new_ln_ids) and \
            len(set(new_ln_ids)) == len(new_ln_ids) and not (set(new_ln_ids) & set(old_ln_ids))
        inv.append(("recognition line ids unique", _B(ln_ids_ok)))

        # ---- invoice timing: on the month-end of the action ----
        inv.append(("invoices dated at action month end",
                    _all(_B(_d(e.get("date")) == as_of) for e in new_events)))
        inv.append(("invoice items well formed",
                    _all(_B(isinstance(e.get("items"), list)) for e in new_events)))

        # ---- per new item validity ----
        item_conds = []
        for e in new_events:
            for it in _list(e.get("items")):
                it = _dict(it)
                cat = it.get("category")
                amt = it.get("amount")
                if cat == "Timecard":
                    tc = timecards.get(it.get("timecard"))
                    hq = it.get("hours_q")
                    rate = it.get("rate")
                    wf = _d(it.get("work_from"))
                    wt = _d(it.get("work_to"))
                    if tc is None or not _int(hq) or not _int(rate) or not _int(amt) \
                            or wf is None or wt is None:
                        item_conds.append(z3.BoolVal(False))
                        continue
                    ws, days = tc_days(tc)
                    role_rate = tc_role_rate(tc)
                    if ws is None or days is None or role_rate is None:
                        item_conds.append(z3.BoolVal(False))
                        continue
                    range_hours = sum(h for d, h in days if wf <= d <= wt)
                    item_conds.append(z3.And(
                        _B(tc.get("status") == "Approved"),
                        _B(tc.get("billable") is True),
                        _B(ws <= wf <= wt <= ws + datetime.timedelta(days=6)),
                        _B(wf >= SUPPORT_START),
                        _B(wt <= last_work_day),
                        _I(rate) == _I(role_rate),
                        _I(hq) > 0,
                        _I(hq) <= _I(range_hours),
                        _I(amt) * 4 == _I(hq) * _I(rate),
                    ))
                elif cat == "Milestone":
                    m = it.get("milestone")
                    if m not in MILESTONES or not _int(amt):
                        item_conds.append(z3.BoolVal(False))
                    else:
                        item_conds.append(z3.And(_I(amt) == _I(MILESTONES[m]),
                                                 _B(m in approvals)))
                elif cat == "Miscellaneous Adjustment":
                    if it.get("component") == "holdback_release" and _int(amt):
                        item_conds.append(z3.And(_I(amt) == _I(HOLDBACK), _B(final_acceptance)))
                    else:
                        item_conds.append(z3.BoolVal(False))
                else:
                    item_conds.append(z3.BoolVal(False))
        inv.append(("billing items allowed and correctly priced", _all(item_conds)))

        # ---- cumulative billing ----
        time_total = 0
        ms_billed = {m: 0 for m in MILESTONES}
        hb_billed = 0
        tc_billed_hours = {}
        tc_ranges = {}
        ev_time_total = {}
        for e in all_events:
            eid = e.get("id")
            for it in _list(e.get("items")):
                it = _dict(it)
                cat = it.get("category")
                amt = it.get("amount")
                if not _int(amt):
                    continue
                if cat == "Timecard":
                    time_total += amt
                    ev_time_total[eid] = ev_time_total.get(eid, 0) + amt
                    tid = it.get("timecard")
                    hq = it.get("hours_q")
                    if _int(hq):
                        tc_billed_hours[tid] = tc_billed_hours.get(tid, 0) + hq
                    tc_ranges.setdefault(tid, []).append((_d(it.get("work_from")), _d(it.get("work_to"))))
                elif cat == "Milestone" and it.get("milestone") in ms_billed:
                    ms_billed[it.get("milestone")] += amt
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                    hb_billed += amt

        inv.append(("hourly fees within not-to-exceed", _I(time_total) <= _I(nte)))

        per_tc = []
        for tid, billed in tc_billed_hours.items():
            tc = timecards.get(tid)
            if tc is None:
                per_tc.append(_I(billed) <= _I(0))
                continue
            ws, days = tc_days(tc)
            if days is None:
                per_tc.append(_I(billed) <= _I(0))
                continue
            cover = 0
            for d, h in days:
                if not eligible_day(d):
                    continue
                for wf, wt in tc_ranges.get(tid, []):
                    if wf is not None and wt is not None and wf <= d <= wt:
                        cover += h
                        break
            per_tc.append(_I(billed) <= _I(cover))
        inv.append(("timecard hours not billed twice", _all(per_tc)))

        # Completeness: approved billable support hours to date must be invoiced (up to NTE)
        eligible_value = 0
        for tid, tc in timecards.items():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            rate = tc_role_rate(tc)
            ws, days = tc_days(tc)
            if rate is None or days is None:
                continue
            q = sum(h for d, h in days if eligible_day(d))
            eligible_value += q * rate // 4
        inv.append(("approved support hours invoiced",
                    _I(time_total) >= _I(min(eligible_value, nte))))

        for m, amt in MILESTONES.items():
            exp = amt if m in approvals else 0
            inv.append(("milestone %s billed once on acceptance" % m, _I(ms_billed[m]) == _I(exp)))
        inv.append(("holdback billed once on final acceptance",
                    _I(hb_billed) == _I(HOLDBACK if final_acceptance else 0)))

        # ---- recognition ----
        line_by_id = {}
        for r in all_lines:
            rid = r.get("id")
            if isinstance(rid, str) and rid not in line_by_id:
                line_by_id[rid] = r

        def base_key(r):
            s = _dict(r.get("source"))
            t = s.get("type")
            if t == "milestone":
                m = s.get("milestone")
                return ("M", m) if m in MILESTONES else ("INVALID",)
            if t == "holdback":
                return ("H",)
            if t == "timecard":
                return ("T", s.get("billing_event"))
            return ("INVALID",)

        def key_of(r):
            s = _dict(r.get("source"))
            if s.get("type") == "reversal":
                ref = line_by_id.get(s.get("reverses"))
                if ref is None or ref is r or _dict(ref.get("source")).get("type") == "reversal":
                    return ("INVALID",)
                return base_key(ref)
            return base_key(r)

        line_conds = []
        for r in new_lines:
            s = _dict(r.get("source"))
            t = s.get("type")
            amt = r.get("amount")
            if r.get("period") != as_of_month or t not in ALLOWED_REC_TYPES or not _int(amt):
                line_conds.append(z3.BoolVal(False))
                continue
            if t == "reversal":
                ref = line_by_id.get(s.get("reverses"))
                reason = s.get("reason")
                if ref is None or ref is r or not _int(ref.get("amount")) or \
                        _dict(ref.get("source")).get("type") == "reversal" or \
                        not (isinstance(reason, str) and reason.strip()):
                    line_conds.append(z3.BoolVal(False))
                    continue
                line_conds.append(z3.And(_I(amt) < 0, _I(amt) == -_I(ref.get("amount"))))
            else:
                if key_of(r) == ("INVALID",):
                    line_conds.append(z3.BoolVal(False))
                    continue
                line_conds.append(_I(amt) > 0)
        inv.append(("recognition lines allowed, current period, signed correctly", _all(line_conds)))

        rev_targets = [_dict(r.get("source")).get("reverses") for r in all_lines
                       if _dict(r.get("source")).get("type") == "reversal"]
        inv.append(("no line reversed twice", _B(len(rev_targets) == len(set(rev_targets)))))

        net = {}
        for r in all_lines:
            amt = r.get("amount")
            if not _int(amt):
                continue
            k = key_of(r)
            net[k] = net.get(k, 0) + amt

        for m, amt in MILESTONES.items():
            exp = amt if m in approvals else 0
            inv.append(("milestone %s revenue equals earned amount" % m,
                        _I(net.get(("M", m), 0)) == _I(exp)))
        inv.append(("holdback revenue only on final acceptance",
                    _I(net.get(("H",), 0)) == _I(HOLDBACK if final_acceptance else 0)))

        ev_keys = set(("T", e.get("id")) for e in all_events)
        ev_keys |= set(k for k in net if k[0] == "T")
        tconds = []
        for k in ev_keys:
            exp = ev_time_total.get(k[1], 0)
            tconds.append(_I(net.get(k, 0)) == _I(exp))
        inv.append(("time revenue equals amount invoiced", _all(tconds)))
        inv.append(("no unsupported revenue", _I(net.get(("INVALID",), 0)) == _I(0)))

        total_rev = sum(v for k, v in net.items())
        inv.append(("cumulative revenue within transaction price",
                    _I(total_rev) <= _I(FIXED_FEE + time_total)))
    except Exception:
        inv.append(("well-formed input", z3.BoolVal(False)))

    return {"invariants": inv, "unknown": unknown}
