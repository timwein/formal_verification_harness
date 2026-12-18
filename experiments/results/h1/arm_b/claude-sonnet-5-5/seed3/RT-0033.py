import z3
import datetime

TERM_START = "2026-07"
TERM_END = "2026-12"
MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
CO1_EFFECTIVE_MONTH = "2026-11"
FEE_BASE, FEE_CO1 = 1200000, 1800000
INC_BASE_Q, INC_CO1_Q = 320, 480      # 80h, 120h in quarter-hours
CARRY_CAP_Q = 80                       # 20h
OVERAGE_RATE = 16000                   # cents per hour
QUARTERS = {"2026-09-30": ["2026-07", "2026-08", "2026-09"],
            "2026-12-31": ["2026-10", "2026-11", "2026-12"]}


def _fee(m):
    return FEE_CO1 if m >= CO1_EFFECTIVE_MONTH else FEE_BASE


def _inc(m):
    return INC_CO1_Q if m >= CO1_EFFECTIVE_MONTH else INC_BASE_Q


def _num(x):
    try:
        return int(x)
    except Exception:
        return -10**12


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    asof_m = as_of[:7]
    post = action.get("post") or {}

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- hours used per month
    try:
        asof_d = datetime.date.fromisoformat(as_of)
    except Exception:
        asof_d = datetime.date(2026, 12, 31)
    used = {m: 0 for m in MONTHS}
    seen = set()
    for tc in history.get("timecards") or []:
        try:
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            tid = tc.get("id")
            if tid in seen:
                continue
            seen.add(tid)
            ws = datetime.date.fromisoformat(tc["week_start"])
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d <= asof_d:
                    k = d.isoformat()[:7]
                    if k in used:
                        used[k] += int(h)
        except Exception:
            continue

    overage = {}
    bal = 0
    for m in MONTHS:
        avail = _inc(m) + bal
        u = used[m]
        overage[m] = max(0, u - avail)
        bal = min(CARRY_CAP_Q, max(0, avail - u))

    due_months = [m for m in MONTHS if m <= asof_m]
    due_quarters = [q for q in QUARTERS if q <= as_of]

    # ---- collect billing items
    bad_items = 0
    ret = {}      # month -> list of (amount, event date)
    tu = {}       # quarter_end -> list of (amount, hours, rate, event date)
    for ev in events:
        edate = str(ev.get("date", "")) if isinstance(ev, dict) else ""
        items = ev.get("items") if isinstance(ev, dict) else None
        for it in items or []:
            if not isinstance(it, dict):
                bad_items += 1
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                ret.setdefault(it.get("month"), []).append((_num(it.get("amount")), edate))
            elif comp == "true_up":
                tu.setdefault(it.get("quarter_end"), []).append(
                    (_num(it.get("amount")), _num(it.get("hours_q")), _num(it.get("rate")), edate))
            else:
                bad_items += 1

    ret_unexpected = sum(len(v) for k, v in ret.items() if k not in due_months)
    tu_unexpected = 0
    for k, v in tu.items():
        if k not in due_quarters:
            tu_unexpected += len(v)

    inv = []
    inv.append(("only retainer and true-up billing allowed", z3.BoolVal(bad_items == 0)))
    inv.append(("no retainer billing outside due months", z3.BoolVal(ret_unexpected == 0)))
    inv.append(("no true-up billing outside ended quarters", z3.BoolVal(tu_unexpected == 0)))

    inv.append(("retainer billed exactly once per month",
                z3.And([z3.IntVal(len(ret.get(m, []))) == z3.IntVal(1) for m in due_months])
                if due_months else z3.BoolVal(True)))
    inv.append(("retainer fee amount",
                z3.And([z3.IntVal(sum(a for a, _ in ret.get(m, []))) == z3.IntVal(_fee(m))
                        for m in due_months]) if due_months else z3.BoolVal(True)))
    inv.append(("retainer invoice date is first of month",
                z3.And([z3.BoolVal(all(d == m + "-01" for _, d in ret.get(m, [])))
                        for m in due_months]) if due_months else z3.BoolVal(True)))

    tconds_cnt, tconds_hrs, tconds_amt, tconds_date = [], [], [], []
    for q in due_quarters:
        ov = sum(overage[m] for m in QUARTERS[q])
        lst = tu.get(q, [])
        if ov > 0:
            tconds_cnt.append(z3.IntVal(len(lst)) == z3.IntVal(1))
        else:
            tconds_cnt.append(z3.IntVal(sum(x[0] for x in lst)) == z3.IntVal(0))
        tconds_hrs.append(z3.IntVal(sum(x[1] for x in lst)) == z3.IntVal(ov))
        tconds_amt.append(z3.And([z3.BoolVal(True)] + [
            z3.And(z3.IntVal(x[2]) == z3.IntVal(OVERAGE_RATE),
                   z3.IntVal(x[0] * 4) == z3.IntVal(x[1]) * z3.IntVal(x[2])) for x in lst]))
        tconds_date.append(z3.BoolVal(all(x[3] == q for x in lst)))
    inv.append(("true-up billed once when overage exists",
                z3.And(tconds_cnt) if tconds_cnt else z3.BoolVal(True)))
    inv.append(("true-up hours equal overage",
                z3.And(tconds_hrs) if tconds_hrs else z3.BoolVal(True)))
    inv.append(("true-up rate and amount",
                z3.And(tconds_amt) if tconds_amt else z3.BoolVal(True)))
    inv.append(("true-up invoice dated quarter end",
                z3.And(tconds_date) if tconds_date else z3.BoolVal(True)))

    # ---- recognition
    bad_rec = 0
    rret = {}
    rtu = {}
    for r in recs:
        if not isinstance(r, dict):
            bad_rec += 1
            continue
        src = r.get("source") or {}
        t = src.get("type") if isinstance(src, dict) else None
        if t == "retainer_fee":
            rret.setdefault(src.get("month"), []).append((_num(r.get("amount")), r.get("period")))
        elif t == "true_up":
            rtu.setdefault(src.get("quarter_end"), []).append((_num(r.get("amount")), r.get("period")))
        else:
            bad_rec += 1
    inv.append(("only retainer and true-up recognition allowed", z3.BoolVal(bad_rec == 0)))
    inv.append(("no retainer recognition outside due months",
                z3.BoolVal(all(k in due_months for k in rret))))
    inv.append(("no true-up recognition outside ended quarters",
                z3.BoolVal(all(k in due_quarters for k in rtu))))
    inv.append(("retainer recognised once in its month",
                z3.And([z3.And(z3.IntVal(len(rret.get(m, []))) == z3.IntVal(1),
                               z3.BoolVal(all(p == m for _, p in rret.get(m, []))))
                        for m in due_months]) if due_months else z3.BoolVal(True)))
    inv.append(("retainer recognition amount",
                z3.And([z3.IntVal(sum(a for a, _ in rret.get(m, []))) == z3.IntVal(_fee(m))
                        for m in due_months]) if due_months else z3.BoolVal(True)))
    rc = []
    for q in due_quarters:
        ov = sum(overage[m] for m in QUARTERS[q])
        exp = ov * OVERAGE_RATE // 4
        lst = rtu.get(q, [])
        rc.append(z3.IntVal(sum(a for a, _ in lst)) == z3.IntVal(exp))
        rc.append(z3.IntVal(len(lst)) == z3.IntVal(1 if ov > 0 else 0)
                  if ov > 0 else z3.IntVal(len(lst)) <= z3.IntVal(1))
        rc.append(z3.BoolVal(all(p == QUARTERS[q][-1] for _, p in lst)))
    inv.append(("true-up recognised once in final month of quarter at overage amount",
                z3.And(rc) if rc else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": []}
