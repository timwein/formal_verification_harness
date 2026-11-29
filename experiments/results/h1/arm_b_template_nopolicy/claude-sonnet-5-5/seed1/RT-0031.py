import z3
import datetime
import calendar

TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = [("2026-04-30", ["2026-02", "2026-03", "2026-04"]),
            ("2026-07-31", ["2026-05", "2026-06", "2026-07"])]
INCLUDED_Q = 320  # 80 hours


def _mend(m):
    y, mo = int(m[:4]), int(m[5:7])
    return "%04d-%02d-%02d" % (y, mo, calendar.monthrange(y, mo)[1])


def _fee(m):
    return 1880000 if m >= "2026-06" else 1760000


def _rate(date):
    return 24000 if date >= "2026-06-01" else 22500


def _cap(m):
    return 320 if m >= "2026-05" else 160


def _conj(l):
    return z3.And(l) if l else z3.BoolVal(True)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))

    items = []  # (event date, item)
    for src in (ledger, post):
        for ev in (src.get("billing_events") or []):
            for it in (ev.get("items") or []):
                items.append((str(ev.get("date", "")), it))
    recs = list((ledger.get("recognition") or [])) + list((post.get("recognition") or []))

    # hours used per month
    assign = {a.get("id"): a for a in (history.get("assignments") or [])}
    used = {m: 0 for m in TERM_MONTHS}
    for tc in (history.get("timecards") or []):
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        try:
            ws = datetime.date.fromisoformat(tc["week_start"])
        except Exception:
            continue
        hrs = tc.get("hours_q") or []
        for i in range(min(7, len(hrs))):
            d = ws + datetime.timedelta(days=i)
            ds = d.isoformat()
            if ds <= as_of and ds[:7] in used:
                used[ds[:7]] += int(hrs[i])

    carry = 0
    over = {}
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        over[m] = max(0, used[m] - avail)
        carry = min(_cap(m), max(0, avail - used[m]))

    inv = []
    unknown = []

    allowed_cat = lambda it: (it.get("category") == "Miscellaneous Adjustment"
                              and it.get("component") in ("retainer_fee", "true_up"))
    bad_items = [1 for _, it in items if not allowed_cat(it)]
    inv.append(("only retainer and true-up billing", z3.IntVal(len(bad_items)) == 0))
    bad_rec = [1 for r in recs if (r.get("source") or {}).get("type") not in ("retainer_fee", "true_up")]
    inv.append(("only retainer and true-up recognition", z3.IntVal(len(bad_rec)) == 0))

    due_months = [m for m in TERM_MONTHS if _mend(m) <= as_of]
    due_q = [(qe, ms) for qe, ms in QUARTERS if qe <= as_of]

    # billing: retainer
    rb = [(d, it) for d, it in items if it.get("category") == "Miscellaneous Adjustment"
          and it.get("component") == "retainer_fee"]
    l = [z3.IntVal(len(rb)) == len(due_months)]
    for m in due_months:
        ms = [(d, it) for d, it in rb if it.get("month") == m]
        l.append(z3.IntVal(len(ms)) == 1)
        l.append(z3.Sum([z3.IntVal(int(it.get("amount", 0))) for _, it in ms] + [z3.IntVal(0)]) == _fee(m))
        l.append(z3.IntVal(len([1 for d, _ in ms if d != _mend(m)])) == 0)
    inv.append(("retainer fee billed once at correct amount", _conj(l)))

    # billing: true-up
    tb = [(d, it) for d, it in items if it.get("category") == "Miscellaneous Adjustment"
          and it.get("component") == "true_up"]
    exp_q = [(qe, ms) for qe, ms in due_q if sum(over[x] for x in ms) > 0]
    l = [z3.IntVal(len(tb)) == len(exp_q)]
    for qe, ms in due_q:
        ov = sum(over[x] for x in ms)
        rate = _rate(qe)
        its = [(d, it) for d, it in tb if it.get("quarter_end") == qe]
        l.append(z3.IntVal(len(its)) == (1 if ov > 0 else 0))
        if ov > 0:
            l.append(z3.Sum([z3.IntVal(int(it.get("amount", 0))) for _, it in its] + [z3.IntVal(0)])
                     == ov * rate // 4)
            l.append(z3.IntVal(len([1 for d, it in its if int(it.get("hours_q", -1)) != ov
                                    or int(it.get("rate", -1)) != rate or d != qe])) == 0)
    inv.append(("quarterly overage billed correctly", _conj(l)))

    # recognition
    rr = [r for r in recs if (r.get("source") or {}).get("type") == "retainer_fee"]
    l = [z3.IntVal(len(rr)) == len(due_months)]
    for m in due_months:
        ms = [r for r in rr if r["source"].get("month") == m]
        l.append(z3.IntVal(len(ms)) == 1)
        l.append(z3.Sum([z3.IntVal(int(r.get("amount", 0))) for r in ms] + [z3.IntVal(0)]) == _fee(m))
        l.append(z3.IntVal(len([1 for r in ms if r.get("period") != m])) == 0)
    inv.append(("retainer revenue recognised once in its month", _conj(l)))

    rt = [r for r in recs if (r.get("source") or {}).get("type") == "true_up"]
    l = [z3.IntVal(len(rt)) == len(exp_q)]
    for qe, ms in due_q:
        ov = sum(over[x] for x in ms)
        rate = _rate(qe)
        rs = [r for r in rt if r["source"].get("quarter_end") == qe]
        l.append(z3.IntVal(len(rs)) == (1 if ov > 0 else 0))
        if ov > 0:
            l.append(z3.Sum([z3.IntVal(int(r.get("amount", 0))) for r in rs] + [z3.IntVal(0)])
                     == ov * rate // 4)
            l.append(z3.IntVal(len([1 for r in rs if r.get("period") != qe[:7]])) == 0)
    inv.append(("overage revenue recognised once at correct amount", _conj(l)))

    return {"invariants": inv, "unknown": unknown}
