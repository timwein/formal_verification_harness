import z3
import datetime


def _d(s):
    return datetime.date.fromisoformat(s)


TERM_START = "2025-12-01"
TERM_END = "2026-05-04"
RATES = {"Solution Architect": 24500, "Senior Consultant": 22500, "QA Analyst": 12500}
# Not-to-exceed schedule: (effective date, cap in cents)
CAPS = [("2025-11-17", 26700000), ("2026-01-22", 34600000),
        ("2026-02-24", 41300000), ("2026-03-16", 47200000)]
MINIMUM = 4750000


def _cap(asof):
    c = CAPS[0][1]
    for eff, v in CAPS:
        if _d(eff) <= asof:
            c = v
    return c


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    return z3.IntVal(a) <= z3.IntVal(b)


def _compute(history, ledger, action):
    inv = []
    asof = _d(action["as_of"])
    month = action["as_of"][:7]
    post = action.get("post", {}) or {}
    pevents = post.get("billing_events", []) or []
    precs = post.get("recognition", []) or []
    levents = ledger.get("billing_events", []) or []
    tstart, tend = _d(TERM_START), _d(TERM_END)
    last = min(asof, tend)

    roles = {a["id"]: a.get("role") for a in history.get("assignments", [])}
    cards = {}
    for tc in history.get("timecards", []):
        cards[tc["id"]] = tc

    def card_rate(tc):
        return RATES.get(roles.get(tc.get("assignment")))

    def day_hours(tc, frm, to):
        ws = _d(tc["week_start"])
        tot = 0
        for i, h in enumerate(tc["hours_q"]):
            d = ws + datetime.timedelta(days=i)
            if frm <= d <= to and tstart <= d <= last:
                tot += h
        return tot

    # eligible hours & amount
    elig = {}
    E = 0
    for tid, tc in cards.items():
        if tc.get("status") == "Approved" and tc.get("billable") and card_rate(tc) is not None:
            h = day_hours(tc, datetime.date.min, datetime.date.max)
            elig[tid] = h
            E += h * card_rate(tc) // 4
        else:
            elig[tid] = 0

    # collect items
    def items_of(evs):
        out = []
        for e in evs:
            for it in e.get("items", []) or []:
                out.append((e, it))
        return out

    litems = items_of(levents)
    pitems = items_of(pevents)

    def is_time(it):
        return it.get("category") == "Timecard"

    def is_topup(it):
        return (it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") == "minimum_topup")

    # allowed kinds
    bad = [it for _, it in pitems if not (is_time(it) or is_topup(it))]
    inv.append(("only timecard and minimum_topup items allowed", z3.BoolVal(len(bad) == 0)))

    # event dates and ids
    lids = set(e.get("id") for e in levents)
    pids = [e.get("id") for e in pevents]
    inv.append(("billing event dated at month end as_of",
                z3.BoolVal(all(e.get("date") == action["as_of"] for e in pevents))))
    inv.append(("billing event ids unique",
                z3.BoolVal(len(set(pids)) == len(pids) and not (set(pids) & lids))))

    # timecard items
    ok_items = True
    ranges = {}
    billed_hours = {}
    for e, it in litems:
        if is_time(it):
            ranges.setdefault(it.get("timecard"), []).append((it.get("work_from"), it.get("work_to"), False))
            billed_hours[it.get("timecard")] = billed_hours.get(it.get("timecard"), 0) + it.get("hours_q", 0)
    for e, it in pitems:
        if not is_time(it):
            continue
        tid = it.get("timecard")
        tc = cards.get(tid)
        good = False
        if tc is not None and tc.get("status") == "Approved" and tc.get("billable") \
                and card_rate(tc) is not None:
            try:
                f, t = _d(it["work_from"]), _d(it["work_to"])
                ws = _d(tc["week_start"])
                we = ws + datetime.timedelta(days=6)
                if f <= t <= asof and ws <= f and t <= we:
                    exp_h = day_hours(tc, f, t)
                    rate = card_rate(tc)
                    good = (it.get("hours_q") == exp_h and it.get("rate") == rate
                            and it.get("amount") == exp_h * rate // 4 and exp_h > 0)
            except Exception:
                good = False
        if not good:
            ok_items = False
        ranges.setdefault(tid, []).append((it.get("work_from"), it.get("work_to"), True))
        billed_hours[tid] = billed_hours.get(tid, 0) + (it.get("hours_q", 0) if isinstance(it.get("hours_q", 0), int) else 0)
    inv.append(("timecard items valid: approved, billable, term, hours, rate, amount",
                z3.BoolVal(ok_items)))

    overlap = False
    for tid, rs in ranges.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                try:
                    if not (rs[i][1] < rs[j][0] or rs[j][1] < rs[i][0]):
                        overlap = True
                except Exception:
                    overlap = True
    inv.append(("no duplicate or overlapping billing of work", z3.BoolVal(not overlap)))
    over = any(billed_hours.get(t, 0) > elig.get(t, 0) for t in billed_hours)
    inv.append(("billed hours within eligible hours per timecard", z3.BoolVal(not over)))

    # totals
    def amt(it):
        a = it.get("amount", 0)
        return a if isinstance(a, int) else 0

    Tl = sum(amt(it) for _, it in litems if is_time(it))
    Tp = sum(amt(it) for _, it in pitems if is_time(it))
    Tcum = Tl + Tp
    topl_all = sum(amt(it) for _, it in litems if is_topup(it))
    topl_month = sum(amt(it) for e, it in litems if is_topup(it) and str(e.get("date", ""))[:7] == month)
    Pprior = topl_all - topl_month
    Pp = sum(amt(it) for _, it in pitems if is_topup(it))
    cap = _cap(asof)

    inv.append(("cumulative fees within not-to-exceed", _le(Tcum + topl_all + Pp, cap)))
    inv.append(("all eligible hours billed up to not-to-exceed",
                _eq(Tcum, min(E, max(0, cap - Pprior)))))

    # minimum
    H = sum(amt(it) for e, it in litems if is_time(it) and str(e.get("date", ""))[:7] == month) + Tp
    in_term_month = "2025-12" <= month <= "2026-05"
    if in_term_month:
        exp_top = max(0, min(MINIMUM - H, cap - Tcum - Pprior))
    else:
        exp_top = 0
    inv.append(("monthly minimum top-up exact", _eq(topl_month + Pp, exp_top)))

    # recognition
    ev_time = {}
    ev_top = {}
    for e in pevents:
        ev_time[e.get("id")] = sum(amt(it) for it in e.get("items", []) if is_time(it))
        ev_top[e.get("id")] = sum(amt(it) for it in e.get("items", []) if is_topup(it))
    rec_ok = True
    rt = {}
    rp = {}
    for r in precs:
        s = r.get("source", {}) or {}
        ty = s.get("type")
        be = s.get("billing_event")
        if r.get("period") != month or be not in ev_time or ty not in ("timecard", "minimum_topup"):
            rec_ok = False
            continue
        a = r.get("amount", 0)
        a = a if isinstance(a, int) else 0
        if ty == "timecard":
            rt[be] = rt.get(be, 0) + a
        else:
            rp[be] = rp.get(be, 0) + a
    inv.append(("recognition lines allowed, in period, tied to posted events", z3.BoolVal(rec_ok)))
    match = all(rt.get(i, 0) == ev_time[i] and rp.get(i, 0) == ev_top[i] for i in ev_time)
    inv.append(("revenue recognised equals amount invoiced in the month", z3.BoolVal(match)))
    return inv


def check(history, ledger, action):
    try:
        inv = _compute(history, ledger, action)
    except Exception:
        inv = [("input well-formed", z3.BoolVal(False))]
    return {"invariants": inv, "unknown": []}
