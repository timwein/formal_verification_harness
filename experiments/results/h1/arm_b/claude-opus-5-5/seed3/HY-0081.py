import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Brightwater Advisory Partners / Pinecrest Mutual
# Order Management Implementation and Stabilization SOW, dated 2025-10-15
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 10, 15)
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 9, 21)
SUPPORT_START = datetime.date(2026, 3, 23)

FIXED_FEE = 4300000
MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
HOLDBACK = 215000  # 5% of fixed fee; earned on Final Acceptance (all milestones accepted)

RATES = {
    "Engagement Manager": 29500,
    "Solution Architect": 24500,
    "Developer": 20000,
    "Consultant": 17500,
    "QA Analyst": 14500,
}
MAX_QH_AMOUNT = max(RATES.values()) // 4  # largest value of one quarter-hour

# Not-to-exceed schedule (effective date, cap in cents)
NTE_SCHEDULE = [
    (AGREEMENT_DATE, 53500000),
    (datetime.date(2026, 6, 19), 76600000),  # Change Order No. 1
]

ALLOWED_ITEM_CATEGORIES = {"Timecard", "Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}
ALLOWED_REC_TYPES = {"milestone", "holdback", "timecard", "reversal"}


def _pd(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _lst(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    if not isinstance(v, list):
        return []
    return [e for e in v if isinstance(e, dict)]


def _I(x):
    return z3.IntVal(x)


def _S(vals):
    vals = [_I(v) if isinstance(v, int) else v for v in vals]
    if not vals:
        return _I(0)
    return z3.Sum(vals)


def _B(b):
    return z3.BoolVal(bool(b))


def _cap_at(d):
    cap = NTE_SCHEDULE[0][1]
    for eff, c in NTE_SCHEDULE:
        if d >= eff:
            cap = c
    return cap


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of_s = action.get("as_of")
    as_of = _pd(as_of_s)
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    period = as_of_s[:7]
    cap = _cap_at(as_of)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # ---------------- history facts on or before as_of ----------------
    appr = {}
    for a in _lst(history, "approvals"):
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    final = all(m in appr for m in MILESTONES)

    assignments = {}
    for a in _lst(history, "assignments"):
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assignments:
            assignments[aid] = a

    timecards = {}
    for t in _lst(history, "timecards"):
        tid = t.get("id")
        if isinstance(tid, str) and tid not in timecards:
            timecards[tid] = t

    def tc_info(tid):
        """Return (rate or None, {date: hours_q}, eligible_flag) for a timecard."""
        t = timecards.get(tid)
        if t is None:
            return None, {}, False
        ws = _pd(t.get("week_start"))
        hrs = t.get("hours_q")
        days = {}
        if ws is not None and isinstance(hrs, list) and len(hrs) == 7 and all(_int(h) and h >= 0 for h in hrs):
            for i, h in enumerate(hrs):
                days[ws + datetime.timedelta(days=i)] = h
        a = assignments.get(t.get("assignment"))
        role = a.get("role") if isinstance(a, dict) else None
        rate = RATES.get(role) if isinstance(role, str) else None
        elig = (t.get("status") == "Approved" and t.get("billable") is True
                and rate is not None and ws is not None and ws.weekday() == 0 and bool(days))
        return rate, days, elig

    def day_ok(d):
        return d >= SUPPORT_START and d >= TERM_START and d <= TERM_END and d <= as_of

    def elig_hours(tid):
        rate, days, elig = tc_info(tid)
        if not elig:
            return 0
        return sum(h for d, h in days.items() if day_ok(d))

    # ---------------- billing events ----------------
    led_be = _lst(ledger, "billing_events")
    post_be = _lst(post, "billing_events")
    all_be = led_be + post_be
    be_ids = [b.get("id") for b in all_be]
    be_by_id = {}
    for b in all_be:
        if isinstance(b.get("id"), str) and b.get("id") not in be_by_id:
            be_by_id[b.get("id")] = b

    def items_of(b):
        return _lst(b, "items")

    for b in post_be:
        bid = b.get("id")
        inv.append((f"billing event {bid}: unique id",
                    _B(isinstance(bid, str) and be_ids.count(bid) == 1)))
        inv.append((f"billing event {bid}: dated on the posting month end {as_of_s}",
                    _B(b.get("date") == as_of_s)))
        if not isinstance(b.get("items"), list):
            inv.append((f"billing event {bid}: items list", z3.BoolVal(False)))
        for k, it in enumerate(items_of(b)):
            cat = it.get("category")
            tag = f"billing event {bid} item {k}"
            if cat not in ALLOWED_ITEM_CATEGORIES:
                inv.append((f"{tag}: category allowed by contract", z3.BoolVal(False)))
                continue
            amt = it.get("amount")
            if not _int(amt):
                inv.append((f"{tag}: integer amount", z3.BoolVal(False)))
                continue
            if cat == "Timecard":
                tid = it.get("timecard")
                rate_c, days, elig = tc_info(tid)
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                hq = it.get("hours_q")
                rt = it.get("rate")
                if not (_int(hq) and _int(rt)):
                    inv.append((f"{tag}: integer hours and rate", z3.BoolVal(False)))
                    continue
                inv.append((f"{tag}: timecard exists, approved and billable", _B(elig)))
                dates_ok = (wf is not None and wt is not None and wf <= wt
                            and wf in days and wt in days
                            and wf >= SUPPORT_START and wf >= TERM_START
                            and wt <= TERM_END and wt <= as_of)
                inv.append((f"{tag}: work dates in support phase, within term and week, not after as_of",
                            _B(dates_ok)))
                rng = sum(h for d, h in days.items() if wf is not None and wt is not None and wf <= d <= wt) if dates_ok else 0
                inv.append((f"{tag}: hours positive and not above timecard hours in range",
                            z3.And(_I(hq) > 0, _I(hq) <= _I(rng))))
                inv.append((f"{tag}: rate equals contract role rate",
                            _I(rt) == _I(rate_c if rate_c is not None else -1)))
                inv.append((f"{tag}: amount = hours x rate",
                            _I(amt) * 4 == _I(hq) * _I(rt)))
            elif cat == "Milestone":
                m = it.get("milestone")
                inv.append((f"{tag}: milestone is in contract", _B(m in MILESTONES)))
                inv.append((f"{tag}: milestone accepted in writing by as_of", _B(m in appr)))
                inv.append((f"{tag}: milestone amount per contract",
                            _I(amt) == _I(MILESTONES.get(m, -1) if isinstance(m, str) else -1)))
            else:
                comp = it.get("component")
                if comp not in ALLOWED_MISC_COMPONENTS:
                    inv.append((f"{tag}: adjustment component {comp} allowed by contract", z3.BoolVal(False)))
                    continue
                inv.append((f"{tag}: holdback only on Final Acceptance", _B(final)))
                inv.append((f"{tag}: holdback amount per contract", _I(amt) == _I(HOLDBACK)))

    # Aggregates over all billing
    tc_items = []  # (tid, wf, wt, hq, amt, is_post, beid)
    ms_billed = {m: [] for m in MILESTONES}
    hb_billed = []
    post_ids = set(id(b) for b in post_be)
    for b in all_be:
        isp = id(b) in post_ids
        for it in items_of(b):
            cat = it.get("category")
            amt = it.get("amount")
            if not _int(amt):
                continue
            if cat == "Timecard":
                hq = it.get("hours_q")
                tc_items.append((it.get("timecard"), _pd(it.get("work_from")), _pd(it.get("work_to")),
                                 hq if _int(hq) else 0, amt, isp, b.get("id")))
            elif cat == "Milestone" and it.get("milestone") in MILESTONES:
                ms_billed[it.get("milestone")].append(amt)
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_billed.append(amt)

    touched = set(t[0] for t in tc_items if t[5] and isinstance(t[0], str))
    for tid in sorted(touched):
        its = [t for t in tc_items if t[0] == tid]
        inv.append((f"timecard {tid}: cumulative billed hours within eligible approved hours",
                    _S([t[3] for t in its]) <= _I(elig_hours(tid))))
        rngs = [(t[1], t[2]) for t in its if t[1] is not None and t[2] is not None]
        overlap = False
        for i in range(len(rngs)):
            for j in range(i + 1, len(rngs)):
                if rngs[i][0] <= rngs[j][1] and rngs[j][0] <= rngs[i][1]:
                    overlap = True
        inv.append((f"timecard {tid}: no work date invoiced twice", _B(not overlap)))

    tc_total = _S([t[4] for t in tc_items])
    inv.append(("hourly fees within not-to-exceed amount", tc_total <= _I(cap)))

    # Completeness: approved billable hours to date are invoiced (unless held by the NTE)
    elig_total = 0
    billed_capped = []
    for tid in timecards:
        rate_c, days, elig = tc_info(tid)
        if not elig:
            continue
        eh = elig_hours(tid)
        elig_total += eh * rate_c // 4
        bh = sum(t[3] for t in tc_items if t[0] == tid)
        billed_capped.append(min(bh, eh) * rate_c // 4)
    bc = _S(billed_capped)
    inv.append(("all approved billable support hours to date invoiced (or NTE reached)",
                z3.Or(bc >= _I(elig_total), tc_total + _I(MAX_QH_AMOUNT) > _I(cap))))

    for m, amt in MILESTONES.items():
        due = amt if m in appr else 0
        inv.append((f"milestone {m}: billed exactly once when accepted", _S(ms_billed[m]) == _I(due)))
    inv.append(("holdback billed exactly once on Final Acceptance",
                _S(hb_billed) == _I(HOLDBACK if final else 0)))

    # ---------------- recognition ----------------
    led_rec = _lst(ledger, "recognition")
    post_rec = _lst(post, "recognition")
    all_rec = led_rec + post_rec
    rec_ids = [r.get("id") for r in all_rec]
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str) and r.get("id") not in rec_by_id:
            rec_by_id[r.get("id")] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    for idx, r in enumerate(post_rec):
        rid = r.get("id")
        tag = f"recognition {rid}"
        amt = r.get("amount")
        s = src(r)
        st = s.get("type")
        inv.append((f"{tag}: unique id", _B(isinstance(rid, str) and rec_ids.count(rid) == 1)))
        inv.append((f"{tag}: period is posting month {period}", _B(r.get("period") == period)))
        if not _int(amt):
            inv.append((f"{tag}: integer amount", z3.BoolVal(False)))
            continue
        if st not in ALLOWED_REC_TYPES:
            inv.append((f"{tag}: source type {st} allowed by contract", z3.BoolVal(False)))
            continue
        if st == "milestone":
            m = s.get("milestone")
            inv.append((f"{tag}: milestone in contract and accepted by as_of", _B(m in MILESTONES and m in appr)))
            inv.append((f"{tag}: positive amount", _I(amt) > 0))
        elif st == "holdback":
            inv.append((f"{tag}: holdback earned only on Final Acceptance", _B(final)))
            inv.append((f"{tag}: positive amount", _I(amt) > 0))
        elif st == "timecard":
            be = be_by_id.get(s.get("billing_event"))
            ok = be is not None and _pd(be.get("date")) is not None and _pd(be.get("date")) <= as_of
            inv.append((f"{tag}: refers to an invoice issued by as_of", _B(ok)))
            inv.append((f"{tag}: positive amount", _I(amt) > 0))
        else:  # reversal
            orig_id = s.get("reverses")
            orig = rec_by_id.get(orig_id)
            earlier = [x.get("id") for x in led_rec] + [x.get("id") for x in post_rec[:idx]]
            ok = (orig is not None and orig_id in earlier and src(orig).get("type") != "reversal"
                  and _int(orig.get("amount")))
            inv.append((f"{tag}: reverses an earlier non-reversal line", _B(ok)))
            n_rev = sum(1 for x in all_rec if src(x).get("type") == "reversal" and src(x).get("reverses") == orig_id)
            inv.append((f"{tag}: line reversed only once", _B(n_rev == 1)))
            inv.append((f"{tag}: reason given", _B(isinstance(s.get("reason"), str) and s.get("reason").strip() != "")))
            oamt = orig.get("amount") if ok else None
            inv.append((f"{tag}: amount is the negative of the reversed line",
                        _I(amt) == _I(-oamt if _int(oamt) else 1)))

    def key_of(r, depth=0):
        s = src(r)
        st = s.get("type")
        if st == "reversal":
            if depth > 3:
                return None
            o = rec_by_id.get(s.get("reverses"))
            return key_of(o, depth + 1) if o is not None else None
        if st == "milestone":
            return ("milestone", s.get("milestone"))
        if st == "holdback":
            return ("holdback",)
        if st == "timecard":
            return ("timecard", s.get("billing_event"))
        return ("other", st)

    net = {}
    all_amts = []
    for r in all_rec:
        a = r.get("amount")
        if not _int(a):
            continue
        all_amts.append(a)
        k = key_of(r)
        net.setdefault(k, []).append(a)

    for m, amt in MILESTONES.items():
        due = amt if m in appr else 0
        inv.append((f"milestone {m}: revenue recognised equals amount earned on acceptance",
                    _S(net.get(("milestone", m), [])) == _I(due)))
    inv.append(("holdback revenue recognised only and fully on Final Acceptance",
                _S(net.get(("holdback",), [])) == _I(HOLDBACK if final else 0)))

    be_keys = set(b.get("id") for b in all_be if isinstance(b.get("id"), str))
    be_keys |= set(k[1] for k in net if isinstance(k, tuple) and k and k[0] == "timecard")
    for bid in sorted(x for x in be_keys if isinstance(x, str)):
        b = be_by_id.get(bid)
        tsum = 0
        if b is not None:
            tsum = sum(it.get("amount") for it in items_of(b)
                       if it.get("category") == "Timecard" and _int(it.get("amount")))
        inv.append((f"invoice {bid}: hourly revenue equals hourly fees invoiced",
                    _S(net.get(("timecard", bid), [])) == _I(tsum)))
    for k in net:
        if k is None or (isinstance(k, tuple) and k and k[0] == "other"):
            inv.append((f"recognition with unsupported source {k}", _S(net[k]) == _I(0)))

    inv.append(("cumulative revenue within transaction price",
                _S(all_amts) <= _I(FIXED_FEE) + tc_total))

    return {"invariants": inv, "unknown": unknown}
