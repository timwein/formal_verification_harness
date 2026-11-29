import z3
import datetime
import calendar

TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = [("2026-04", ["2026-02", "2026-03", "2026-04"]),
            ("2026-07", ["2026-05", "2026-06", "2026-07"])]
INCLUDED_Q = 320  # 80 hours in quarter-hours


def month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def fee(ym):
    return 1880000 if ym >= "2026-06" else 1760000


def rate(ym):
    return 24000 if ym >= "2026-06" else 22500


def cap(ym):
    return 320 if ym >= "2026-05" else 160


def _int(x):
    try:
        return int(x)
    except Exception:
        return -10**12


def allof(lst):
    return z3.And(lst) if lst else z3.BoolVal(True)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}

    # usage per month
    usage = {m: 0 for m in TERM_MONTHS}
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        try:
            ws = datetime.date.fromisoformat(tc.get("week_start"))
        except Exception:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            d = ws + datetime.timedelta(days=i)
            ds = d.isoformat()
            if ds > as_of:
                continue
            ym = ds[:7]
            if ym in usage:
                usage[ym] += _int(h)

    over = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = usage[m]
        over[m] = max(0, u - avail)
        carry = min(cap(m), max(0, avail - u))

    # collect entries
    items = []
    for ev in list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or []):
        for it in ev.get("items", []) or []:
            items.append((ev, it))
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    def is_ret(it):
        return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee"

    def is_tu(it):
        return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up"

    ret_items = [(e, i) for e, i in items if is_ret(i)]
    tu_items = [(e, i) for e, i in items if is_tu(i)]
    ret_recs = [r for r in recs if (r.get("source") or {}).get("type") == "retainer_fee"]
    tu_recs = [r for r in recs if (r.get("source") or {}).get("type") == "true_up"]

    inv = []
    exp_months = [m for m in TERM_MONTHS if month_end(m) <= as_of]
    exp_q = [(qe, ms) for qe, ms in QUARTERS if month_end(qe) <= as_of]

    # Retainer fee billing
    for m in exp_months:
        ms = [(e, i) for e, i in ret_items if i.get("month") == m]
        inv.append(("retainer billed once " + m, z3.IntVal(len(ms)) == 1))
        inv.append(("retainer billing amount/date " + m, allof(
            [z3.And(z3.IntVal(_int(i.get("amount"))) == fee(m),
                    z3.BoolVal(e.get("date") == month_end(m))) for e, i in ms])))
        rs = [r for r in ret_recs if (r.get("source") or {}).get("month") == m]
        inv.append(("retainer recognised once " + m, z3.IntVal(len(rs)) == 1))
        inv.append(("retainer recognition amount/period " + m, allof(
            [z3.And(z3.IntVal(_int(r.get("amount"))) == fee(m),
                    z3.BoolVal(r.get("period") == m)) for r in rs])))
    inv.append(("no unexpected retainer billing",
                z3.IntVal(len(ret_items)) == len(exp_months)))
    inv.append(("no unexpected retainer recognition",
                z3.IntVal(len(ret_recs)) == len(exp_months)))

    # True-up
    exp_tu = 0
    for qe, qms in exp_q:
        oh = sum(over[m] for m in qms)
        r_ = rate(qe)
        qend = month_end(qe)
        ms = [(e, i) for e, i in tu_items if i.get("quarter_end") == qend]
        rs = [r for r in tu_recs if (r.get("source") or {}).get("quarter_end") == qend]
        if oh > 0:
            exp_tu += 1
            amt = oh * r_ // 4
            inv.append(("true-up billed once " + qe, z3.IntVal(len(ms)) == 1))
            inv.append(("true-up billing values " + qe, allof(
                [z3.And(z3.IntVal(_int(i.get("hours_q"))) == oh,
                        z3.IntVal(_int(i.get("rate"))) == r_,
                        z3.IntVal(_int(i.get("amount"))) == amt,
                        z3.BoolVal(e.get("date") == qend)) for e, i in ms])))
            inv.append(("true-up recognised once " + qe, z3.IntVal(len(rs)) == 1))
            inv.append(("true-up recognition values " + qe, allof(
                [z3.And(z3.IntVal(_int(r.get("amount"))) == amt,
                        z3.BoolVal(r.get("period") == qe)) for r in rs])))
        else:
            inv.append(("no true-up billed when no overage " + qe, z3.IntVal(len(ms)) == 0))
            inv.append(("no true-up recognised when no overage " + qe, z3.IntVal(len(rs)) == 0))
    inv.append(("no unexpected true-up billing", z3.IntVal(len(tu_items)) == exp_tu))
    inv.append(("no unexpected true-up recognition", z3.IntVal(len(tu_recs)) == exp_tu))

    # nothing else allowed
    inv.append(("only retainer/true-up billing items",
                z3.IntVal(len(items)) == len(ret_items) + len(tu_items)))
    inv.append(("only retainer/true-up recognition lines",
                z3.IntVal(len(recs)) == len(ret_recs) + len(tu_recs)))

    return {"invariants": inv, "unknown": []}
