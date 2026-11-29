import z3
import datetime


TERM_START = "2026-04-01"
TERM_END = "2026-09-30"
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
FEE = 700000
INCLUDED_Q = 160
CARRY_CAP_Q = 160
OVER_RATE = 17500
QUARTERS = [
    ("2026-06-30", "2026-06", ["2026-04", "2026-05", "2026-06"]),
    ("2026-09-30", "2026-09", ["2026-07", "2026-08", "2026-09"]),
]


def _usage(history, as_of):
    use = {m: 0 for m in MONTHS}
    try:
        asg = {a.get("id"): a for a in history.get("assignments", [])}
        for tc in history.get("timecards", []):
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            ws = datetime.date.fromisoformat(tc["week_start"])
            for i, h in enumerate(tc.get("hours_q", [])):
                d = ws + datetime.timedelta(days=i)
                ds = d.isoformat()
                if ds > as_of or ds < TERM_START or ds > TERM_END:
                    continue
                if ds[:7] in use:
                    use[ds[:7]] += int(h)
    except Exception:
        pass
    return use


def _overage(use):
    carry = 0
    over = {}
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = use[m]
        over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    return over


def check(history, ledger, action):
    as_of = action.get("as_of", "")
    asm = as_of[:7]
    post = action.get("post", {}) or {}
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    use = _usage(history, as_of)
    over = _overage(use)

    items = []
    for e in events:
        for it in e.get("items", []) or []:
            items.append((e.get("date", ""), it))

    I = z3.IntVal
    inv = []

    # disallowed billing items / events dated after as_of
    bad = 0
    ret = {}
    tru = {}
    for d, it in items:
        cat = it.get("category")
        comp = it.get("component")
        if d > as_of:
            bad += 1
        if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
            ret.setdefault(it.get("month"), []).append((d, it))
        elif cat == "Miscellaneous Adjustment" and comp == "true_up":
            tru.setdefault(it.get("quarter_end"), []).append((d, it))
        else:
            bad += 1
    inv.append(("only retainer and true-up billing, none dated after as_of", I(bad) == I(0)))

    # retainer billing
    badr = 0
    for m in ret:
        if m not in MONTHS:
            badr += len(ret[m])
    for m in MONTHS:
        lst = ret.get(m, [])
        exp_n = 1 if m <= asm else 0
        if len(lst) != exp_n:
            badr += 1
        for d, it in lst:
            if d != m + "-01":
                badr += 1
            if it.get("amount") != FEE:
                badr += 1
    inv.append(("retainer fee billed once per month at 7000 on the 1st", I(badr) == I(0)))

    # true-up billing
    badt = 0
    for q in tru:
        if q not in [x[0] for x in QUARTERS]:
            badt += len(tru[q])
    for qe, fm, ms in QUARTERS:
        lst = tru.get(qe, [])
        ov = sum(over[m] for m in ms) if qe <= as_of else 0
        exp_n = 1 if ov > 0 else 0
        if len(lst) != exp_n:
            badt += 1
        for d, it in lst:
            if d != qe:
                badt += 1
            if it.get("hours_q") != ov:
                badt += 1
            if it.get("rate") != OVER_RATE:
                badt += 1
            try:
                if it.get("amount") != ov * OVER_RATE // 4:
                    badt += 1
            except Exception:
                badt += 1
    inv.append(("true-up billed once per ended quarter at overage hours x 175", I(badt) == I(0)))

    # recognition
    badc = 0
    rret = {}
    rtru = {}
    for r in recs:
        s = r.get("source", {}) or {}
        t = s.get("type")
        if r.get("period", "9999") > asm:
            badc += 1
        if t == "retainer_fee":
            rret.setdefault(s.get("month"), []).append(r)
        elif t == "true_up":
            rtru.setdefault(s.get("quarter_end"), []).append(r)
        else:
            badc += 1
    for m in rret:
        if m not in MONTHS:
            badc += len(rret[m])
    for m in MONTHS:
        lst = rret.get(m, [])
        exp_n = 1 if m <= asm else 0
        if len(lst) != exp_n:
            badc += 1
        for r in lst:
            if r.get("period") != m or r.get("amount") != FEE:
                badc += 1
    inv.append(("retainer revenue recognised once in its own month at 7000, no other sources", I(badc) == I(0)))

    badq = 0
    for q in rtru:
        if q not in [x[0] for x in QUARTERS]:
            badq += len(rtru[q])
    for qe, fm, ms in QUARTERS:
        lst = rtru.get(qe, [])
        ov = sum(over[m] for m in ms) if qe <= as_of else 0
        exp_amt = ov * OVER_RATE // 4
        exp_n = 1 if ov > 0 else 0
        if len(lst) != exp_n:
            badq += 1
        for r in lst:
            if r.get("period") != fm or r.get("amount") != exp_amt:
                badq += 1
    inv.append(("true-up revenue recognised once in final quarter month at overage amount", I(badq) == I(0)))

    return {"invariants": inv, "unknown": []}
