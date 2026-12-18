import z3
import datetime
import calendar
import math
import itertools
import functools
import collections

# ---- Contract constants (Retainer Services Agreement, no change orders on record) ----
RETAINER_CENTS = 700000          # $7,000 per month
INCLUDED_Q = 160                 # 40 hours included, in quarter-hours
CARRY_CAP_Q = 160                # carried balance never exceeds 40 hours
RATE_CENTS_PER_HOUR = 17500      # $175 per hour, whole dollars
CENTS_PER_QHOUR = RATE_CENTS_PER_HOUR // 4   # 4375, exact

TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
MONTHS = [(2026, m) for m in range(4, 10)]
QEND_LIST = [datetime.date(2026, 6, 30), datetime.date(2026, 9, 30)]
QMONTHS = {
    datetime.date(2026, 6, 30): [(2026, 4), (2026, 5), (2026, 6)],
    datetime.date(2026, 9, 30): [(2026, 7), (2026, 8), (2026, 9)],
}
ALLOWED_COMPONENTS = {"retainer_fee", "true_up"}
ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}


def _d(s):
    if isinstance(s, str):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None
    return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _parse_period(s):
    if isinstance(s, str) and len(s) == 7 and s[4] == "-":
        try:
            d = datetime.date(int(s[:4]), int(s[5:7]), 1)
            return (d.year, d.month)
        except Exception:
            return None
    return None


def _eq(pairs):
    return z3.And([z3.IntVal(int(a)) == z3.IntVal(int(b)) for a, b in pairs])


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        as_of = datetime.date.min
    as_of_ym = (as_of.year, as_of.month)

    unknown = []

    # ---- Measured usage from timecards (quarter-hours, by work day) ----
    used = {m: 0 for m in MONTHS}
    pending = 0
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        st = tc.get("status")
        for idx, h in enumerate(hq[:7]):
            hv = _i(h)
            if hv is None:
                hv = 0
            d = ws + datetime.timedelta(days=idx)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            if st == "Approved":
                used[(d.year, d.month)] += hv
            elif st == "Submitted":
                pending += hv
    if pending > 0:
        unknown.append("Submitted billable timecards in the term are not yet approved; "
                       "the agreement does not say whether unapproved hours count as used "
                       "toward the quarterly overage, and no decision is recorded")

    # ---- Carry-forward simulation and overage per month ----
    over = {}
    carry = 0
    for m in MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        over[m] = max(0, u - avail)
        rem = max(0, avail - u)
        carry = min(CARRY_CAP_Q, rem)
    qover = {qe: sum(over[m] for m in QMONTHS[qe]) for qe in QEND_LIST}
    qended = {qe: qe <= as_of for qe in QEND_LIST}

    # ---- Collect billing events ----
    events = []
    for src in (ledger.get("billing_events") or [], post.get("billing_events") or []):
        for ev in src:
            events.append(ev)

    bad_bill = 0
    future_bad = 0
    ret_items = collections.defaultdict(list)   # (y,m) -> [(amount, evdate)]
    tu_items = collections.defaultdict(list)    # qe -> [(hours, rate, amount, evdate)]
    ev_ids = []
    for ev in events:
        if not isinstance(ev, dict):
            bad_bill += 1
            continue
        ev_ids.append(ev.get("id"))
        evd = _d(ev.get("date"))
        if evd is None or evd > as_of:
            future_bad += 1
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                bad_bill += 1
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad_bill += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                mo = _parse_period(it.get("month"))
                amt = _i(it.get("amount"))
                if mo is None or mo not in MONTHS or amt is None:
                    bad_bill += 1
                    if mo is not None:
                        ret_items[mo].append((0, evd))
                else:
                    ret_items[mo].append((amt, evd))
            elif comp == "true_up":
                qe = _d(it.get("quarter_end"))
                hours = _i(it.get("hours_q"))
                rate = _i(it.get("rate"))
                amount = _i(it.get("amount"))
                if qe not in QEND_LIST:
                    bad_bill += 1
                    continue
                tu_items[qe].append((hours, rate, amount, evd))
            else:
                bad_bill += 1

    # ---- Collect recognition lines ----
    lines = []
    for src in (ledger.get("recognition") or [], post.get("recognition") or []):
        for ln in src:
            lines.append(ln)

    line_ids = []
    line_by_id = {}
    for ln in lines:
        if isinstance(ln, dict):
            line_ids.append(ln.get("id"))
            if ln.get("id") is not None and ln.get("id") not in line_by_id:
                line_by_id[ln.get("id")] = ln

    def key_of(line):
        src = line.get("source") if isinstance(line.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            mo = _parse_period(src.get("month"))
            return ("ret", mo) if mo in MONTHS else None
        if t == "true_up":
            qe = _d(src.get("quarter_end"))
            return ("tu", qe) if qe in QEND_LIST else None
        return None

    net = collections.defaultdict(int)
    total = 0
    rec_bad = 0
    period_bad = 0
    for ln in lines:
        if not isinstance(ln, dict):
            rec_bad += 1
            continue
        amt = _i(ln.get("amount"))
        if amt is None:
            rec_bad += 1
            continue
        total += amt
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = src.get("type")
        per = _parse_period(ln.get("period"))
        if per is None or per > as_of_ym:
            future_bad += 1
        if t in ("retainer_fee", "true_up"):
            k = key_of(ln)
            if k is None:
                rec_bad += 1
                continue
            net[k] += amt
            if per is not None:
                if t == "retainer_fee" and per != k[1]:
                    period_bad += 1
                if t == "true_up" and per != QMONTHS[k[1]][-1]:
                    period_bad += 1
            else:
                period_bad += 1
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = line_by_id.get(tid)
            if tgt is None or tgt is ln:
                rec_bad += 1
                continue
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            if tsrc.get("type") not in ("retainer_fee", "true_up"):
                rec_bad += 1
                continue
            tamt = _i(tgt.get("amount"))
            if tamt is None or amt != -tamt:
                rec_bad += 1
            reason = src.get("reason")
            if not (isinstance(reason, str) and reason.strip()):
                rec_bad += 1
            tk = key_of(tgt)
            if tk is None:
                rec_bad += 1
            else:
                net[tk] += amt
        else:
            rec_bad += 1

    # ---- Duplicate ids ----
    all_ids = ev_ids + line_ids
    none_ids = sum(1 for x in all_ids if x is None)
    counts = collections.Counter(x for x in all_ids if x is not None)
    dup = sum(c - 1 for c in counts.values() if c > 1)

    invariants = []

    invariants.append(("billing_items_are_contract_charges",
                       _eq([(bad_bill, 0)])))
    invariants.append(("recognition_lines_allowed_and_valid",
                       _eq([(rec_bad, 0)])))
    invariants.append(("postings_not_future_dated",
                       _eq([(future_bad, 0)])))
    invariants.append(("recognition_period_matches_earning_month",
                       _eq([(period_bad, 0)])))
    invariants.append(("unique_ids_and_present",
                       _eq([(dup, 0), (none_ids, 0)])))

    # Retainer billing: one per term month, invoiced on the first day, once the month has started.
    for (y, m) in MONTHS:
        start = datetime.date(y, m, 1)
        exp = 1 if start <= as_of else 0
        items = ret_items.get((y, m), [])
        cnt = len(items)
        tot = sum(a for a, _ in items)
        bad_dates = sum(1 for _, d in items if d != start)
        invariants.append((f"retainer_billed_{y:04d}-{m:02d}",
                           _eq([(cnt, exp), (tot, exp * RETAINER_CENTS), (bad_dates, 0)])))

    # Retainer recognition: earned in its month, recognised once the month has ended.
    for (y, m) in MONTHS:
        end = datetime.date(y, m, calendar.monthrange(y, m)[1])
        exp = 1 if end <= as_of else 0
        invariants.append((f"retainer_recognized_{y:04d}-{m:02d}",
                           _eq([(net[("ret", (y, m))], exp * RETAINER_CENTS)])))

    # True-up billing and recognition per contract quarter.
    for qe in QEND_LIST:
        items = tu_items.get(qe, [])
        if qended[qe]:
            exp_h = qover[qe]
            exp_amt = exp_h * CENTS_PER_QHOUR
            hsum = sum(h for h, _, _, _ in items if h is not None)
            asum = sum(a for _, _, a, _ in items if a is not None)
            bad = 0
            for h, r, a, d in items:
                if h is None or r is None or a is None or d != qe:
                    bad += 1
                    continue
                if r != RATE_CENTS_PER_HOUR or a != h * CENTS_PER_QHOUR:
                    bad += 1
            invariants.append((f"true_up_billed_{qe.isoformat()}",
                               _eq([(hsum, exp_h), (asum, exp_amt), (bad, 0)])))
            invariants.append((f"true_up_recognized_{qe.isoformat()}",
                               _eq([(net[("tu", qe)], exp_amt)])))
        else:
            invariants.append((f"true_up_not_before_quarter_end_{qe.isoformat()}",
                               _eq([(len(items), 0), (net[("tu", qe)], 0)])))

    # Cumulative revenue cannot exceed what the contract can yield up to as_of.
    cap = 0
    for (y, m) in MONTHS:
        end = datetime.date(y, m, calendar.monthrange(y, m)[1])
        if end <= as_of:
            cap += RETAINER_CENTS
    for qe in QEND_LIST:
        if qended[qe]:
            cap += qover[qe] * CENTS_PER_QHOUR
    invariants.append(("recognition_within_contract_amount",
                       _le(total, cap)))

    return {"invariants": invariants, "unknown": unknown}
