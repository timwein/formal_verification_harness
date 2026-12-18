import z3
import datetime

TERM_START = "2026-05-18"
TERM_END = "2027-04-29"
SUPPORT_START = "2026-11-02"
MILESTONES = {"M1": 1600000, "M2": 4800000, "M3": 3200000, "M4": 3235000}
HOLDBACK = 2265000
RATES = {"Consultant": 18500, "QA Analyst": 13500}
NTE = 12500000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _dl(x):
    return [e for e in (x or []) if isinstance(e, dict)] if isinstance(x, list) else []


def check(history, ledger, action):
    V = z3.IntVal
    inv = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    led_be = _dl(ledger.get("billing_events"))
    new_be = _dl(post.get("billing_events"))
    led_rc = _dl(ledger.get("recognition"))
    new_rc = _dl(post.get("recognition"))
    all_be = led_be + new_be
    all_rc = led_rc + new_rc
    t_start, t_end, sup = _d(TERM_START), _d(TERM_END), _d(SUPPORT_START)
    cutoff = min(as_of, t_end)
    month = as_of.strftime("%Y-%m")

    # approvals
    approved = set()
    for a in _dl(history.get("approvals")):
        dd = _d(a.get("actual_date"))
        if a.get("milestone") in MILESTONES and dd is not None and dd <= as_of:
            approved.add(a.get("milestone"))
    final = len(approved) == len(MILESTONES)

    # timecards
    roles = {}
    for a in _dl(history.get("assignments")):
        roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _dl(history.get("timecards")):
        ws = _d(t.get("week_start"))
        hq = t.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        days = {}
        for k, h in enumerate(hq[:7]):
            h = _i(h)
            days[ws + datetime.timedelta(days=k)] = h if h is not None else 0
        tcs[t.get("id")] = {
            "days": days, "ws": ws,
            "ok": t.get("status") == "Approved" and t.get("billable") is True
                  and roles.get(t.get("assignment")) in RATES,
            "rate": RATES.get(roles.get(t.get("assignment"))),
        }

    def eligible_day(tc, dt):
        return tc["ok"] and sup <= dt <= cutoff

    # ---- billing items
    bad_cat = 0
    bad_item = 0
    bad_tc_amt = 0
    cover = {}
    ms_billed = {m: 0 for m in MILESTONES}
    hb_billed = 0
    time_total = 0
    ev_time = {}
    for e in all_be:
        for it in (e.get("items") if isinstance(e.get("items"), list) else []):
            if not isinstance(it, dict):
                bad_cat += 1
                continue
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt is None:
                bad_cat += 1
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    bad_cat += 1
                else:
                    ms_billed[m] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_billed += amt
            elif cat == "Timecard":
                time_total += amt
                ev_time[e.get("id")] = ev_time.get(e.get("id"), 0) + amt
                tc = tcs.get(it.get("timecard"))
                f, t = _d(it.get("work_from")), _d(it.get("work_to"))
                hq, rate = _i(it.get("hours_q")), _i(it.get("rate"))
                if tc is None or f is None or t is None or hq is None or rate is None or f > t:
                    bad_item += 1
                    continue
                exp = 0
                dt = f
                okr = True
                while dt <= t:
                    if dt not in tc["days"] or not eligible_day(tc, dt):
                        okr = False
                        break
                    h = tc["days"][dt]
                    exp += h
                    if h > 0:
                        k = (it.get("timecard"), dt)
                        cover[k] = cover.get(k, 0) + 1
                    dt += datetime.timedelta(days=1)
                if not okr:
                    bad_item += 1
                    continue
                inv.append(("timecard item hours match approved time",
                            V(hq) == V(exp)))
                inv.append(("timecard item rate is role rate",
                            V(rate) == V(tc["rate"])))
                inv.append(("timecard item amount = hours x rate / 4",
                            V(amt * 4) == V(hq * rate)))
            else:
                bad_cat += 1
    inv.append(("only allowed billing item kinds", V(bad_cat) == 0))
    inv.append(("timecard items refer to approved billable eligible work", V(bad_item) == 0))
    inv.append(("no hours billed twice",
                V(sum(1 for v in cover.values() if v > 1)) == 0))
    inv.append(("hourly fees within not-to-exceed", V(time_total) <= V(NTE)))

    # completeness of hourly billing
    tot_elig = 0
    missing = 0
    for tid, tc in tcs.items():
        for dt, h in tc["days"].items():
            if h > 0 and eligible_day(tc, dt):
                tot_elig += h * tc["rate"] // 4
                if cover.get((tid, dt), 0) == 0:
                    missing += 1
    inv.append(("all approved billable hours invoiced",
                z3.Or(V(tot_elig) > V(NTE), V(missing) == 0)))

    # milestone / holdback billing
    for m, a in MILESTONES.items():
        inv.append(("milestone %s billed once when accepted" % m,
                    V(ms_billed[m]) == V(a if m in approved else 0)))
    inv.append(("holdback billed only on final acceptance",
                V(hb_billed) == V(HOLDBACK if final else 0)))

    inv.append(("new billing events dated as_of",
                z3.And([z3.BoolVal(e.get("date") == action.get("as_of")) for e in new_be])))
    ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique", V(len(ids) - len(set(map(str, ids)))) == 0))

    # ---- recognition
    rid = {}
    for r in all_rc:
        rid[r.get("id")] = r
    ids = [r.get("id") for r in all_rc]
    inv.append(("recognition ids unique", V(len(ids) - len(set(map(str, ids)))) == 0))
    ev_ids = set(e.get("id") for e in all_be)

    def key(r):
        s = r.get("source")
        if not isinstance(s, dict):
            return None
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MILESTONES:
            return ("m", s.get("milestone"))
        if t == "holdback":
            return ("h",)
        if t == "timecard" and s.get("billing_event") in ev_ids:
            return ("t", s.get("billing_event"))
        return None

    bad_rc = 0
    bad_rev = 0
    nets = {}
    reversed_cnt = {}
    new_ids = set(id(r) for r in new_rc)
    for r in all_rc:
        amt = _i(r.get("amount"))
        s = r.get("source")
        if amt is None or not isinstance(s, dict):
            bad_rc += 1
            continue
        if id(r) in new_ids and r.get("period") != month:
            bad_rc += 1
        t = s.get("type")
        if t == "reversal":
            tg = rid.get(s.get("reverses"))
            rs = s.get("reason")
            if (tg is None or not isinstance(rs, str) or not rs.strip()
                    or tg is r or (isinstance(tg.get("source"), dict) and tg["source"].get("type") == "reversal")
                    or _i(tg.get("amount")) is None or amt != -tg["amount"]):
                bad_rev += 1
                continue
            reversed_cnt[s.get("reverses")] = reversed_cnt.get(s.get("reverses"), 0) + 1
            k = key(tg)
            if k is None:
                bad_rc += 1
                continue
            nets[k] = nets.get(k, 0) + amt
        else:
            k = key(r)
            if k is None:
                bad_rc += 1
                continue
            if amt < 0:
                bad_rc += 1
            if k[0] == "t":
                ev = [e for e in all_be if e.get("id") == k[1]]
                if not ev or str(ev[0].get("date"))[:7] != r.get("period"):
                    bad_rc += 1
            nets[k] = nets.get(k, 0) + amt
    inv.append(("recognition lines valid kind, period, sign", V(bad_rc) == 0))
    inv.append(("reversals explicit and supported",
                V(bad_rev + sum(1 for v in reversed_cnt.values() if v > 1)) == 0))
    for m, a in MILESTONES.items():
        inv.append(("milestone %s revenue on acceptance only" % m,
                    V(nets.get(("m", m), 0)) == V(a if m in approved else 0)))
    inv.append(("holdback revenue only on final acceptance",
                V(nets.get(("h",), 0)) == V(HOLDBACK if final else 0)))
    evs = set(ev_time.keys())
    tcheck = []
    for ev in evs:
        tcheck.append(V(nets.get(("t", ev), 0)) == V(ev_time[ev]))
    for k, v in nets.items():
        if k[0] == "t" and k[1] not in evs:
            tcheck.append(V(v) == 0)
    inv.append(("hourly revenue equals invoiced time", z3.And(tcheck)))
    total_rev = sum(nets.values())
    inv.append(("cumulative revenue within transaction price",
                V(total_rev) <= V(sum(MILESTONES.values()) + HOLDBACK + NTE)))
    return {"invariants": inv, "unknown": []}
