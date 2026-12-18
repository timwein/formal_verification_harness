import z3
import datetime

TERM_START = "2025-10-20"
TERM_END = "2026-09-21"
SUPPORT_START = "2026-03-23"
MILESTONES = {"M1": 6000_00, "M2": 11500_00, "M3": 6000_00, "M4": 17350_00}
HOLDBACK = 2150_00
FIXED_FEE = 43000_00
RATES = {"Engagement Manager": 295_00, "Solution Architect": 245_00,
         "Developer": 200_00, "Consultant": 175_00, "QA Analyst": 145_00}
NTE_BASE = 535000_00
NTE_CO1 = 766000_00
CO1_EFFECTIVE = "2026-06-19"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _cap(date_s):
    d = _d(date_s)
    c = _d(CO1_EFFECTIVE)
    if d is not None and d >= c:
        return NTE_CO1
    return NTE_BASE


def _I(x):
    return z3.IntVal(int(x))


def _B(c):
    return z3.BoolVal(bool(c))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = action.get("as_of")
    asd = _d(as_of)
    post = action.get("post") or {}
    unknown = []
    if asd is None:
        return {"invariants": [("valid as_of date", _B(False))], "unknown": unknown}

    ledger_be = list(ledger.get("billing_events") or [])
    post_be = list(post.get("billing_events") or [])
    all_be = ledger_be + post_be
    all_rec = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    ym = as_of[:7]

    # ---- facts from history
    appr = {}
    for a in history.get("approvals") or []:
        dd = _d(a.get("actual_date"))
        m = a.get("milestone")
        if dd is None or dd > asd:
            continue
        if m not in appr or dd < appr[m]:
            appr[m] = dd
    final_date = None
    if all(m in appr for m in MILESTONES):
        final_date = max(appr[m] for m in MILESTONES)

    roles = {a.get("id"): a.get("role") for a in history.get("assignments") or []}
    tcs = {t.get("id"): t for t in history.get("timecards") or []}
    end_lim = min(asd, _d(TERM_END))
    sup = _d(SUPPORT_START)

    def tc_days(t):
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q") or []
        out = {}
        if ws is None:
            return out
        for i, h in enumerate(hrs[:7]):
            out[ws + datetime.timedelta(days=i)] = h
        return out

    def tc_ok(t):
        return t.get("status") == "Approved" and t.get("billable") is True \
            and roles.get(t.get("assignment")) in RATES

    # eligible (tc, day) -> amount
    eligible = {}
    for tid, t in tcs.items():
        if not tc_ok(t):
            continue
        rate = RATES[roles[t.get("assignment")]]
        for d, h in tc_days(t).items():
            if isinstance(h, int) and h > 0 and sup <= d <= end_lim:
                eligible[(tid, d)] = (h, rate)
    eligible_total = sum(h * r // 4 for h, r in eligible.values())

    # ---- scan billing items
    struct_ok = True
    ms_billed = {}
    ms_bad_date = False
    hb_billed = 0
    hb_bad_date = False
    item_ok = True
    cover = {}
    time_by_event = {}
    cum_checks = []
    event_dates_ok = True

    for be in post_be:
        if be.get("date") != as_of:
            event_dates_ok = False

    for be in all_be:
        bd = _d(be.get("date"))
        if bd is None:
            struct_ok = False
            continue
        tot = 0
        for it in be.get("items") or []:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                struct_ok = False
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    struct_ok = False
                    continue
                ms_billed[m] = ms_billed.get(m, 0) + amt
                if m not in appr or bd < appr[m]:
                    ms_bad_date = True
            elif cat == "Miscellaneous Adjustment":
                if it.get("component") == "holdback_release":
                    hb_billed += amt
                    if final_date is None or bd < final_date:
                        hb_bad_date = True
                else:
                    struct_ok = False
            elif cat == "Timecard":
                tot += amt
                time_by_event[be.get("id")] = time_by_event.get(be.get("id"), 0) + amt
                t = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                if t is None or wf is None or wt is None or wf > wt or not tc_ok(t):
                    item_ok = False
                    continue
                days = tc_days(t)
                rate = RATES[roles[t.get("assignment")]]
                if wf < sup or wt > end_lim or wf not in days or wt not in days:
                    item_ok = False
                    continue
                hsum = 0
                d = wf
                while d <= wt:
                    h = days.get(d, 0)
                    hsum += h if isinstance(h, int) else 0
                    if isinstance(h, int) and h > 0:
                        k = (it.get("timecard"), d)
                        cover[k] = cover.get(k, 0) + 1
                    d += datetime.timedelta(days=1)
                if it.get("hours_q") != hsum or it.get("rate") != rate or amt != hsum * rate // 4:
                    item_ok = False
            else:
                struct_ok = False

    # NTE prefix checks by event date
    evs = sorted([(be.get("date") or "", be) for be in all_be], key=lambda x: x[0])
    cum = 0
    nte_exprs = []
    for dstr, be in evs:
        for it in be.get("items") or []:
            if it.get("category") == "Timecard" and isinstance(it.get("amount"), int):
                cum += it["amount"]
        nte_exprs.append(_I(cum) <= _I(_cap(dstr)))
    nte = z3.And(*nte_exprs) if nte_exprs else _B(True)

    inv = []
    inv.append(("only allowed billing categories", _B(struct_ok)))
    inv.append(("invoice dated at month end of posting", _B(event_dates_ok)))

    ms_exprs = []
    for m, a in MILESTONES.items():
        exp = a if m in appr else 0
        ms_exprs.append(_I(ms_billed.get(m, 0)) == _I(exp))
    inv.append(("milestone billed once, only when accepted, at its amount",
                z3.And(_B(not ms_bad_date), *ms_exprs)))

    hb_exp = HOLDBACK if final_date is not None else 0
    inv.append(("holdback billed only on final acceptance",
                z3.And(_B(not hb_bad_date), _I(hb_billed) == _I(hb_exp))))

    inv.append(("time items match timecard, role rate, hours and amount", _B(item_ok)))

    full = eligible_total <= _cap(as_of)
    cov_ok = True
    for k, c in cover.items():
        if c > 1 or k not in eligible:
            cov_ok = False
    if full:
        for k in eligible:
            if cover.get(k, 0) != 1:
                cov_ok = False
    inv.append(("no duplicate or omitted billable hours", _B(cov_ok)))
    inv.append(("not-to-exceed cap", nte))

    # ---- recognition
    expected = {}
    exp_period = {}
    for m in MILESTONES:
        if m in appr:
            expected[("milestone", m)] = MILESTONES[m]
            exp_period[("milestone", m)] = str(appr[m])[:7]
    if final_date is not None:
        expected[("holdback", "")] = HOLDBACK
        exp_period[("holdback", "")] = str(final_date)[:7]
    for be in all_be:
        if be.get("id") in time_by_event:
            k = ("timecard", be.get("id"))
            expected[k] = time_by_event[be.get("id")]
            exp_period[k] = (be.get("date") or "")[:7]

    lines = {}
    for r in all_rec:
        lines[r.get("id")] = r

    def key_of(r):
        s = r.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback", "")
        if t == "timecard":
            return ("timecard", s.get("billing_event"))
        return None

    net = {}
    rec_ok = True
    rev_ok = True
    for r in all_rec:
        amt = r.get("amount")
        s = r.get("source") or {}
        t = s.get("type")
        per = r.get("period")
        if not isinstance(amt, int) or not isinstance(per, str) or _d(per + "-01") is None \
                or per > ym:
            rec_ok = False
            continue
        if t == "reversal":
            o = lines.get(s.get("reverses"))
            if o is None or o is r or (o.get("source") or {}).get("type") == "reversal" \
                    or not s.get("reason") or amt != -o.get("amount", 0) or amt >= 0 \
                    or per < str(o.get("period")):
                rev_ok = False
                continue
            k = key_of(o)
            if k is None:
                rev_ok = False
                continue
            net[k] = net.get(k, 0) + amt
        else:
            k = key_of(r)
            if k is None:
                rec_ok = False
                continue
            net[k] = net.get(k, 0) + amt
            if exp_period.get(k) != per:
                rec_ok = False

    inv.append(("recognition lines well formed and in correct period", _B(rec_ok)))
    inv.append(("reversals explicit and supported", _B(rev_ok)))
    rexprs = []
    for k in set(net) | set(expected):
        rexprs.append(_I(net.get(k, 0)) == _I(expected.get(k, 0)))
    inv.append(("revenue recognised equals amount earned, once",
                z3.And(*rexprs) if rexprs else _B(True)))

    total_rev = sum(net.values())
    price = FIXED_FEE + sum(time_by_event.values())
    inv.append(("cumulative revenue within transaction price",
                _I(total_rev) <= _I(price)))

    return {"invariants": inv, "unknown": unknown}
