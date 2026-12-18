import z3
import datetime

TERM_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
QUARTER_ENDS = {"2026-09-30": ["2026-07", "2026-08", "2026-09"],
                "2026-12-31": ["2026-10", "2026-11", "2026-12"]}
CO1_MONTH = "2026-11"
OLD_FEE, OLD_Q = 1200000, 320
NEW_FEE, NEW_Q = 1800000, 480
CARRY_CAP_Q = 80
OVER_RATE = 16000


def fee_of(m):
    return NEW_FEE if m >= CO1_MONTH else OLD_FEE


def inc_of(m):
    return NEW_Q if m >= CO1_MONTH else OLD_Q


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    aom = as_of[:7]
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # hours used per month
    assign_ok = True
    used = {m: 0 for m in TERM_MONTHS}
    for tc in history.get("timecards") or []:
        try:
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = datetime.date.fromisoformat(tc["week_start"])
            ao = datetime.date.fromisoformat(as_of)
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d > ao:
                    continue
                k = d.isoformat()[:7]
                if k in used and _int(h) is not None:
                    used[k] += h
        except Exception:
            continue

    over = {}
    carry = 0
    for m in TERM_MONTHS:
        if m > aom:
            break
        avail = inc_of(m) + carry
        u = used[m]
        over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    q_over = {}
    for qe, ms in QUARTER_ENDS.items():
        if qe <= as_of:
            q_over[qe] = sum(over.get(m, 0) for m in ms)

    # billing analysis
    allowed_only = True
    ids_seen = set()
    dup = False
    ret_amt, ret_cnt = {}, {}
    tu_hours, tu_amt = {}, {}
    item_checks = []
    date_ok = True
    for be in bes:
        if not isinstance(be, dict):
            allowed_only = False
            continue
        bid = be.get("id")
        if bid in ids_seen:
            dup = True
        ids_seen.add(bid)
        bdate = str(be.get("date", ""))
        for it in be.get("items") or []:
            if not isinstance(it, dict):
                allowed_only = False
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if it.get("category") != "Miscellaneous Adjustment" or amt is None:
                allowed_only = False
                continue
            if comp == "retainer_fee":
                m = str(it.get("month"))
                ret_amt[m] = ret_amt.get(m, 0) + amt
                ret_cnt[m] = ret_cnt.get(m, 0) + 1
                if bdate != m + "-01":
                    date_ok = False
            elif comp == "true_up":
                qe = str(it.get("quarter_end"))
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                if h is None or r is None:
                    allowed_only = False
                    continue
                tu_hours[qe] = tu_hours.get(qe, 0) + h
                tu_amt[qe] = tu_amt.get(qe, 0) + amt
                item_checks.append(z3.And(z3.IntVal(r) == OVER_RATE,
                                          z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r),
                                          z3.IntVal(h) >= 0))
                if bdate != qe:
                    date_ok = False
            else:
                allowed_only = False

    # recognition analysis
    by_id = {}
    for r in recs:
        if isinstance(r, dict):
            by_id[r.get("id")] = r
    rec_ret, rec_tu = {}, {}
    rec_ok = True
    period_ok = True
    reversed_tot = {}
    rec_ids = set()
    rec_dup = False

    def key_of(src):
        t = src.get("type")
        if t == "retainer_fee":
            return ("r", str(src.get("month")))
        if t == "true_up":
            return ("t", str(src.get("quarter_end")))
        return None

    for r in recs:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        if r.get("id") in rec_ids:
            rec_dup = True
        rec_ids.add(r.get("id"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        amt = _int(r.get("amount"))
        if amt is None:
            rec_ok = False
            continue
        t = src.get("type")
        k = None
        if t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or not reason or amt >= 0 or
                    not isinstance(tgt.get("source"), dict) or
                    tgt["source"].get("type") == "reversal"):
                rec_ok = False
                continue
            tid = tgt.get("id")
            reversed_tot[tid] = reversed_tot.get(tid, 0) + (-amt)
            tamt = _int(tgt.get("amount"))
            if tamt is None or reversed_tot[tid] > tamt:
                rec_ok = False
            k = key_of(tgt["source"])
            if k is None:
                rec_ok = False
                continue
        elif t in ("retainer_fee", "true_up"):
            k = key_of(src)
            if t == "retainer_fee" and str(r.get("period")) != k[1]:
                period_ok = False
            if t == "true_up" and str(r.get("period")) != k[1][:7]:
                period_ok = False
            if amt < 0:
                rec_ok = False
        else:
            rec_ok = False
            continue
        d = rec_ret if k[0] == "r" else rec_tu
        d[k[1]] = d.get(k[1], 0) + amt

    inv = []
    inv.append(("only retainer and true-up billing items", z3.BoolVal(allowed_only)))
    inv.append(("only retainer and true-up recognition, reversals supported", z3.BoolVal(rec_ok)))
    inv.append(("no duplicate ids", z3.BoolVal(not dup and not rec_dup)))
    inv.append(("invoice dates per contract", z3.BoolVal(date_ok)))
    inv.append(("recognition period correct", z3.BoolVal(period_ok)))
    inv.append(("true-up items rate and amount", z3.And(item_checks) if item_checks else z3.BoolVal(True)))

    req_months = [m for m in TERM_MONTHS if m <= aom]
    mk = set(req_months) | set(ret_amt) | set(rec_ret)
    c1, c2, c3 = [], [], []
    for m in sorted(mk):
        exp = fee_of(m) if m in req_months else 0
        cnt = 1 if m in req_months else 0
        c1.append(z3.IntVal(ret_amt.get(m, 0)) == exp)
        c2.append(z3.IntVal(ret_cnt.get(m, 0)) == cnt)
        c3.append(z3.IntVal(rec_ret.get(m, 0)) == exp)
    inv.append(("retainer fee billed correctly per month", z3.And(c1)))
    inv.append(("retainer fee billed exactly once", z3.And(c2)))
    inv.append(("retainer fee revenue earned in its month", z3.And(c3)))

    qk = set(q_over) | set(tu_hours) | set(rec_tu)
    d1, d2, d3 = [], [], []
    for q in sorted(qk):
        eh = q_over.get(q, 0)
        d1.append(z3.IntVal(tu_hours.get(q, 0)) == eh)
        d2.append(z3.IntVal(tu_amt.get(q, 0)) == eh * OVER_RATE // 4)
        d3.append(z3.IntVal(rec_tu.get(q, 0)) == eh * OVER_RATE // 4)
    inv.append(("true-up hours match overage", z3.And(d1)))
    inv.append(("true-up billed amount", z3.And(d2)))
    inv.append(("true-up revenue recognised in quarter-end month", z3.And(d3)))

    return {"invariants": inv, "unknown": []}
