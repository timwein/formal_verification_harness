import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration, LLC / Tidewater Plains CU
# SOW (Time and Materials), Quote-to-Cash Process Redesign, dated 2025-09-01
# ---------------------------------------------------------------------------
PROVIDER = "Tessera Systems Integration, LLC"
CLIENT = "Tidewater Plains Credit Union"
AGREEMENT_DATE = datetime.date(2025, 9, 1)
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)

# Base rates, in cents per hour
RATES_BASE = {
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}

# Change Order No. 1: signed 2025-11-24, effective 2025-11-25.
# Applies to work performed on or after the effective date.
CO1_EFFECTIVE = datetime.date(2025, 11, 25)
RATES_CO1 = {
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}

# Not-to-exceed amount for hourly fees, in cents. No change order raises it.
NTE_CENTS = 56700000

N_WELL = "input well formed"
N_MONTHEND = "posting dated at month end"
N_BEID = "billing event ids unique"
N_BEDATE = "invoice dated on posting month end"
N_CAT = "only timecard items allowed"
N_TC = "timecard exists, approved, billable"
N_ROLE = "timecard role has a contract rate"
N_RANGE = "work range within timecard week and not in future"
N_TERM = "no billing for work outside term"
N_RATE = "rate matches role and work date"
N_HOURS = "hours billed match timecard"
N_AMT = "amount equals hours x rate"
N_DUP = "no hours invoiced twice"
N_NTE = "hourly fees within not-to-exceed"
N_COMPLETE = "all eligible approved hours invoiced"
N_RECID = "recognition ids unique"
N_RECTYPE = "recognition source type allowed"
N_RECPER = "recognition period is posting month"
N_RECBE = "recognition references a billed invoice"
N_REV = "reversal explicit and supported"
N_MATCH = "revenue equals amount invoiced"
N_RECCAP = "cumulative revenue within not-to-exceed"

ALL_NAMES = [N_WELL, N_MONTHEND, N_BEID, N_BEDATE, N_CAT, N_TC, N_ROLE, N_RANGE,
             N_TERM, N_RATE, N_HOURS, N_AMT, N_DUP, N_NTE, N_COMPLETE, N_RECID,
             N_RECTYPE, N_RECPER, N_RECBE, N_REV, N_MATCH, N_RECCAP]

T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _B(x):
    return T if x else F


def _sint(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate_for(role, d):
    if d is None or role not in RATES_BASE:
        return None
    if d >= CO1_EFFECTIVE:
        return RATES_CO1[role]
    return RATES_BASE[role]


def _in_term(d):
    return TERM_START <= d <= TERM_END


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action, add):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        add(N_WELL, F)
        return
    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    add(N_MONTHEND, _B(month_end))
    period_str = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history ----------------
    asgs = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in asgs:
            asgs[a["id"]] = a
    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] not in tcs:
            tcs[t["id"]] = t

    def tcinfo(tid):
        if not isinstance(tid, str):
            return None
        t = tcs.get(tid)
        if t is None:
            return None
        ws = _pdate(t.get("week_start"))
        hrs = t.get("hours_q")
        if not (isinstance(hrs, list) and len(hrs) == 7 and all(_sint(h) is not None for h in hrs)):
            hrs = None
        asg = asgs.get(t.get("assignment")) if isinstance(t.get("assignment"), str) else None
        role = asg.get("role") if isinstance(asg, dict) else None
        return {"ws": ws, "hrs": hrs, "role": role, "status": t.get("status"),
                "billable": t.get("billable") is True}

    # ---------------- billing events ----------------
    old_bes = [b for b in _lst(ledger.get("billing_events")) if isinstance(b, dict)]
    new_bes_raw = _lst(post.get("billing_events"))
    new_bes = []
    for b in new_bes_raw:
        if isinstance(b, dict):
            new_bes.append(b)
        else:
            add(N_WELL, F)

    old_be_ids = set(b.get("id") for b in old_bes if isinstance(b.get("id"), str))
    seen = set()
    for b in new_bes:
        bid = b.get("id")
        ok = isinstance(bid, str) and bid not in old_be_ids and bid not in seen
        add(N_BEID, _B(ok))
        if isinstance(bid, str):
            seen.add(bid)
        add(N_BEDATE, _B(_pdate(b.get("date")) == as_of))

    be_date = {}
    for b in old_bes + new_bes:
        bid = b.get("id")
        if isinstance(bid, str) and bid not in be_date:
            be_date[bid] = _pdate(b.get("date"))
    all_be_ids = set(be_date.keys())

    all_items = []
    for b in old_bes:
        for it in _lst(b.get("items")):
            all_items.append((b.get("id"), it, False))
    for b in new_bes:
        if not isinstance(b.get("items"), list):
            add(N_WELL, F)
        for it in _lst(b.get("items")):
            all_items.append((b.get("id"), it, True))

    billed_amounts = []
    billed_by_be = {}
    cover_map = {}
    item_cover = []
    shortfall_rates = []

    for idx, (bid, it, is_new) in enumerate(all_items):
        if not isinstance(it, dict):
            if is_new:
                add(N_CAT, F)
            item_cover.append([])
            continue
        if it.get("category") != "Timecard":
            if is_new:
                add(N_CAT, F)
            item_cover.append([])
            continue
        tid = it.get("timecard")
        info = tcinfo(tid)
        wf = _pdate(it.get("work_from"))
        wt = _pdate(it.get("work_to"))
        h = _sint(it.get("hours_q"))
        r = _sint(it.get("rate"))
        a = _sint(it.get("amount"))

        a_val = a if a is not None else 0
        billed_amounts.append(a_val)
        if isinstance(bid, str):
            billed_by_be[bid] = billed_by_be.get(bid, 0) + a_val

        days = []
        if info and info["ws"] and info["hrs"] is not None and wf and wt:
            for i in range(7):
                d = info["ws"] + datetime.timedelta(days=i)
                if wf <= d <= wt and info["hrs"][i] > 0:
                    days.append((d, info["hrs"][i]))
        keys = []
        if info and info["ws"] and info["hrs"] is not None:
            keys = [(tid, d) for d, _ in days]
        elif wf and wt and 0 <= (wt - wf).days <= 31:
            keys = [(tid, wf + datetime.timedelta(days=k)) for k in range((wt - wf).days + 1)]
        for k in keys:
            cover_map.setdefault(k, []).append(idx)
        item_cover.append(keys)

        term_hours = sum(hh for d, hh in days if _in_term(d))
        if h is not None and r is not None and term_hours - h > 0:
            shortfall_rates.append(r)

        if not is_new:
            continue

        add(N_CAT, T)
        tc_ok = (info is not None and info["ws"] is not None and info["hrs"] is not None
                 and info["ws"] <= as_of and info["status"] == "Approved" and info["billable"])
        add(N_TC, _B(tc_ok))
        role = info["role"] if info else None
        add(N_ROLE, _B(role in RATES_BASE))
        range_ok = (info is not None and info["ws"] is not None and wf is not None
                    and wt is not None and info["ws"] <= wf <= wt
                    <= info["ws"] + datetime.timedelta(days=6) and wt <= as_of)
        add(N_RANGE, _B(range_ok))
        out_hours = sum(hh for d, hh in days if not _in_term(d))
        add(N_TERM, z3.IntVal(out_hours) == z3.IntVal(0))
        if r is None:
            add(N_RATE, F)
        else:
            for d, hh in days:
                rr = _rate_for(role, d)
                if rr is None:
                    add(N_RATE, F)
                else:
                    add(N_RATE, z3.IntVal(r) == z3.IntVal(rr))
        if h is None:
            add(N_HOURS, F)
        else:
            add(N_HOURS, z3.And(z3.IntVal(h) > 0, z3.IntVal(h) <= z3.IntVal(term_hours)))
        if h is None or r is None or a is None:
            add(N_AMT, F)
        else:
            add(N_AMT, z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r))

    # duplicates: any day of a timecard covered by a new item must be covered once
    for idx, (bid, it, is_new) in enumerate(all_items):
        if not is_new:
            continue
        for k in item_cover[idx]:
            add(N_DUP, z3.IntVal(len(set(cover_map.get(k, [])))) <= z3.IntVal(1))

    total_billed = _zsum(billed_amounts)
    add(N_NTE, total_billed <= z3.IntVal(NTE_CENTS))

    # completeness: every approved billable in-term hour up to as_of is invoiced,
    # unless not even one more quarter-hour fits under the NTE.
    unbilled_rates = []
    for tid in tcs:
        info = tcinfo(tid)
        if not info or info["ws"] is None or info["hrs"] is None:
            continue
        if info["status"] != "Approved" or not info["billable"]:
            continue
        if info["role"] not in RATES_BASE:
            continue
        for i in range(7):
            d = info["ws"] + datetime.timedelta(days=i)
            if d <= as_of and _in_term(d) and info["hrs"][i] > 0 and (tid, d) not in cover_map:
                unbilled_rates.append(_rate_for(info["role"], d))
    pend = [x for x in unbilled_rates + shortfall_rates if x is not None]
    if pend:
        add(N_COMPLETE, z3.IntVal(min(pend)) > 4 * (z3.IntVal(NTE_CENTS) - total_billed))
    else:
        add(N_COMPLETE, T)

    # ---------------- recognition ----------------
    old_rec = [l for l in _lst(ledger.get("recognition")) if isinstance(l, dict)]
    new_rec = []
    for l in _lst(post.get("recognition")):
        if isinstance(l, dict):
            new_rec.append(l)
        else:
            add(N_WELL, F)

    old_rec_ids = set(l.get("id") for l in old_rec if isinstance(l.get("id"), str))
    rec_by_id = {}
    for l in old_rec:
        lid = l.get("id")
        if isinstance(lid, str) and lid not in rec_by_id:
            rec_by_id[lid] = l

    seen = set()
    for l in new_rec:
        lid = l.get("id")
        add(N_RECID, _B(isinstance(lid, str) and lid not in old_rec_ids and lid not in seen))
        if isinstance(lid, str):
            seen.add(lid)

    def src(l):
        return _dct(l.get("source"))

    rev_count = {}
    for l in old_rec + new_rec:
        s = src(l)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_count[s["reverses"]] = rev_count.get(s["reverses"], 0) + 1

    def be_of_line(l, depth=0):
        s = src(l)
        if s.get("type") == "timecard":
            return s.get("billing_event") if isinstance(s.get("billing_event"), str) else None
        if s.get("type") == "reversal" and depth < 5:
            o = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if o is not None:
                return be_of_line(o, depth + 1)
        return None

    affected = set(b.get("id") for b in new_bes if isinstance(b.get("id"), str))
    rec_amounts = []
    for l in old_rec:
        a = _sint(l.get("amount"))
        rec_amounts.append(a if a is not None else 0)

    for l in new_rec:
        s = src(l)
        t = s.get("type")
        a = _sint(l.get("amount"))
        rec_amounts.append(a if a is not None else 0)
        add(N_RECTYPE, _B(t in ("timecard", "reversal")))
        add(N_RECPER, _B(l.get("period") == period_str))
        if a is None:
            add(N_WELL, F)
        if t == "timecard":
            beid = s.get("billing_event")
            ok = (isinstance(beid, str) and beid in all_be_ids
                  and be_date.get(beid) is not None and be_date[beid] <= as_of)
            add(N_RECBE, _B(ok))
            add(N_RECBE, z3.IntVal(a if a is not None else 0) > 0)
            if isinstance(beid, str):
                affected.add(beid)
        elif t == "reversal":
            rid = s.get("reverses")
            o = rec_by_id.get(rid) if isinstance(rid, str) else None
            reason = s.get("reason")
            ok = (o is not None and isinstance(reason, str) and reason.strip() != ""
                  and rev_count.get(rid, 0) <= 1 and a is not None
                  and _sint(o.get("amount")) is not None)
            if ok:
                add(N_REV, z3.IntVal(a) == -z3.IntVal(_sint(o.get("amount"))))
                add(N_REV, z3.IntVal(a) < 0)
                b = be_of_line(o)
                if b is not None:
                    affected.add(b)
            else:
                add(N_REV, F)

    net = {}
    for l in old_rec + new_rec:
        b = be_of_line(l)
        a = _sint(l.get("amount"))
        if b is not None and a is not None:
            net[b] = net.get(b, 0) + a

    for b in sorted(affected):
        if b not in all_be_ids:
            add(N_RECBE, F)
            continue
        add(N_MATCH, z3.IntVal(net.get(b, 0)) == z3.IntVal(billed_by_be.get(b, 0)))

    add(N_RECCAP, _zsum(rec_amounts) <= z3.IntVal(NTE_CENTS))
    add(N_RECCAP, _zsum(rec_amounts) <= total_billed)


def check(history: dict, ledger: dict, action: dict) -> dict:
    conds = {n: [] for n in ALL_NAMES}

    def add(name, e):
        conds.setdefault(name, []).append(e)

    try:
        _check(history, ledger, action, add)
    except Exception:
        conds[N_WELL].append(F)

    invariants = []
    for n in conds:
        es = conds[n]
        if not es:
            invariants.append((n, T))
        elif len(es) == 1:
            invariants.append((n, es[0]))
        else:
            invariants.append((n, z3.And(*es)))
    return {"invariants": invariants, "unknown": []}
