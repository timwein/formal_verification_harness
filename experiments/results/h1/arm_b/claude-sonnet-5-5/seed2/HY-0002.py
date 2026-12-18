import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    MS = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
    RATES = {"Consultant": 16500, "Project Coordinator": 11000}
    NTE = 31200000
    HOURLY_START = "2026-08-31"
    TERM_END = "2027-01-01"

    def D(s):
        return datetime.date.fromisoformat(s)

    def B(c):
        return z3.BoolVal(bool(c))

    def eq(a, b):
        return z3.IntVal(int(a)) == z3.IntVal(int(b))

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = action.get("as_of", "1970-01-31")
    post = action.get("post") or {}
    try:
        asof_d = D(as_of)
    except Exception:
        asof_d = datetime.date(1970, 1, 31)
    month = as_of[:7]

    led_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    led_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])
    all_be = led_be + new_be
    all_rc = led_rc + new_rc

    # facts
    appr = {}
    for a in history.get("approvals") or []:
        try:
            d = D(a["actual_date"])
        except Exception:
            continue
        if d <= asof_d and a.get("milestone") in MS:
            if a["milestone"] not in appr or d < appr[a["milestone"]]:
                appr[a["milestone"]] = d
    assign = {a.get("id"): a for a in history.get("assignments") or []}
    cards = {}
    for c in history.get("timecards") or []:
        cards[c.get("id")] = c

    def card_role(c):
        a = assign.get(c.get("assignment"))
        return a.get("role") if a else None

    def card_days(c):
        try:
            ws = D(c["week_start"])
            hs = list(c["hours_q"])
            return {ws + datetime.timedelta(days=i): int(h) for i, h in enumerate(hs[:7])}
        except Exception:
            return {}

    bad_items = []
    bad_misc = []
    bad_date = []
    covered = {}
    dup_days = False
    ms_billed = {}
    ms_dup_or_bad = []
    hourly_total = 0
    ev_items_sum = {}
    ids = [e.get("id") for e in all_be]
    ids_unique = len(ids) == len(set(ids))

    for e in all_be:
        eid = e.get("id")
        ev_items_sum.setdefault(eid, 0)
        for it in e.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                ok = False
                try:
                    c = cards.get(it.get("timecard"))
                    role = card_role(c) if c else None
                    if c and role in RATES:
                        days = card_days(c)
                        f, t = D(it["work_from"]), D(it["work_to"])
                        ws = D(c["week_start"])
                        exp = sum(h for d, h in days.items() if f <= d <= t)
                        ok = (c.get("status") == "Approved" and c.get("billable") is True
                              and f <= t and f >= ws and t <= ws + datetime.timedelta(days=6)
                              and f >= D(HOURLY_START) and t <= asof_d and t <= D(TERM_END)
                              and int(it["hours_q"]) == exp
                              and int(it["rate"]) == RATES[role]
                              and int(it["amount"]) * 4 == int(it["hours_q"]) * RATES[role])
                        d = f
                        while d <= t:
                            k = (it["timecard"], d)
                            if days.get(d, 0) > 0:
                                if k in covered:
                                    dup_days = True
                                covered[k] = True
                            d += datetime.timedelta(days=1)
                        if ok:
                            hourly_total += int(it["amount"])
                            ev_items_sum[eid] += int(it["amount"])
                except Exception:
                    ok = False
                if not ok:
                    bad_items.append(it.get("timecard"))
            elif cat == "Milestone":
                m = it.get("milestone")
                try:
                    amt = int(it.get("amount"))
                except Exception:
                    amt = -1
                ok = m in MS and m in appr and amt == MS[m] and D(e["date"]) >= appr[m]
                ms_billed[m] = ms_billed.get(m, 0) + 1
                if not ok:
                    ms_dup_or_bad.append(m)
            else:
                bad_misc.append(it.get("component"))

    for m, n in ms_billed.items():
        if n > 1:
            ms_dup_or_bad.append(m)
    for e in new_be:
        try:
            if e.get("date") != as_of:
                bad_date.append(e.get("id"))
        except Exception:
            bad_date.append(None)

    # completeness of billing: milestones
    missing_ms = [m for m in appr if ms_billed.get(m, 0) == 0]

    # completeness of time
    eligible_total = 0
    missing_time = False
    lo = D(HOURLY_START)
    hi = min(asof_d, D(TERM_END))
    for cid, c in cards.items():
        role = card_role(c)
        if c.get("status") != "Approved" or c.get("billable") is not True or role not in RATES:
            continue
        for d, h in card_days(c).items():
            if lo <= d <= hi and h > 0:
                eligible_total += h * RATES[role] // 4
                if (cid, d) not in covered:
                    missing_time = True
    time_complete = (not missing_time) or eligible_total > NTE

    # recognition
    ev_ids = set(ids)
    rc_ids = {r.get("id"): r for r in all_rc}
    bad_rc = []
    ms_rec = {}
    tc_rec = {}
    for r in all_rc:
        s = r.get("source") or {}
        t = s.get("type")
        try:
            amt = int(r.get("amount"))
        except Exception:
            bad_rc.append(r.get("id"))
            continue
        if t == "milestone":
            ms_rec[s.get("milestone")] = ms_rec.get(s.get("milestone"), 0) + amt
        elif t == "timecard":
            be = s.get("billing_event")
            if be not in ev_ids:
                bad_rc.append(r.get("id"))
            tc_rec[be] = tc_rec.get(be, 0) + amt
        elif t == "reversal":
            tgt = rc_ids.get(s.get("reverses"))
            if not (tgt and amt < 0 and s.get("reason") and -amt <= int(tgt.get("amount", 0))):
                bad_rc.append(r.get("id"))
        else:
            bad_rc.append(r.get("id"))
    bad_period = [r.get("id") for r in new_rc if r.get("period") != month]
    ms_rec_bad = [m for m in set(list(ms_rec) + list(appr))
                  if m not in MS or ms_rec.get(m, 0) != (MS[m] if m in appr else 0)]
    # milestone recognition must follow acceptance month
    early = []
    for r in all_rc:
        s = r.get("source") or {}
        if s.get("type") == "milestone" and s.get("milestone") in appr:
            if str(r.get("period")) < appr[s["milestone"]].isoformat()[:7]:
                early.append(r.get("id"))
    tc_bad = [e for e in set(list(tc_rec) + list(ev_items_sum))
              if tc_rec.get(e, 0) != ev_items_sum.get(e, 0)]

    inv = [
        ("timecard items valid (approved, billable, dates, rate, amount)", B(not bad_items)),
        ("no day billed twice", B(not dup_days)),
        ("no unsupported billing categories", B(not bad_misc)),
        ("milestone billing accepted, exact, once", B(not ms_dup_or_bad)),
        ("accepted milestones billed", B(not missing_ms)),
        ("approved hours billed", B(time_complete)),
        ("not-to-exceed cap", z3.IntVal(hourly_total) <= z3.IntVal(NTE)),
        ("billing event dated at month end", B(not bad_date)),
        ("billing event ids unique", B(ids_unique)),
        ("recognition lines allowed and supported", B(not bad_rc)),
        ("recognition period is posting month", B(not bad_period)),
        ("milestone revenue equals accepted amount", B(not ms_rec_bad)),
        ("milestone revenue not before acceptance", B(not early)),
        ("time revenue equals invoiced time", B(not tc_bad)),
    ]
    return {"invariants": inv, "unknown": []}
