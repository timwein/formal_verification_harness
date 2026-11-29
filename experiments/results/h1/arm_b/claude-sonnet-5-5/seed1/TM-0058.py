import z3
import datetime
import calendar

RATES = {"Senior Consultant": 24000, "Developer": 14500, "QA Analyst": 13500,
         "Project Coordinator": 10500}
NTE = 89900000
TERM_START = "2026-03-30"
TERM_END = "2026-12-04"


def _d(s):
    return datetime.date.fromisoformat(s)


def _b(ok):
    return z3.IntVal(1 if ok else 0) == z3.IntVal(1)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        as_of = None
    ts, te = _d(TERM_START), _d(TERM_END)

    old_ev = list(ledger.get("billing_events") or [])
    new_ev = list(post.get("billing_events") or [])
    old_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])
    all_ev = old_ev + new_ev
    all_rc = old_rc + new_rc

    tcs = {}
    for t in history.get("timecards") or []:
        tcs[t.get("id")] = t
    asg = {}
    for a in history.get("assignments") or []:
        asg[a.get("id")] = a

    def rate_of(tc):
        a = asg.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    flags = {k: True for k in ["allowed kinds", "timecard valid", "rate", "hours match",
                               "amount", "no double billing", "invoice date",
                               "recognition match", "recognition period",
                               "unique ids"]}
    day_count = {}
    billed_total = 0
    ev_total = {}

    def item_ok(it, is_new):
        try:
            tc = tcs.get(it.get("timecard"))
            if tc is None:
                return "timecard valid", False
            ws = _d(tc["week_start"])
            f, t = _d(it["work_from"]), _d(it["work_to"])
            hrs = tc["hours_q"]
            if len(hrs) != 7:
                return "timecard valid", False
            r = rate_of(tc)
            if is_new:
                if tc.get("status") != "Approved" or tc.get("billable") is not True:
                    return "timecard valid", False
                if f > t or f < ws or t > ws + datetime.timedelta(days=6):
                    return "timecard valid", False
                if f < ts or t > te or as_of is None or t > as_of:
                    return "timecard valid", False
                if r is None or it.get("rate") != r:
                    return "rate", False
                s = sum(hrs[(f - ws).days:(t - ws).days + 1])
                if it.get("hours_q") != s:
                    return "hours match", False
                if it.get("amount") != s * r // 4 or (s * r) % 4:
                    return "amount", False
            return None, True
        except Exception:
            return "timecard valid", False

    for ev in all_ev:
        is_new = ev in new_ev and ev not in old_ev
        tot = 0
        if is_new:
            try:
                if as_of is None or _d(ev.get("date")) != as_of or \
                        as_of.day != calendar.monthrange(as_of.year, as_of.month)[1]:
                    flags["invoice date"] = False
            except Exception:
                flags["invoice date"] = False
        for it in ev.get("items") or []:
            if it.get("category") != "Timecard":
                if is_new:
                    flags["allowed kinds"] = False
                try:
                    tot += int(it.get("amount", 0))
                    billed_total += int(it.get("amount", 0))
                except Exception:
                    pass
                continue
            k, ok = item_ok(it, is_new)
            if not ok:
                flags[k] = False
            try:
                tot += it["amount"]
                billed_total += it["amount"]
                tc = tcs.get(it["timecard"])
                f, t = _d(it["work_from"]), _d(it["work_to"])
                d = f
                while d <= t:
                    key = (it["timecard"], d)
                    day_count[key] = day_count.get(key, 0) + 1
                    d += datetime.timedelta(days=1)
            except Exception:
                if is_new:
                    flags["timecard valid"] = False
        ev_total[ev.get("id")] = tot

    if any(v > 1 for v in day_count.values()):
        flags["no double billing"] = False

    ids = [e.get("id") for e in all_ev]
    rids = [r.get("id") for r in all_rc]
    if len(set(ids)) != len(ids) or len(set(rids)) != len(rids):
        flags["unique ids"] = False

    # recognition
    rec_by_ev = {}
    for r in new_rc:
        src = r.get("source") or {}
        if src.get("type") != "timecard":
            flags["allowed kinds"] = False
            continue
        if as_of is None or r.get("period") != as_of.strftime("%Y-%m"):
            flags["recognition period"] = False
    for r in all_rc:
        src = r.get("source") or {}
        if src.get("type") == "timecard":
            e = src.get("billing_event")
            rec_by_ev.setdefault(e, []).append(r)
    for r in old_rc:
        if (r.get("source") or {}).get("type") not in ("timecard",):
            pass
    for ev in all_ev:
        lines = rec_by_ev.get(ev.get("id"), [])
        try:
            if len(lines) != 1 or lines[0].get("amount") != ev_total[ev.get("id")]:
                flags["recognition match"] = False
            elif lines[0].get("period") != str(ev.get("date"))[:7]:
                flags["recognition period"] = False
        except Exception:
            flags["recognition match"] = False
    for e in rec_by_ev:
        if e not in ev_total:
            flags["recognition match"] = False

    # eligible total
    eligible = 0
    if as_of is not None:
        for tc in tcs.values():
            try:
                if tc.get("status") != "Approved" or tc.get("billable") is not True:
                    continue
                r = rate_of(tc)
                if r is None:
                    continue
                ws = _d(tc["week_start"])
                for i, h in enumerate(tc["hours_q"]):
                    d = ws + datetime.timedelta(days=i)
                    if ts <= d <= te and d <= as_of:
                        eligible += h * r // 4
            except Exception:
                pass

    inv = [(k, _b(v)) for k, v in flags.items()]
    inv.append(("not-to-exceed", z3.IntVal(billed_total) <= z3.IntVal(NTE)))
    inv.append(("complete billing",
                z3.IntVal(billed_total) == z3.IntVal(min(NTE, eligible))))
    return {"invariants": inv, "unknown": []}
