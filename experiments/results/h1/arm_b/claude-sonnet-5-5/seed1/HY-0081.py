import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    START = datetime.date(2026, 3, 23)
    TERM_END = datetime.date(2026, 9, 21)
    CO1_EFF = datetime.date(2026, 6, 19)
    NTE_BASE = 53500000
    NTE_CO1 = 76600000
    MS = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
    HOLDBACK = 215000
    RATES = {"Engagement Manager": 29500, "Solution Architect": 24500,
             "Developer": 20000, "Consultant": 17500, "QA Analyst": 14500}

    def pd(s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None

    def num(x):
        if isinstance(x, int) and not isinstance(x, bool):
            return x
        return None

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = pd(action.get("as_of")) or datetime.date(2000, 1, 1)
    apm = as_of.isoformat()[:7]
    post = action.get("post") or {}

    led_be = list(ledger.get("billing_events") or [])
    post_be = list(post.get("billing_events") or [])
    led_rc = list(ledger.get("recognition") or [])
    post_rc = list(post.get("recognition") or [])
    all_be = led_be + post_be
    all_rc = led_rc + post_rc

    bad = {"structure": [], "dates": [], "billing": [], "tc": [], "rec": []}

    # approvals
    approved = set()
    for a in history.get("approvals") or []:
        d = pd(a.get("actual_date"))
        if d is not None and d <= as_of and a.get("milestone") in MS:
            approved.add(a["milestone"])
    final = all(m in approved for m in MS)

    # timecards
    roles = {}
    for a in history.get("assignments") or []:
        roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in history.get("timecards") or []:
        tcs[t.get("id")] = t
    top = min(as_of, TERM_END)
    elig = {}  # (tc, day) -> (hours, rate)
    for tid, t in tcs.items():
        if t.get("status") != "Approved" or not t.get("billable"):
            continue
        ws = pd(t.get("week_start"))
        rate = RATES.get(roles.get(t.get("assignment")))
        if ws is None or rate is None:
            continue
        for i, h in enumerate(t.get("hours_q") or []):
            day = ws + datetime.timedelta(days=i)
            if isinstance(h, int) and h > 0 and START <= day <= top:
                elig[(tid, day)] = (h, rate)

    # ids unique
    ids = [e.get("id") for e in all_be]
    if len(ids) != len(set(ids)):
        bad["structure"].append("dup be")
    rids = [r.get("id") for r in all_rc]
    if len(rids) != len(set(rids)):
        bad["structure"].append("dup rc")

    for e in post_be:
        if e.get("date") != as_of.isoformat():
            bad["dates"].append("be date")

    ms_billed = {m: 0 for m in MS}
    hb_billed = 0
    covered = {}
    tc_total = 0
    ev_tc_sum = {}
    for e in all_be:
        eid = e.get("id")
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = num(it.get("amount"))
            if amt is None:
                bad["structure"].append("amount")
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    bad["billing"].append("unknown ms")
                else:
                    ms_billed[m] += amt
            elif cat == "Miscellaneous Adjustment":
                if it.get("component") == "holdback_release":
                    hb_billed += amt
                else:
                    bad["billing"].append("component not allowed")
            elif cat == "Timecard":
                tc_total += amt
                ev_tc_sum[eid] = ev_tc_sum.get(eid, 0) + amt
                t = tcs.get(it.get("timecard"))
                f = pd(it.get("work_from"))
                to = pd(it.get("work_to"))
                hq = num(it.get("hours_q"))
                rt = num(it.get("rate"))
                if t is None or f is None or to is None or hq is None or rt is None or f > to:
                    bad["tc"].append("bad item")
                    continue
                ws = pd(t.get("week_start"))
                if ws is None or f < ws or to > ws + datetime.timedelta(days=6):
                    bad["tc"].append("range")
                    continue
                if t.get("status") != "Approved" or not t.get("billable"):
                    bad["tc"].append("not approved")
                    continue
                if to > as_of:
                    bad["tc"].append("future")
                role_rate = RATES.get(roles.get(t.get("assignment")))
                if role_rate is None or rt != role_rate:
                    bad["tc"].append("rate")
                if amt * 4 != hq * rt:
                    bad["tc"].append("amount")
                exp = 0
                d = f
                hrs = t.get("hours_q") or []
                while d <= to:
                    i = (d - ws).days
                    h = hrs[i] if i < len(hrs) and isinstance(hrs[i], int) else 0
                    if h > 0:
                        k = (t.get("id"), d)
                        if k in elig:
                            exp += elig[k][0]
                            covered[k] = covered.get(k, 0) + 1
                        else:
                            bad["tc"].append("ineligible day")
                    d += datetime.timedelta(days=1)
                if hq != exp:
                    bad["tc"].append("hours")
            else:
                bad["billing"].append("category")

    dup_cov = any(v > 1 for v in covered.values())
    cap = NTE_CO1 if as_of >= CO1_EFF else NTE_BASE
    elig_amt = sum(h * r // 4 for (h, r) in elig.values())
    missing = [k for k in elig if k not in covered]
    need_all = elig_amt <= cap

    # recognition
    by_id = {r.get("id"): r for r in all_rc}
    net = {}
    for r in all_rc:
        amt = num(r.get("amount"))
        s = r.get("source") or {}
        ty = s.get("type")
        if amt is None:
            bad["rec"].append("amount")
            continue
        if r in post_rc and r.get("period") != apm:
            bad["rec"].append("period")
        key = None
        if ty == "reversal":
            o = by_id.get(s.get("reverses"))
            if (o is None or o is r or not s.get("reason") or amt >= 0
                    or (o.get("source") or {}).get("type") == "reversal"
                    or num(o.get("amount")) is None or amt < -o["amount"]):
                bad["rec"].append("reversal")
                continue
            os_ = o.get("source") or {}
            ty = os_.get("type")
            s = os_
        if ty == "milestone":
            if s.get("milestone") not in MS:
                bad["rec"].append("ms")
                continue
            key = ("m", s.get("milestone"))
        elif ty == "holdback":
            key = ("h",)
        elif ty == "timecard":
            key = ("t", s.get("billing_event"))
        else:
            bad["rec"].append("source type")
            continue
        net[key] = net.get(key, 0) + amt

    rec_ok = []
    for m, a in MS.items():
        rec_ok.append(z3.IntVal(net.get(("m", m), 0)) == z3.IntVal(a if m in approved else 0))
    rec_hb = z3.IntVal(net.get(("h",), 0)) == z3.IntVal(HOLDBACK if final else 0)
    evs = set(ev_tc_sum.keys())
    tkeys = [k for k in net if k[0] == "t"]
    rec_tc = []
    for eid in evs:
        rec_tc.append(z3.IntVal(net.get(("t", eid), 0)) == z3.IntVal(ev_tc_sum[eid]))
    for k in tkeys:
        if k[1] not in evs:
            rec_tc.append(z3.BoolVal(net[k] == 0))

    total_rev = sum(net.values())
    rev_cap = sum(MS.values()) + HOLDBACK + cap

    def ok(l):
        return z3.BoolVal(len(l) == 0)

    inv = [
        ("ledger structure valid", ok(bad["structure"])),
        ("invoice dated at as_of", ok(bad["dates"])),
        ("only allowed billing categories", ok(bad["billing"])),
        ("milestones billed only when accepted, once, full amount",
         z3.And([z3.IntVal(ms_billed[m]) == z3.IntVal(MS[m] if m in approved else 0) for m in MS])),
        ("holdback billed only on final acceptance, once",
         z3.IntVal(hb_billed) == z3.IntVal(HOLDBACK if final else 0)),
        ("timecard items valid (hours, rate, amount, status, dates)", ok(bad["tc"])),
        ("no hours invoiced twice", z3.BoolVal(not dup_cov)),
        ("all approved billable hours invoiced unless cap binds",
         z3.Or(z3.BoolVal(not need_all), z3.BoolVal(len(missing) == 0))),
        ("not-to-exceed amount", z3.IntVal(tc_total) <= z3.IntVal(cap)),
        ("recognition lines valid", ok(bad["rec"])),
        ("milestone revenue equals accepted milestones", z3.And(rec_ok)),
        ("holdback revenue only on final acceptance", rec_hb),
        ("time revenue equals invoiced time", z3.And(rec_tc) if rec_tc else z3.BoolVal(True)),
        ("cumulative revenue within transaction price",
         z3.IntVal(total_rev) <= z3.IntVal(rev_cap)),
    ]
    return {"invariants": inv, "unknown": []}
