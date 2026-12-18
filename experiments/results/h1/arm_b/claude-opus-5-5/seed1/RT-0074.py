import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Sablewood Analytics, Inc. /
# Tidewater Plains Credit Union, "Platform Administration Services",
# Agreement Date 2025-07-17. No change orders are recorded.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Tidewater Plains Credit Union"
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
TERM_MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11",
               "2025-12", "2026-01", "2026-02"]
MONTHLY_FEE = 460000            # $4,600.00 in cents
INCLUDED_Q_PER_MONTH = 80       # 20 hours, in quarter-hours
CARRY_CAP_Q = 80                # carried-forward balance never exceeds 20 hours
OVERAGE_RATE = 26500            # $265 per hour, in cents
# Contract Quarters: (last day, months in the quarter). The last one is shorter.
QUARTERS = [
    ("2025-10-31", ["2025-08", "2025-09", "2025-10"]),
    ("2025-01-31".replace("2025-01", "2026-01"), ["2025-11", "2025-12", "2026-01"]),
    ("2026-02-28", ["2026-02"]),
]
CAT_MISC = "Miscellaneous Adjustment"
COMP_RETAINER = "retainer_fee"
COMP_TRUE_UP = "true_up"


def _pdate(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _gi(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _mi(s):
    """'YYYY-MM' -> month index, or None."""
    try:
        s = str(s)
        if len(s) != 7 or s[4] != "-":
            return None
        y = int(s[:4])
        m = int(s[5:7])
        if m < 1 or m > 12:
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _lst(x):
    return x if isinstance(x, list) else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = {}
    order = []

    def add(name, expr):
        if isinstance(expr, bool):
            expr = z3.BoolVal(expr)
        if name not in inv:
            inv[name] = []
            order.append(name)
        inv[name].append(expr)

    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    IV = z3.IntVal

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    # ---------------- as_of ----------------
    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", F)
        as_of = datetime.date(1900, 1, 1)
    else:
        add("action as_of is a valid date", T)
    asof_ord = as_of.toordinal()
    asof_mi = as_of.year * 12 + (as_of.month - 1)

    # ---------------- post / ledger structure ----------------
    post = action.get("post")
    if not isinstance(post, dict):
        add("posting is well-formed", F)
        post = {}
    led_be = _lst(ledger.get("billing_events")) or []
    led_rt = _lst(ledger.get("recognition")) or []
    p_be = post.get("billing_events", [])
    p_rt = post.get("recognition", [])
    if _lst(p_be) is None:
        add("posting is well-formed", F)
        p_be = []
    if _lst(p_rt) is None:
        add("posting is well-formed", F)
        p_rt = []
    add("posting is well-formed", T)

    # ---------------- hours used (approved, billable, dated <= as_of) -------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in (_lst(history.get("timecards")) or []):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        key = tid if isinstance(tid, str) else id(tc)
        if key in seen_tc:
            continue
        seen_tc.add(key)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = _lst(tc.get("hours_q"))
        if ws is None or hq is None:
            continue
        for i, h in enumerate(hq[:7]):
            h = _gi(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            mk = d.strftime("%Y-%m")
            if mk in used:
                used[mk] += h

    # ---------------- quarterly overage (Z3 expressions) ----------------
    qinfo = {}
    carry = IV(0)
    for qe, months in QUARTERS:
        u = IV(sum(used[m] for m in months))
        avail = IV(INCLUDED_Q_PER_MONTH * len(months)) + carry
        over = z3.If(u > avail, u - avail, IV(0))
        left = avail - u
        carry = z3.If(left > IV(CARRY_CAP_Q), IV(CARRY_CAP_Q),
                      z3.If(left > IV(0), left, IV(0)))
        qd = _pdate(qe)
        ended = qd.toordinal() <= asof_ord
        # amount = hours_q * rate / 4 ; 26500/4 = 6625 exactly
        qinfo[qe] = {"over": over, "ended": ended, "ord": qd.toordinal(),
                     "pmi": qd.year * 12 + (qd.month - 1),
                     "amount": over * IV(OVERAGE_RATE // 4)}

    # ---------------- billing events ----------------
    all_be = [(e, False) for e in led_be] + [(e, True) for e in p_be]
    be_ids = {}
    ret_bill_count = {m: 0 for m in TERM_MONTHS}
    tu_bill_count = {qe: 0 for qe, _ in QUARTERS}
    tu_bill_sum = {qe: 0 for qe, _ in QUARTERS}

    for e, is_new in all_be:
        if not isinstance(e, dict):
            add("billing events are well-formed", F)
            continue
        eid = e.get("id")
        if not isinstance(eid, str) or not eid:
            add("billing events are well-formed", F)
        else:
            be_ids[eid] = be_ids.get(eid, 0) + 1
        ed = _pdate(e.get("date"))
        if ed is None:
            add("billing events are well-formed", F)
            edo = 0
        else:
            edo = ed.toordinal()
        if is_new:
            add("billing dated on or before as_of", IV(edo) <= IV(asof_ord))
        items = _lst(e.get("items"))
        if not items:
            add("billing events are well-formed", F)
            continue
        for it in items:
            if not isinstance(it, dict):
                add("only retainer fee and true-up may be billed", F)
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = _gi(it.get("amount"))
            if cat == CAT_MISC and comp == COMP_RETAINER:
                m = it.get("month")
                if m not in TERM_MONTHS:
                    add("retainer billed only for months of the Term", F)
                    continue
                first = _pdate(m + "-01").toordinal()
                add("retainer billing amount is $4,600",
                    F if amt is None else IV(amt) == IV(MONTHLY_FEE))
                add("retainer invoiced on first day of its month",
                    IV(edo) == IV(first))
                add("retainer not billed in advance",
                    IV(_mi(m)) <= IV(asof_mi))
                ret_bill_count[m] += 1
            elif cat == CAT_MISC and comp == COMP_TRUE_UP:
                qe = it.get("quarter_end")
                if qe not in qinfo:
                    add("true-up billed only for a Contract Quarter end", F)
                    continue
                q = qinfo[qe]
                hrs = _gi(it.get("hours_q"))
                rate = _gi(it.get("rate"))
                add("true-up invoiced on the quarter's last day",
                    IV(edo) == IV(q["ord"]))
                add("true-up not billed before quarter end",
                    IV(q["ord"]) <= IV(asof_ord))
                add("true-up rate is $265 per hour",
                    F if rate is None else IV(rate) == IV(OVERAGE_RATE))
                add("true-up hours equal quarterly overage",
                    F if hrs is None else IV(hrs) == q["over"])
                add("true-up amount equals hours times rate",
                    F if (hrs is None or rate is None or amt is None)
                    else IV(amt) * IV(4) == IV(hrs) * IV(rate))
                tu_bill_count[qe] += 1
                if amt is not None:
                    tu_bill_sum[qe] += amt
            else:
                add("only retainer fee and true-up may be billed", F)

    for eid, c in be_ids.items():
        add("billing event ids are unique", IV(c) <= IV(1))

    for m in TERM_MONTHS:
        c = IV(ret_bill_count[m])
        if _mi(m) <= asof_mi:
            add("each month's retainer billed exactly once", c == IV(1))
        else:
            add("no retainer billed for future months", c == IV(0))

    for qe, _ in QUARTERS:
        q = qinfo[qe]
        add("at most one true-up per quarter", IV(tu_bill_count[qe]) <= IV(1))
        expected = q["amount"] if q["ended"] else IV(0)
        add("true-up billed equals quarterly overage",
            IV(tu_bill_sum[qe]) == expected)

    # ---------------- recognition ----------------
    all_rt = [(r, False) for r in led_rt] + [(r, True) for r in p_rt]
    rt_ids = {}
    idmap = {}
    for r, _ in all_rt:
        if isinstance(r, dict):
            rid = r.get("id")
            if isinstance(rid, str) and rid:
                rt_ids[rid] = rt_ids.get(rid, 0) + 1
                if rid not in idmap:
                    idmap[rid] = r

    def _bucket(r):
        """Return (kind, key) for a non-reversal line, or None."""
        src = r.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == COMP_RETAINER and src.get("month") in TERM_MONTHS:
            return ("m", src.get("month"))
        if t == COMP_TRUE_UP and src.get("quarter_end") in qinfo:
            return ("q", src.get("quarter_end"))
        return None

    net_m = {m: 0 for m in TERM_MONTHS}
    net_q = {qe: 0 for qe, _ in QUARTERS}
    rev_count = {}

    for r, is_new in all_rt:
        if not isinstance(r, dict):
            add("recognition lines are well-formed", F)
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not rid:
            add("recognition lines are well-formed", F)
        pm = _mi(r.get("period"))
        if pm is None:
            add("recognition lines are well-formed", F)
            pm = 10 ** 6
        add("revenue not recognised after as_of month", IV(pm) <= IV(asof_mi))
        amt = _gi(r.get("amount"))
        if amt is None:
            add("recognition lines are well-formed", F)
            continue
        src = r.get("source")
        typ = src.get("type") if isinstance(src, dict) else None
        if typ == COMP_RETAINER:
            m = src.get("month")
            if m not in TERM_MONTHS:
                add("retainer revenue only for months of the Term", F)
                continue
            add("retainer earned in its own month", IV(pm) == IV(_mi(m)))
            add("retainer revenue line is $4,600", IV(amt) == IV(MONTHLY_FEE))
            net_m[m] += amt
        elif typ == COMP_TRUE_UP:
            qe = src.get("quarter_end")
            if qe not in qinfo:
                add("true-up revenue only for a Contract Quarter end", F)
                continue
            q = qinfo[qe]
            add("true-up earned in the quarter's final month",
                IV(pm) == IV(q["pmi"]))
            add("true-up not recognised before quarter end",
                IV(q["ord"]) <= IV(asof_ord))
            add("true-up revenue equals quarterly overage",
                IV(amt) == q["amount"])
            net_q[qe] += amt
        elif typ == "reversal":
            tgt = src.get("reverses")
            reason = src.get("reason")
            target = idmap.get(tgt) if isinstance(tgt, str) else None
            if target is None or tgt == rid:
                add("reversal references an existing line", F)
                continue
            tsrc = target.get("source")
            ttyp = tsrc.get("type") if isinstance(tsrc, dict) else None
            tamt = _gi(target.get("amount"))
            tpm = _mi(target.get("period"))
            b = _bucket(target)
            if ttyp == "reversal" or tamt is None or b is None:
                add("reversal references an existing line", F)
                continue
            add("reversal is negative and undoes the full line",
                z3.And(IV(amt) < IV(0), IV(amt) == -IV(tamt)))
            add("reversal states a reason",
                isinstance(reason, str) and reason.strip() != "")
            add("reversal not dated before the reversed line",
                F if tpm is None else IV(pm) >= IV(tpm))
            rev_count[tgt] = rev_count.get(tgt, 0) + 1
            if b[0] == "m":
                net_m[b[1]] += amt
            else:
                net_q[b[1]] += amt
        else:
            add("only retainer, true-up and reversal revenue allowed", F)

    for rid, c in rt_ids.items():
        add("recognition line ids are unique", IV(c) <= IV(1))
    for tgt, c in rev_count.items():
        add("a line is reversed at most once", IV(c) <= IV(1))

    for m in TERM_MONTHS:
        if _mi(m) <= asof_mi:
            add("each month's retainer revenue recognised exactly once",
                IV(net_m[m]) == IV(MONTHLY_FEE))
        else:
            add("no retainer revenue for future months", IV(net_m[m]) == IV(0))

    for qe, _ in QUARTERS:
        q = qinfo[qe]
        expected = q["amount"] if q["ended"] else IV(0)
        add("net true-up revenue equals quarterly overage",
            IV(net_q[qe]) == expected)

    invariants = [(n, z3.And(T, *inv[n])) for n in order]
    return {"invariants": invariants, "unknown": []}
