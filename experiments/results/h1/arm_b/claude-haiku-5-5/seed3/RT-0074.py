import z3
import datetime
import calendar

# ---- Contract figures (Retainer Services Agreement, Sablewood / Tidewater) ----
RETAINER_CENTS = 460000          # $4,600 monthly fee
INCLUDED_Q = 80                  # 20 hours included per calendar month, in quarter-hours
CARRY_CAP_Q = 80                 # carried-forward balance never exceeds 20 hours
TRUEUP_RATE_CENTS_PER_HOUR = 26500   # $265 per hour
TRUEUP_CENTS_PER_Q = 6625        # $265 per hour = $66.25 per quarter-hour
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
MONTHS = [(2025, 8), (2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2)]
GROUPS = [[0, 1, 2], [3, 4, 5], [6]]   # Contract Quarters as month indices


# ---- helpers ----
def _mstr(y, m):
    return "%04d-%02d" % (y, m)


MSTRS = [_mstr(y, m) for (y, m) in MONTHS]


def _month_first(i):
    y, m = MONTHS[i]
    return datetime.date(y, m, 1)


def _month_last(i):
    y, m = MONTHS[i]
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _quarter_end(g):
    return _month_last(GROUPS[g][-1])


def _final_month(g):
    return MSTRS[GROUPS[g][-1]]


def _group_of_index(i):
    for g, gr in enumerate(GROUPS):
        if i in gr:
            return g
    return None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _pb(b):
    return z3.BoolVal(bool(b))


def _sumz(vals):
    e = z3.IntVal(0)
    for v in vals:
        e = e + z3.IntVal(int(v))
    return e


def _andz(lst):
    lst = list(lst)
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _approved_hours(history, as_of):
    used = [0] * len(MONTHS)
    pending = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        if tc.get("billable") is not True:
            continue
        status = tc.get("status")
        if status not in ("Approved", "Submitted"):
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hv = _int(h)
            if hv is None:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            idx = MONTHS.index((d.year, d.month))
            if status == "Approved":
                used[idx] += hv
            elif hv != 0:
                pending.add(_group_of_index(idx))
    return used, pending


def _overage(used, due, ended):
    bal = 0
    over = {}
    for i in range(len(MONTHS)):
        if i not in due:
            break
        bal = min(CARRY_CAP_Q, bal + INCLUDED_Q - used[i])
        g = _group_of_index(i)
        if i == GROUPS[g][-1] and g in ended:
            if bal < 0:
                over[g] = -bal
                bal = 0
    return over


def _rec_key(src):
    typ = src.get("type")
    if typ == "retainer_fee":
        mo = src.get("month")
        return ("ret", mo) if isinstance(mo, str) else None
    if typ == "true_up":
        qe = _date(src.get("quarter_end"))
        if qe is None:
            return None
        for g in range(len(GROUPS)):
            if _quarter_end(g) == qe:
                return ("tu", g)
        return None
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_a_date", _pb(False))], "unknown": []}

    due = [i for i in range(len(MONTHS)) if _month_first(i) <= as_of]
    ended = [g for g in range(len(GROUPS)) if _quarter_end(g) <= as_of]
    used, pending = _approved_hours(history, as_of)
    over = _overage(used, due, ended)
    over_q = {g: over.get(g, 0) for g in ended}
    exp_tu = {g: over_q[g] * TRUEUP_CENTS_PER_Q for g in ended}

    unknown = []
    for g in sorted(pending, key=lambda x: (x is None, x)):
        if g in ended:
            unknown.append("billable timecard(s) in Contract Quarter %d still Submitted, not Approved; "
                           "overage for that quarter may change" % (g + 1))

    invariants = []

    # ---------- billing ----------
    ret_strs = {MSTRS[i]: i for i in due}
    bill_events = _list(ledger.get("billing_events")) + _list(post.get("billing_events"))
    ev_ids = [repr(e.get("id")) for e in bill_events if isinstance(e, dict)]
    kinds_ok = True
    ret_ok = True
    tu_ok = True
    ret_amts = {m: [] for m in ret_strs}
    tu_amts = {g: [] for g in ended}
    for e in bill_events:
        if not isinstance(e, dict):
            kinds_ok = False
            continue
        edate = _date(e.get("date"))
        for it in _list(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                kinds_ok = False
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                mo = it.get("month")
                if not isinstance(mo, str) or mo not in ret_strs:
                    ret_ok = False
                    continue
                first = _month_first(ret_strs[mo] if False else MSTRS.index(mo))
                ok = (edate == first) and (amt == RETAINER_CENTS)
                ret_ok = ret_ok and ok
                ret_amts[mo].append(amt if amt is not None else 0)
            elif comp == "true_up":
                qe = _date(it.get("quarter_end"))
                g = None
                for gg in ended:
                    if _quarter_end(gg) == qe:
                        g = gg
                if g is None:
                    tu_ok = False
                    continue
                hrs = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                ok = (edate == qe and hrs is not None and hrs == over_q[g]
                      and rate == TRUEUP_RATE_CENTS_PER_HOUR and amt is not None
                      and 4 * amt == hrs * rate)
                tu_ok = tu_ok and ok
                tu_amts[g].append(amt if amt is not None else 0)
            else:
                kinds_ok = False

    invariants.append(("billing_event_ids_unique", _pb(len(ev_ids) == len(set(ev_ids)))))
    invariants.append(("billing_item_kinds_allowed", _pb(kinds_ok)))

    ret_terms = [_pb(ret_ok)]
    for mo in ret_strs:
        ret_terms.append(_sumz([1] * len(ret_amts[mo])) == z3.IntVal(1))
        ret_terms.append(_sumz(ret_amts[mo]) == z3.IntVal(RETAINER_CENTS))
    invariants.append(("retainer_billing_exact", _andz(ret_terms)))

    tu_terms = [_pb(tu_ok)]
    for g in ended:
        tu_terms.append(_sumz([1] * len(tu_amts[g])) == z3.IntVal(1 if exp_tu[g] > 0 else 0))
        tu_terms.append(_sumz(tu_amts[g]) == z3.IntVal(exp_tu[g]))
    invariants.append(("true_up_billing_exact", _andz(tu_terms)))

    # ---------- recognition ----------
    exp_val = {}
    exp_period = {}
    for mo in ret_strs:
        k = ("ret", mo)
        exp_val[k] = RETAINER_CENTS
        exp_period[k] = mo
    for g in ended:
        k = ("tu", g)
        exp_val[k] = exp_tu[g]
        exp_period[k] = _final_month(g)

    rec_lines = _list(ledger.get("recognition")) + _list(post.get("recognition"))
    rec_ids = [repr(r.get("id")) for r in rec_lines if isinstance(r, dict)]

    orig = {}
    for r in rec_lines:
        if not isinstance(r, dict):
            continue
        src = r.get("source")
        if not isinstance(src, dict) or src.get("type") not in ("retainer_fee", "true_up"):
            continue
        rid = r.get("id")
        if isinstance(rid, str):
            orig[rid] = (_rec_key(src), r.get("period"), _int(r.get("amount")))

    net = {k: [] for k in exp_val}
    line_ok = True
    for r in rec_lines:
        if not isinstance(r, dict):
            line_ok = False
            continue
        src = r.get("source")
        if not isinstance(src, dict):
            line_ok = False
            continue
        typ = src.get("type")
        amt = _int(r.get("amount"))
        per = r.get("period")
        if amt is None:
            line_ok = False
            continue
        if typ in ("retainer_fee", "true_up"):
            key = _rec_key(src)
            if key is None or key not in exp_val:
                line_ok = False
                continue
            if per != exp_period[key] or amt != exp_val[key]:
                line_ok = False
            net[key].append(amt)
        elif typ == "reversal":
            tgt = src.get("reverses")
            reason = src.get("reason")
            if not isinstance(tgt, str) or tgt not in orig:
                line_ok = False
                continue
            okey, operiod, oamt = orig[tgt]
            if okey is None or okey not in exp_val or oamt is None:
                line_ok = False
                continue
            if amt != -oamt or per != operiod or not (isinstance(reason, str) and reason.strip()):
                line_ok = False
            net[okey].append(amt)
        else:
            line_ok = False

    invariants.append(("recognition_ids_unique", _pb(len(rec_ids) == len(set(rec_ids)))))
    invariants.append(("recognition_lines_valid", _pb(line_ok)))
    net_terms = []
    for k in exp_val:
        net_terms.append(_sumz(net[k]) == z3.IntVal(exp_val[k]))
    invariants.append(("recognition_net_per_obligation_exact", _andz(net_terms)))

    return {"invariants": invariants, "unknown": unknown}
