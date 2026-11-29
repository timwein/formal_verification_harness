import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Quote-to-Cash Process Redesign (T&M SOW, Sept 1, 2025)
# Tessera Systems Integration, LLC -> Tidewater Plains Credit Union
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)

NTE_CAP = 56700000  # $567,000 in cents, hourly fees

CO1_EFFECTIVE = datetime.date(2025, 11, 25)
BASE_RATES = {
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}
CO1_RATES = {
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}

ALLOWED_RECOG_TYPES = ("timecard", "reversal")


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _rate(role, day):
    if role not in BASE_RATES or day is None:
        return None
    if day >= CO1_EFFECTIVE:
        return CO1_RATES[role]
    return BASE_RATES[role]


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        inv.append(("valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    period = as_of.strftime("%Y-%m")

    post = _dict(action.get("post"))
    new_bes = [b for b in _list(post.get("billing_events"))]
    new_rts = [r for r in _list(post.get("recognition"))]
    old_bes = [b for b in _list(ledger.get("billing_events")) if isinstance(b, dict)]
    old_rts = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]

    # --------------------------- history ---------------------------------
    roles = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in roles:
            roles[a["id"]] = a.get("role")

    tcs = {}
    for t in _list(history.get("timecards")):
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid in tcs:
            continue
        ws = _d(t.get("week_start"))
        if ws is None or ws > as_of:
            continue
        hrs = t.get("hours_q")
        if not (isinstance(hrs, list) and len(hrs) == 7 and all(_i(h) is not None and h >= 0 for h in hrs)):
            hrs = None
        role = roles.get(t.get("assignment"))
        eligible = (hrs is not None and t.get("status") == "Approved"
                    and t.get("billable") is True and role in BASE_RATES)
        tcs[tid] = {"ws": ws, "hours": hrs or [0] * 7, "role": role, "eligible": eligible}

    def day_ok(tc, i):
        d = tc["ws"] + datetime.timedelta(days=i)
        return TERM_START <= d <= TERM_END and d <= as_of

    # --------------------------- billing ---------------------------------
    if new_bes or new_rts:
        inv.append(("posting at a month end", z3.BoolVal(_is_month_end(as_of))))

    old_be_ids = [b.get("id") for b in old_bes]
    seen_ids = set(old_be_ids)
    items = []  # dicts: tc, wf, wt, hq, rate, amount, new, be
    be_amounts = {}

    for is_new, bes in ((False, old_bes), (True, new_bes)):
        for bi, be in enumerate(bes):
            if not isinstance(be, dict):
                inv.append(("billing event well formed #%d" % bi, z3.BoolVal(False)))
                continue
            bid = be.get("id")
            if is_new:
                inv.append(("billing event %s id unique" % bid,
                            z3.BoolVal(isinstance(bid, str) and bid not in seen_ids)))
                seen_ids.add(bid)
                bd = _d(be.get("date"))
                inv.append(("billing event %s dated on as_of month end" % bid,
                            z3.BoolVal(bd is not None and bd == as_of and _is_month_end(bd))))
            tot = []
            for k, it in enumerate(_list(be.get("items"))):
                if not isinstance(it, dict):
                    if is_new:
                        inv.append(("%s item %d well formed" % (bid, k), z3.BoolVal(False)))
                    continue
                if it.get("category") != "Timecard":
                    if is_new:
                        inv.append(("%s item %d category allowed (hourly only)" % (bid, k),
                                    z3.BoolVal(False)))
                    continue
                rec = {"tc": it.get("timecard"), "wf": _d(it.get("work_from")),
                       "wt": _d(it.get("work_to")), "hq": _i(it.get("hours_q")),
                       "rate": _i(it.get("rate")), "amount": _i(it.get("amount")),
                       "new": is_new, "be": bid, "k": k}
                items.append(rec)
                if rec["amount"] is not None:
                    tot.append(rec["amount"])
                elif is_new:
                    inv.append(("%s item %d amount integer" % (bid, k), z3.BoolVal(False)))
            be_amounts[bid] = be_amounts.get(bid, 0) + sum(tot)

    def item_days(rec):
        """indices of timecard days covered by item range, or None if invalid"""
        tc = tcs.get(rec["tc"]) if isinstance(rec["tc"], str) else None
        if tc is None or rec["wf"] is None or rec["wt"] is None:
            return None
        if rec["wf"] > rec["wt"]:
            return None
        a = (rec["wf"] - tc["ws"]).days
        b = (rec["wt"] - tc["ws"]).days
        if a < 0 or b > 6:
            return None
        return list(range(a, b + 1))

    for rec in items:
        if not rec["new"]:
            continue
        nm = "%s item %d (%s)" % (rec["be"], rec["k"], rec["tc"])
        tc = tcs.get(rec["tc"]) if isinstance(rec["tc"], str) else None
        inv.append((nm + " timecard approved, billable, known role",
                    z3.BoolVal(tc is not None and tc["eligible"])))
        days = item_days(rec)
        inv.append((nm + " work range within timecard week", z3.BoolVal(days is not None)))
        if tc is None or days is None or not tc["eligible"]:
            continue
        hdays = [i for i in days if tc["hours"][i] > 0]
        inv.append((nm + " work within term and not after as_of",
                    z3.BoolVal(all(day_ok(tc, i) for i in hdays))))
        rs = sum(tc["hours"][i] for i in hdays)
        hq = rec["hq"]
        if hq is None:
            inv.append((nm + " hours integer", z3.BoolVal(False)))
            continue
        inv.append((nm + " hours within timecard hours",
                    z3.And(z3.IntVal(hq) >= 0, z3.IntVal(hq) <= z3.IntVal(rs))))
        r = rec["rate"]
        if r is None:
            inv.append((nm + " rate integer", z3.BoolVal(False)))
            continue
        exp = [_rate(tc["role"], tc["ws"] + datetime.timedelta(days=i)) for i in hdays]
        inv.append((nm + " rate per role and work date",
                    z3.And([z3.IntVal(r) == z3.IntVal(e) for e in exp] + [z3.BoolVal(True)])))
        amt = rec["amount"]
        if amt is not None:
            inv.append((nm + " amount = hours x rate",
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(r)))

    # duplicates: each worked day billed at most once
    cover = {}
    for rec in items:
        days = item_days(rec)
        if days is None:
            continue
        for i in days:
            cover.setdefault((rec["tc"], i), []).append(rec)
    for tid, tc in tcs.items():
        conds = []
        for i in range(7):
            if tc["hours"][i] > 0:
                c = len(cover.get((tid, i), []))
                conds.append(z3.IntVal(c) <= 1)
        if conds and any((tid, i) in cover for i in range(7)):
            inv.append(("timecard %s not billed twice" % tid, z3.And(conds)))

    # not-to-exceed
    all_amounts = [rec["amount"] for rec in items if rec["amount"] is not None]
    billed_total = _sum(all_amounts)
    inv.append(("hourly fees within not-to-exceed", billed_total <= z3.IntVal(NTE_CAP)))

    # completeness: all approved billable hours invoiced up to the cap
    unbilled = []
    for tid, tc in tcs.items():
        if not tc["eligible"]:
            continue
        for i in range(7):
            if tc["hours"][i] > 0 and day_ok(tc, i) and (tid, i) not in cover:
                unbilled.append((tc["hours"][i],
                                 _rate(tc["role"], tc["ws"] + datetime.timedelta(days=i))))
    for rec in items:
        tc = tcs.get(rec["tc"]) if isinstance(rec["tc"], str) else None
        days = item_days(rec)
        if tc is None or not tc["eligible"] or days is None or rec["hq"] is None:
            continue
        hd = [i for i in days if tc["hours"][i] > 0 and day_ok(tc, i)]
        rs = sum(tc["hours"][i] for i in hd)
        if rs > rec["hq"]:
            r = rec["rate"]
            if r is None:
                r = max([_rate(tc["role"], tc["ws"] + datetime.timedelta(days=i)) for i in hd] or [0])
            unbilled.append((rs - rec["hq"], r))
    uq = sum(q for q, _ in unbilled)
    maxr = max([r for _, r in unbilled if r is not None] or [0])
    inv.append(("approved billable hours invoiced (up to not-to-exceed)",
                z3.Or(z3.IntVal(uq) == 0,
                      (z3.IntVal(NTE_CAP) - billed_total) * 4 < z3.IntVal(maxr))))

    # --------------------------- recognition -----------------------------
    all_rts = old_rts + [r for r in new_rts if isinstance(r, dict)]
    by_id = {}
    for r in old_rts:
        if r.get("id") not in by_id:
            by_id[r.get("id")] = r
    rt_seen = set(by_id.keys())
    for k, r in enumerate(new_rts):
        if not isinstance(r, dict):
            inv.append(("recognition line %d well formed" % k, z3.BoolVal(False)))
            continue
        rid = r.get("id")
        inv.append(("recognition %s id unique" % rid,
                    z3.BoolVal(isinstance(rid, str) and rid not in rt_seen)))
        rt_seen.add(rid)
        if rid not in by_id:
            by_id[rid] = r
        inv.append(("recognition %s in current period" % rid, z3.BoolVal(r.get("period") == period)))
        src = _dict(r.get("source"))
        st = src.get("type")
        inv.append(("recognition %s source type allowed" % rid, z3.BoolVal(st in ALLOWED_RECOG_TYPES)))
        amt = _i(r.get("amount"))
        if amt is None:
            inv.append(("recognition %s amount integer" % rid, z3.BoolVal(False)))
            continue
        if st == "timecard":
            inv.append(("recognition %s references an invoice" % rid,
                        z3.BoolVal(src.get("billing_event") in seen_ids and src.get("billing_event") in be_amounts)))
            inv.append(("recognition %s non-negative" % rid, z3.IntVal(amt) >= 0))
        elif st == "reversal":
            orig = by_id.get(src.get("reverses")) if src.get("reverses") != rid else None
            oamt = _i(orig.get("amount")) if isinstance(orig, dict) else None
            otype = _dict(orig.get("source")).get("type") if isinstance(orig, dict) else None
            ok = orig is not None and oamt is not None and otype != "reversal"
            inv.append(("reversal %s references an earlier line" % rid, z3.BoolVal(ok)))
            if ok:
                inv.append(("reversal %s negates the line" % rid, z3.IntVal(amt) == -z3.IntVal(oamt)))
            reason = src.get("reason")
            inv.append(("reversal %s has a reason" % rid,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))

    # each line reversed at most once
    rev_count = {}
    for r in all_rts:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            rev_count[src.get("reverses")] = rev_count.get(src.get("reverses"), 0) + 1
    for lid, c in rev_count.items():
        if c > 1:
            inv.append(("line %s reversed at most once" % lid, z3.IntVal(c) <= 1))

    # net recognition per invoice equals invoiced hourly fees (earned when invoiced)
    net = {}
    for r in all_rts:
        src = _dict(r.get("source"))
        amt = _i(r.get("amount"))
        if amt is None:
            continue
        if src.get("type") == "timecard":
            net.setdefault(src.get("billing_event"), []).append(amt)
        elif src.get("type") == "reversal":
            orig = by_id.get(src.get("reverses"))
            osrc = _dict(orig.get("source")) if isinstance(orig, dict) else {}
            if osrc.get("type") == "timecard":
                net.setdefault(osrc.get("billing_event"), []).append(amt)
    keys = [b for b in be_amounts if be_amounts[b] != 0 or b in net]
    for b in net:
        if b not in keys:
            keys.append(b)
    for b in keys:
        inv.append(("revenue for invoice %s equals invoiced fees" % b,
                    _sum(net.get(b, [])) == z3.IntVal(be_amounts.get(b, 0))))

    # cumulative revenue (timecard-based) cannot exceed billed hourly fees
    tot_rev = []
    for lst in net.values():
        tot_rev.extend(lst)
    inv.append(("cumulative revenue within invoiced fees", _sum(tot_rev) <= billed_total))

    return {"invariants": inv, "unknown": unknown}
