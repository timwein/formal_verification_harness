import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Tessera Systems Integration
# LLC / Marlowe & Tate Retail Group, Inc. (Revenue Operations Advisory),
# dated 2026-02-09, with Change Orders 1-3.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 3, 1)
TERM_END = datetime.date(2027, 2, 28)

MONTHS = ["2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08",
          "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02"]

# Contract Quarters: three-month periods from the start of the Term
QUARTERS = [
    ("2026-05-31", ["2026-03", "2026-04", "2026-05"]),
    ("2026-08-31", ["2026-06", "2026-07", "2026-08"]),
    ("2026-11-30", ["2026-09", "2026-10", "2026-11"]),
    ("2027-02-28", ["2026-12", "2027-01", "2027-02"]),
]
QUARTER_ENDS = set(q for q, _ in QUARTERS)

CARRY_CAP_Q = 160 * 4                 # carried-forward balance never exceeds 160 h

CO1_EFFECTIVE_MONTH = "2026-05"       # fee $39,700
CO2_EFFECTIVE_MONTH = "2026-09"       # fee $28,800, 120 included hours
CO3_EFFECTIVE_MONTH = "2027-01"       # overage rate $280/h

FEE_ORIGINAL = 3840000
FEE_CO1 = 3970000
FEE_CO2 = 2880000
INCLUDED_ORIGINAL_Q = 160 * 4
INCLUDED_CO2_Q = 120 * 4
RATE_ORIGINAL = 26000
RATE_CO3 = 28000

ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_RECOGNITION_TYPES = ("retainer_fee", "true_up", "reversal")


def _fee(m):
    if m >= CO2_EFFECTIVE_MONTH:
        return FEE_CO2
    if m >= CO1_EFFECTIVE_MONTH:
        return FEE_CO1
    return FEE_ORIGINAL


def _incl_q(m):
    return INCLUDED_CO2_Q if m >= CO2_EFFECTIVE_MONTH else INCLUDED_ORIGINAL_Q


def _ov_rate(m):
    # overage is determined month by month; a change order applies only from
    # its effective date, so each month's overage is priced at that month's rate
    return RATE_CO3 if m >= CO3_EFFECTIVE_MONTH else RATE_ORIGINAL


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7:
        return None
    d = _date(s + "-01")
    if d is None:
        return None
    return s


def _I(v):
    return z3.IntVal(int(v))


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(lst)


def _dicts(lst):
    if isinstance(lst, list):
        return lst
    return []


def _check(history, ledger, action):
    inv = []
    unknown = []

    if not isinstance(action, dict):
        return {"invariants": [("valid action", z3.BoolVal(False))], "unknown": []}
    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    asm = as_of.strftime("%Y-%m")
    as_of_s = as_of.isoformat()

    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    P = action.get("post")
    P = P if isinstance(P, dict) else {}

    old_be = _dicts(L.get("billing_events"))
    old_rt = _dicts(L.get("recognition"))
    new_be = _dicts(P.get("billing_events"))
    new_rt = _dicts(P.get("recognition"))

    structure_ok = []

    # ---------------- hours used per month (approved, billable time) -------
    asg_ids = set()
    for a in _dicts(H.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            asg_ids.add(a["id"])
    used = dict((m, 0) for m in MONTHS)
    seen_tc = set()
    seen_key = set()
    for tc in _dicts(H.get("timecards")):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        if tc.get("assignment") not in asg_ids:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            continue
        if any(_int(h) is None or _int(h) < 0 for h in hrs):
            continue
        tid = tc.get("id")
        key = (tc.get("assignment"), tc.get("week_start"), tuple(hrs))
        if (isinstance(tid, str) and tid in seen_tc) or key in seen_key:
            continue
        if isinstance(tid, str):
            seen_tc.add(tid)
        seen_key.add(key)
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            m = d.strftime("%Y-%m")
            if m in used:
                used[m] += hrs[i]

    # ---------------- overage per quarter ----------------------------------
    q_hours = {}       # qe -> {rate: overage_q}
    q_amount = {}      # qe -> cents
    q_rates = {}
    for qe, ms in QUARTERS:
        carry = 0
        byrate = {}
        amt = 0
        for m in ms:
            avail = _incl_q(m) + carry
            u = used[m]
            if u > avail:
                ov = u - avail
                carry = 0
            else:
                ov = 0
                carry = min(CARRY_CAP_Q, avail - u)
            r = _ov_rate(m)
            byrate[r] = byrate.get(r, 0) + ov
            amt += ov * r // 4
        q_hours[qe] = byrate
        q_amount[qe] = amt
        q_rates[qe] = set(_ov_rate(m) for m in ms)

    # ---------------- billing events ----------------------------------------
    be_ids = []
    for e in old_be:
        if isinstance(e, dict):
            be_ids.append(e.get("id"))
    new_be_ok = []
    for e in new_be:
        if not isinstance(e, dict):
            new_be_ok.append(z3.BoolVal(False))
            continue
        be_ids.append(e.get("id"))
        d = _date(e.get("date"))
        ok = isinstance(e.get("id"), str) and d is not None and d <= as_of \
            and isinstance(e.get("items"), list) and len(e.get("items")) > 0
        new_be_ok.append(z3.BoolVal(bool(ok)))
    inv.append(("new billing events well formed and dated on or before as_of",
                _conj(new_be_ok)))
    ids_str = [i for i in be_ids if isinstance(i, str)]
    inv.append(("billing event ids unique",
                _I(len(set(ids_str))) == _I(len(be_ids))))

    # gather items
    all_items = []   # (event, item, is_new)
    for e in old_be:
        if isinstance(e, dict):
            for it in _dicts(e.get("items")):
                if isinstance(it, dict):
                    all_items.append((e, it, False))
    new_item_kind_ok = []
    for e in new_be:
        if isinstance(e, dict):
            for it in _dicts(e.get("items")):
                if isinstance(it, dict):
                    all_items.append((e, it, True))
                else:
                    new_item_kind_ok.append(z3.BoolVal(False))

    rf_item_ok = []
    tu_item_ok = []
    for e, it, is_new in all_items:
        if not is_new:
            continue
        cat = it.get("category")
        comp = it.get("component")
        if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_BILLING_COMPONENTS:
            # Timecard / Milestone items and holdback, deposit, minimum_topup,
            # descope_wip adjustments have no basis in this retainer contract
            new_item_kind_ok.append(z3.BoolVal(False))
            continue
        new_item_kind_ok.append(z3.BoolVal(True))
        amt = _int(it.get("amount"))
        if comp == "retainer_fee":
            m = _month(it.get("month"))
            if m is None or m not in MONTHS or amt is None:
                rf_item_ok.append(z3.BoolVal(False))
                continue
            rf_item_ok.append(_I(amt) == _I(_fee(m)))
            rf_item_ok.append(z3.BoolVal(e.get("date") == m + "-01"))
            rf_item_ok.append(z3.BoolVal(m <= asm))
        else:
            qe = it.get("quarter_end")
            h = _int(it.get("hours_q"))
            r = _int(it.get("rate"))
            if qe not in QUARTER_ENDS or h is None or r is None or amt is None:
                tu_item_ok.append(z3.BoolVal(False))
                continue
            tu_item_ok.append(z3.BoolVal(e.get("date") == qe))
            tu_item_ok.append(z3.BoolVal(qe <= as_of_s))
            tu_item_ok.append(_I(h) > _I(0))
            tu_item_ok.append(z3.BoolVal(r in q_rates[qe]))
            tu_item_ok.append(_I(amt) * _I(4) == _I(h) * _I(r))
    inv.append(("billing items are only retainer fees and quarterly true-ups",
                _conj(new_item_kind_ok)))
    inv.append(("retainer fee item: correct fee for month, invoiced on first day",
                _conj(rf_item_ok)))
    inv.append(("true-up item: on quarter end, overage rate, amount = hours x rate",
                _conj(tu_item_ok)))

    # combined retainer billing per month
    rf_month = []
    for m in MONTHS:
        cnt = 0
        amts = []
        for e, it, _n in all_items:
            if it.get("category") == "Miscellaneous Adjustment" and \
                    it.get("component") == "retainer_fee" and it.get("month") == m:
                cnt += 1
                a = _int(it.get("amount"))
                amts.append(_I(a if a is not None else 0))
        due = m <= asm
        tot = z3.Sum(amts) if amts else _I(0)
        rf_month.append(z3.And(_I(cnt) == _I(1 if due else 0),
                               tot == _I(_fee(m) if due else 0)))
    inv.append(("each month's retainer fee billed exactly once, no future months",
                _conj(rf_month)))

    # combined true-up billing per quarter
    tu_q = []
    for qe, ms in QUARTERS:
        due = qe <= as_of_s
        hrs_by_rate = {}
        amts = []
        for e, it, _n in all_items:
            if it.get("category") == "Miscellaneous Adjustment" and \
                    it.get("component") == "true_up" and it.get("quarter_end") == qe:
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                a = _int(it.get("amount"))
                hrs_by_rate.setdefault(r, []).append(_I(h if h is not None else 0))
                amts.append(_I(a if a is not None else 0))
        conds = []
        rates = set(q_rates[qe]) | set(hrs_by_rate.keys())
        for r in rates:
            billed = z3.Sum(hrs_by_rate[r]) if r in hrs_by_rate and hrs_by_rate[r] else _I(0)
            exp = q_hours[qe].get(r, 0) if (due and r in q_rates[qe]) else 0
            conds.append(billed == _I(exp))
        tot = z3.Sum(amts) if amts else _I(0)
        conds.append(tot == _I(q_amount[qe] if due else 0))
        tu_q.append(_conj(conds))
    inv.append(("quarterly overage billed in full, once, at monthly rates",
                _conj(tu_q)))

    # ---------------- recognition -------------------------------------------
    all_rt = []
    for r in old_rt:
        if isinstance(r, dict):
            all_rt.append((r, False))
    rt_ok = []
    for r in new_rt:
        if isinstance(r, dict):
            all_rt.append((r, True))
        else:
            rt_ok.append(z3.BoolVal(False))
    rt_ids = [r.get("id") for r, _n in all_rt]
    inv.append(("recognition line ids unique",
                z3.And(z3.BoolVal(all(isinstance(i, str) for i in rt_ids)),
                       _I(len(set(i for i in rt_ids if isinstance(i, str)))) == _I(len(rt_ids)))))
    by_id = {}
    for r, _n in all_rt:
        if isinstance(r.get("id"), str) and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    def _src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def _key(r):
        s = _src(r)
        t = s.get("type")
        if t == "retainer_fee" and s.get("month") in MONTHS:
            return ("rf", s.get("month"))
        if t == "true_up" and s.get("quarter_end") in QUARTER_ENDS:
            return ("tu", s.get("quarter_end"))
        return ("other", id(r))

    def _valid_reversal(r):
        s = _src(r)
        tgt = by_id.get(s.get("reverses"))
        a = _int(r.get("amount"))
        if tgt is None or tgt is r or a is None:
            return None
        if _src(tgt).get("type") == "reversal":
            return None
        ta = _int(tgt.get("amount"))
        if ta is None or ta <= 0 or a != -ta:
            return None
        return tgt

    for r, is_new in all_rt:
        if not is_new:
            continue
        s = _src(r)
        t = s.get("type")
        per = _month(r.get("period"))
        amt = _int(r.get("amount"))
        if per is None or amt is None or t not in ALLOWED_RECOGNITION_TYPES:
            rt_ok.append(z3.BoolVal(False))
            continue
        rt_ok.append(z3.BoolVal(per <= asm))
        if t == "retainer_fee":
            m = s.get("month")
            if m not in MONTHS:
                rt_ok.append(z3.BoolVal(False))
                continue
            rt_ok.append(z3.BoolVal(per == m))
            rt_ok.append(_I(amt) == _I(_fee(m)))
        elif t == "true_up":
            qe = s.get("quarter_end")
            if qe not in QUARTER_ENDS:
                rt_ok.append(z3.BoolVal(False))
                continue
            rt_ok.append(z3.BoolVal(per == qe[:7]))
            rt_ok.append(z3.BoolVal(qe <= as_of_s))
            rt_ok.append(_I(amt) > _I(0))
        else:
            reason = s.get("reason")
            rt_ok.append(z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            rt_ok.append(z3.BoolVal(_valid_reversal(r) is not None))
            rt_ok.append(_I(amt) < _I(0))
    inv.append(("recognition lines: allowed source, earned month, correct amount",
                _conj(rt_ok)))

    # each line reversed at most once
    rev_targets = []
    for r, _n in all_rt:
        if _src(r).get("type") == "reversal":
            rev_targets.append(_src(r).get("reverses"))
    inv.append(("no line reversed more than once",
                _I(len(set(map(str, rev_targets)))) == _I(len(rev_targets))))

    # net recognised per key
    net = {}
    for r, _n in all_rt:
        if _src(r).get("type") == "reversal":
            continue
        a = _int(r.get("amount"))
        net.setdefault(_key(r), []).append(_I(a if a is not None else 0))
    for r, _n in all_rt:
        if _src(r).get("type") != "reversal":
            continue
        tgt = _valid_reversal(r)
        if tgt is None:
            continue
        net.setdefault(_key(tgt), []).append(_I(_int(r.get("amount"))))

    def _net(k):
        v = net.get(k, [])
        return z3.Sum(v) if v else _I(0)

    rf_net = []
    for m in MONTHS:
        rf_net.append(_net(("rf", m)) == _I(_fee(m) if m <= asm else 0))
    inv.append(("retainer fee recognised in full in its month, not before",
                _conj(rf_net)))

    tu_net = []
    for qe, ms in QUARTERS:
        tu_net.append(_net(("tu", qe)) == _I(q_amount[qe] if qe <= as_of_s else 0))
    inv.append(("quarterly overage recognised in final month of quarter at correct amount",
                _conj(tu_net)))

    other_net = []
    for k in net:
        if k[0] == "other":
            other_net.append(_net(k) == _I(0))
    inv.append(("no net revenue from sources outside the contract", _conj(other_net)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could be evaluated", z3.BoolVal(False))],
                "unknown": []}
