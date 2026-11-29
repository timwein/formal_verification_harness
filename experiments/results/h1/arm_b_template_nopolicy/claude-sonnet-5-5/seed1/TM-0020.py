import z3
import datetime
import calendar

TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES = {"Engagement Manager": 31500, "Consultant": 19000}
NTE = 26600000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of", "")
    as_of = _d(as_of_s)
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    ym = as_of_s[:7]
    last = calendar.monthrange(as_of.year, as_of.month)[1]

    B = lambda x: z3.BoolVal(bool(x))
    I = z3.IntVal

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    new_events = list(post.get("billing_events") or [])
    new_recs = list(post.get("recognition") or [])

    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    cards = {t.get("id"): t for t in history.get("timecards") or []}

    def card_days(tc):
        ws = _d(tc.get("week_start", ""))
        hrs = tc.get("hours_q") or []
        out = {}
        if ws is None:
            return out
        for i, h in enumerate(hrs[:7]):
            out[ws + datetime.timedelta(days=i)] = h
        return out

    def role_rate(tc):
        a = assigns.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def eligible_card(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    lim = min(TERM_END, as_of)

    bad_kind = []
    item_ok = []
    cover = {}  # card -> {day: count}
    billed_hours = {}
    total_billed = 0
    be_time_sum = {}

    for e in events:
        for it in e.get("items") or []:
            if it.get("category") != "Timecard":
                bad_kind.append(1)
                continue
            tcid = it.get("timecard")
            tc = cards.get(tcid)
            amt = it.get("amount", 0)
            total_billed += amt if isinstance(amt, int) else 0
            be_time_sum[e.get("id")] = be_time_sum.get(e.get("id"), 0) + (amt if isinstance(amt, int) else 0)
            ok = tc is not None
            wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if ok and (wf is None or wt is None or wf > wt):
                ok = False
            if ok:
                ok = eligible_card(tc)
            if ok:
                rr = role_rate(tc)
                ok = rr is not None and it.get("rate") == rr
            if ok:
                days = card_days(tc)
                h = 0
                d = wf
                while d <= wt:
                    if d not in days or d < TERM_START or d > lim:
                        ok = False
                        break
                    h += days[d]
                    cv = cover.setdefault(tcid, {})
                    cv[d] = cv.get(d, 0) + 1
                    d += datetime.timedelta(days=1)
                if ok:
                    ok = it.get("hours_q") == h and amt == h * it.get("rate") // 4 \
                        and h * it.get("rate") % 4 == 0
            item_ok.append(ok)

    dup = all(c <= 1 for cv in cover.values() for c in cv.values())

    # completeness
    elig_total = 0
    complete = True
    for tid, tc in cards.items():
        if not eligible_card(tc):
            continue
        rr = role_rate(tc)
        if rr is None:
            continue
        for d, h in card_days(tc).items():
            if TERM_START <= d <= lim and h > 0:
                elig_total += h * rr // 4
                if cover.get(tid, {}).get(d, 0) < 1:
                    complete = False
    complete_cond = z3.Or(I(elig_total) > I(NTE), B(complete))

    # event dates / ids
    dates_ok = all(e.get("date") == as_of_s for e in new_events) and as_of.day == last
    ids = [e.get("id") for e in events]
    ids_unique = len(ids) == len(set(ids))

    # recognition
    ev_ids = {e.get("id") for e in events}
    line_ids = [r.get("id") for r in recs]
    rec_ok = []
    rec_by_be = {}
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            rec_ok.append(False)
            continue
        if t == "timecard":
            be = src.get("billing_event")
            rec_by_be[be] = rec_by_be.get(be, []) + [r]
            rec_ok.append(be in ev_ids)
        elif t == "reversal":
            tgt = [x for x in recs if x.get("id") == src.get("reverses")]
            rec_ok.append(bool(tgt) and bool(src.get("reason")) and amt < 0
                          and isinstance(tgt[0].get("amount"), int) and -amt <= tgt[0]["amount"])
        else:
            rec_ok.append(False)
    period_ok = all(r.get("period") == ym for r in new_recs)
    match_ok = True
    for e in events:
        ls = rec_by_be.get(e.get("id"), [])
        s = be_time_sum.get(e.get("id"), 0)
        if s != 0 or ls:
            if len(ls) != 1 or ls[0].get("amount") != s:
                match_ok = False
    net_rec = sum(r.get("amount", 0) for r in recs if isinstance(r.get("amount"), int))
    for r in recs:
        if (r.get("period") or "") > ym:
            rec_ok.append(False)

    inv = [
        ("only hourly timecard billing allowed", B(not bad_kind)),
        ("timecard items valid (approved, billable, role rate, term, hours, amount)", B(all(item_ok))),
        ("no day billed twice", B(dup)),
        ("all approved billable hours billed", complete_cond),
        ("not-to-exceed cap", I(total_billed) <= I(NTE)),
        ("invoice dated at month end as_of", B(dates_ok)),
        ("unique billing event ids", B(ids_unique)),
        ("recognition lines valid", B(all(rec_ok) and len(line_ids) == len(set(line_ids)))),
        ("recognition in posting period", B(period_ok)),
        ("recognition equals billed time per invoice", B(match_ok)),
        ("cumulative revenue within cap", I(net_rec) <= I(NTE)),
    ]
    return {"invariants": inv, "unknown": []}
