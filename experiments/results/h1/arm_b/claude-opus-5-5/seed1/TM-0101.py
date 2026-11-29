import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M), Service Desk Platform Migration
# Provider: Sablewood Analytics, Inc.   Client: Orchard Valley Health System
# Agreement date: 2026-04-27.  No change orders recorded.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Orchard Valley Health System"
AGREEMENT_DATE = datetime.date(2026, 4, 27)
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)

RATES = {                      # cents per hour
    "Senior Consultant": 20500,
    "Developer": 19500,
    "Business Analyst": 15000,
    "QA Analyst": 13000,
    "Project Coordinator": 13000,
}
NTE_CENTS = 110200000          # $1,102,000 cap on hourly fees
CHANGE_ORDERS = []             # none


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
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


def _allb(conds):
    conds = [c if isinstance(c, z3.ExprRef) else z3.BoolVal(bool(c)) for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    inv = {}

    def add(name, cond):
        inv.setdefault(name, []).append(
            cond if isinstance(cond, z3.ExprRef) else z3.BoolVal(bool(cond)))

    as_of = _date(action.get("as_of"))
    add("action dated at a month end", as_of is not None and _is_month_end(as_of))
    if as_of is None:
        return {"invariants": [(k, _allb(v)) for k, v in inv.items()], "unknown": []}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history ----------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        if isinstance(t.get("id"), str) and t["id"] not in timecards:
            timecards[t["id"]] = t

    def tc_info(tc_id):
        """Return (rate, week_start, hours list, eligible day map) or None."""
        t = timecards.get(tc_id)
        if t is None:
            return None
        ws = _date(t.get("week_start"))
        if ws is None or ws > as_of:
            return None
        a = assignments.get(t.get("assignment"))
        if a is None:
            return None
        role = a.get("role")
        rate = RATES.get(role) if isinstance(role, str) else None
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or any(_int(h) is None or h < 0 for h in hrs):
            return None
        approved = t.get("status") == "Approved" and t.get("billable") is True
        elig = {}
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                elig[d] = hrs[i]
        return {"rate": rate, "ws": ws, "hours": hrs, "elig": elig, "approved": approved}

    # ---------------- billing events ----------------
    ledger_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
    post_bes = [_dict(b) for b in _list(post.get("billing_events"))]
    ledger_ids = [b.get("id") for b in ledger_bes]
    seen = set(x for x in ledger_ids if isinstance(x, str))
    for b in post_bes:
        bid = b.get("id")
        add("billing event ids unique", isinstance(bid, str) and bid not in seen)
        if isinstance(bid, str):
            seen.add(bid)
        bd = _date(b.get("date"))
        add("invoice dated on the action's month end", bd is not None and bd == as_of and _is_month_end(bd))

    all_bes = [(b, False) for b in ledger_bes] + [(b, True) for b in post_bes]
    be_amount = {}          # billing event id -> sum of timecard amounts
    be_month = {}
    billed_q = {}           # timecard id -> billed quarter hours
    ranges = {}             # timecard id -> list of (from, to, is_post)
    total_billed = []

    for b, is_post in all_bes:
        bid = b.get("id")
        bd = _date(b.get("date"))
        amt_sum = 0
        for it in _list(b.get("items")):
            it = _dict(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if is_post:
                add("only hourly timecard items are billable", cat == "Timecard")
            if amt is not None:
                total_billed.append(amt)
                amt_sum += amt
            elif is_post:
                add("item amount is an integer", False)
            if cat != "Timecard":
                continue
            tcid = it.get("timecard")
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if isinstance(tcid, str) and hq is not None:
                billed_q[tcid] = billed_q.get(tcid, 0) + hq
            if isinstance(tcid, str) and wf is not None and wt is not None:
                ranges.setdefault(tcid, []).append((wf, wt, is_post))
            if not is_post:
                continue
            info = tc_info(tcid) if isinstance(tcid, str) else None
            add("timecard exists, is approved and billable", info is not None and info["approved"])
            if info is None or hq is None or rate is None or amt is None or wf is None or wt is None:
                add("timecard item well formed", False)
                continue
            add("contract rate for role", info["rate"] is not None and
                z3.IntVal(rate) == z3.IntVal(info["rate"]))
            add("amount equals hours times rate",
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            ok_range = (wf <= wt and wf >= info["ws"] and wt <= info["ws"] + datetime.timedelta(days=6)
                        and wf >= TERM_START and wt <= TERM_END and wt <= as_of)
            add("work dated within timecard week, the Term and the month billed", ok_range)
            if ok_range:
                in_range = sum(h for d, h in info["elig"].items() if wf <= d <= wt)
                add("hours billed not above hours on timecard",
                    z3.And(z3.IntVal(hq) >= 0, z3.IntVal(hq) <= z3.IntVal(in_range)))
        if isinstance(bid, str):
            be_amount[bid] = be_amount.get(bid, 0) + amt_sum
            if bd is not None:
                be_month[bid] = "%04d-%02d" % (bd.year, bd.month)

    # duplicates / overlaps
    for tcid, rs in ranges.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                if a[2] or b[2]:
                    overlap = not (a[1] < b[0] or b[1] < a[0])
                    add("no time billed twice", not overlap)
    for tcid, q in billed_q.items():
        info = tc_info(tcid)
        elig = sum(info["elig"].values()) if info is not None else 0
        add("no time billed twice", z3.IntVal(q) <= z3.IntVal(elig))

    total = z3.Sum([z3.IntVal(x) for x in total_billed]) if total_billed else z3.IntVal(0)
    add("hourly fees within not-to-exceed", total <= z3.IntVal(NTE_CENTS))

    # completeness: all approved billable hours to date invoiced, unless capped
    complete = []
    max_rate_unbilled = 0
    for tcid in timecards:
        info = tc_info(tcid)
        if info is None or not info["approved"] or info["rate"] is None:
            continue
        elig = sum(info["elig"].values())
        if elig == 0:
            continue
        bq = billed_q.get(tcid, 0)
        complete.append(z3.IntVal(bq) >= z3.IntVal(elig))
        if bq < elig:
            max_rate_unbilled = max(max_rate_unbilled, info["rate"])
    room = z3.IntVal(NTE_CENTS) - total
    add("all approved billable hours invoiced at month end",
        z3.Or(_allb(complete), room * 4 < z3.IntVal(max_rate_unbilled)))

    # ---------------- recognition ----------------
    ledger_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_rec = [(r, False) for r in ledger_rec] + [(r, True) for r in post_rec]
    rec_by_id = {}
    for r, _ in all_rec:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r
    rseen = set(r.get("id") for r in ledger_rec if isinstance(r.get("id"), str))
    reversed_count = {}
    for r, _ in all_rec:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            reversed_count[s["reverses"]] = reversed_count.get(s["reverses"], 0) + 1

    net = {}
    for r, is_post in all_rec:
        s = _dict(r.get("source"))
        st = s.get("type")
        amt = _int(r.get("amount"))
        if is_post:
            rid = r.get("id")
            add("recognition ids unique", isinstance(rid, str) and rid not in rseen)
            if isinstance(rid, str):
                rseen.add(rid)
            add("recognition in the action's month", r.get("period") == as_of_period)
            add("revenue only for invoiced hourly fees", st in ("timecard", "reversal") and amt is not None)
        if amt is None:
            continue
        if st == "timecard":
            be = s.get("billing_event")
            if is_post:
                add("revenue tied to an existing invoice", isinstance(be, str) and be in be_amount)
                add("revenue recognised in the month invoiced",
                    isinstance(be, str) and be_month.get(be) == r.get("period"))
            if isinstance(be, str):
                net[be] = net.get(be, 0) + amt
        elif st == "reversal":
            tgt = rec_by_id.get(s.get("reverses"))
            ts = _dict(tgt.get("source")) if tgt else {}
            tamt = _int(tgt.get("amount")) if tgt else None
            if is_post:
                ok = (tgt is not None and ts.get("type") == "timecard" and tamt is not None
                      and reversed_count.get(s.get("reverses"), 0) == 1
                      and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
                add("reversal explicit and supported", ok)
                if tamt is not None:
                    add("reversal explicit and supported", z3.IntVal(amt) == -z3.IntVal(tamt))
            if ts.get("type") == "timecard" and isinstance(ts.get("billing_event"), str):
                be = ts["billing_event"]
                net[be] = net.get(be, 0) + amt

    for be, amt in be_amount.items():
        add("revenue equals amount invoiced", z3.IntVal(net.get(be, 0)) == z3.IntVal(amt))
    for be in net:
        if be not in be_amount:
            add("revenue equals amount invoiced", z3.IntVal(net[be]) == z3.IntVal(0))

    tot_rev = z3.Sum([z3.IntVal(v) for v in net.values()]) if net else z3.IntVal(0)
    add("cumulative revenue within not-to-exceed", tot_rev <= z3.IntVal(NTE_CENTS))

    return {"invariants": [(k, _allb(v)) for k, v in inv.items()], "unknown": []}
