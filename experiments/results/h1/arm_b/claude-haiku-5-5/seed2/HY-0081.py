import z3
import datetime
import calendar
import functools

FIXED_FEE = 4300000  # cents
MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
HOLDBACK = 215000
TERM_START = "2025-10-20"
TERM_END = "2026-09-21"
SUPPORT_START = "2026-03-23"
RATES = {
    "Engagement Manager": 29500,
    "Solution Architect": 24500,
    "Developer": 20000,
    "Consultant": 17500,
    "QA Analyst": 14500,
}
NTE_BASE = 53500000
NTE_CO1 = 76600000
CO1_EFFECTIVE = "2026-06-19"
ALLOWED_ADJ_COMPONENTS = {"holdback_release"}
ALLOWED_SOURCES = {"milestone", "holdback", "timecard", "reversal"}


def _ord(s):
    try:
        return datetime.date.fromisoformat(str(s)).toordinal()
    except Exception:
        return None


def _zsum(xs):
    return functools.reduce(lambda a, b: a + b, xs, z3.IntVal(0))


def check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    malformed = []

    B = z3.BoolVal
    I = z3.IntVal

    def conj(xs):
        return z3.And(list(xs) + [B(True)])

    def disj(xs):
        return z3.Or(list(xs) + [B(False)])

    def dicts(seq, where):
        out = []
        if seq is None:
            return out
        if not isinstance(seq, list):
            malformed.append(where)
            return out
        for x in seq:
            if isinstance(x, dict):
                out.append(x)
            else:
                malformed.append(where)
        return out

    def num(x, where):
        if isinstance(x, bool) or not isinstance(x, int):
            malformed.append(where)
            return 0
        return x

    def date_ord(x, where):
        d = _ord(x)
        if d is None:
            malformed.append(where)
            return 0
        return d

    as_of_s = action.get("as_of")
    A = _ord(as_of_s)
    if A is None:
        return {"invariants": [("as_of is a valid date", B(False))], "unknown": []}

    SUP = _ord(SUPPORT_START)
    TS = _ord(TERM_START)
    TE = _ord(TERM_END)
    CO1 = _ord(CO1_EFFECTIVE)
    cap = NTE_CO1 if A >= CO1 else NTE_BASE

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    led_be = dicts(ledger.get("billing_events"), "ledger billing events")
    post_be = dicts(post.get("billing_events"), "post billing events")
    led_rc = dicts(ledger.get("recognition"), "ledger recognition")
    post_rc = dicts(post.get("recognition"), "post recognition")
    all_be = led_be + post_be
    all_rc = led_rc + post_rc

    tcs = {}
    for t in dicts(history.get("timecards"), "timecards"):
        tid = t.get("id")
        if isinstance(tid, str):
            tcs[tid] = t
    assignments = {}
    for a in dicts(history.get("assignments"), "assignments"):
        aid = a.get("id")
        if isinstance(aid, str):
            assignments[aid] = a

    appr = {}
    for a in dicts(history.get("approvals"), "approvals"):
        m = a.get("milestone")
        d = _ord(a.get("actual_date"))
        if d is not None and d <= A and isinstance(m, str):
            appr[m] = min(appr.get(m, d), d)
    final_accepted = all(m in appr for m in MILESTONES)

    def hours_in(tc, lo, hi):
        wk = _ord(tc.get("week_start"))
        hq = tc.get("hours_q")
        if wk is None or not isinstance(hq, list):
            return 0
        tot = 0
        for i, h in enumerate(hq):
            if isinstance(h, bool) or not isinstance(h, int):
                continue
            day = wk + i
            if day < SUP or day > A:
                continue
            if lo is not None and day < lo:
                continue
            if hi is not None and day > hi:
                continue
            tot += h
        return tot

    inv = []

    def add(name, expr):
        inv.append((name, expr))

    # ---- structural / timing ----
    d_as = datetime.date.fromordinal(A)
    add("as_of is a month end",
        B(d_as.day == calendar.monthrange(d_as.year, d_as.month)[1]))
    add("as_of within contract term", B(TS <= A <= TE))
    add("posted billing events dated as_of",
        B(all(_ord(e.get("date")) == A for e in post_be)))
    add("billing events not dated after as_of",
        B(all((_ord(e.get("date")) or 0) <= A for e in all_be)))
    period = str(as_of_s)[:7]
    add("posted recognition lines in as_of month",
        B(all(r.get("period") == period for r in post_rc)))
    ids_b = [repr(e.get("id")) for e in all_be]
    add("billing event ids unique", B(len(ids_b) == len(set(ids_b))))
    ids_r = [repr(r.get("id")) for r in all_rc]
    add("recognition line ids unique", B(len(ids_r) == len(set(ids_r))))
    add("records well formed", B(len(malformed) == 0))

    # ---- allowed kinds ----
    bill_items = []
    for e in all_be:
        for it in dicts(e.get("items"), "billing items"):
            bill_items.append((e, it))

    def item_allowed(it):
        c = it.get("category")
        if c == "Timecard":
            return True
        if c == "Milestone":
            return it.get("milestone") in MILESTONES
        if c == "Miscellaneous Adjustment":
            return it.get("component") in ALLOWED_ADJ_COMPONENTS
        return False

    add("billing item kinds allowed by contract",
        B(all(item_allowed(it) for _, it in bill_items)))

    def src_of(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    add("recognition source kinds allowed",
        B(all(src_of(r).get("type") in ALLOWED_SOURCES for r in all_rc)))

    # ---- milestones ----
    for m, amt_c in MILESTONES.items():
        bill_m = [num(it.get("amount"), "milestone amount") for _, it in bill_items
                  if it.get("category") == "Milestone" and it.get("milestone") == m]
        add(f"milestone {m} billed once at contract amount",
            conj([B(len(bill_m) <= 1)] + [I(a) == I(amt_c) for a in bill_m]))
        add(f"milestone {m} billed only after written acceptance by as_of",
            disj([B(len(bill_m) == 0), B(m in appr)]))
        rec_m = [num(r.get("amount"), "milestone rec amount") for r in all_rc
                 if src_of(r).get("type") == "milestone" and src_of(r).get("milestone") == m]
        add(f"milestone {m} recognised once at contract amount only after acceptance",
            conj([B(len(rec_m) <= 1)] + [I(a) == I(amt_c) for a in rec_m]
                 + [disj([B(len(rec_m) == 0), B(m in appr)])]))

    # ---- holdback ----
    hb_bill = [num(it.get("amount"), "holdback amount") for _, it in bill_items
               if it.get("category") == "Miscellaneous Adjustment"
               and it.get("component") == "holdback_release"]
    add("holdback billed once at contract amount only on final acceptance",
        conj([B(len(hb_bill) <= 1)] + [I(a) == I(HOLDBACK) for a in hb_bill]
             + [disj([B(len(hb_bill) == 0), B(final_accepted)])]))
    hb_rec = [num(r.get("amount"), "holdback rec amount") for r in all_rc
              if src_of(r).get("type") == "holdback"]
    add("holdback recognised once at contract amount only on final acceptance",
        conj([B(len(hb_rec) <= 1)] + [I(a) == I(HOLDBACK) for a in hb_rec]
             + [disj([B(len(hb_rec) == 0), B(final_accepted)])]))

    # ---- timecard billing ----
    tc_items = [(e, it) for e, it in bill_items if it.get("category") == "Timecard"]
    status_exprs, rate_exprs, amount_exprs, hours_exprs, date_exprs = [], [], [], [], []
    overlap_exprs = []
    range_info = {}
    billed_hours = {}
    billed_amounts_all = []
    for k, (e, it) in enumerate(tc_items):
        tid = it.get("timecard")
        tc = tcs.get(tid) if isinstance(tid, str) else None
        hq = num(it.get("hours_q"), "timecard hours")
        rate_v = num(it.get("rate"), "timecard rate")
        amt = num(it.get("amount"), "timecard amount")
        lo = date_ord(it.get("work_from"), "work_from")
        hi = date_ord(it.get("work_to"), "work_to")
        range_info.setdefault(tid, []).append((lo, hi))
        billed_hours[tid] = billed_hours.get(tid, 0) + hq
        billed_amounts_all.append(I(amt))
        date_exprs.append(B(lo <= hi <= A))
        if tc is None:
            status_exprs.append(B(False))
            rate_exprs.append(B(False))
            hours_exprs.append(B(False))
            amount_exprs.append(I(hq) * I(rate_v) == I(4) * I(amt))
            continue
        wk = _ord(tc.get("week_start"))
        role = assignments.get(tc.get("assignment"), {}).get("role") \
            if isinstance(assignments.get(tc.get("assignment")), dict) else None
        rate_exp = RATES.get(role)
        status_exprs.append(B(tc.get("status") == "Approved" and tc.get("billable") is True
                              and wk is not None and wk <= A))
        rate_exprs.append(B(False) if rate_exp is None else I(rate_v) == I(rate_exp))
        amount_exprs.append(I(hq) * I(rate_v) == I(4) * I(amt))
        hours_exprs.append(I(hq) == I(hours_in(tc, lo, hi)))

    add("timecard items reference approved billable timecards dated by as_of",
        conj(status_exprs))
    add("timecard items billed at role rate", conj(rate_exprs))
    add("timecard item amount equals hours x rate / 4", conj(amount_exprs))
    add("timecard items bill exactly the support-phase hours in their range",
        conj(hours_exprs))
    add("timecard item work ranges valid and not after as_of", conj(date_exprs))

    for tid, rngs in range_info.items():
        for i in range(len(rngs)):
            for j in range(i + 1, len(rngs)):
                li, hi_ = rngs[i]
                lj, hj = rngs[j]
                overlap_exprs.append(B(hi_ < lj or hj < li))
    add("timecard work ranges do not double-bill any day", conj(overlap_exprs))

    # completeness: all approved billable support hours through as_of invoiced
    included = []
    total_expected_amt = 0
    for tid, tc in tcs.items():
        wk = _ord(tc.get("week_start"))
        if tc.get("status") == "Approved" and tc.get("billable") is True \
                and wk is not None and wk <= A:
            exp_h = hours_in(tc, None, None)
            role = assignments.get(tc.get("assignment"), {}).get("role") \
                if isinstance(assignments.get(tc.get("assignment")), dict) else None
            rate_exp = RATES.get(role, 0)
            total_expected_amt += exp_h * rate_exp // 4
            included.append((tid, exp_h))
    over_cap = total_expected_amt > cap
    comp_exprs = []
    for tid, exp_h in included:
        comp_exprs.append(disj([I(billed_hours.get(tid, 0)) == I(exp_h), B(over_cap)]))
    add("approved billable support hours through as_of are invoiced (unless NTE binds)",
        conj(comp_exprs))

    add("hourly fees within not-to-exceed amount in force at as_of",
        _zsum(billed_amounts_all) <= I(cap))

    # ---- timecard recognition ----
    event_ids = set(e.get("id") for e in all_be if isinstance(e.get("id"), str))
    tc_rec_exprs = []
    for e in all_be:
        evid = e.get("id")
        evitems = [it for it in dicts(e.get("items"), "items") if it.get("category") == "Timecard"]
        if not evitems:
            continue
        ev_amt = sum(num(it.get("amount"), "amount") for it in evitems)
        lines = [r for r in all_rc if src_of(r).get("type") == "timecard"
                 and src_of(r).get("billing_event") == evid]
        exprs = [B(len(lines) == 1)]
        for r in lines:
            exprs.append(I(num(r.get("amount"), "rec amount")) == I(ev_amt))
        tc_rec_exprs.append(conj(exprs))
    add("each invoiced timecard billing recognised once at invoiced amount",
        conj(tc_rec_exprs))
    ref_exprs = []
    for r in all_rc:
        if src_of(r).get("type") == "timecard":
            ref_exprs.append(B(src_of(r).get("billing_event") in event_ids))
    add("timecard recognition references existing billing event", conj(ref_exprs))

    # ---- recognition sign and reversals ----
    pos_exprs = []
    rev_exprs = []
    for r in all_rc:
        s = src_of(r)
        amt = num(r.get("amount"), "rec amount")
        if s.get("type") != "reversal":
            pos_exprs.append(I(amt) > I(0))
        else:
            tgt_id = s.get("reverses")
            tgt = None
            for t in all_rc:
                if t.get("id") == tgt_id and t is not r:
                    tgt = t
                    break
            reason = s.get("reason")
            n_rev = sum(1 for x in all_rc if src_of(x).get("type") == "reversal"
                        and src_of(x).get("reverses") == tgt_id)
            if tgt is None:
                rev_exprs.append(B(False))
            else:
                tamt = num(tgt.get("amount"), "target amount")
                rev_exprs.append(conj([
                    I(amt) == I(-tamt),
                    B(isinstance(reason, str) and len(reason.strip()) > 0),
                    B(src_of(tgt).get("type") != "reversal"),
                    B(n_rev == 1),
                ]))
    add("non-reversal recognition amounts are positive", conj(pos_exprs))
    add("reversals explicit, supported and match a single reversed line", conj(rev_exprs))

    # ---- transaction price ----
    all_rec_amounts = [I(num(r.get("amount"), "rec amount")) for r in all_rc]
    add("cumulative recognised revenue within transaction price",
        _zsum(all_rec_amounts) <= I(FIXED_FEE + cap))

    return {"invariants": inv, "unknown": []}
