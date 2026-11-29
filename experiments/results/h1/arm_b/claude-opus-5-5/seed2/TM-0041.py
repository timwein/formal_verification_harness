import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Time and Materials), Reporting and Analytics Uplift
# Alder & Finch Consulting, LLP  /  Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
PROVIDER = "Alder & Finch Consulting, LLP"
CLIENT = "Marlowe & Tate Retail Group, Inc."
AGREEMENT_DATE = datetime.date(2025, 12, 8)
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)

BASE_RATES = {                      # cents per hour
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}
NTE_CENTS = 45400000                # $454,000 for hourly services

# Change Order No. 1: signed 2026-05-04, effective 2026-05-13
CO1_EFFECTIVE = datetime.date(2026, 5, 13)
CO1_ROLE = "Engagement Manager"
CO1_RATE = 31500

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}


def _pd(s):
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def _gi(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _rate(role, d):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == CO1_ROLE and d is not None and d >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _is_month_end(d):
    return d is not None and (d + datetime.timedelta(days=1)).day == 1


T = z3.BoolVal(True)
F = z3.BoolVal(False)
I = z3.IntVal


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        history = _dict(history)
        ledger = _dict(ledger)
        action = _dict(action)
        post = _dict(action.get("post"))
        as_of = _pd(action.get("as_of"))
        as_of_ok = as_of is not None
        as_of_month = as_of.strftime("%Y-%m") if as_of_ok else None

        old_bes = [b for b in _list(ledger.get("billing_events")) if isinstance(b, dict)]
        new_bes = [b for b in _list(post.get("billing_events")) if isinstance(b, dict)]
        old_rec = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
        new_rec = [r for r in _list(post.get("recognition")) if isinstance(r, dict)]
        bad_shape = (len(new_bes) != len(_list(post.get("billing_events"))) or
                     len(new_rec) != len(_list(post.get("recognition"))))
        inv.append(("post records well formed", z3.BoolVal(not bad_shape)))

        # ---------------- history: assignments, timecards ----------------
        assigns = {}
        for a in _list(history.get("assignments")):
            if isinstance(a, dict) and a.get("id") is not None and a.get("id") not in assigns:
                assigns[a.get("id")] = a
        tcs = {}
        for t in _list(history.get("timecards")):
            if isinstance(t, dict) and t.get("id") is not None and t.get("id") not in tcs:
                tcs[t.get("id")] = t

        # eligible quarter-hours per timecard per day, with rate
        elig = {}   # tc_id -> {date: (q, rate)}
        tc_week = {}
        for tid, t in tcs.items():
            ws = _pd(t.get("week_start"))
            if ws is None:
                continue
            tc_week[tid] = ws
            if not as_of_ok or ws > as_of:
                continue
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            a = assigns.get(t.get("assignment"))
            if a is None:
                continue
            role = a.get("role")
            hq = _list(t.get("hours_q"))
            days = {}
            for i in range(min(7, len(hq))):
                q = _gi(hq[i])
                if q is None or q <= 0:
                    continue
                d = ws + datetime.timedelta(days=i)
                if d < TERM_START or d > TERM_END or d > as_of:
                    continue
                r = _rate(role, d)
                if r is None:
                    continue
                days[d] = (q, r)
            elig[tid] = days

        # ---------------- billing events ----------------
        old_ids = [b.get("id") for b in old_bes]
        new_ids = [b.get("id") for b in new_bes]
        uniq = (all(i is not None for i in new_ids) and len(set(new_ids)) == len(new_ids)
                and not (set(new_ids) & set(old_ids)))
        inv.append(("billing event ids unique", z3.BoolVal(uniq)))

        date_conds = []
        for b in new_bes:
            d = _pd(b.get("date"))
            ok = d is not None and as_of_ok and d == as_of and _is_month_end(d)
            date_conds.append(z3.BoolVal(ok))
        inv.append(("invoice dated at action month end", z3.And(T, *date_conds)))

        # gather all items
        def items_of(b):
            return [x for x in _list(b.get("items"))]

        cat_conds = []
        for b in new_bes:
            for it in items_of(b):
                ok = isinstance(it, dict) and it.get("category") in ALLOWED_ITEM_CATEGORIES
                cat_conds.append(z3.BoolVal(ok))
        inv.append(("only hourly timecard items allowed", z3.And(T, *cat_conds)))

        def tc_items(bes):
            out = []
            for b in bes:
                for it in items_of(b):
                    if isinstance(it, dict) and it.get("category") == "Timecard":
                        out.append((b, it))
            return out

        old_items = tc_items(old_bes)
        new_items = tc_items(new_bes)

        # cumulative amounts (NTE)
        def amt(it):
            a = _gi(it.get("amount"))
            return a if a is not None else 0

        total_billed_terms = [I(amt(it)) for _, it in old_items + new_items]
        total_billed = z3.Sum(*total_billed_terms) if total_billed_terms else I(0)
        all_amounts_int = all(_gi(it.get("amount")) is not None for _, it in new_items)
        inv.append(("item amounts are integers", z3.BoolVal(all_amounts_int)))
        inv.append(("not-to-exceed $454,000", total_billed <= I(NTE_CENTS)))
        headroom = I(NTE_CENTS) - total_billed

        # per new item checks
        tc_valid_c, range_c, hours_c, rate_c, amount_c, short_c = [], [], [], [], [], []
        for _, it in new_items:
            tid = it.get("timecard")
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            hq = _gi(it.get("hours_q"))
            r = _gi(it.get("rate"))
            a = _gi(it.get("amount"))
            tc_valid_c.append(z3.BoolVal(tid in elig))
            ws = tc_week.get(tid)
            rng_ok = (wf is not None and wt is not None and ws is not None and as_of_ok
                      and ws <= wf <= wt <= ws + datetime.timedelta(days=6) and wt <= as_of)
            range_c.append(z3.BoolVal(rng_ok))
            days = elig.get(tid, {})
            er = 0
            rates = set()
            if rng_ok:
                for d, (q, rr) in days.items():
                    if wf <= d <= wt:
                        er += q
                        rates.add(rr)
            if hq is None or r is None or a is None:
                hours_c.append(F); rate_c.append(F); amount_c.append(F); short_c.append(F)
                continue
            hours_c.append(z3.And(I(hq) > 0, I(er) > 0, I(hq) <= I(er)))
            rate_c.append(z3.BoolVal(len(rates) == 1 and r in rates))
            amount_c.append(I(hq) * I(r) == I(4) * I(a))
            short_c.append(z3.Or(I(hq) == I(er),
                                 headroom * I(4) < (I(er) - I(hq)) * I(r)))
        inv.append(("timecard approved, billable, dated by as_of", z3.And(T, *tc_valid_c)))
        inv.append(("work range within timecard week and not future", z3.And(T, *range_c)))
        inv.append(("hours match eligible timecard hours in range", z3.And(T, *hours_c)))
        inv.append(("rate is contract rate for role on work date", z3.And(T, *rate_c)))
        inv.append(("amount equals hours times rate", z3.And(T, *amount_c)))
        inv.append(("hours short only where NTE prevents billing", z3.And(T, *short_c)))

        # no duplicate billing: overlapping ranges on the same timecard
        rng = []
        for idx, (_, it) in enumerate(old_items + new_items):
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            rng.append((it.get("timecard"), wf, wt, idx >= len(old_items)))
        dup_ok = True
        for i in range(len(rng)):
            for j in range(i + 1, len(rng)):
                ti, fi, ei, ni = rng[i]
                tj, fj, ej, nj = rng[j]
                if not (ni or nj) or ti != tj:
                    continue
                if None in (fi, ei, fj, ej):
                    dup_ok = False
                    continue
                if fi <= ej and fj <= ei:
                    dup_ok = False
        inv.append(("no hours invoiced twice", z3.BoolVal(dup_ok)))

        # completeness: approved billable hours not yet invoiced must be invoiced (subject to NTE)
        covered = {}
        for tid, wf, wt, _n in rng:
            if wf is not None and wt is not None:
                covered.setdefault(tid, []).append((wf, wt))
        remaining_terms = []
        for tid, days in elig.items():
            for d, (q, rr) in days.items():
                if not any(f <= d <= e for f, e in covered.get(tid, [])):
                    remaining_terms.append(I(q * rr))  # value *4
        for _, it in old_items + new_items:
            tid = it.get("timecard")
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            hq = _gi(it.get("hours_q"))
            if tid not in elig or wf is None or wt is None or hq is None:
                continue
            er, rr0 = 0, None
            for d, (q, rr) in elig[tid].items():
                if wf <= d <= wt:
                    er += q
                    rr0 = rr
            if rr0 is not None and er > hq:
                remaining_terms.append(I((er - hq) * rr0))
        remaining4 = z3.Sum(*remaining_terms) if remaining_terms else I(0)
        inv.append(("all approved billable hours invoiced at month end",
                    z3.Or(remaining4 == I(0), remaining4 > headroom * I(4))))

        # ---------------- recognition ----------------
        old_rids = [r.get("id") for r in old_rec]
        new_rids = [r.get("id") for r in new_rec]
        inv.append(("recognition ids unique", z3.BoolVal(
            all(i is not None for i in new_rids) and len(set(new_rids)) == len(new_rids)
            and not (set(new_rids) & set(old_rids)))))

        all_rec = old_rec + new_rec
        rec_by_id = {}
        for r in all_rec:
            if r.get("id") is not None and r.get("id") not in rec_by_id:
                rec_by_id[r.get("id")] = r
        be_by_id = {}
        for b in old_bes + new_bes:
            if b.get("id") is not None and b.get("id") not in be_by_id:
                be_by_id[b.get("id")] = b

        type_c, period_c, link_c, rev_c = [], [], [], []
        touched = set(b.get("id") for b in new_bes if b.get("id") is not None)
        for r in new_rec:
            src = _dict(r.get("source"))
            st = src.get("type")
            a = _gi(r.get("amount"))
            type_c.append(z3.BoolVal(st in ALLOWED_REC_TYPES and a is not None))
            period_c.append(z3.BoolVal(as_of_ok and r.get("period") == as_of_month))
            if st == "timecard":
                be = be_by_id.get(src.get("billing_event"))
                bd = _pd(be.get("date")) if be else None
                ok = be is not None and bd is not None and bd.strftime("%Y-%m") == r.get("period")
                link_c.append(z3.And(z3.BoolVal(ok), I(a if a is not None else 0) > 0))
                touched.add(src.get("billing_event"))
            elif st == "reversal":
                tgt = rec_by_id.get(src.get("reverses"))
                cnt = sum(1 for x in all_rec
                          if _dict(x.get("source")).get("type") == "reversal"
                          and _dict(x.get("source")).get("reverses") == src.get("reverses"))
                ta = _gi(tgt.get("amount")) if tgt else None
                ok = (tgt is not None and ta is not None and a is not None and cnt == 1
                      and _dict(tgt.get("source")).get("type") != "reversal"
                      and bool(src.get("reason")))
                rev_c.append(z3.And(z3.BoolVal(ok), I(a if a is not None else 0) == -I(ta if ta is not None else 0)))
                if tgt is not None:
                    touched.add(_dict(tgt.get("source")).get("billing_event"))
        inv.append(("recognition source allowed for this contract", z3.And(T, *type_c)))
        inv.append(("recognition posted in action month", z3.And(T, *period_c)))
        inv.append(("recognition in month invoiced", z3.And(T, *link_c)))
        inv.append(("reversal explicit and exact", z3.And(T, *rev_c)))

        # net revenue per billing event equals amount invoiced (earned when invoiced)
        net_terms = {}
        for r in all_rec:
            src = _dict(r.get("source"))
            a = _gi(r.get("amount"))
            if a is None:
                continue
            st = src.get("type")
            if st == "timecard":
                net_terms.setdefault(src.get("billing_event"), []).append(I(a))
            elif st == "reversal":
                tgt = rec_by_id.get(src.get("reverses"))
                if tgt is not None and _dict(tgt.get("source")).get("type") == "timecard":
                    net_terms.setdefault(_dict(tgt.get("source")).get("billing_event"), []).append(I(a))
        eq_c = []
        for bid in touched:
            if bid is None:
                continue
            b = be_by_id.get(bid)
            billed = [I(amt(it)) for _, it in tc_items([b])] if b else []
            bsum = z3.Sum(*billed) if billed else I(0)
            rsum = z3.Sum(*net_terms.get(bid, [])) if net_terms.get(bid) else I(0)
            eq_c.append(rsum == bsum)
        inv.append(("revenue equals amount invoiced", z3.And(T, *eq_c)))

        all_rec_amts = [I(_gi(r.get("amount"))) for r in all_rec if _gi(r.get("amount")) is not None]
        rec_total = z3.Sum(*all_rec_amts) if all_rec_amts else I(0)
        inv.append(("cumulative revenue within amount invoiced and NTE",
                    z3.And(rec_total <= total_billed, rec_total <= I(NTE_CENTS))))
    except Exception:
        inv.append(("input could be evaluated", F))
    return {"invariants": inv, "unknown": unknown}
