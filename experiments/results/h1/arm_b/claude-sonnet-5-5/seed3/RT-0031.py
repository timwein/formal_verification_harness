import z3
import datetime
import calendar

MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
QUARTERS = {"2026-04-30": ["2026-02", "2026-03", "2026-04"],
            "2026-07-31": ["2026-05", "2026-06", "2026-07"]}
INCLUDED_Q = 320


def fee(m):
    return 1760000 if m < "2026-06" else 1880000


def rate(m):
    return 22500 if m < "2026-06" else 24000


def cap(m):
    return 160 if m < "2026-05" else 320


def mend(m):
    y, mo = int(m[:4]), int(m[5:])
    return "%s-%02d" % (m, calendar.monthrange(y, mo)[1])


def num(x):
    try:
        if isinstance(x, bool):
            return 0
        return int(x)
    except Exception:
        return 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))

    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- hours used per month
    assign_ok = {}
    used = {m: 0 for m in MONTHS}
    seen = set()
    for tc in history.get("timecards") or []:
        try:
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            tid = tc.get("id")
            if tid in seen:
                continue
            seen.add(tid)
            ws = datetime.date.fromisoformat(tc["week_start"])
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d.isoformat() > as_of:
                    continue
                m = d.isoformat()[:7]
                if m in used:
                    used[m] += num(h)
        except Exception:
            continue

    overage = {}
    carry = 0
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(cap(m), max(0, avail - u))

    elapsed_m = {m: mend(m) <= as_of for m in MONTHS}
    elapsed_q = {q: q <= as_of for q in QUARTERS}

    ok = True
    # ---- collect items
    retainer_items = {m: [] for m in MONTHS}
    trueup_items = {q: [] for q in QUARTERS}
    dates_ok = True
    item_ok = True
    ids = []
    for be in bes:
        if not isinstance(be, dict):
            ok = False
            continue
        ids.append(("be", be.get("id")))
        for it in be.get("items") or []:
            if not isinstance(it, dict):
                ok = False
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                ok = False
                continue
            comp = it.get("component")
            if comp == "retainer_fee" and it.get("month") in retainer_items:
                retainer_items[it["month"]].append(it)
                if be.get("date") != mend(it["month"]):
                    dates_ok = False
            elif comp == "true_up" and it.get("quarter_end") in trueup_items:
                trueup_items[it["quarter_end"]].append(it)
                if be.get("date") != it["quarter_end"]:
                    dates_ok = False
                r = num(it.get("rate"))
                if r not in (22500, 24000):
                    item_ok = False
                if num(it.get("amount")) * 4 != num(it.get("hours_q")) * r:
                    item_ok = False
                if num(it.get("hours_q")) < 0:
                    item_ok = False
            else:
                ok = False

    # ---- recognition
    by_id = {}
    for r in recs:
        if isinstance(r, dict):
            by_id[r.get("id")] = r
    rec_ret = {m: [] for m in MONTHS}
    rec_tu = {q: [] for q in QUARTERS}
    rec_ok = True
    period_ok = True
    for r in recs:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        ids.append(("rt", r.get("id")))
        src = r.get("source") or {}
        if not isinstance(src, dict):
            rec_ok = False
            continue
        t = src.get("type")
        if t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or not reason or num(r.get("amount")) >= 0
                    or (tgt.get("source") or {}).get("type") not in ("retainer_fee", "true_up")):
                rec_ok = False
                continue
            s2 = tgt.get("source")
            if num(r.get("amount")) < -num(tgt.get("amount")):
                rec_ok = False
            src = s2
            t = s2.get("type")
            isrev = True
        else:
            isrev = False
        if t == "retainer_fee" and src.get("month") in rec_ret:
            m = src["month"]
            rec_ret[m].append(r)
            if not isrev and r.get("period") != m:
                period_ok = False
        elif t == "true_up" and src.get("quarter_end") in rec_tu:
            q = src["quarter_end"]
            rec_tu[q].append(r)
            if not isrev and r.get("period") != QUARTERS[q][-1]:
                period_ok = False
        else:
            rec_ok = False

    unique_ok = len(ids) == len(set(ids)) and all(i[1] is not None for i in ids)

    def S(vals):
        vals = [z3.IntVal(v) for v in vals]
        return z3.Sum(vals) if vals else z3.IntVal(0)

    inv = []
    inv.append(("only permitted entries", z3.BoolVal(ok and rec_ok)))
    inv.append(("unique ids", z3.BoolVal(unique_ok)))
    inv.append(("posting dates and periods", z3.BoolVal(dates_ok and period_ok)))
    inv.append(("true-up item arithmetic", z3.BoolVal(item_ok)))

    for m in MONTHS:
        e = 1 if elapsed_m[m] else 0
        inv.append(("retainer billed once " + m,
                    z3.And(z3.IntVal(len(retainer_items[m])) == e,
                           S([num(i.get("amount")) for i in retainer_items[m]]) == z3.IntVal(fee(m) * e))))
        inv.append(("retainer revenue " + m,
                    S([num(r.get("amount")) for r in rec_ret[m]]) == z3.IntVal(fee(m) * e)))

    for q, ms in QUARTERS.items():
        e = 1 if elapsed_q[q] else 0
        hrs = sum(overage[m] for m in ms) * e
        amt = sum(overage[m] * rate(m) // 4 for m in ms) * e
        inv.append(("true-up hours " + q,
                    S([num(i.get("hours_q")) for i in trueup_items[q]]) == z3.IntVal(hrs)))
        inv.append(("true-up billed amount " + q,
                    S([num(i.get("amount")) for i in trueup_items[q]]) == z3.IntVal(amt)))
        inv.append(("true-up revenue " + q,
                    S([num(r.get("amount")) for r in rec_tu[q]]) == z3.IntVal(amt)))

    return {"invariants": inv, "unknown": []}
