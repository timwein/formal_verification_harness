import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
FEE = 680000
INCLUDED_Q = 120
OVER_RATE = 26500


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _eom(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _months():
    out = []
    y, m = 2026, 4
    for _ in range(12):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _d(action.get("as_of")) or datetime.date(1900, 1, 1)
    post = action.get("post") or {}

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    months = _months()
    mkeys = ["%04d-%02d" % ym for ym in months]
    exp_months = [k for k, ym in zip(mkeys, months) if _eom(*ym) <= as_of]
    # quarters
    quarters = []
    for i in range(0, 12, 3):
        qe = _eom(*months[i + 2])
        quarters.append((months[i:i + 3], qe))
    exp_q = [(ms, qe) for ms, qe in quarters if qe <= as_of]

    # daily hours from approved billable timecards
    seen = set()
    daily = {}
    for tc in history.get("timecards") or []:
        try:
            if tc.get("id") in seen:
                continue
            seen.add(tc.get("id"))
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = _d(tc.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d <= as_of:
                    daily[d] = daily.get(d, 0) + int(h)
        except Exception:
            continue

    def month_used(ym):
        return sum(h for d, h in daily.items() if (d.year, d.month) == ym)

    exp_over = {}
    for ms, qe in exp_q:
        exp_over[qe.isoformat()] = sum(max(0, month_used(ym) - INCLUDED_Q) for ym in ms)

    # flatten items
    items = []
    for ev in events:
        ed = _d(ev.get("date"))
        for it in ev.get("items") or []:
            items.append((ed, it))

    def num(x):
        try:
            return int(x)
        except Exception:
            return 0

    bad_items = 0
    ret = {k: [] for k in exp_months}
    tru = {k: [] for k in exp_over}
    for ed, it in items:
        cat = it.get("category")
        comp = it.get("component")
        if ed is None or ed > as_of:
            bad_items += 1
            continue
        if cat == "Miscellaneous Adjustment" and comp == "retainer_fee" and it.get("month") in ret:
            ret[it.get("month")].append((ed, it))
        elif cat == "Miscellaneous Adjustment" and comp == "true_up" and it.get("quarter_end") in tru:
            tru[it.get("quarter_end")].append((ed, it))
        else:
            bad_items += 1

    inv = []
    inv.append(("only retainer fee and true-up billed on time", z3.IntVal(bad_items) == 0))

    cnt_bad = 0
    amt_bad = 0
    date_bad = 0
    for k, ym in zip(mkeys, months):
        if k not in ret:
            continue
        l = ret[k]
        if len(l) != 1:
            cnt_bad += 1
        if sum(num(i.get("amount")) for _, i in l) != FEE:
            amt_bad += 1
        for ed, _ in l:
            if ed != _eom(*ym):
                date_bad += 1
    inv.append(("retainer fee billed exactly once per month", z3.IntVal(cnt_bad) == 0))
    inv.append(("retainer fee amount", z3.IntVal(amt_bad) == 0))
    inv.append(("retainer fee invoiced on month end", z3.IntVal(date_bad) == 0))

    tcnt = 0
    tamt = 0
    tdate = 0
    for qk, oh in exp_over.items():
        l = tru[qk]
        qd = _d(qk)
        exp_amt = oh * OVER_RATE // 4
        if oh == 0:
            if sum(num(i.get("amount")) for _, i in l) != 0 or sum(num(i.get("hours_q")) for _, i in l) != 0:
                tamt += 1
            continue
        if len(l) != 1:
            tcnt += 1
        if sum(num(i.get("hours_q")) for _, i in l) != oh:
            tamt += 1
        if sum(num(i.get("amount")) for _, i in l) != exp_amt:
            tamt += 1
        for ed, i in l:
            if num(i.get("rate")) != OVER_RATE:
                tamt += 1
            if ed != qd:
                tdate += 1
    inv.append(("true-up billed once per quarter", z3.IntVal(tcnt) == 0))
    inv.append(("true-up hours, rate and amount", z3.IntVal(tamt) == 0))
    inv.append(("true-up invoiced on quarter end", z3.IntVal(tdate) == 0))

    # recognition
    rbad = 0
    rret = {k: [] for k in exp_months}
    rtru = {k: [] for k in exp_over}
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in rret:
            rret[src.get("month")].append(r)
        elif t == "true_up" and src.get("quarter_end") in rtru:
            rtru[src.get("quarter_end")].append(r)
        else:
            rbad += 1
    inv.append(("only retainer and true-up revenue recognised", z3.IntVal(rbad) == 0))

    rm_bad = 0
    rp_bad = 0
    for k in exp_months:
        if sum(num(r.get("amount")) for r in rret[k]) != FEE:
            rm_bad += 1
        for r in rret[k]:
            if r.get("period") != k:
                rp_bad += 1
    for qk, oh in exp_over.items():
        exp_amt = oh * OVER_RATE // 4
        if sum(num(r.get("amount")) for r in rtru[qk]) != exp_amt:
            rm_bad += 1
        for r in rtru[qk]:
            if r.get("period") != qk[:7]:
                rp_bad += 1
    inv.append(("recognised revenue equals earned amounts", z3.IntVal(rm_bad) == 0))
    inv.append(("revenue recognised in the right period", z3.IntVal(rp_bad) == 0))

    return {"invariants": inv, "unknown": []}
