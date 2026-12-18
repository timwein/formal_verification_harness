import z3
import datetime

TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
RATES = {"Engagement Manager": 29000, "Consultant": 19000, "Senior Consultant": 19000}
NTE_BASE = 47700000
NTE_CO1 = 64900000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)


def _d(s):
    return datetime.date.fromisoformat(s)


def _i(v, default=-10**12):
    try:
        if isinstance(v, bool):
            return default
        return int(v)
    except Exception:
        return default


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _month_end(d):
    nxt = (d.replace(day=28) + datetime.timedelta(days=4))
    return nxt - datetime.timedelta(days=nxt.day)


def check(history, ledger, action):
    inv = []
    unknown = []
    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") or {}
    p_be = list(post.get("billing_events") or [])
    p_rec = list(post.get("recognition") or [])
    l_be = list((ledger or {}).get("billing_events") or [])
    l_rec = list((ledger or {}).get("recognition") or [])
    all_be = l_be + p_be
    all_rec = l_rec + p_rec

    assigns = {a.get("id"): a for a in (history.get("assignments") or [])}
    cards = {t.get("id"): t for t in (history.get("timecards") or [])}

    def card_days(tc):
        ws = _d(tc["week_start"])
        hrs = tc["hours_q"]
        return {ws + datetime.timedelta(days=k): _i(hrs[k], 0) for k in range(7)}

    def card_rate(tc):
        a = assigns.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    # ---- billing event dates / ids
    ok_date = True
    for be in p_be:
        try:
            if _d(be.get("date")) != as_of or _month_end(as_of) != as_of:
                ok_date = False
        except Exception:
            ok_date = False
    inv.append(("invoice dated at month end as_of", z3.BoolVal(ok_date)))

    ids = [be.get("id") for be in all_be]
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in all_rec]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(rids)))))

    # ---- item checks
    cover = {}
    billed_total = 0
    be_amount = {}
    allowed_cat = True
    item_conds = []
    for be in all_be:
        is_new = be in p_be
        tot = 0
        for it in (be.get("items") or []):
            if it.get("category") != "Timecard":
                if is_new:
                    allowed_cat = False
                tot += _i(it.get("amount"), 0)
                continue
            amt = _i(it.get("amount"), 0)
            tot += amt
            try:
                tc = cards.get(it.get("timecard"))
                wf = _d(it.get("work_from"))
                wt = _d(it.get("work_to"))
                good = tc is not None and wf <= wt
                exp_h = 0
                rate = None
                if good:
                    days = card_days(tc)
                    rate = card_rate(tc)
                    k = wf
                    while k <= wt:
                        if k not in days or k < TERM_START or k > TERM_END or k > as_of:
                            good = False
                            break
                        exp_h += days[k]
                        key = (it.get("timecard"), k)
                        cover[key] = cover.get(key, 0) + 1
                        k += datetime.timedelta(days=1)
                    if tc.get("status") != "Approved" or tc.get("billable") is not True:
                        good = False
                    if rate is None:
                        good = False
                if is_new:
                    if not good:
                        item_conds.append(z3.BoolVal(False))
                    else:
                        h = _i(it.get("hours_q"))
                        r = _i(it.get("rate"))
                        item_conds.append(z3.And(_eq(h, exp_h), _eq(r, rate),
                                                 z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r)))
            except Exception:
                if is_new:
                    item_conds.append(z3.BoolVal(False))
        be_amount[be.get("id")] = tot
        billed_total += tot
    inv.append(("only valid timecard items", z3.BoolVal(allowed_cat)))
    inv.append(("timecard items match approved billable hours, rate and amount",
                z3.And(*item_conds) if item_conds else z3.BoolVal(True)))
    inv.append(("no work day billed twice",
                z3.BoolVal(all(v == 1 for v in cover.values()))))

    # ---- not to exceed
    cap = NTE_CO1 if as_of >= CO1_EFFECTIVE else NTE_BASE
    inv.append(("cumulative billing within not-to-exceed",
                z3.IntVal(billed_total) <= z3.IntVal(cap)))

    # ---- omissions: all eligible approved hours billed unless cap binds
    eligible = 0
    try:
        for tc in cards.values():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            rate = card_rate(tc)
            if rate is None:
                continue
            for k, h in card_days(tc).items():
                if TERM_START <= k <= min(TERM_END, as_of):
                    eligible += h * rate // 4
    except Exception:
        eligible = 0
    inv.append(("all eligible approved hours invoiced (up to cap)",
                z3.If(z3.IntVal(eligible) <= z3.IntVal(cap),
                      z3.IntVal(billed_total) == z3.IntVal(eligible),
                      z3.IntVal(billed_total) <= z3.IntVal(cap))))

    # ---- recognition
    line_by_id = {r.get("id"): r for r in all_rec}
    be_dates = {}
    for be in all_be:
        be_dates[be.get("id")] = be.get("date")
    net = {k: 0 for k in be_amount}
    rec_ok = True
    for r in all_rec:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"), 0)
        target = None
        if t == "timecard":
            target = src.get("billing_event")
            if amt < 0:
                rec_ok = False
        elif t == "reversal":
            orig = line_by_id.get(src.get("reverses"))
            if (orig is None or not src.get("reason")
                    or (orig.get("source") or {}).get("type") != "timecard"
                    or amt != -_i(orig.get("amount"), 0)):
                rec_ok = False
            else:
                target = (orig.get("source") or {}).get("billing_event")
        else:
            rec_ok = False
        if t in ("timecard", "reversal"):
            if target not in be_amount:
                rec_ok = False
            else:
                net[target] += amt
                if t == "timecard":
                    try:
                        if str(r.get("period")) != str(be_dates[target])[:7]:
                            rec_ok = False
                    except Exception:
                        rec_ok = False
                else:
                    try:
                        if str(r.get("period")) != as_of.isoformat()[:7] and r in p_rec:
                            rec_ok = False
                    except Exception:
                        rec_ok = False
    inv.append(("recognition lines valid, in invoice month, supported", z3.BoolVal(rec_ok)))
    inv.append(("revenue equals billed amount for each invoice",
                z3.And(*[_eq(net[k], be_amount[k]) for k in be_amount])
                if be_amount else z3.BoolVal(True)))
    total_rec = sum(_i(r.get("amount"), 0) for r in all_rec)
    inv.append(("cumulative revenue within billed and cap",
                z3.And(z3.IntVal(total_rec) <= z3.IntVal(billed_total),
                       z3.IntVal(total_rec) <= z3.IntVal(cap))))

    return {"invariants": inv, "unknown": unknown}
