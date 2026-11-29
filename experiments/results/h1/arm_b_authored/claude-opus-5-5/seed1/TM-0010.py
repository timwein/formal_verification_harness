import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Legacy Data Remediation SOW (Ironbridge / Granite Basin)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 8, 11)
TERM_END = datetime.date(2025, 12, 16)
NTE_CENTS = 28100000  # $281,000, never raised by CO-1 or CO-2

ROLE_SA = "Solution Architect"
ROLE_DEV = "Developer"

CO1_EFFECTIVE = datetime.date(2025, 10, 12)  # Developer rate $195
CO2_EFFECTIVE = datetime.date(2025, 11, 2)   # SA $285, Developer $220 (overrides CO-1)

SA_BASE_RATE = 25500
SA_CO2_RATE = 28500
DEV_BASE_RATE = 18500
DEV_CO1_RATE = 19500
DEV_CO2_RATE = 22000

ALLOWED_REC_TYPES = ("timecard", "reversal")


def rate_for(role, d):
    """Return the rate in cents per hour for a role on a work date, or None."""
    if role == ROLE_SA:
        return SA_BASE_RATE if d < CO2_EFFECTIVE else SA_CO2_RATE
    if role == ROLE_DEV:
        if d < CO1_EFFECTIVE:
            return DEV_BASE_RATE
        if d < CO2_EFFECTIVE:
            return DEV_CO1_RATE
        return DEV_CO2_RATE
    return None


# ---------------------------------------------------------------------------
# Defensive helpers
# ---------------------------------------------------------------------------
def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _month_end(d):
    return (d + datetime.timedelta(days=1)).day == 1


def _hours7(h):
    if not isinstance(h, list) or len(h) != 7:
        return None
    out = []
    for v in h:
        iv = _int(v)
        if iv is None:
            return None
        out.append(iv)
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    B = z3.BoolVal
    I = z3.IntVal
    inv = []

    def add(name, cond):
        inv.append((name, cond))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        add("valid as_of date", B(False))
        return {"invariants": inv, "unknown": []}
    add("posting at month end", B(_month_end(as_of)))
    as_of_period = as_of.strftime("%Y-%m")

    # ---- history ----------------------------------------------------------
    assign_role = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        aid = a.get("id")
        if isinstance(aid, str) and aid not in assign_role:
            assign_role[aid] = a.get("role")

    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        tid = t.get("id")
        if isinstance(tid, str) and tid not in timecards:
            timecards[tid] = t

    def raw_tc(tid):
        t = timecards.get(tid) if isinstance(tid, str) else None
        if t is None:
            return None
        ws = _pdate(t.get("week_start"))
        hrs = _hours7(t.get("hours_q"))
        if ws is None or hrs is None:
            return None
        return t, ws, hrs

    def eligible_tc(tid):
        r = raw_tc(tid)
        if r is None:
            return None
        t, ws, hrs = r
        if t.get("status") != "Approved" or t.get("billable") is not True:
            return None
        if ws > as_of or ws.weekday() != 0:
            return None
        role = assign_role.get(t.get("assignment"))
        if role not in (ROLE_SA, ROLE_DEV):
            return None
        return role, ws, hrs

    # ---- billing events ---------------------------------------------------
    ledger_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
    post_bes = [_dict(b) for b in _list(post.get("billing_events"))]

    covered = {}
    total_billed = 0
    be_info = {}  # id -> (date, total)

    def cover(item):
        tid = item.get("timecard")
        r = raw_tc(tid)
        wf = _pdate(item.get("work_from"))
        wt = _pdate(item.get("work_to"))
        if r is None or wf is None or wt is None:
            return
        _, ws, hrs = r
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt and hrs[i] > 0:
                covered[(tid, d)] = covered.get((tid, d), 0) + 1

    for be in ledger_bes:
        tot = 0
        for it in _list(be.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount")) or 0
            tot += amt
            if it.get("category") == "Timecard":
                cover(it)
        total_billed += tot
        bid = be.get("id")
        if isinstance(bid, str) and bid not in be_info:
            be_info[bid] = (_pdate(be.get("date")), tot)

    ledger_be_ids = set(be_info.keys())
    seen_post_be = set()
    partial_rates = []

    for bi, be in enumerate(post_bes):
        bid = be.get("id")
        label = bid if isinstance(bid, str) else "#%d" % bi
        add("billing event id unique [%s]" % label,
            B(isinstance(bid, str) and bid not in ledger_be_ids and bid not in seen_post_be))
        if isinstance(bid, str):
            seen_post_be.add(bid)
        bdate = _pdate(be.get("date"))
        add("invoice dated on posting month end [%s]" % label,
            B(bdate is not None and bdate == as_of and _month_end(bdate)))
        add("billing event has item list [%s]" % label, B(isinstance(be.get("items"), list)))

        tot = 0
        for ii, it in enumerate(_list(be.get("items"))):
            it = _dict(it)
            il = "%s item %d" % (label, ii)
            amt = _int(it.get("amount"))
            tot += amt or 0
            cat = it.get("category")
            add("only timecard items allowed [%s]" % il, B(cat == "Timecard"))
            if cat != "Timecard":
                continue
            cover(it)
            tid = it.get("timecard")
            info = eligible_tc(tid)
            add("timecard approved, billable, valid role [%s]" % il, B(info is not None))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            wf = _pdate(it.get("work_from"))
            wt = _pdate(it.get("work_to"))
            add("item fields well formed [%s]" % il,
                B(hq is not None and hq >= 0 and rate is not None and rate > 0
                  and amt is not None and amt >= 0 and wf is not None and wt is not None))
            if info is None or hq is None or rate is None or amt is None or wf is None or wt is None:
                continue
            role, ws, hrs = info
            we = ws + datetime.timedelta(days=6)
            add("work range within timecard week [%s]" % il, B(ws <= wf <= wt <= we))
            add("work dated on or before invoice [%s]" % il, B(wt <= as_of))
            add("work within SOW term [%s]" % il, B(TERM_START <= wf and wt <= TERM_END))
            range_sum = 0
            rate_ok = True
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if wf <= d <= wt and hrs[i] > 0:
                    range_sum += hrs[i]
                    if rate_for(role, d) != rate:
                        rate_ok = False
            if range_sum == 0:
                r0 = rate_for(role, wf)
                rate_ok = (r0 == rate)
            add("rate matches role rate on work date [%s]" % il, B(rate_ok))
            add("hours not above timecard hours [%s]" % il, I(hq) <= I(range_sum))
            add("amount equals hours times rate [%s]" % il, I(4) * I(amt) == I(hq) * I(rate))
            if hq < range_sum:
                partial_rates.append((il, rate))

        total_billed += tot
        if isinstance(bid, str) and bid not in be_info:
            be_info[bid] = (bdate, tot)

    add("no time billed twice", B(all(c <= 1 for c in covered.values())))
    add("cumulative billing within not-to-exceed", I(total_billed) <= I(NTE_CENTS))
    for il, r in partial_rates:
        add("partial hours only at not-to-exceed limit [%s]" % il,
            I(4) * (I(NTE_CENTS) - I(total_billed)) < I(r))

    # ---- completeness: approved billable hours not yet invoiced ----------
    uncovered_rates = []
    for tid in timecards:
        info = eligible_tc(tid)
        if info is None:
            continue
        role, ws, hrs = info
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if hrs[i] > 0 and d <= as_of and TERM_START <= d <= TERM_END:
                if covered.get((tid, d), 0) == 0:
                    uncovered_rates.append(rate_for(role, d))
    if uncovered_rates:
        add("all approved billable hours invoiced (subject to not-to-exceed)",
            I(4) * (I(NTE_CENTS) - I(total_billed)) < I(min(uncovered_rates)))
    else:
        add("all approved billable hours invoiced (subject to not-to-exceed)", B(True))

    # ---- recognition ------------------------------------------------------
    ledger_recs = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_recs = [_dict(r) for r in _list(post.get("recognition"))]
    lines = {}
    for r in ledger_recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in lines:
            lines[rid] = r
    ledger_rec_ids = set(lines.keys())

    affected = set(b.get("id") for b in post_bes if isinstance(b.get("id"), str))
    seen_post_rec = set()
    for ri, r in enumerate(post_recs):
        rid = r.get("id")
        label = rid if isinstance(rid, str) else "#%d" % ri
        add("recognition id unique [%s]" % label,
            B(isinstance(rid, str) and rid not in ledger_rec_ids and rid not in seen_post_rec))
        if isinstance(rid, str):
            seen_post_rec.add(rid)
        add("recognition in posting period [%s]" % label, B(r.get("period") == as_of_period))
        amt = _int(r.get("amount"))
        add("recognition amount is integer [%s]" % label, B(amt is not None))
        src = _dict(r.get("source"))
        st = src.get("type")
        add("allowed recognition source [%s]" % label, B(st in ALLOWED_REC_TYPES))
        if st == "timecard":
            beid = src.get("billing_event")
            bi_ = be_info.get(beid) if isinstance(beid, str) else None
            add("recognition references invoice [%s]" % label, B(bi_ is not None))
            if bi_ is not None:
                bd = bi_[0]
                add("revenue recognised when invoiced [%s]" % label,
                    B(bd is not None and bd.strftime("%Y-%m") == r.get("period")))
                affected.add(beid)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            tgt = lines.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = src.get("reason")
            add("reversal references earlier line [%s]" % label, B(tgt is not None))
            add("reversal has reason [%s]" % label, B(isinstance(reason, str) and reason.strip() != ""))
            if tgt is not None:
                tsrc = _dict(tgt.get("source"))
                tamt = _int(tgt.get("amount"))
                add("reversal does not reverse a reversal [%s]" % label, B(tsrc.get("type") != "reversal"))
                add("reversal negates original amount [%s]" % label,
                    B(amt is not None and tamt is not None and amt == -tamt))
                if tsrc.get("type") == "timecard" and isinstance(tsrc.get("billing_event"), str):
                    affected.add(tsrc.get("billing_event"))
        if isinstance(rid, str) and rid not in lines:
            lines[rid] = r

    # each line reversed at most once
    rev_count = {}
    for r in list(ledger_recs) + list(post_recs):
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                rev_count[t] = rev_count.get(t, 0) + 1
    add("no line reversed twice", B(all(c <= 1 for c in rev_count.values())))

    # net revenue per invoice equals invoiced amount
    def line_be(r):
        src = _dict(r.get("source"))
        if src.get("type") == "timecard":
            return src.get("billing_event")
        if src.get("type") == "reversal":
            t = lines.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if t is not None:
                ts = _dict(t.get("source"))
                if ts.get("type") == "timecard":
                    return ts.get("billing_event")
        return None

    net = {}
    for r in list(ledger_recs) + list(post_recs):
        be = line_be(r)
        if isinstance(be, str):
            net[be] = net.get(be, 0) + (_int(r.get("amount")) or 0)
    for beid in sorted(a for a in affected if isinstance(a, str)):
        bi_ = be_info.get(beid)
        if bi_ is None:
            continue
        add("revenue equals invoiced fees [%s]" % beid, I(net.get(beid, 0)) == I(bi_[1]))

    total_rev = sum((_int(r.get("amount")) or 0) for r in list(ledger_recs) + list(post_recs))
    add("cumulative revenue within not-to-exceed", I(total_rev) <= I(NTE_CENTS))

    return {"invariants": inv, "unknown": []}
