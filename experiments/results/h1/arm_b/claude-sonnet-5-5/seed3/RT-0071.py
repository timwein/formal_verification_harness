import z3
import datetime

FEE = 560000
INCL_Q = 160            # 40 hours per month, in quarter-hours
RATE_OLD = 17500
RATE_NEW = 19000
CO1_EFFECTIVE = "2026-06-01"
TERM_START = "2025-12-01"
MONTHS = ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05",
          "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
QUARTERS = [("2026-02-28", ["2025-12", "2026-01", "2026-02"]),
            ("2026-05-31", ["2026-03", "2026-04", "2026-05"]),
            ("2026-08-31", ["2026-06", "2026-07", "2026-08"]),
            ("2026-11-30", ["2026-09", "2026-10", "2026-11"])]


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _rate(qe):
    return RATE_NEW if qe >= CO1_EFFECTIVE else RATE_OLD


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = action.get("as_of") or ""
    ao = _d(as_of)
    if ao is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    ao_month = as_of[:7]

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    bad = []          # structural violations
    ret_items = {}    # month -> list of (date, amount)
    tu_items = {}     # qe -> list of (hours, amount)
    for ev in events:
        if not isinstance(ev, dict):
            bad.append(1)
            continue
        edate = ev.get("date") or ""
        if _d(edate) is None or edate > as_of:
            bad.append(1)
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                bad.append(1)
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad.append(1)
                continue
            comp = it.get("component")
            amt = _i(it.get("amount"))
            if amt is None:
                bad.append(1)
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in MONTHS or m > ao_month or edate != str(m) + "-01":
                    bad.append(1)
                    continue
                ret_items.setdefault(m, []).append(amt)
            elif comp == "true_up":
                qe = it.get("quarter_end")
                h = _i(it.get("hours_q"))
                r = _i(it.get("rate"))
                if qe not in [q[0] for q in QUARTERS] or qe > as_of or edate != qe \
                        or h is None or r is None:
                    bad.append(1)
                    continue
                if r != _rate(qe) or 4 * amt != h * r:
                    bad.append(1)
                tu_items.setdefault(qe, []).append((h, amt))
            else:
                bad.append(1)

    # hours used per quarter
    tcs = {}
    assigns = {a.get("id") for a in (history.get("assignments") or []) if isinstance(a, dict)}
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        if assigns and tc.get("assignment") not in assigns:
            continue
        tcs[tc.get("id")] = tc
    used = {}
    for qe, months in QUARTERS:
        qs = months[0] + "-01"
        tot = 0
        for tc in tcs.values():
            ws = _d(tc.get("week_start") or "")
            hs = tc.get("hours_q") or []
            if ws is None:
                continue
            for k, h in enumerate(hs[:7]):
                if _i(h) is None or h < 0:
                    continue
                day = (ws + datetime.timedelta(days=k)).isoformat()
                if qs <= day <= qe and day <= as_of:
                    tot += h
        used[qe] = tot

    def overage(qe):
        return max(0, used[qe] - 3 * INCL_Q)

    inv = []
    inv.append(("only retainer and true-up billing allowed, valid dates",
                z3.BoolVal(len(bad) == 0)))

    # retainer billing
    conds = []
    for m in MONTHS:
        amts = ret_items.get(m, [])
        if m <= ao_month:
            conds.append(z3.IntVal(len(amts)) == 1)
            conds.append(z3.Sum([z3.IntVal(a) for a in amts] + [z3.IntVal(0)]) == FEE)
        else:
            conds.append(z3.IntVal(len(amts)) == 0)
    inv.append(("monthly retainer billed exactly once at fee", z3.And(conds)))

    # true-up billing
    conds = []
    for qe, months in QUARTERS:
        items = tu_items.get(qe, [])
        if qe <= as_of:
            ov = overage(qe)
            conds.append(z3.IntVal(len(items)) <= 1)
            conds.append(z3.Sum([z3.IntVal(h) for h, a in items] + [z3.IntVal(0)]) == ov)
            conds.append(z3.Sum([z3.IntVal(a) for h, a in items] + [z3.IntVal(0)]) * 4
                         == z3.IntVal(ov) * _rate(qe))
        else:
            conds.append(z3.IntVal(len(items)) == 0)
    inv.append(("quarterly overage billed correctly", z3.And(conds)))

    # recognition
    rbad = []
    by_id = {}
    for ln in recs:
        if isinstance(ln, dict) and isinstance(ln.get("source"), dict):
            by_id[ln.get("id")] = ln
    ret_net = {m: [] for m in MONTHS}
    ret_cnt = {m: 0 for m in MONTHS}
    tu_net = {q[0]: [] for q in QUARTERS}
    tu_cnt = {q[0]: 0 for q in QUARTERS}
    for ln in recs:
        if not isinstance(ln, dict) or not isinstance(ln.get("source"), dict):
            rbad.append(1)
            continue
        src = ln["source"]
        t = src.get("type")
        amt = _i(ln.get("amount"))
        per = ln.get("period") or ""
        if amt is None or per > ao_month or _d(per + "-01") is None:
            rbad.append(1)
            continue
        if t == "retainer_fee":
            m = src.get("month")
            if m not in MONTHS or m > ao_month or per != m:
                rbad.append(1)
                continue
            ret_net[m].append(amt)
            ret_cnt[m] += 1
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in tu_net or qe > as_of or per != qe[:7]:
                rbad.append(1)
                continue
            tu_net[qe].append(amt)
            tu_cnt[qe] += 1
        elif t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or not isinstance(reason, str) or not reason.strip():
                rbad.append(1)
                continue
            ts = tgt["source"]
            tamt = _i(tgt.get("amount"))
            if amt >= 0 or tamt is None or amt < -tamt or ts.get("type") not in ("retainer_fee", "true_up"):
                rbad.append(1)
                continue
            if ts.get("type") == "retainer_fee" and ts.get("month") in ret_net:
                ret_net[ts["month"]].append(amt)
            elif ts.get("type") == "true_up" and ts.get("quarter_end") in tu_net:
                tu_net[ts["quarter_end"]].append(amt)
            else:
                rbad.append(1)
        else:
            rbad.append(1)
    inv.append(("recognition entries allowed and well-formed", z3.BoolVal(len(rbad) == 0)))

    conds = []
    for m in MONTHS:
        s = z3.Sum([z3.IntVal(a) for a in ret_net[m]] + [z3.IntVal(0)])
        if m <= ao_month:
            conds.append(s == FEE)
            conds.append(z3.IntVal(ret_cnt[m]) <= 1)
        else:
            conds.append(s == 0)
    inv.append(("retainer revenue earned in its month, once", z3.And(conds)))

    conds = []
    for qe, months in QUARTERS:
        s = z3.Sum([z3.IntVal(a) for a in tu_net[qe]] + [z3.IntVal(0)])
        if qe <= as_of:
            conds.append(s * 4 == z3.IntVal(overage(qe)) * _rate(qe))
            conds.append(z3.IntVal(tu_cnt[qe]) <= 1)
        else:
            conds.append(s == 0)
    inv.append(("true-up revenue equals overage in final month of quarter", z3.And(conds)))

    return {"invariants": inv, "unknown": []}
