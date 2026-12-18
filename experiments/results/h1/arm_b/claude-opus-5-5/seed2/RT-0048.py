import z3
import datetime
import calendar

# ---------------- Contract constants ----------------
CONTRACT = "Fractional Solution Architecture - Halcyon Wharf Partners, LLC / City of Easton Falls"
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2027, 4, 30)

INCLUDED_Q = 120                 # 30 hours per month, in quarter-hours
FEE_BASE = 640000                # $6,400.00
FEE_YEAR2 = 665600               # $6,656.00 (4% increase from 2027-02-01, nearest dollar)
ANNIVERSARY_MONTH = "2027-02"

CARRY_CAP_BASE_Q = 60            # 15 hours
CARRY_CAP_CO1_Q = 120            # 30 hours, Change Order No. 1, effective 2026-12-01
CO1_EFFECTIVE_MONTH = "2026-12"

OVERAGE_RATE_BASE = 26000        # $260/hour
OVERAGE_RATE_CO2 = 28500         # $285/hour, Change Order No. 2, effective 2027-01-01
CO2_EFFECTIVE_MONTH = "2027-01"


def _months():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


TERM_MONTHS = _months()


def _last_day(mkey):
    y, m = int(mkey[:4]), int(mkey[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


QUARTERS = []
for _i in range(0, len(TERM_MONTHS), 3):
    _ms = TERM_MONTHS[_i:_i + 3]
    QUARTERS.append((_last_day(_ms[-1]), _ms))
QUARTER_MONTHS = {qe: ms for qe, ms in QUARTERS}


def fee_for(mkey):
    return FEE_BASE if mkey < ANNIVERSARY_MONTH else FEE_YEAR2


def cap_for(mkey):
    return CARRY_CAP_BASE_Q if mkey < CO1_EFFECTIVE_MONTH else CARRY_CAP_CO1_Q


def rate_for(mkey):
    return OVERAGE_RATE_BASE if mkey < CO2_EFFECTIVE_MONTH else OVERAGE_RATE_CO2


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    IV = z3.IntVal

    def add(name, cond):
        inv.append((name, cond))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", F)
        return {"invariants": inv, "unknown": unknown}
    as_of_s = as_of.isoformat()
    as_of_m = as_of_s[:7]
    add("action is posted at a month end", T if as_of_s == _last_day(as_of_m) else F)

    post = _dct(action.get("post"))
    old_events = [e for e in _lst(ledger.get("billing_events"))]
    new_events = [e for e in _lst(post.get("billing_events"))]
    old_rec = [r for r in _lst(ledger.get("recognition"))]
    new_rec = [r for r in _lst(post.get("recognition"))]

    # ---------------- Hours used per month (approved, billable, <= as_of) ----------------
    used = {m: 0 for m in TERM_MONTHS}
    tcs = {}
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        tid = tc.get("id")
        tcs[tid if isinstance(tid, str) else id(tc)] = tc
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = _lst(tc.get("hours_q"))
        if ws is None:
            continue
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[d.isoformat()[:7]] += h

    overage = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(cap_for(m), max(0, avail - u))

    exp_q = {}  # quarter_end -> {rate: hours_q}
    for qe, ms in QUARTERS:
        d = {}
        for m in ms:
            r = rate_for(m)
            d[r] = d.get(r, 0) + overage[m]
        exp_q[qe] = d

    # ---------------- Billing events ----------------
    ids_seen = {}
    for e in old_events + new_events:
        eid = _dct(e).get("id")
        ids_seen[eid] = ids_seen.get(eid, 0) + 1
    for e in new_events:
        eid = _dct(e).get("id")
        add("billing event id %r is unique" % (eid,),
            T if isinstance(eid, str) and ids_seen.get(eid, 0) == 1 else F)

    ret_count = {}
    tu_hours = {}   # qe -> {rate: hours}
    tu_amount = {}  # qe -> amount

    def scan(e, is_new):
        e = _dct(e)
        eid = e.get("id")
        edate = e.get("date")
        if is_new:
            add("%s: invoice dated on the posting date %s" % (eid, as_of_s),
                T if edate == as_of_s else F)
        items = e.get("items")
        if not isinstance(items, list):
            if is_new:
                add("%s: items is a list" % (eid,), F)
            return
        for idx, it in enumerate(items):
            it = _dct(it)
            tag = "%s item %d" % (eid, idx)
            cat = it.get("category")
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                mk = it.get("month")
                if mk in TERM_MONTHS:
                    ret_count[mk] = ret_count.get(mk, 0) + 1
                if is_new:
                    if mk not in TERM_MONTHS or amt is None:
                        add("%s: retainer month within Term and amount valid" % tag, F)
                    else:
                        add("%s: retainer fee for %s equals contract fee" % (tag, mk),
                            IV(amt) == IV(fee_for(mk)))
                        add("%s: retainer for %s invoiced on its last day" % (tag, mk),
                            T if edate == _last_day(mk) else F)
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                if qe in QUARTER_MONTHS and h is not None and r is not None and amt is not None:
                    tu_hours.setdefault(qe, {})
                    tu_hours[qe][r] = tu_hours[qe].get(r, 0) + h
                    tu_amount[qe] = tu_amount.get(qe, 0) + amt
                if is_new:
                    if qe not in QUARTER_MONTHS or h is None or r is None or amt is None:
                        add("%s: true-up has valid quarter_end, hours, rate, amount" % tag, F)
                    else:
                        add("%s: true-up invoiced on quarter end %s" % (tag, qe),
                            T if edate == qe else F)
                        add("%s: true-up hours non-negative" % tag, IV(h) >= IV(0))
                        add("%s: true-up amount = hours x rate" % tag,
                            IV(amt) * IV(4) == IV(h) * IV(r))
                        allowed = sorted(exp_q[qe].keys())
                        add("%s: true-up rate is a contract overage rate for the work months" % tag,
                            z3.Or([IV(r) == IV(a) for a in allowed]))
            else:
                if is_new:
                    add("%s: billing item category/component allowed by the contract" % tag, F)

    for e in old_events:
        scan(e, False)
    for e in new_events:
        scan(e, True)

    for m in TERM_MONTHS:
        c = ret_count.get(m, 0)
        add("retainer for %s invoiced at most once" % m, IV(c) <= IV(1))
        if m <= as_of_m:
            add("retainer for %s invoiced by %s" % (m, as_of_s), IV(c) >= IV(1))

    for qe, ms in QUARTERS:
        billed_h = tu_hours.get(qe, {})
        billed_a = tu_amount.get(qe, 0)
        if qe <= as_of_s:
            exp = exp_q[qe]
            exp_amt = sum(h * r for r, h in exp.items()) // 4
            for r in sorted(set(exp.keys()) | set(billed_h.keys())):
                add("true-up %s hours at rate %d match overage" % (qe, r),
                    IV(billed_h.get(r, 0)) == IV(exp.get(r, 0)))
            add("true-up %s total amount matches overage" % qe,
                IV(billed_a) == IV(exp_amt))
        else:
            add("no true-up invoiced before quarter end %s" % qe,
                z3.And(IV(billed_a) == IV(0), IV(sum(billed_h.values())) == IV(0)))

    # ---------------- Recognition ----------------
    all_rec = old_rec + new_rec
    rid_count = {}
    for r in all_rec:
        rid = _dct(r).get("id")
        rid_count[rid] = rid_count.get(rid, 0) + 1
    by_id = {}
    for r in all_rec:
        r = _dct(r)
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    rev_count = {}
    for r in all_rec:
        s = _dct(_dct(r).get("source"))
        if s.get("type") == "reversal":
            t = s.get("reverses")
            rev_count[t] = rev_count.get(t, 0) + 1

    def eff_source(r, depth=0):
        s = _dct(_dct(r).get("source"))
        if s.get("type") == "reversal" and depth < 3:
            t = by_id.get(s.get("reverses"))
            if t is None:
                return {}
            return eff_source(t, depth + 1)
        return s

    ret_net = {}
    tu_net = {}
    for r in all_rec:
        r = _dct(r)
        a = _int(r.get("amount"))
        if a is None:
            continue
        s = eff_source(r)
        if s.get("type") == "retainer_fee" and s.get("month") in TERM_MONTHS:
            ret_net[s["month"]] = ret_net.get(s["month"], 0) + a
        elif s.get("type") == "true_up" and s.get("quarter_end") in QUARTER_MONTHS:
            tu_net[s["quarter_end"]] = tu_net.get(s["quarter_end"], 0) + a

    old_ids = set(_dct(r).get("id") for r in old_rec)
    seen_new = set()
    for r in new_rec:
        r = _dct(r)
        rid = r.get("id")
        tag = "recognition %s" % (rid,)
        add("%s: id unique" % tag,
            T if isinstance(rid, str) and rid_count.get(rid, 0) == 1 else F)
        per = r.get("period")
        a = _int(r.get("amount"))
        s = _dct(r.get("source"))
        st = s.get("type")
        if not (isinstance(per, str) and len(per) == 7) or a is None:
            add("%s: valid period and amount" % tag, F)
            seen_new.add(rid)
            continue
        add("%s: period not after posting month %s" % (tag, as_of_m),
            T if per <= as_of_m else F)
        if st == "retainer_fee":
            mk = s.get("month")
            if mk not in TERM_MONTHS:
                add("%s: retainer month within Term" % tag, F)
            else:
                add("%s: retainer earned in its month" % tag, T if per == mk else F)
                add("%s: retainer revenue equals fee for %s" % (tag, mk),
                    IV(a) == IV(fee_for(mk)))
        elif st == "true_up":
            qe = s.get("quarter_end")
            if qe not in QUARTER_MONTHS:
                add("%s: true-up quarter_end is a Contract Quarter end" % tag, F)
            else:
                add("%s: overage earned in final month of quarter" % tag,
                    T if per == qe[:7] else F)
        elif st == "reversal":
            t = s.get("reverses")
            reason = s.get("reason")
            target = by_id.get(t)
            ok_ref = target is not None and (t in old_ids or t in seen_new) and t != rid
            if not ok_ref:
                add("%s: reversal references an earlier line" % tag, F)
            else:
                ts = _dct(target.get("source"))
                ta = _int(target.get("amount"))
                add("%s: reversal target is not itself a reversal" % tag,
                    T if ts.get("type") != "reversal" else F)
                add("%s: reversal amount negates target" % tag,
                    IV(a) == IV(-(ta if ta is not None else 0)) if ta is not None else F)
                add("%s: target reversed only once" % tag,
                    IV(rev_count.get(t, 0)) <= IV(1))
            add("%s: reversal has a stated reason" % tag,
                T if isinstance(reason, str) and reason.strip() else F)
        else:
            add("%s: recognition source type allowed by the contract" % tag, F)
        seen_new.add(rid)

    for m in TERM_MONTHS:
        net = ret_net.get(m, 0)
        if m <= as_of_m:
            add("retainer revenue for %s recognised exactly once" % m,
                IV(net) == IV(fee_for(m)))
        else:
            add("no retainer revenue for future month %s" % m, IV(net) == IV(0))

    for qe, ms in QUARTERS:
        net = tu_net.get(qe, 0)
        if qe <= as_of_s:
            exp_amt = sum(h * r for r, h in exp_q[qe].items()) // 4
            add("true-up revenue %s equals overage earned" % qe, IV(net) == IV(exp_amt))
            add("true-up revenue %s equals amount invoiced" % qe,
                IV(net) == IV(tu_amount.get(qe, 0)))
        else:
            add("no true-up revenue before quarter end %s" % qe, IV(net) == IV(0))

    return {"invariants": inv, "unknown": unknown}
