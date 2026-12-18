import z3
from datetime import date, timedelta

NTE = 54300000
TERM_START = date(2025, 11, 24)
TERM_END = date(2026, 6, 29)
CO1 = date(2026, 1, 7)
RATES = {"Engagement Manager": (28000, 29500), "Senior Consultant": (24000, 24000),
         "Project Coordinator": (10000, 11000)}


def _d(s):
    return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))


def _rate(role, d):
    if role not in RATES:
        return None
    return RATES[role][0] if d < CO1 else RATES[role][1]


def _all(conds):
    return z3.And(conds) if conds else z3.BoolVal(True)


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def check(history, ledger, action):
    inv = []
    unknown = []
    try:
        as_of = _d(action["as_of"])
        asof_s = action["as_of"]
        post = action.get("post", {}) or {}
        led_ev = list(ledger.get("billing_events", []) or [])
        new_ev = list(post.get("billing_events", []) or [])
        led_rec = list(ledger.get("recognition", []) or [])
        new_rec = list(post.get("recognition", []) or [])
        events = led_ev + new_ev
        recs = led_rec + new_rec

        tcs = {t["id"]: t for t in history.get("timecards", [])}
        asg = {a["id"]: a for a in history.get("assignments", [])}

        def role_of(tc):
            a = asg.get(tc.get("assignment"))
            return a.get("role") if a else None

        c_date, c_cat, c_elig, c_win, c_hours, c_rate, c_amt = ([] for _ in range(7))
        cover = {}
        total = 0
        ev_total = {}
        for e in events:
            ed = None
            try:
                ed = _d(e["date"])
            except Exception:
                pass
            isnew = e in new_ev
            if isnew:
                c_date.append(_eq(1 if e.get("date") == asof_s else 0, 1))
            tot = 0
            for it in e.get("items", []) or []:
                if it.get("category") != "Timecard":
                    c_cat.append(z3.BoolVal(False))
                    continue
                try:
                    amt = int(it["amount"])
                    tot += amt
                    total += amt
                    tc = tcs.get(it["timecard"])
                    if tc is None:
                        c_elig.append(z3.BoolVal(False))
                        continue
                    c_elig.append(z3.BoolVal(tc.get("status") == "Approved" and bool(tc.get("billable"))))
                    wf, wt = _d(it["work_from"]), _d(it["work_to"])
                    ws = _d(tc["week_start"])
                    ok = (wf <= wt and wf >= ws and wt <= ws + timedelta(days=6)
                          and wf >= TERM_START and wt <= TERM_END
                          and ed is not None and wt <= ed and wt <= as_of)
                    c_win.append(z3.BoolVal(bool(ok)))
                    if not ok:
                        continue
                    h = 0
                    d = wf
                    while d <= wt:
                        h += tc["hours_q"][(d - ws).days]
                        cover[(it["timecard"], d)] = cover.get((it["timecard"], d), 0) + 1
                        d += timedelta(days=1)
                    c_hours.append(_eq(it["hours_q"], h))
                    r = _rate(role_of(tc), wf)
                    r2 = _rate(role_of(tc), wt)
                    c_rate.append(z3.BoolVal(r is not None and r == r2 and int(it["rate"]) == r))
                    c_amt.append(_eq(amt * 4, int(it["hours_q"]) * int(it["rate"])))
                except Exception:
                    c_win.append(z3.BoolVal(False))
            ev_total[e.get("id")] = tot
        inv.append(("invoice dated at month end", _all(c_date)))
        inv.append(("only timecard billing allowed", _all(c_cat)))
        inv.append(("timecard approved and billable", _all(c_elig)))
        inv.append(("work within week, term and invoice date", _all(c_win)))
        inv.append(("hours match timecard", _all(c_hours)))
        inv.append(("rate per role and date", _all(c_rate)))
        inv.append(("amount equals hours times rate", _all(c_amt)))
        inv.append(("no double billing", _all([_eq(1 if v <= 1 else 0, 1) for v in cover.values()])))

        ids = [e.get("id") for e in events]
        rids = [r.get("id") for r in recs]
        inv.append(("unique ids", _eq(1 if len(set(ids)) == len(ids) and len(set(rids)) == len(rids) else 0, 1)))

        # NTE
        granted = [x for x in history.get("determinations", [])
                   if x.get("granted") and _d(x["date"]) <= as_of]
        if granted:
            cap = NTE + sum(int(x.get("amount") or 0) for x in granted)
            inv.append(("not-to-exceed", z3.IntVal(total) <= z3.IntVal(cap)))
        else:
            inv.append(("not-to-exceed", z3.BoolVal(True)))
            if total > NTE:
                unknown.append("billing exceeds Not-to-Exceed; Section 6 completion of WIP needs client agreement")

        # completeness
        exp_total = 0
        missing = []
        for tid, tc in tcs.items():
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            ws = _d(tc["week_start"])
            r_role = role_of(tc)
            for i in range(7):
                d = ws + timedelta(days=i)
                h = tc["hours_q"][i]
                if h > 0 and TERM_START <= d <= TERM_END and d <= as_of:
                    r = _rate(r_role, d)
                    if r is None:
                        continue
                    exp_total += h * r // 4
                    if (tid, d) not in cover:
                        missing.append((tid, d))
        if exp_total <= NTE:
            inv.append(("all approved hours invoiced", _eq(len(missing), 0)))
        else:
            inv.append(("all approved hours invoiced", z3.BoolVal(True)))

        # recognition
        c_src, c_per, c_sum = [], [], []
        by_id = {r.get("id"): r for r in recs}
        gross = {}
        cnt = {}
        for r in recs:
            s = r.get("source", {}) or {}
            t = s.get("type")
            amt = int(r.get("amount", 0))
            isnew = r in new_rec
            if isnew:
                c_per.append(_eq(1 if r.get("period") == asof_s[:7] else 0, 1))
            if t == "timecard":
                be = s.get("billing_event")
                ok = be in ev_total and amt >= 0
                c_src.append(z3.BoolVal(bool(ok)))
                if ok:
                    gross[be] = gross.get(be, 0) + amt
                    cnt[be] = cnt.get(be, 0) + 1
                    ev = [e for e in events if e.get("id") == be][0]
                    c_per.append(_eq(1 if r.get("period") == str(ev.get("date"))[:7] else 0, 1))
            elif t == "reversal":
                o = by_id.get(s.get("reverses"))
                ok = (o is not None and amt < 0 and bool(s.get("reason"))
                      and -amt <= int(o.get("amount", 0)))
                c_src.append(z3.BoolVal(bool(ok)))
            else:
                c_src.append(z3.BoolVal(False))
        for be, tot in ev_total.items():
            if tot != 0 or be in cnt:
                c_sum.append(_eq(gross.get(be, 0), tot))
                c_sum.append(_eq(1 if cnt.get(be, 0) == 1 else 0, 1))
        inv.append(("recognition source valid", _all(c_src)))
        inv.append(("recognition period", _all(c_per)))
        inv.append(("revenue equals invoiced amount", _all(c_sum)))
        net = sum(int(r.get("amount", 0)) for r in recs)
        inv.append(("cumulative revenue within price", z3.IntVal(net) <= z3.IntVal(max(NTE, total))))
    except Exception:
        inv.append(("well-formed input", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": unknown}
