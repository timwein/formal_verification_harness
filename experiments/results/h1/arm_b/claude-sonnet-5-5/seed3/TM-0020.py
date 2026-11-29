import z3
import datetime as _dt

NTE = 26600000
TERM_START = "2025-10-20"
TERM_END = "2026-04-28"
RATES = {"Engagement Manager": 31500, "Consultant": 19000}


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(d):
    return (d + _dt.timedelta(days=1)).month != d.month


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    ts, te = _d(TERM_START), _d(TERM_END)
    I = z3.IntVal

    def zero(name, n):
        return (name, I(int(n)) == 0)

    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    cards = {t.get("id"): t for t in history.get("timecards") or []}
    assigns = {a.get("id"): a for a in history.get("assignments") or []}

    def card_days(tc):
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q") or []
        out = {}
        if ws is None:
            return out
        for i, h in enumerate(hrs[:7]):
            out[ws + _dt.timedelta(days=i)] = h if isinstance(h, int) else 0
        return out

    def role_rate(tc):
        a = assigns.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    bad_timing = 0
    if as_of is None or not _month_end(as_of):
        bad_timing += 1
    bad_kind = bad_ref = bad_elig = bad_hours = bad_rate = bad_amt = bad_dup = bad_range = 0
    bad_date = 0
    seen_ids = set()
    items = []
    event_total = {}
    for e in bes:
        eid = e.get("id")
        if eid in seen_ids or eid is None:
            bad_dup += 1
        seen_ids.add(eid)
        ed = _d(e.get("date"))
        if ed is None or as_of is None or ed > as_of or not _month_end(ed):
            bad_date += 1
        tot = 0
        for it in e.get("items") or []:
            if it.get("category") != "Timecard":
                bad_kind += 1
                continue
            items.append(it)
            amt = it.get("amount")
            tot += amt if isinstance(amt, int) else 0
            tc = cards.get(it.get("timecard"))
            if tc is None:
                bad_ref += 1
                continue
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                bad_elig += 1
            rr = role_rate(tc)
            if rr is None or it.get("rate") != rr:
                bad_rate += 1
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if wf is None or wt is None or wf > wt or ts is None or as_of is None:
                bad_range += 1
                continue
            days = card_days(tc)
            if wf < ts or wt > te or wt > as_of or wf not in days or wt not in days:
                bad_range += 1
            exp = sum(h for d, h in days.items() if wf <= d <= wt and ts <= d <= te)
            hq = it.get("hours_q")
            if hq != exp or not isinstance(hq, int) or hq <= 0:
                bad_hours += 1
            if rr is not None and isinstance(hq, int) and amt != hq * rr // 4:
                bad_amt += 1
        event_total[eid] = tot

    # overlaps / over-billing per card; completeness
    bad_overlap = 0
    billed_by_card = {}
    ranges = {}
    for it in items:
        c = it.get("timecard")
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        if wf and wt:
            for r in ranges.get(c, []):
                if wf <= r[1] and r[0] <= wt:
                    bad_overlap += 1
            ranges.setdefault(c, []).append((wf, wt))
        hq = it.get("hours_q")
        billed_by_card[c] = billed_by_card.get(c, 0) + (hq if isinstance(hq, int) else 0)

    elig = {}
    elig_amt_total = 0
    for cid, tc in cards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        rr = role_rate(tc)
        if rr is None or as_of is None:
            continue
        h = sum(v for d, v in card_days(tc).items() if ts <= d <= te and d <= as_of)
        elig[cid] = h
        elig_amt_total += h * rr // 4
    total_billed = 0
    for it in items:
        a = it.get("amount")
        total_billed += a if isinstance(a, int) else 0
    over_card = sum(1 for c, h in billed_by_card.items() if h > elig.get(c, 0))
    expected_total = min(NTE, elig_amt_total)

    # recognition
    bad_rk = 0
    rec_ids = set()
    line_event = {}
    net = {}
    for r in recs:
        rid = r.get("id")
        if rid in rec_ids or rid is None:
            bad_rk += 1
        rec_ids.add(rid)
        src = r.get("source") or {}
        if src.get("type") == "timecard":
            line_event[rid] = src.get("billing_event")
    evdate = {e.get("id"): _d(e.get("date")) for e in bes}
    for r in recs:
        src = r.get("source") or {}
        amt = r.get("amount")
        if not isinstance(amt, int):
            bad_rk += 1
            continue
        t = src.get("type")
        if t == "timecard":
            be = src.get("billing_event")
            if be not in event_total or amt <= 0:
                bad_rk += 1
                continue
            ed = evdate.get(be)
            if ed is None or r.get("period") != ed.strftime("%Y-%m"):
                bad_rk += 1
            net[be] = net.get(be, 0) + amt
        elif t == "reversal":
            tgt = src.get("reverses")
            if tgt not in line_event or amt >= 0 or not src.get("reason"):
                bad_rk += 1
                continue
            net[line_event[tgt]] = net.get(line_event[tgt], 0) + amt
        else:
            bad_rk += 1
    mism = sum(1 for be, tot in event_total.items() if net.get(be, 0) != tot)
    mism += sum(1 for be in net if be not in event_total)
    total_rec = sum(net.values())

    return {
        "invariants": [
            zero("billing on a month-end as_of", bad_timing),
            zero("invoice dated within allowed month-end", bad_date),
            zero("unique billing event ids", bad_dup),
            zero("only hourly Timecard items allowed", bad_kind),
            zero("timecard exists in history", bad_ref),
            zero("timecard approved and billable", bad_elig),
            zero("work dates in term, week, and not future", bad_range),
            zero("hours match timecard", bad_hours),
            zero("rate matches role", bad_rate),
            zero("amount equals hours times rate", bad_amt),
            zero("no overlapping billing of same time", bad_overlap),
            zero("no billing beyond card hours", over_card),
            ("total billed within not-to-exceed", I(total_billed) <= I(NTE)),
            ("all eligible hours billed up to cap", I(total_billed) == I(expected_total)),
            zero("recognition entries valid", bad_rk),
            zero("revenue equals amount invoiced per event", mism),
            ("cumulative revenue within not-to-exceed", I(total_rec) <= I(NTE)),
        ],
        "unknown": [],
    }
