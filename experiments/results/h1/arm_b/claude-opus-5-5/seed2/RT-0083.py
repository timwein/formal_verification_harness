import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Revenue Operations Advisory
# Provider: Tessera Systems Integration, LLC / Client: Pinecrest Mutual Insurance
# No change orders have been supplied.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
RETAINER_FEE = 410000            # $4,100 per month, in cents
INCLUDED_Q = 80                  # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 40                 # carried-forward balance never exceeds 10 hours
OVERAGE_RATE = 21500             # $215 per hour, in cents
ALLOWED_MISC = ("retainer_fee", "true_up")


def _build_months():
    res = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        res.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return res


MONTHS = _build_months()


def _month_last_day(p):
    y, m = int(p[:4]), int(p[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _build_quarters():
    qs = []
    for i in range(0, len(MONTHS), 3):
        ms = MONTHS[i:i + 3]
        qe = _month_last_day(ms[-1])
        if qe > TERM_END:
            qe = TERM_END
        qs.append((qe.isoformat(), ms))
    return qs


QUARTERS = _build_quarters()
QUARTER_ENDS = [q[0] for q in QUARTERS]


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _period_ok(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    try:
        datetime.datetime.strptime(p + "-01", "%Y-%m-%d")
        return True
    except Exception:
        return False


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _check(history, ledger, action):
    inv = []
    F = z3.BoolVal(False)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        return {"invariants": [("action well formed", F)], "unknown": []}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", F)], "unknown": []}
    asp = as_of.strftime("%Y-%m")
    post = action.get("post")
    if not isinstance(post, dict):
        post = {}
        inv.append(("post well formed", F))

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    # ---------------- hours used and overage ----------------
    usage = {m: 0 for m in MONTHS}
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved":
            continue
        if tc.get("billable") is False:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            if not _int(h):
                continue
            day = ws + datetime.timedelta(days=i)
            if day < TERM_START or day > TERM_END or day > as_of:
                continue
            key = day.strftime("%Y-%m")
            if key in usage:
                usage[key] += h

    month_over = {}
    carry = 0
    for m in MONTHS:
        if m > asp:
            break
        u = usage[m]
        avail = INCLUDED_Q + carry
        month_over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))

    q_over = {}
    for qe, ms in QUARTERS:
        if _d(qe) <= as_of:
            q_over[qe] = sum(month_over.get(m, 0) for m in ms)

    # ---------------- billing ----------------
    events = _lst(ledger, "billing_events") + _lst(post, "billing_events")
    recs = _lst(ledger, "recognition") + _lst(post, "recognition")

    struct_ok = []
    allowed_kind = []
    ret_bill_rules = []
    tu_bill_rules = []
    date_rules = []
    ret_items = {m: [] for m in MONTHS}
    tu_items = {qe: [] for qe in QUARTER_ENDS}
    ids_seen = set()
    dup_ok = []

    for ev in events:
        if not isinstance(ev, dict):
            struct_ok.append(F)
            continue
        eid = ev.get("id")
        edate = _d(ev.get("date"))
        items = ev.get("items")
        if not isinstance(eid, str) or edate is None or not isinstance(items, list):
            struct_ok.append(F)
            continue
        if ("BE", eid) in ids_seen:
            dup_ok.append(F)
        ids_seen.add(("BE", eid))
        date_rules.append(z3.IntVal(edate.toordinal()) <= z3.IntVal(as_of.toordinal()))
        for it in items:
            if not isinstance(it, dict):
                struct_ok.append(F)
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                allowed_kind.append(F)
                continue
            comp = it.get("component")
            if comp not in ALLOWED_MISC:
                allowed_kind.append(F)
                continue
            amt = it.get("amount")
            if comp == "retainer_fee":
                mo = it.get("month")
                if not _int(amt) or mo not in MONTHS:
                    ret_bill_rules.append(F)
                    continue
                ret_bill_rules.append(z3.IntVal(amt) == z3.IntVal(RETAINER_FEE))
                # not billed in advance of the month it covers
                ret_bill_rules.append(z3.BoolVal(mo <= asp))
                # invoiced in the month it covers (first day of that month)
                ret_bill_rules.append(z3.BoolVal(edate.strftime("%Y-%m") == mo))
                ret_items[mo].append(amt)
            else:
                qe = it.get("quarter_end")
                hq = it.get("hours_q")
                rate = it.get("rate")
                if (not _int(amt) or not _int(hq) or not _int(rate)
                        or qe not in QUARTER_ENDS):
                    tu_bill_rules.append(F)
                    continue
                tu_bill_rules.append(z3.BoolVal(_d(qe) <= as_of))
                tu_bill_rules.append(z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE))
                tu_bill_rules.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                tu_bill_rules.append(z3.IntVal(hq) >= 0)
                tu_bill_rules.append(z3.BoolVal(edate.isoformat() == qe))
                tu_items[qe].append((hq, amt))

    # completeness / duplicates of retainer billing
    ret_complete = []
    for m in MONTHS:
        if m <= asp:
            ret_complete.append(z3.IntVal(len(ret_items[m])) == z3.IntVal(1))
            ret_complete.append(_zsum(ret_items[m]) == z3.IntVal(RETAINER_FEE))
        else:
            ret_complete.append(z3.IntVal(len(ret_items[m])) == z3.IntVal(0))

    tu_complete = []
    for qe in QUARTER_ENDS:
        lst = tu_items[qe]
        if qe in q_over:
            oh = q_over[qe]
            tu_complete.append(_zsum([h for h, _ in lst]) == z3.IntVal(oh))
            tu_complete.append(_zsum([a for _, a in lst]) == z3.IntVal(oh * OVERAGE_RATE // 4))
        else:
            tu_complete.append(z3.IntVal(len(lst)) == z3.IntVal(0))

    # ---------------- recognition ----------------
    rec_by_id = {}
    for r in recs:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            if r["id"] in rec_by_id:
                dup_ok.append(F)
            else:
                rec_by_id[r["id"]] = r

    def _key(r):
        src = r.get("source") if isinstance(r, dict) else None
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in MONTHS:
            return ("R", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTER_ENDS:
            return ("T", src.get("quarter_end"))
        return None

    rec_rules = []
    rev_rules = []
    net = {}
    reversed_ids = set()
    for r in recs:
        if not isinstance(r, dict):
            struct_ok.append(F)
            continue
        per = r.get("period")
        amt = r.get("amount")
        src = r.get("source")
        if not isinstance(r.get("id"), str) or not _period_ok(per) or not _int(amt) \
                or not isinstance(src, dict):
            struct_ok.append(F)
            continue
        rec_rules.append(z3.BoolVal(per <= asp))
        t = src.get("type")
        if t == "retainer_fee":
            mo = src.get("month")
            if mo not in MONTHS:
                rec_rules.append(F)
                continue
            rec_rules.append(z3.BoolVal(per == mo))
            rec_rules.append(z3.IntVal(amt) == z3.IntVal(RETAINER_FEE))
            net.setdefault(("R", mo), []).append(amt)
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTER_ENDS:
                rec_rules.append(F)
                continue
            rec_rules.append(z3.BoolVal(per == qe[:7]))
            rec_rules.append(z3.IntVal(amt) > z3.IntVal(0))
            net.setdefault(("T", qe), []).append(amt)
        elif t == "reversal":
            tid = src.get("reverses")
            reason = src.get("reason")
            tgt = rec_by_id.get(tid) if isinstance(tid, str) else None
            if tgt is None or not isinstance(tgt.get("source"), dict) \
                    or tgt["source"].get("type") == "reversal" \
                    or not _int(tgt.get("amount")) or not _period_ok(tgt.get("period")):
                rev_rules.append(F)
                continue
            if tid in reversed_ids:
                rev_rules.append(F)
            reversed_ids.add(tid)
            rev_rules.append(z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            rev_rules.append(z3.IntVal(amt) == -z3.IntVal(tgt["amount"]))
            rev_rules.append(z3.BoolVal(per >= tgt["period"]))
            k = _key(tgt)
            if k is None:
                rev_rules.append(F)
                continue
            net.setdefault(k, []).append(amt)
        else:
            allowed_kind.append(F)

    rec_complete = []
    for m in MONTHS:
        vals = net.get(("R", m), [])
        if m <= asp:
            rec_complete.append(_zsum(vals) == z3.IntVal(RETAINER_FEE))
        else:
            rec_complete.append(_zsum(vals) == z3.IntVal(0))
    for qe in QUARTER_ENDS:
        vals = net.get(("T", qe), [])
        if qe in q_over:
            rec_complete.append(_zsum(vals) == z3.IntVal(q_over[qe] * OVERAGE_RATE // 4))
        else:
            rec_complete.append(_zsum(vals) == z3.IntVal(0))

    # cumulative revenue within transaction price to date
    total_rev = []
    for vals in net.values():
        total_rev.extend(vals)
    cap = RETAINER_FEE * len([m for m in MONTHS if m <= asp]) + \
        sum(v * OVERAGE_RATE // 4 for v in q_over.values())

    inv += [
        ("records well formed", _all(struct_ok)),
        ("only retainer fee and true-up items/sources allowed", _all(allowed_kind)),
        ("no duplicate ids", _all(dup_ok)),
        ("billing dated on or before as_of", _all(date_rules)),
        ("retainer invoice: $4,100, invoiced in its month, not in advance", _all(ret_bill_rules)),
        ("retainer billed exactly once per elapsed month of term", _all(ret_complete)),
        ("true-up item: $215/h, amount = hours x rate, dated quarter end", _all(tu_bill_rules)),
        ("true-up billed equals computed quarterly overage", _all(tu_complete)),
        ("recognition lines: correct period and amount", _all(rec_rules)),
        ("reversals explicit, exact and single", _all(rev_rules)),
        ("recognised revenue equals earned retainer and overage", _all(rec_complete)),
        ("cumulative revenue within transaction price",
         _zsum(total_rev) <= z3.IntVal(cap)),
    ]
    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could not be evaluated", z3.BoolVal(False))],
                "unknown": []}
