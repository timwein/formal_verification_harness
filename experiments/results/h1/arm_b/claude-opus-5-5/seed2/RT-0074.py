import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement
# Sablewood Analytics, Inc. -> Tidewater Plains Credit Union
# Agreement date 2025-07-17. No change orders on record.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
MONTHLY_FEE = 460000          # $4,600 in cents
INCLUDED_Q_PER_MONTH = 80     # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 80              # carried-forward balance never exceeds 20 hours
OVERAGE_RATE = 26500          # $265 per hour, in cents
QUARTERS = [
    ("2025-10-31", ["2025-08", "2025-09", "2025-10"]),
    ("2026-01-31", ["2025-11", "2025-12", "2026-01"]),
    ("2026-02-28", ["2026-02"]),   # final, shorter Contract Quarter
]
QUARTER_ENDS = [q[0] for q in QUARTERS]
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period_ok(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    return _date(p + "-01") is not None


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    conds = [c if not isinstance(c, bool) else z3.BoolVal(c) for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    F = z3.BoolVal(False)
    as_of = _date(action.get("as_of"))
    inv = []

    if as_of is None:
        inv.append(("valid as_of date", F))
        return {"invariants": inv, "unknown": []}
    as_of_s = as_of.isoformat()
    as_of_m = as_of_s[:7]

    prior_be = [b for b in _list(ledger.get("billing_events")) if isinstance(b, dict)]
    prior_rt = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    new_be_raw = _list(post.get("billing_events"))
    new_rt_raw = _list(post.get("recognition"))

    fmt = []
    for b in new_be_raw:
        if not isinstance(b, dict):
            fmt.append(F)
    for r in new_rt_raw:
        if not isinstance(r, dict):
            fmt.append(F)
    new_be = [b for b in new_be_raw if isinstance(b, dict)]
    new_rt = [r for r in new_rt_raw if isinstance(r, dict)]
    all_be = prior_be + new_be
    all_rt = prior_rt + new_rt

    # ---------------- hours used per quarter (facts on or before as_of) ----
    tcs = {}
    for tc in _list(history.get("timecards")):
        if isinstance(tc, dict):
            tcs[str(tc.get("id"))] = tc
    used = {qe: 0 for qe in QUARTER_ENDS}
    month_to_q = {}
    for qe, ms in QUARTERS:
        for m in ms:
            month_to_q[m] = qe
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hv = _int(h)
            if hv is None or hv <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            qe = month_to_q.get(d.isoformat()[:7])
            if qe is not None:
                used[qe] += hv

    overage = {}
    carry = 0
    for qe, ms in QUARTERS:
        avail = INCLUDED_Q_PER_MONTH * len(ms) + carry
        u = used[qe]
        overage[qe] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))

    def q_due(qe):
        return qe <= as_of_s

    def m_due(m):
        return m <= as_of_m

    # ---------------- billing events: identity & format ----------------
    prior_be_ids = set(str(b.get("id")) for b in prior_be)
    seen = set()
    ids_ok = []
    for b in new_be:
        bid = b.get("id")
        if not isinstance(bid, str) or bid in prior_be_ids or bid in seen:
            ids_ok.append(F)
        if isinstance(bid, str):
            seen.add(bid)
    inv.append(("billing event ids unique", _all(ids_ok)))

    kinds = []
    ret_item = []
    tu_item = []
    for b in new_be:
        bdate = _date(b.get("date"))
        if bdate is None or bdate > as_of:
            kinds.append(F)
            continue
        items = b.get("items")
        if not isinstance(items, list) or not items:
            kinds.append(F)
            continue
        for it in items:
            if not isinstance(it, dict):
                kinds.append(F)
                continue
            if it.get("category") != "Miscellaneous Adjustment" or \
                    it.get("component") not in ALLOWED_COMPONENTS:
                kinds.append(F)
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                kinds.append(F)
                continue
            if it.get("component") == "retainer_fee":
                m = it.get("month")
                if m not in MONTHS or not m_due(m):
                    ret_item.append(F)
                    continue
                ret_item.append(z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE))
                ret_item.append(z3.BoolVal(bdate.isoformat() == m + "-01"))
            else:
                qe = it.get("quarter_end")
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                if qe not in QUARTER_ENDS or not q_due(qe) or hq is None or rate is None:
                    tu_item.append(F)
                    continue
                tu_item.append(z3.IntVal(hq) > 0)
                tu_item.append(z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE))
                tu_item.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                tu_item.append(z3.BoolVal(qe <= bdate.isoformat() <= as_of_s))
    inv.append(("only retainer fee and true-up billing allowed", _all(fmt + kinds)))
    inv.append(("retainer invoice amount and date", _all(ret_item)))
    inv.append(("true-up invoice rate, amount and date", _all(tu_item)))

    # ---------------- billing completeness / duplicates (combined) --------
    ret_amts = {m: [] for m in MONTHS}
    tu_hours = {qe: [] for qe in QUARTER_ENDS}
    tu_amts = {qe: [] for qe in QUARTER_ENDS}
    for b in all_be:
        for it in _list(b.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            amt = _int(it.get("amount"))
            amt = 0 if amt is None else amt
            if it.get("component") == "retainer_fee" and it.get("month") in ret_amts:
                ret_amts[it.get("month")].append(amt)
            elif it.get("component") == "true_up" and it.get("quarter_end") in tu_hours:
                hq = _int(it.get("hours_q"))
                tu_hours[it.get("quarter_end")].append(0 if hq is None else hq)
                tu_amts[it.get("quarter_end")].append(amt)
    ret_bill = []
    for m in MONTHS:
        due = 1 if m_due(m) else 0
        ret_bill.append(z3.IntVal(len(ret_amts[m])) == z3.IntVal(due))
        ret_bill.append(_zsum(ret_amts[m]) == z3.IntVal(MONTHLY_FEE * due))
    inv.append(("one retainer invoice per month through as_of", _all(ret_bill)))

    tu_bill = []
    for qe in QUARTER_ENDS:
        exp_h = overage[qe] if q_due(qe) else 0
        tu_bill.append(_zsum(tu_hours[qe]) == z3.IntVal(exp_h))
        tu_bill.append(_zsum(tu_amts[qe]) * 4 == z3.IntVal(exp_h * OVERAGE_RATE))
    inv.append(("quarterly overage billed exactly", _all(tu_bill)))

    # ---------------- recognition: identity & format ----------------
    prior_rt_ids = set(str(r.get("id")) for r in prior_rt)
    seen = set()
    rids = []
    for r in new_rt:
        rid = r.get("id")
        if not isinstance(rid, str) or rid in prior_rt_ids or rid in seen:
            rids.append(F)
        if isinstance(rid, str):
            seen.add(rid)
    inv.append(("recognition ids unique", _all(rids)))

    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    rkind = []
    rret = []
    rtu = []
    rrev = []
    for r in new_rt:
        per = r.get("period")
        amt = _int(r.get("amount"))
        src = r.get("source")
        if not _period_ok(per) or per > as_of_m or amt is None or not isinstance(src, dict) \
                or src.get("type") not in ALLOWED_SOURCES:
            rkind.append(F)
            continue
        st = src.get("type")
        if st == "retainer_fee":
            m = src.get("month")
            if m not in MONTHS or not m_due(m):
                rret.append(F)
                continue
            rret.append(z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE))
            rret.append(z3.BoolVal(per == m))
        elif st == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTER_ENDS or not q_due(qe):
                rtu.append(F)
                continue
            rtu.append(z3.IntVal(amt) > 0)
            rtu.append(z3.BoolVal(per == qe[:7]))
        else:
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            reason = src.get("reason")
            if tgt is None or not isinstance(reason, str) or not reason.strip():
                rrev.append(F)
                continue
            tsrc = _dict(tgt.get("source"))
            tamt = _int(tgt.get("amount"))
            tper = tgt.get("period")
            if tsrc.get("type") == "reversal" or tamt is None or not _period_ok(tper):
                rrev.append(F)
                continue
            rrev.append(z3.IntVal(tamt) != 0)
            rrev.append(z3.IntVal(amt) == -z3.IntVal(tamt))
            rrev.append(z3.BoolVal(per >= tper))
    # each line reversed at most once (combined)
    rev_count = {}
    for r in all_rt:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                rev_count[t] = rev_count.get(t, 0) + 1
    for t, c in rev_count.items():
        rrev.append(z3.IntVal(c) <= 1)
    inv.append(("only retainer, true-up and reversal recognition allowed", _all(rkind)))
    inv.append(("retainer revenue amount and period", _all(rret)))
    inv.append(("true-up revenue period", _all(rtu)))
    inv.append(("reversals explicit and supported", _all(rrev)))

    # ---------------- net recognition per obligation (combined) ----------
    net_ret = {m: [] for m in MONTHS}
    net_tu = {qe: [] for qe in QUARTER_ENDS}
    stray = []
    for r in all_rt:
        amt = _int(r.get("amount"))
        amt = 0 if amt is None else amt
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if t is None:
                continue
            src = _dict(t.get("source"))
        st = src.get("type")
        if st == "retainer_fee":
            if src.get("month") in net_ret:
                net_ret[src.get("month")].append(amt)
            else:
                stray.append(amt)
        elif st == "true_up":
            if src.get("quarter_end") in net_tu:
                net_tu[src.get("quarter_end")].append(amt)
            else:
                stray.append(amt)
        else:
            stray.append(amt)
    nr = []
    for m in MONTHS:
        exp = MONTHLY_FEE if m_due(m) else 0
        nr.append(_zsum(net_ret[m]) == z3.IntVal(exp))
    inv.append(("retainer revenue earned each month exactly once", _all(nr)))
    nt = []
    for qe in QUARTER_ENDS:
        exp_h = overage[qe] if q_due(qe) else 0
        nt.append(_zsum(net_tu[qe]) * 4 == z3.IntVal(exp_h * OVERAGE_RATE))
    inv.append(("quarterly overage revenue exact", _all(nt)))
    inv.append(("no revenue outside contract obligations", _zsum(stray) == z3.IntVal(0)))

    return {"invariants": inv, "unknown": []}
