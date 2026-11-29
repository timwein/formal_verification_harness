import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Brightwater Advisory Partners / Pinecrest Mutual
# Order Management Implementation and Stabilization (SOW dated 2025-10-15)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 9, 21)
SUPPORT_START = datetime.date(2026, 3, 23)     # hourly services start
FIXED_FEE = 4300000                            # $43,000 total fixed fee
MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
HOLDBACK = 215000                              # 5% of fixed fee, on Final Acceptance
RATES = {
    "Engagement Manager": 29500,
    "Solution Architect": 24500,
    "Developer": 20000,
    "Consultant": 17500,
    "QA Analyst": 14500,
}
NTE_ORIGINAL = 53500000                        # $535,000
CO1_EFFECTIVE = datetime.date(2026, 6, 19)
NTE_CO1 = 76600000                             # $766,000 from CO1 effective date

ALLOWED_RECOG_TYPES = ("milestone", "holdback", "timecard", "reversal")


def _d(s):
    try:
        if isinstance(s, str) and len(s) == 10:
            return datetime.date.fromisoformat(s)
    except Exception:
        return None
    return None


def _i(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _iv(x):
    return z3.IntVal(x if _i(x) else 0)


def _ord(d):
    return z3.IntVal(d.toordinal())


def _nte(d):
    return NTE_CO1 if d >= CO1_EFFECTIVE else NTE_ORIGINAL


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}


def _check(history, ledger, action):
    inv = []

    def add(name, conds):
        if isinstance(conds, list):
            inv.append((name, z3.And(*conds) if conds else z3.BoolVal(True)))
        else:
            inv.append((name, conds))

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    period = as_of.strftime("%Y-%m")
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def lst(x):
        return x if isinstance(x, list) else []

    old_be_raw = lst(ledger.get("billing_events"))
    new_be_raw = lst(post.get("billing_events"))
    old_rc_raw = lst(ledger.get("recognition"))
    new_rc_raw = lst(post.get("recognition"))

    struct_ok = all(isinstance(x, dict) for x in old_be_raw + new_be_raw + old_rc_raw + new_rc_raw)
    add("records are well-formed", z3.BoolVal(struct_ok))
    old_be = [x for x in old_be_raw if isinstance(x, dict)]
    new_be = [x for x in new_be_raw if isinstance(x, dict)]
    old_rc = [x for x in old_rc_raw if isinstance(x, dict)]
    new_rc = [x for x in new_rc_raw if isinstance(x, dict)]

    # ---------------- history facts as of as_of ----------------
    approvals = {}
    for a in lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m in MILESTONES and dt is not None and dt <= as_of:
            if m not in approvals or dt < approvals[m]:
                approvals[m] = dt
    final_acc = max(approvals.values()) if len(approvals) == len(MILESTONES) else None

    assignments = {}
    for a in lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            timecards[t["id"]] = t

    def tcinfo(tid):
        if not isinstance(tid, str) or tid not in timecards:
            return None
        t = timecards[tid]
        ws = _d(t.get("week_start"))
        hq = t.get("hours_q")
        if ws is None or not isinstance(hq, list) or len(hq) != 7 or not all(_i(h) and h >= 0 for h in hq):
            return None
        a = assignments.get(t.get("assignment"))
        rate = RATES.get(a.get("role")) if isinstance(a, dict) else None
        ok = t.get("status") == "Approved" and t.get("billable") is True
        return {"ws": ws, "hq": hq, "rate": rate, "ok": ok}

    def range_hours(info, a, b):
        s = 0
        for i in range(7):
            d = info["ws"] + datetime.timedelta(days=i)
            if a <= d <= b:
                s += info["hq"][i]
        return s

    # ---------------- billing events ----------------
    all_be = old_be + new_be
    be_ids = [b.get("id") for b in all_be]
    add("billing event ids unique", z3.BoolVal(all(isinstance(x, str) for x in be_ids)
                                               and len(set(be_ids)) == len(be_ids)))
    be_by_id = {b.get("id"): b for b in all_be if isinstance(b.get("id"), str)}

    date_conds = []
    for b in new_be:
        bd = _d(b.get("date"))
        if bd is None:
            date_conds.append(z3.BoolVal(False))
            continue
        date_conds.append(_ord(bd) == _ord(as_of))
        date_conds.append(z3.BoolVal(_is_month_end(bd)))
        date_conds.append(z3.And(_ord(bd) >= _ord(TERM_START)))
        date_conds.append(z3.BoolVal(isinstance(b.get("items"), list)))
    add("invoice dated on the action month end", date_conds)

    kind_conds, tc_ref, tc_dates, tc_rate, tc_amt, tc_hours = [], [], [], [], [], []
    ms_conds, hb_conds = [], []
    for b in new_be:
        bd = _d(b.get("date")) or as_of
        for it in lst(b.get("items")):
            if not isinstance(it, dict):
                kind_conds.append(z3.BoolVal(False))
                continue
            cat = it.get("category")
            if cat == "Timecard":
                info = tcinfo(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                h, r, amt = it.get("hours_q"), it.get("rate"), it.get("amount")
                if info is None or wf is None or wt is None or not (_i(h) and _i(r) and _i(amt)):
                    tc_ref.append(z3.BoolVal(False))
                    continue
                tc_ref.append(z3.BoolVal(info["ok"] and info["rate"] is not None))
                lim = min(TERM_END, bd, as_of)
                tc_dates.append(z3.And(_ord(wf) <= _ord(wt),
                                       _ord(wf) >= _ord(info["ws"]),
                                       _ord(wt) <= _ord(info["ws"] + datetime.timedelta(days=6)),
                                       _ord(wf) >= _ord(SUPPORT_START),
                                       _ord(wt) <= _ord(lim)))
                tc_rate.append(z3.IntVal(r) == z3.IntVal(info["rate"] if info["rate"] is not None else -1))
                tc_amt.append(z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r))
                tc_hours.append(z3.And(z3.IntVal(h) >= 0,
                                       z3.IntVal(h) <= z3.IntVal(range_hours(info, wf, wt))))
            elif cat == "Milestone":
                m, amt = it.get("milestone"), it.get("amount")
                if m not in MILESTONES or not _i(amt):
                    ms_conds.append(z3.BoolVal(False))
                    continue
                ms_conds.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                ad = approvals.get(m)
                ms_conds.append(z3.BoolVal(ad is not None) if ad is None else _ord(ad) <= _ord(bd))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                amt = it.get("amount")
                hb_conds.append(z3.BoolVal(_i(amt)) if not _i(amt) else z3.IntVal(amt) == z3.IntVal(HOLDBACK))
                hb_conds.append(z3.BoolVal(False) if final_acc is None else _ord(final_acc) <= _ord(bd))
            else:
                kind_conds.append(z3.BoolVal(False))
    add("only contract item kinds billed", kind_conds)
    add("timecard billed is approved and billable", tc_ref)
    add("timecard work dated in support phase, term and before invoice", tc_dates)
    add("timecard rate matches role rate", tc_rate)
    add("timecard amount equals hours x rate", tc_amt)
    add("timecard hours within hours recorded", tc_hours)
    add("milestone billed at contract amount after written acceptance", ms_conds)
    add("holdback billed at contract amount after final acceptance", hb_conds)

    # cumulative billing over whole ledger
    ms_count = {m: 0 for m in MILESTONES}
    hb_count = 0
    tc_items = []          # (tid, wf, wt, hours, be)
    for b in all_be:
        bd = _d(b.get("date"))
        for it in lst(b.get("items")):
            if not isinstance(it, dict):
                continue
            cat = it.get("category")
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                ms_count[it["milestone"]] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_count += 1
            elif cat == "Timecard":
                tc_items.append((it.get("timecard"), _d(it.get("work_from")), _d(it.get("work_to")),
                                 it.get("hours_q"), it.get("amount"), bd))

    add("each milestone billed at most once", [z3.IntVal(ms_count[m]) <= 1 for m in MILESTONES])
    add("holdback billed at most once", z3.IntVal(hb_count) <= 1)
    add("accepted milestones are billed",
        [z3.IntVal(ms_count[m]) == 1 for m in MILESTONES if m in approvals])
    add("holdback billed on final acceptance",
        [z3.IntVal(hb_count) == 1] if final_acc is not None else [])

    # duplicate time: per-timecard totals and overlapping ranges
    dup_conds = []
    by_tc = {}
    for t in tc_items:
        by_tc.setdefault(t[0], []).append(t)
    billed_q = {}
    for tid, items in by_tc.items():
        info = tcinfo(tid)
        hs = [x[3] for x in items]
        billed_q[tid] = sum(h for h in hs if _i(h))
        if info is None:
            continue
        cap = range_hours(info, SUPPORT_START, TERM_END)
        dup_conds.append(z3.Sum([_iv(h) for h in hs] + [z3.IntVal(0)]) <= z3.IntVal(cap))
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                if None in (a[1], a[2], b[1], b[2]):
                    continue
                if a[1] <= b[2] and b[1] <= a[2]:
                    union = range_hours(info, min(a[1], b[1]), max(a[2], b[2]))
                    dup_conds.append(_iv(a[3]) + _iv(b[3]) <= z3.IntVal(union))
    add("time not invoiced twice", dup_conds)

    # Not-to-exceed
    nte_conds = []
    for b in new_be:
        bd = _d(b.get("date"))
        if bd is None:
            continue
        amts = [_iv(x[4]) for x in tc_items if x[5] is not None and x[5] <= bd]
        nte_conds.append(z3.Sum(amts + [z3.IntVal(0)]) <= z3.IntVal(_nte(bd)))
    add("hourly fees within not-to-exceed", nte_conds)

    # completeness of hourly invoicing
    cum_hourly = sum(x[4] for x in tc_items if _i(x[4]))
    lim = min(TERM_END, as_of)
    max_unbilled = 0
    for tid in timecards:
        info = tcinfo(tid)
        if info is None or not info["ok"] or info["rate"] is None:
            continue
        elig = range_hours(info, SUPPORT_START, lim)
        un = elig - billed_q.get(tid, 0)
        if un > 0:
            max_unbilled = max(max_unbilled, un * info["rate"] // 4)
    add("approved billable hours invoiced at month end",
        z3.Or(z3.IntVal(max_unbilled) <= 0,
              z3.IntVal(cum_hourly) + z3.IntVal(max_unbilled) > z3.IntVal(_nte(as_of))))

    # ---------------- recognition ----------------
    all_rc = old_rc + new_rc
    rc_ids = [r.get("id") for r in all_rc]
    add("recognition ids unique", z3.BoolVal(all(isinstance(x, str) for x in rc_ids)
                                             and len(set(rc_ids)) == len(rc_ids)))
    rc_by_id = {}
    for r in all_rc:
        if isinstance(r.get("id"), str) and r["id"] not in rc_by_id:
            rc_by_id[r["id"]] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def key_of(r, depth=0):
        s = src(r)
        t = s.get("type")
        if t == "milestone":
            return ("M", s.get("milestone"))
        if t == "holdback":
            return ("H",)
        if t == "timecard":
            return ("TC", s.get("billing_event"))
        if t == "reversal" and depth < 5:
            tgt = rc_by_id.get(s.get("reverses"))
            if tgt is not None:
                return key_of(tgt, depth + 1)
        return ("X", t)

    rp, rtype, rms, rhb, rtc, rrev = [], [], [], [], [], []
    seen_ids = set(r.get("id") for r in old_rc)
    for r in new_rc:
        amt = r.get("amount")
        rp.append(z3.BoolVal(r.get("period") == period and _i(amt)))
        s = src(r)
        t = s.get("type")
        rtype.append(z3.BoolVal(t in ALLOWED_RECOG_TYPES))
        if t == "milestone":
            m = s.get("milestone")
            ad = approvals.get(m)
            rms.append(z3.BoolVal(m in MILESTONES and ad is not None))
        elif t == "holdback":
            rhb.append(z3.BoolVal(final_acc is not None))
        elif t == "timecard":
            b = be_by_id.get(s.get("billing_event"))
            ok = b is not None and (_d(b.get("date")) or datetime.date.max) <= as_of and any(
                isinstance(it, dict) and it.get("category") == "Timecard" for it in lst(b.get("items")))
            rtc.append(z3.BoolVal(ok))
        elif t == "reversal":
            tgt_id = s.get("reverses")
            tgt = rc_by_id.get(tgt_id) if tgt_id in seen_ids else None
            if tgt is None or src(tgt).get("type") == "reversal" or not _i(amt) or not _i(tgt.get("amount")):
                rrev.append(z3.BoolVal(False))
            else:
                rrev.append(z3.And(z3.IntVal(amt) == -z3.IntVal(tgt["amount"]),
                                   z3.IntVal(amt) < 0,
                                   z3.BoolVal(isinstance(s.get("reason"), str) and s.get("reason").strip() != "")))
        seen_ids.add(r.get("id"))
    add("recognition posted in the action month", rp)
    add("only contract revenue types recognised", rtype)
    add("milestone revenue only after written acceptance", rms)
    add("holdback revenue only after final acceptance", rhb)
    add("time revenue tied to an issued invoice with time", rtc)
    add("reversals explicit, exact and supported", rrev)

    rev_targets = [src(r).get("reverses") for r in all_rc if src(r).get("type") == "reversal"]
    add("a line is reversed at most once", z3.BoolVal(len(set(rev_targets)) == len(rev_targets)))

    # net recognition per obligation
    net = {}
    for r in all_rc:
        net.setdefault(key_of(r), []).append(_iv(r.get("amount")))
    required = {}
    for m in MILESTONES:
        required[("M", m)] = MILESTONES[m] if m in approvals else 0
    required[("H",)] = HOLDBACK if final_acc is not None else 0
    for b in all_be:
        tcs = [it for it in lst(b.get("items")) if isinstance(it, dict) and it.get("category") == "Timecard"]
        if tcs and isinstance(b.get("id"), str):
            required[("TC", b["id"])] = sum(it.get("amount") for it in tcs if _i(it.get("amount")))
    net_conds = []
    for k in set(list(net.keys()) + list(required.keys())):
        req = required.get(k, 0)
        net_conds.append(z3.Sum(net.get(k, []) + [z3.IntVal(0)]) == z3.IntVal(req))
    add("revenue recognised equals amount earned per obligation", net_conds)

    total_rec = z3.Sum([_iv(r.get("amount")) for r in all_rc] + [z3.IntVal(0)])
    add("cumulative revenue within transaction price",
        total_rec <= z3.IntVal(FIXED_FEE) + z3.IntVal(cum_hourly))

    return {"invariants": inv, "unknown": []}
