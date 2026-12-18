import z3
import datetime
import calendar
from collections import defaultdict

# ---- Contract constants (Retainer Services Agreement, no Change Orders in the record) ----
RETAINER_FEE = 410000          # $4,100 per month, in cents
INCLUDED_Q = 80                # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 40               # carried-forward balance never exceeds 10 hours
RATE_CENTS_PER_HOUR = 21500    # $215 per hour, true-up rate
TERM_MONTHS = 18               # 2025-11 through 2027-04 inclusive
BASE = 2025 * 12 + 10          # month index of 2025-11 (idx = year*12 + month-1)
N_QUARTERS = 6                 # Contract Quarters: each three months from term start


def _month_str(rel):
    idx = BASE + rel
    return "%04d-%02d" % (idx // 12, idx % 12 + 1)


def _rel_of_month(s):
    if not isinstance(s, str):
        return None
    try:
        parts = s.split("-")
        if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
            return None
        y = int(parts[0])
        m = int(parts[1])
        if not 1 <= m <= 12:
            return None
        return y * 12 + (m - 1) - BASE
    except Exception:
        return None


def _quarter_end_info(k):
    """Return (quarter_end_date_string, quarter_end_month_string) for quarter k."""
    rel = 3 * k + 2
    idx = BASE + rel
    y, m = idx // 12, idx % 12 + 1
    last = calendar.monthrange(y, m)[1]
    return "%04d-%02d-%02d" % (y, m, last), _month_str(rel)


_QE_TO_K = {}
for _k in range(N_QUARTERS):
    _QE_TO_K[_quarter_end_info(_k)[0]] = _k


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _ivals(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _cnt(n):
    return z3.IntVal(n)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    unknown = []
    invariants = []

    # ---- as_of ----
    try:
        as_of = datetime.date.fromisoformat(action.get("as_of"))
    except Exception:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}
    r_asof = (as_of.year * 12 + as_of.month - 1) - BASE

    # ---- hours used: approved, billable timecards dated on or before as_of ----
    used = [0] * TERM_MONTHS
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            unknown.append("malformed timecard record")
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        try:
            ws = datetime.date.fromisoformat(tc.get("week_start"))
        except Exception:
            ws = None
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            unknown.append("approved timecard %s has unreadable dates or hours" % (tc.get("id"),))
            continue
        for i, h in enumerate(hq[:7]):
            hv = _int(h)
            if hv is None:
                unknown.append("approved timecard %s has unreadable hours" % (tc.get("id"),))
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of:
                continue
            rel = (d.year * 12 + d.month - 1) - BASE
            if 0 <= rel < TERM_MONTHS:
                used[rel] += hv

    # ---- retainer carry-forward and monthly overage ----
    over = [0] * TERM_MONTHS
    carry = 0
    for r in range(TERM_MONTHS):
        avail = INCLUDED_Q + carry
        u = used[r]
        over[r] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    qhours = []
    qamt = []
    for k in range(N_QUARTERS):
        h = sum(over[3 * k:3 * k + 3])
        qhours.append(h)
        qamt.append(h * RATE_CENTS_PER_HOUR // 4)

    def ret_due(r):
        return 0 <= r <= min(TERM_MONTHS - 1, r_asof)

    def tu_due(k):
        return 3 * k + 2 <= r_asof

    # ---- billing items ----
    bill_items = []
    for ev in (ledger.get("billing_events") or []) + (post.get("billing_events") or []):
        if not isinstance(ev, dict):
            bill_items.append(None)
            continue
        for it in ev.get("items") or []:
            bill_items.append(it)

    bad_bill = []
    ret_items = defaultdict(list)
    tu_items = defaultdict(list)
    for it in bill_items:
        if not isinstance(it, dict):
            bad_bill.append(it)
            continue
        if it.get("category") != "Miscellaneous Adjustment":
            bad_bill.append(it)
            continue
        comp = it.get("component")
        amt = _int(it.get("amount"))
        if comp == "retainer_fee":
            r = _rel_of_month(it.get("month"))
            if (r is None or not ret_due(r) or amt is None or amt != RETAINER_FEE):
                bad_bill.append(it)
                continue
            ret_items[r].append(amt)
        elif comp == "true_up":
            k = _QE_TO_K.get(it.get("quarter_end"))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            if (k is None or not tu_due(k) or hq is None or rate is None or amt is None
                    or rate != RATE_CENTS_PER_HOUR or amt != hq * RATE_CENTS_PER_HOUR // 4):
                bad_bill.append(it)
                continue
            tu_items[k].append((hq, amt))
        else:
            bad_bill.append(it)

    invariants.append(("billing limited to retainer fees and quarterly true-ups",
                       z3.BoolVal(len(bad_bill) == 0)))

    for r in range(TERM_MONTHS):
        ms = _month_str(r)
        vals = ret_items.get(r, [])
        if ret_due(r):
            expr = z3.And(_cnt(len(vals)) == z3.IntVal(1),
                          _ivals(vals) == z3.IntVal(RETAINER_FEE))
        else:
            expr = _cnt(len(vals)) == z3.IntVal(0)
        invariants.append(("retainer fee billed exactly once for %s" % ms, expr))

    for k in range(N_QUARTERS):
        qe, _ = _quarter_end_info(k)
        items = tu_items.get(k, [])
        cnt = _cnt(len(items))
        hsum = _ivals([h for h, _ in items])
        asum = _ivals([a for _, a in items])
        if tu_due(k):
            H = qhours[k]
            A = qamt[k]
            if H > 0:
                expr = z3.And(cnt == z3.IntVal(1), hsum == z3.IntVal(H), asum == z3.IntVal(A))
            else:
                expr = z3.And(cnt <= z3.IntVal(1), hsum == z3.IntVal(0), asum == z3.IntVal(0))
        else:
            expr = cnt == z3.IntVal(0)
        invariants.append(("quarterly true-up billed correctly for quarter ending %s" % qe, expr))

    # ---- recognition lines ----
    rec_lines = []
    for ln in (ledger.get("recognition") or []) + (post.get("recognition") or []):
        rec_lines.append(ln)
    byid = {}
    for ln in rec_lines:
        if isinstance(ln, dict) and "id" in ln:
            try:
                byid.setdefault(ln["id"], ln)
            except TypeError:
                pass

    def key_of(line):
        if not isinstance(line, dict):
            return None
        src = line.get("source")
        if not isinstance(src, dict):
            return None
        st = src.get("type")
        if st == "retainer_fee":
            r = _rel_of_month(src.get("month"))
            if r is None or not ret_due(r):
                return None
            return ("ret", r)
        if st == "true_up":
            k = _QE_TO_K.get(src.get("quarter_end"))
            if k is None or not tu_due(k):
                return None
            return ("tu", k)
        return None

    keyed = defaultdict(list)
    bad_rec = []
    reversed_targets = set()

    for ln in rec_lines:
        if not isinstance(ln, dict):
            bad_rec.append(ln)
            continue
        src = ln.get("source")
        if not isinstance(src, dict):
            bad_rec.append(ln)
            continue
        st = src.get("type")
        amt = _int(ln.get("amount"))
        per = ln.get("period")
        if st == "reversal":
            continue
        if amt is None:
            bad_rec.append(ln)
            continue
        if st == "retainer_fee":
            r = _rel_of_month(src.get("month"))
            if (r is None or not ret_due(r) or per != _month_str(r)
                    or amt != RETAINER_FEE):
                bad_rec.append(ln)
                continue
            keyed[("ret", r)].append(amt)
        elif st == "true_up":
            k = _QE_TO_K.get(src.get("quarter_end"))
            if k is None or not tu_due(k) or per != _quarter_end_info(k)[1] or amt <= 0:
                bad_rec.append(ln)
                continue
            keyed[("tu", k)].append(amt)
        else:
            bad_rec.append(ln)

    for ln in rec_lines:
        if not isinstance(ln, dict):
            continue
        src = ln.get("source")
        if not isinstance(src, dict) or src.get("type") != "reversal":
            continue
        amt = _int(ln.get("amount"))
        reason = src.get("reverses")
        tgt = None
        try:
            tgt = byid.get(reason)
        except TypeError:
            tgt = None
        if (amt is None or tgt is None or not isinstance(tgt, dict)
                or not isinstance(src.get("reason"), str) or not src.get("reason").strip()):
            bad_rec.append(ln)
            continue
        tsrc = tgt.get("source")
        tamt = _int(tgt.get("amount"))
        key = key_of(tgt)
        if (key is None or tamt is None or amt != -tamt
                or ln.get("period") != tgt.get("period")
                or reason in reversed_targets):
            bad_rec.append(ln)
            continue
        reversed_targets.add(reason)
        keyed[key].append(amt)

    invariants.append(("recognition limited to retainer, true-up and explicit reversals",
                       z3.BoolVal(len(bad_rec) == 0)))

    for r in range(TERM_MONTHS):
        vals = keyed.get(("ret", r), [])
        exp = RETAINER_FEE if ret_due(r) else 0
        invariants.append(("retainer revenue recognized correctly for %s" % _month_str(r),
                           _ivals(vals) == z3.IntVal(exp)))

    for k in range(N_QUARTERS):
        qe, qm = _quarter_end_info(k)
        vals = keyed.get(("tu", k), [])
        exp = qamt[k] if tu_due(k) else 0
        invariants.append(("true-up revenue recognized correctly for quarter ending %s" % qe,
                           _ivals(vals) == z3.IntVal(exp)))

    return {"invariants": invariants, "unknown": unknown}
