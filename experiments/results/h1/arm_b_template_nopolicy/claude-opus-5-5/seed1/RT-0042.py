import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement
# Brightwater Advisory Partners, Inc. -> Coppermine Logistics, Inc.
# Revenue Operations Advisory, Agreement Date 2026-03-31. No change orders.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
QUARTERS = {
    "2026-06-30": ["2026-04", "2026-05", "2026-06"],
    "2026-09-30": ["2026-07", "2026-08", "2026-09"],
}
MONTHLY_FEE = 700000          # $7,000 in cents
INCLUDED_Q = 160              # 40 hours per month, in quarter-hours
CARRY_CAP_Q = 160             # carried balance never exceeds 40 hours
OVERAGE_RATE = 17500          # $175 per hour, in cents

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _period_ok(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    try:
        datetime.datetime.strptime(p + "-01", "%Y-%m-%d")
        return True
    except Exception:
        return False


def _dicts(x):
    if not isinstance(x, list):
        return []
    return [e for e in x if isinstance(e, dict)]


def _expected_overage(history, as_of):
    """Monthly used hours (approved, billable, work date in term and <= as_of)
    and per-quarter overage in quarter-hours."""
    used = {m: 0 for m in MONTHS}
    tcs = _dicts(history.get("timecards")) if isinstance(history, dict) else []
    for tc in tcs:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hq = _int(h)
            if hq is None or hq <= 0:
                continue
            wd = ws + datetime.timedelta(days=i)
            if wd > as_of or wd < TERM_START or wd > TERM_END:
                continue
            used[wd.strftime("%Y-%m")] += hq
    carry = 0
    month_over = {}
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        month_over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    q_over = {qe: sum(month_over[m] for m in ms) for qe, ms in QUARTERS.items()}
    return q_over


def _check(history, ledger, action):
    conds = {}

    def add(name, expr):
        conds.setdefault(name, []).append(expr)

    if not isinstance(action, dict):
        return {"invariants": [("valid action", z3.BoolVal(False))], "unknown": []}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    asof_m = as_of.strftime("%Y-%m")
    AS_OF = z3.IntVal(as_of.toordinal())

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    led_be = _dicts(ledger.get("billing_events"))
    post_be = _dicts(post.get("billing_events"))
    led_rec = _dicts(ledger.get("recognition"))
    post_rec = _dicts(post.get("recognition"))
    if (post.get("billing_events") is not None and not isinstance(post.get("billing_events"), list)) or \
       (post.get("recognition") is not None and not isinstance(post.get("recognition"), list)):
        add("post well formed", z3.BoolVal(False))
    for lst_name in ("billing_events", "recognition"):
        raw = post.get(lst_name)
        if isinstance(raw, list) and any(not isinstance(e, dict) for e in raw):
            add("post well formed", z3.BoolVal(False))

    q_over = _expected_overage(history, as_of)

    # ---- unique ids ----
    led_be_ids = set(e.get("id") for e in led_be if isinstance(e.get("id"), str))
    seen = set()
    for ev in post_be:
        i = ev.get("id")
        ok = isinstance(i, str) and i not in led_be_ids and i not in seen
        add("billing event ids unique", z3.BoolVal(ok))
        if isinstance(i, str):
            seen.add(i)
    led_rec_ids = set(r.get("id") for r in led_rec if isinstance(r.get("id"), str))
    seen = set()
    for r in post_rec:
        i = r.get("id")
        ok = isinstance(i, str) and i not in led_rec_ids and i not in seen
        add("recognition ids unique", z3.BoolVal(ok))
        if isinstance(i, str):
            seen.add(i)

    # ---- posted billing items ----
    for ev in post_be:
        ev_d = _d(ev.get("date"))
        if ev_d is None:
            add("billing event date valid", z3.BoolVal(False))
            continue
        EVD = z3.IntVal(ev_d.toordinal())
        add("billing not dated after as_of", EVD <= AS_OF)
        items = ev.get("items")
        if not isinstance(items, list) or len(items) == 0:
            add("billing event has items", z3.BoolVal(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                add("billing item well formed", z3.BoolVal(False))
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                add("only retainer fee and true-up may be billed", z3.BoolVal(False))
                continue
            comp = it.get("component")
            if comp not in ALLOWED_COMPONENTS:
                add("only retainer fee and true-up may be billed", z3.BoolVal(False))
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                add("billing amount is integer", z3.BoolVal(False))
                continue
            A = z3.IntVal(amt)
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in MONTHS:
                    add("retainer fee month within term", z3.BoolVal(False))
                    continue
                add("retainer fee amount $7,000", A == z3.IntVal(MONTHLY_FEE))
                first = datetime.date(int(m[:4]), int(m[5:7]), 1)
                add("retainer fee invoiced on first day of month",
                    EVD == z3.IntVal(first.toordinal()))
            else:
                qe = it.get("quarter_end")
                if qe not in QUARTERS:
                    add("true-up quarter end valid", z3.BoolVal(False))
                    continue
                add("true-up invoiced on last day of quarter",
                    EVD == z3.IntVal(_d(qe).toordinal()))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                if hq is None or rate is None:
                    add("true-up hours and rate present", z3.BoolVal(False))
                    continue
                H, R = z3.IntVal(hq), z3.IntVal(rate)
                add("true-up rate $175/hour", R == z3.IntVal(OVERAGE_RATE))
                add("true-up amount = hours x rate", A * 4 == H * R)
                add("true-up hours non-negative", H >= 0)

    # ---- billing totals (ledger + post) ----
    fee_billed = {m: [] for m in MONTHS}
    tu_amt = {qe: [] for qe in QUARTERS}
    tu_hrs = {qe: [] for qe in QUARTERS}
    for ev in led_be + post_be:
        items = ev.get("items")
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            if it.get("component") == "retainer_fee" and it.get("month") in fee_billed:
                fee_billed[it.get("month")].append(z3.IntVal(amt))
            elif it.get("component") == "true_up" and it.get("quarter_end") in tu_amt:
                tu_amt[it.get("quarter_end")].append(z3.IntVal(amt))
                hq = _int(it.get("hours_q"))
                tu_hrs[it.get("quarter_end")].append(z3.IntVal(hq if hq is not None else 0))
    for m in MONTHS:
        tot = z3.Sum(fee_billed[m]) if fee_billed[m] else z3.IntVal(0)
        exp = MONTHLY_FEE if m <= asof_m else 0
        add("retainer fee billed exactly once per month due", tot == z3.IntVal(exp))
    for qe in QUARTERS:
        tot = z3.Sum(tu_amt[qe]) if tu_amt[qe] else z3.IntVal(0)
        toth = z3.Sum(tu_hrs[qe]) if tu_hrs[qe] else z3.IntVal(0)
        due = _d(qe) <= as_of
        exp_h = q_over[qe] if due else 0
        add("true-up billed equals quarter overage",
            z3.And(tot == z3.IntVal(exp_h * OVERAGE_RATE // 4), toth == z3.IntVal(exp_h)))

    # ---- recognition lines ----
    all_rec = led_rec + post_rec
    by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str) and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    def bucket(r, depth=0):
        src = r.get("source")
        if not isinstance(src, dict) or depth > 1:
            return None
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in MONTHS:
            return ("m", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTERS:
            return ("q", src.get("quarter_end"))
        if t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is not None and tgt is not r:
                tsrc = tgt.get("source")
                if isinstance(tsrc, dict) and tsrc.get("type") != "reversal":
                    return bucket(tgt, depth + 1)
        return None

    reversal_counts = {}
    for r in all_rec:
        src = r.get("source")
        if isinstance(src, dict) and src.get("type") == "reversal":
            k = src.get("reverses")
            if isinstance(k, str):
                reversal_counts[k] = reversal_counts.get(k, 0) + 1

    for r in post_rec:
        p = r.get("period")
        if not _period_ok(p):
            add("recognition period valid", z3.BoolVal(False))
            continue
        add("recognition posted in the as_of month", z3.BoolVal(p == asof_m))
        amt = _int(r.get("amount"))
        src = r.get("source")
        if amt is None or not isinstance(src, dict):
            add("recognition line well formed", z3.BoolVal(False))
            continue
        A = z3.IntVal(amt)
        t = src.get("type")
        if t not in ALLOWED_REC_TYPES:
            add("only retainer fee, true-up and reversal revenue allowed", z3.BoolVal(False))
            continue
        if t == "retainer_fee":
            m = src.get("month")
            if m not in MONTHS:
                add("retainer revenue month within term", z3.BoolVal(False))
                continue
            add("retainer revenue recognised in its own month", z3.BoolVal(p == m))
            add("retainer revenue line $7,000", A == z3.IntVal(MONTHLY_FEE))
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTERS:
                add("true-up revenue quarter valid", z3.BoolVal(False))
                continue
            add("true-up revenue recognised at quarter end", z3.BoolVal(p == qe[:7]))
            add("true-up revenue positive", A > 0)
        else:
            tid = src.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            reason = src.get("reason")
            if tgt is None or tgt is r:
                add("reversal references an existing line", z3.BoolVal(False))
                continue
            tsrc = tgt.get("source")
            tamt = _int(tgt.get("amount"))
            if not isinstance(tsrc, dict) or tsrc.get("type") == "reversal" or tamt is None:
                add("reversal targets an original line", z3.BoolVal(False))
                continue
            add("reversal negates the original amount", z3.And(A < 0, A == -z3.IntVal(tamt)))
            add("reversal has a reason", z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            add("line reversed at most once", z3.BoolVal(reversal_counts.get(tid, 0) <= 1))

    # ---- recognition totals ----
    rec_m = {m: [] for m in MONTHS}
    rec_q = {qe: [] for qe in QUARTERS}
    for r in all_rec:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        b = bucket(r)
        if b is None:
            continue
        if b[0] == "m":
            rec_m[b[1]].append(z3.IntVal(amt))
        else:
            rec_q[b[1]].append(z3.IntVal(amt))
    for m in MONTHS:
        tot = z3.Sum(rec_m[m]) if rec_m[m] else z3.IntVal(0)
        exp = MONTHLY_FEE if m <= asof_m else 0
        add("retainer revenue = $7,000 per elapsed month, none in advance", tot == z3.IntVal(exp))
    for qe in QUARTERS:
        tot = z3.Sum(rec_q[qe]) if rec_q[qe] else z3.IntVal(0)
        exp = q_over[qe] * OVERAGE_RATE // 4 if _d(qe) <= as_of else 0
        add("true-up revenue equals quarter overage", tot == z3.IntVal(exp))

    invariants = [(name, z3.And(exprs) if len(exprs) > 1 else exprs[0])
                  for name, exprs in conds.items()]
    if not invariants:
        invariants = [("no violations", z3.BoolVal(True))]
    return {"invariants": invariants, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could be evaluated", z3.BoolVal(False))], "unknown": []}
