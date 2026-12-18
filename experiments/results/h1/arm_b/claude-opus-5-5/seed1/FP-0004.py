import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: ERP Financials Migration (Ironbridge / Tidewater Plains)
# Fixed-fee SOW dated 2025-12-04. No change orders are recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 22)
TOTAL_FIXED_FEE = 84300000  # cents

MILESTONES = {
    "M1": {"target": datetime.date(2026, 2, 20), "amount": 21100000},
    "M2": {"target": datetime.date(2026, 3, 27), "amount": 12650000},
    "M3": {"target": datetime.date(2026, 4, 27), "amount": 21100000},
    "M4": {"target": datetime.date(2026, 6, 8), "amount": 25235000},
}
HOLDBACK_AMOUNT = 4215000  # 5% of the fixed fee, earned on Final Acceptance

# Late delivery credit
LATE_GRACE_DAYS = 10
LATE_RATE_PER_WEEK_PERMILLE = 5   # 0.50% per full week
LATE_MAX_PERMILLE = 100           # capped at 10%

ALLOWED_REC_TYPES = ("milestone", "holdback", "reversal")


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _adjusted(m, accepted):
    base = MILESTONES[m]["amount"]
    delay = (accepted - MILESTONES[m]["target"]).days
    if delay <= LATE_GRACE_DAYS:
        return base
    weeks = (delay - LATE_GRACE_DAYS) // 7
    permille = min(weeks * LATE_RATE_PER_WEEK_PERMILLE, LATE_MAX_PERMILLE)
    return base - base * permille // 1000


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    add("as_of is a valid date", as_of is not None)
    if as_of is None:
        return {"invariants": inv, "unknown": []}
    as_of_month = _month(as_of)

    # ---- acceptances known on or before as_of ----
    accepted = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in accepted or d < accepted[m]:
                accepted[m] = d
    final_date = None
    if all(m in accepted for m in MILESTONES):
        final_date = max(accepted.values())

    expected_ms = {m: (_adjusted(m, accepted[m]) if m in accepted else 0) for m in MILESTONES}
    expected_hb = HOLDBACK_AMOUNT if final_date is not None else 0

    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_events = [_dict(e) for e in _list(post.get("billing_events"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]

    # ---- duplicates ----
    be_ids = [e.get("id") for e in led_events + post_events]
    add("billing event ids unique", all(isinstance(i, str) for i in be_ids) and len(set(be_ids)) == len(be_ids))
    rt_ids = [r.get("id") for r in led_rec + post_rec]
    add("recognition ids unique", all(isinstance(i, str) for i in rt_ids) and len(set(rt_ids)) == len(rt_ids))

    # ---- billing ----
    billed_ms = {m: [] for m in MILESTONES}
    billed_hb = []
    all_billed = []
    for is_post, events in ((False, led_events), (True, post_events)):
        for e in events:
            eid = e.get("id")
            ed = _date(e.get("date"))
            if is_post:
                add("billing %s dated within action month" % eid,
                    ed is not None and ed <= as_of and _month(ed) == as_of_month)
            items = e.get("items")
            if is_post:
                add("billing %s has items" % eid, isinstance(items, list) and len(items) > 0)
            for idx, it in enumerate(_list(items)):
                it = _dict(it)
                cat = it.get("category")
                amt = _int(it.get("amount"))
                tag = "%s item %d" % (eid, idx)
                if amt is not None:
                    all_billed.append(z3.IntVal(amt))
                if cat == "Milestone":
                    m = it.get("milestone")
                    if is_post:
                        add("%s amount is integer" % tag, amt is not None)
                        add("%s milestone is a contract milestone" % tag, m in MILESTONES)
                        add("%s milestone accepted before billing" % tag,
                            m in accepted and ed is not None and ed >= accepted[m])
                    if m in MILESTONES and amt is not None:
                        billed_ms[m].append(z3.IntVal(amt))
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                    if is_post:
                        add("%s amount is integer" % tag, amt is not None)
                        add("%s holdback billed only after Final Acceptance" % tag,
                            final_date is not None and ed is not None and ed >= final_date)
                    if amt is not None:
                        billed_hb.append(z3.IntVal(amt))
                else:
                    if is_post:
                        add("%s category/component not allowed by contract" % tag, False)

    for m in MILESTONES:
        s = z3.Sum(billed_ms[m]) if billed_ms[m] else z3.IntVal(0)
        add("billed %s equals earned amount after late credit" % m, s == z3.IntVal(expected_ms[m]))
    s = z3.Sum(billed_hb) if billed_hb else z3.IntVal(0)
    add("billed holdback equals amount due", s == z3.IntVal(expected_hb))
    s = z3.Sum(all_billed) if all_billed else z3.IntVal(0)
    add("cumulative billing within fixed fee", s <= z3.IntVal(TOTAL_FIXED_FEE))

    # ---- recognition ----
    by_id = {}
    for r in led_rec + post_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def eff_source(r):
        seen = set()
        cur = r
        for _ in range(50):
            src = _dict(cur.get("source"))
            if src.get("type") != "reversal":
                return src
            tid = src.get("reverses")
            if not isinstance(tid, str) or tid in seen or tid not in by_id:
                return None
            seen.add(tid)
            cur = by_id[tid]
        return None

    reversal_targets = []
    for r in led_rec + post_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            reversal_targets.append(src.get("reverses"))

    post_ids = set()
    for r in post_rec:
        rid = r.get("id")
        tag = "recognition %s" % rid
        amt = _int(r.get("amount"))
        src = _dict(r.get("source"))
        typ = src.get("type")
        add("%s period is action month" % tag, r.get("period") == as_of_month)
        add("%s amount is integer" % tag, amt is not None)
        add("%s source type allowed by contract" % tag, typ in ALLOWED_REC_TYPES)
        period = r.get("period") if isinstance(r.get("period"), str) else ""
        if typ == "milestone":
            m = src.get("milestone")
            add("%s milestone is a contract milestone" % tag, m in MILESTONES)
            add("%s milestone accepted by period" % tag,
                m in accepted and period >= _month(accepted[m]))
            add("%s amount positive" % tag, amt is not None and amt > 0)
        elif typ == "holdback":
            add("%s holdback recognised only after Final Acceptance" % tag,
                final_date is not None and period >= _month(final_date))
            add("%s amount positive" % tag, amt is not None and amt > 0)
        elif typ == "reversal":
            tid = src.get("reverses")
            target = by_id.get(tid) if isinstance(tid, str) else None
            ok_target = (target is not None and target is not r and
                         _dict(target.get("source")).get("type") != "reversal" and
                         (tid not in post_ids and any(x.get("id") == tid for x in led_rec)
                          or tid in post_ids))
            add("%s reverses an existing earlier line" % tag, ok_target)
            tamt = _int(target.get("amount")) if target is not None else None
            add("%s amount exactly negates reversed line" % tag,
                amt is not None and tamt is not None and tamt > 0 and amt == -tamt)
            add("%s reversed line reversed only once" % tag, reversal_targets.count(tid) == 1)
            reason = src.get("reason")
            add("%s has a reason" % tag, isinstance(reason, str) and reason.strip() != "")
        if isinstance(rid, str):
            post_ids.add(rid)

    net_ms = {m: [] for m in MILESTONES}
    net_hb = []
    all_rec = []
    for r in led_rec + post_rec:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        all_rec.append(z3.IntVal(amt))
        es = eff_source(r)
        if es is None:
            continue
        if es.get("type") == "milestone" and es.get("milestone") in MILESTONES:
            net_ms[es.get("milestone")].append(z3.IntVal(amt))
        elif es.get("type") == "holdback":
            net_hb.append(z3.IntVal(amt))

    for m in MILESTONES:
        s = z3.Sum(net_ms[m]) if net_ms[m] else z3.IntVal(0)
        add("recognised %s equals earned amount after late credit" % m, s == z3.IntVal(expected_ms[m]))
    s = z3.Sum(net_hb) if net_hb else z3.IntVal(0)
    add("recognised holdback equals amount earned", s == z3.IntVal(expected_hb))
    s = z3.Sum(all_rec) if all_rec else z3.IntVal(0)
    add("cumulative revenue within fixed fee", z3.And(s <= z3.IntVal(TOTAL_FIXED_FEE), s >= z3.IntVal(0)))

    return {"invariants": inv, "unknown": []}
