import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: SOW "Legacy Data Remediation"
# Alder & Finch Consulting, LLP  ->  City of Easton Falls
# Agreement date 2025-10-03. No change orders are part of this contract.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES = {                       # cents per hour
    "Engagement Manager": 31500,
    "Consultant": 19000,
}
NTE_CENTS = 26600000            # $266,000 not-to-exceed for hourly services
ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _l(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _B(b):
    return z3.BoolVal(bool(b))


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        inv.append(("action has a valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    month_end = calendar.monthrange(as_of.year, as_of.month)[1]

    # ---------------- history (facts on or before as_of) ----------------
    roles = {}
    for a in _l(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    tcs = {}
    for t in _l(history.get("timecards")):
        t = _dict(t)
        tid = t.get("id")
        ws = _d(t.get("week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        hrs = t.get("hours_q")
        if not (isinstance(hrs, list) and len(hrs) == 7 and all(_i(h) is not None for h in hrs)):
            hrs = None
        tcs[tid] = {
            "ws": ws,
            "hours": hrs,
            "status": t.get("status"),
            "billable": t.get("billable") is True,
            "role": roles.get(t.get("assignment")),
        }

    # ---------------- ledger + post collections ----------------
    ledger_bes = [_dict(b) for b in _l(ledger.get("billing_events"))]
    post_bes = [_dict(b) for b in _l(post.get("billing_events"))]
    all_bes = ledger_bes + post_bes
    ledger_rec = [_dict(r) for r in _l(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _l(post.get("recognition"))]
    all_rec = ledger_rec + post_rec

    be_by_id = {}
    for b in all_bes:
        bid = b.get("id")
        if isinstance(bid, str) and bid not in be_by_id:
            be_by_id[bid] = b

    # totals and billed days across everything
    be_total = {}
    billed_days = defaultdict(int)
    billed_total = 0
    for b in all_bes:
        tot = 0
        for it in _l(b.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            amt = _i(it.get("amount"))
            if amt is not None:
                tot += amt
            tid = it.get("timecard")
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if isinstance(tid, str) and wf and wt and wf <= wt and (wt - wf).days <= 400:
                d = wf
                while d <= wt:
                    billed_days[(tid, d)] += 1
                    d += datetime.timedelta(days=1)
        billed_total += tot
        bid = b.get("id")
        if isinstance(bid, str):
            be_total[bid] = be_total.get(bid, 0) + tot

    # ---------------- new billing events ----------------
    ledger_be_ids = [b.get("id") for b in ledger_bes]
    seen_post_ids = []
    for bi, b in enumerate(post_bes):
        bid = b.get("id")
        name = "billing event %s" % (bid if isinstance(bid, str) else "#%d" % bi)
        inv.append((name + ": id is unique",
                    _B(isinstance(bid, str) and bid not in ledger_be_ids and bid not in seen_post_ids)))
        seen_post_ids.append(bid)
        bdate = _d(b.get("date"))
        inv.append((name + ": invoiced on the posting month end",
                    _B(bdate is not None and bdate == as_of and as_of.day == month_end)))
        items = b.get("items")
        inv.append((name + ": items list present", _B(isinstance(items, list))))
        for ii, it in enumerate(_l(items)):
            it = _dict(it)
            iname = "%s item %d" % (name, ii + 1)
            cat = it.get("category")
            inv.append((iname + ": only hourly timecard charges are billable",
                        _B(cat in ALLOWED_ITEM_CATEGORIES)))
            if cat != "Timecard":
                continue
            tid = it.get("timecard")
            tc = tcs.get(tid) if isinstance(tid, str) else None
            inv.append((iname + ": timecard exists", _B(tc is not None)))
            if tc is None:
                continue
            inv.append((iname + ": timecard approved and billable",
                        _B(tc["status"] == "Approved" and tc["billable"])))
            role = tc["role"]
            std_rate = RATES.get(role) if isinstance(role, str) else None
            rate = _i(it.get("rate"))
            hq = _i(it.get("hours_q"))
            amt = _i(it.get("amount"))
            inv.append((iname + ": role has a contract rate", _B(std_rate is not None)))
            if std_rate is not None and rate is not None:
                inv.append((iname + ": rate equals contract rate for role",
                            z3.IntVal(rate) == z3.IntVal(std_rate)))
            else:
                inv.append((iname + ": rate equals contract rate for role", z3.BoolVal(False)))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            ws = tc["ws"]
            range_ok = (wf is not None and wt is not None and ws <= wf <= wt
                        and wt <= ws + datetime.timedelta(days=6)
                        and bdate is not None and wt <= bdate and wt <= as_of)
            inv.append((iname + ": work range inside the timecard week and before invoice",
                        _B(range_ok)))
            if not range_ok or tc["hours"] is None:
                inv.append((iname + ": hours match timecard", z3.BoolVal(False)))
                continue
            in_term = 0
            out_term = 0
            d = wf
            while d <= wt:
                h = tc["hours"][(d - ws).days]
                if TERM_START <= d <= TERM_END:
                    in_term += h
                else:
                    out_term += h
                d += datetime.timedelta(days=1)
            inv.append((iname + ": no hours outside the Term",
                        z3.IntVal(out_term) == z3.IntVal(0)))
            if hq is None:
                inv.append((iname + ": hours match timecard", z3.BoolVal(False)))
            else:
                inv.append((iname + ": hours match timecard",
                            z3.And(z3.IntVal(hq) == z3.IntVal(in_term), z3.IntVal(hq) >= 0)))
            if hq is None or rate is None or amt is None:
                inv.append((iname + ": amount = hours x rate", z3.BoolVal(False)))
            else:
                inv.append((iname + ": amount = hours x rate",
                            z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)))

    # ---------------- cumulative billing invariants ----------------
    dup = [z3.IntVal(c) <= 1 for k, c in billed_days.items() if c > 1]
    inv.append(("no work day billed twice", z3.And(dup) if dup else z3.BoolVal(True)))

    inv.append(("cumulative hourly fees within not-to-exceed",
                z3.IntVal(billed_total) <= z3.IntVal(NTE_CENTS)))

    # completeness: approved billable in-term hours up to as_of must be invoiced,
    # except where invoicing them would exceed the NTE
    comp = []
    for tid, tc in tcs.items():
        if tc["status"] != "Approved" or not tc["billable"] or tc["hours"] is None:
            continue
        rate = RATES.get(tc["role"]) if isinstance(tc["role"], str) else None
        if rate is None:
            continue
        for i in range(7):
            d = tc["ws"] + datetime.timedelta(days=i)
            h = tc["hours"][i]
            if h > 0 and TERM_START <= d <= TERM_END and d <= as_of and billed_days.get((tid, d), 0) == 0:
                comp.append(z3.IntVal(billed_total) + z3.IntVal(h * rate // 4) > z3.IntVal(NTE_CENTS))
    inv.append(("all approved billable hours invoiced (subject to not-to-exceed)",
                z3.And(comp) if comp else z3.BoolVal(True)))

    # ---------------- recognition ----------------
    rec_by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    ledger_rec_ids = [r.get("id") for r in ledger_rec]
    seen_rec = []
    reversal_targets = defaultdict(int)
    for r in all_rec:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            reversal_targets[s["reverses"]] += 1

    for ri, r in enumerate(post_rec):
        rid = r.get("id")
        name = "recognition %s" % (rid if isinstance(rid, str) else "#%d" % ri)
        inv.append((name + ": id is unique",
                    _B(isinstance(rid, str) and rid not in ledger_rec_ids and rid not in seen_rec)))
        seen_rec.append(rid)
        inv.append((name + ": recognised in the posting month", _B(r.get("period") == period)))
        amt = _i(r.get("amount"))
        s = _dict(r.get("source"))
        st = s.get("type")
        inv.append((name + ": source type allowed by contract", _B(st in ALLOWED_REC_SOURCES)))
        if amt is None:
            inv.append((name + ": amount is an integer", z3.BoolVal(False)))
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            be = be_by_id.get(beid) if isinstance(beid, str) else None
            inv.append((name + ": references an existing invoice", _B(be is not None)))
            bd = _d(be.get("date")) if be is not None else None
            inv.append((name + ": recognised in the month invoiced",
                        _B(bd is not None and "%04d-%02d" % (bd.year, bd.month) == r.get("period"))))
            inv.append((name + ": amount positive", z3.IntVal(amt) > 0))
        elif st == "reversal":
            tgt = s.get("reverses")
            orig = rec_by_id.get(tgt) if isinstance(tgt, str) else None
            oamt = _i(orig.get("amount")) if orig is not None else None
            otype = _dict(orig.get("source")).get("type") if orig is not None else None
            inv.append((name + ": reverses an existing non-reversal line",
                        _B(orig is not None and orig is not r and otype != "reversal" and oamt is not None)))
            inv.append((name + ": reason given",
                        _B(isinstance(s.get("reason"), str) and s.get("reason").strip() != "")))
            inv.append((name + ": line reversed only once",
                        z3.IntVal(reversal_targets.get(tgt, 0) if isinstance(tgt, str) else 2) <= 1))
            if oamt is not None:
                inv.append((name + ": exactly negates the original",
                            z3.And(z3.IntVal(amt) == -z3.IntVal(oamt), z3.IntVal(oamt) > 0)))
            else:
                inv.append((name + ": exactly negates the original", z3.BoolVal(False)))

    # net recognition per invoice equals invoiced hourly fees
    net = defaultdict(int)
    total_rev = 0
    for r in all_rec:
        amt = _i(r.get("amount"))
        if amt is None:
            continue
        total_rev += amt
        s = _dict(r.get("source"))
        if s.get("type") == "timecard" and isinstance(s.get("billing_event"), str):
            net[s["billing_event"]] += amt
        elif s.get("type") == "reversal":
            orig = rec_by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if orig is not None:
                os_ = _dict(orig.get("source"))
                if os_.get("type") == "timecard" and isinstance(os_.get("billing_event"), str):
                    net[os_["billing_event"]] += amt

    for bid in sorted(set(be_total.keys()) | set(net.keys())):
        inv.append(("revenue equals invoiced fees for %s" % bid,
                    z3.IntVal(net.get(bid, 0)) == z3.IntVal(be_total.get(bid, 0))))

    inv.append(("cumulative revenue within not-to-exceed",
                z3.IntVal(total_rev) <= z3.IntVal(NTE_CENTS)))
    inv.append(("cumulative revenue equals cumulative billing",
                z3.IntVal(total_rev) == z3.IntVal(billed_total)))

    return {"invariants": inv, "unknown": unknown}
