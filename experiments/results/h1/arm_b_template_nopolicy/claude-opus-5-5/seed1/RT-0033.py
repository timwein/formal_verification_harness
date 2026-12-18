import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Managed Analytics Support
# Provider: Meridian Ridge Solutions, LLC   Client: Coppermine Logistics, Inc.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 7, 1)
TERM_END = datetime.date(2026, 12, 31)
TERM_MONTHS = [(2026, 7), (2026, 8), (2026, 9), (2026, 10), (2026, 11), (2026, 12)]

BASE_FEE = 1200000            # $12,000 per month
BASE_INCLUDED_Q = 320         # 80 hours
CO1_EFFECTIVE = (2026, 11)    # Change Order No. 1 effective 2026-11-01
CO1_FEE = 1800000             # $18,000 per month
CO1_INCLUDED_Q = 480          # 120 hours
CARRY_CAP_Q = 80              # 20 hours maximum carried-forward balance
OVERAGE_RATE = 16000          # $160 per hour

# Contract Quarters: three months each from the start of the Term
QUARTERS = [
    (datetime.date(2026, 9, 30), [(2026, 7), (2026, 8), (2026, 9)]),
    (datetime.date(2026, 12, 31), [(2026, 10), (2026, 11), (2026, 12)]),
]
QUARTER_ENDS = {q[0].isoformat(): q for q in QUARTERS}


def _fee(m):
    return CO1_FEE if m >= CO1_EFFECTIVE else BASE_FEE


def _incl(m):
    return CO1_INCLUDED_Q if m >= CO1_EFFECTIVE else BASE_INCLUDED_Q


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _ym(s):
    try:
        s = str(s)
        if len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:])
        if 1 <= m <= 12:
            return (y, m)
    except Exception:
        pass
    return None


def _S(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


def _list(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    return v if isinstance(v, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = {}

    def add(name, cond):
        inv.setdefault(name, []).append(cond)

    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    if not isinstance(action, dict):
        action = {}
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_m = (as_of.year, as_of.month)
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    old_be = [e for e in _list(ledger, "billing_events") if isinstance(e, dict)]
    new_be = [e for e in _list(post, "billing_events") if isinstance(e, dict)]
    old_rt = [r for r in _list(ledger, "recognition") if isinstance(r, dict)]
    new_rt = [r for r in _list(post, "recognition") if isinstance(r, dict)]
    if len(old_be) != len(_list(ledger, "billing_events")) or len(new_be) != len(_list(post, "billing_events")):
        add("well-formed billing events", F)
    if len(old_rt) != len(_list(ledger, "recognition")) or len(new_rt) != len(_list(post, "recognition")):
        add("well-formed recognition lines", F)

    # ---------------- unique ids ----------------
    seen = set()
    for e in old_be + new_be:
        i = e.get("id")
        if i is None or i in seen:
            add("unique billing event ids", F)
        seen.add(i)
    seen = set()
    for r in old_rt + new_rt:
        i = r.get("id")
        if i is None or i in seen:
            add("unique recognition ids", F)
        seen.add(i)

    # ---------------- hours used per month ----------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[(d.year, d.month)] += h

    overage = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = _incl(m) + carry
        overage[m] = max(0, used[m] - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used[m]))
    q_over = {qe.isoformat(): sum(overage[m] for m in ms) for qe, ms in QUARTERS}

    # ---------------- billing events ----------------
    bill_fee = {m: [] for m in TERM_MONTHS}
    bill_tu_h = {k: [] for k in QUARTER_ENDS}
    bill_tu_a = {k: [] for k in QUARTER_ENDS}
    new_ids = set(id(e) for e in new_be)
    for e in old_be + new_be:
        is_new = id(e) in new_ids
        ed = _date(e.get("date"))
        if ed is None:
            add("billing event dates valid", F)
            continue
        if is_new and ed > as_of:
            add("no billing dated after as_of", F)
        items = e.get("items")
        if not isinstance(items, list):
            add("well-formed billing events", F)
            continue
        for it in items:
            if not isinstance(it, dict):
                add("well-formed billing events", F)
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                add("only retainer fee and true-up billing allowed", F)
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if amt is None:
                add("billing amounts are integers", F)
                continue
            if comp == "retainer_fee":
                m = _ym(it.get("month"))
                if m not in bill_fee:
                    add("retainer fee month within term", F)
                    continue
                if ed != datetime.date(m[0], m[1], 1):
                    add("retainer fee invoiced on first day of month", F)
                add("retainer fee item amount matches monthly fee",
                    z3.Or(z3.IntVal(amt) == z3.IntVal(_fee(m)),
                          z3.IntVal(amt) == z3.IntVal(-_fee(m))))
                bill_fee[m].append(amt)
            elif comp == "true_up":
                qe = str(it.get("quarter_end"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                if qe not in QUARTER_ENDS:
                    add("true-up quarter_end is a contract quarter end", F)
                    continue
                if hq is None or rate is None:
                    add("true-up item well-formed", F)
                    continue
                if ed != QUARTER_ENDS[qe][0]:
                    add("true-up invoiced on last day of quarter", F)
                add("true-up rate is $160/hour", z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE))
                add("true-up amount equals hours x rate",
                    z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                bill_tu_h[qe].append(hq)
                bill_tu_a[qe].append(amt)
            else:
                add("only retainer fee and true-up billing allowed", F)

    # ---------------- recognition ----------------
    all_rt = old_rt + new_rt
    new_rids = set(id(r) for r in new_rt)
    by_id = {}
    for r in all_rt:
        if r.get("id") is not None and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    def key_of(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        per = _ym(r.get("period"))
        if t == "retainer_fee":
            m = _ym(src.get("month"))
            if m not in used:
                return None, "retainer fee recognition month within term"
            if per != m:
                return None, "retainer fee recognised in its own month"
            return ("fee", m), None
        if t == "true_up":
            qe = str(src.get("quarter_end"))
            if qe not in QUARTER_ENDS:
                return None, "true-up recognition quarter is a contract quarter"
            qd = QUARTER_ENDS[qe][0]
            if per != (qd.year, qd.month):
                return None, "true-up recognised in quarter-end month"
            return ("tu", qe), None
        return None, "only retainer fee, true-up and reversal recognition allowed"

    rec_fee = {m: [] for m in TERM_MONTHS}
    rec_tu = {k: [] for k in QUARTER_ENDS}
    reversed_count = {}
    for r in all_rt:
        is_new = id(r) in new_rids
        amt = _int(r.get("amount"))
        per = _ym(r.get("period"))
        if amt is None or per is None:
            add("well-formed recognition lines", F)
            continue
        if is_new and per > as_of_m:
            add("no recognition in a future period", F)
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None or not isinstance(tgt.get("source"), dict) \
                    or tgt.get("source", {}).get("type") == "reversal":
                add("reversal references a valid earlier line", F)
                continue
            if not str(src.get("reason") or "").strip():
                add("reversal has a reason", F)
            tamt = _int(tgt.get("amount"))
            if tamt is None:
                add("reversal references a valid earlier line", F)
                continue
            add("reversal amount negates reversed line", z3.IntVal(amt) == z3.IntVal(-tamt))
            reversed_count[tgt.get("id")] = reversed_count.get(tgt.get("id"), 0) + 1
            k, err = key_of(tgt)
            if k is None:
                continue
        else:
            k, err = key_of(r)
            if k is None:
                add(err, F)
                continue
            add("recognition amounts are non-negative", z3.IntVal(amt) >= 0)
        if k[0] == "fee":
            rec_fee[k[1]].append(amt)
        else:
            rec_tu[k[1]].append(amt)
    for rid, c in reversed_count.items():
        add("line reversed at most once", z3.IntVal(c) <= 1)

    # ---------------- completeness and no over-billing ----------------
    for m in TERM_MONTHS:
        started = datetime.date(m[0], m[1], 1) <= as_of
        target = _fee(m) if started else 0
        add("retainer fee billed exactly once per month", _S(bill_fee[m]) == z3.IntVal(target))
        add("retainer fee recognised exactly once per month", _S(rec_fee[m]) == z3.IntVal(target))

    for qe, (qd, ms) in QUARTER_ENDS.items():
        ended = qd <= as_of
        hrs = q_over[qe] if ended else 0
        amt = hrs * OVERAGE_RATE // 4
        add("true-up overage hours billed correctly", _S(bill_tu_h[qe]) == z3.IntVal(hrs))
        add("true-up overage amount billed correctly", _S(bill_tu_a[qe]) == z3.IntVal(amt))
        add("true-up overage recognised correctly", _S(rec_tu[qe]) == z3.IntVal(amt))

    invariants = []
    for name, conds in inv.items():
        invariants.append((name, z3.And(*conds) if conds else T))
    if not invariants:
        invariants.append(("no-op", T))
    return {"invariants": invariants, "unknown": []}
