import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement
# Brightwater Advisory Partners, Inc. -> Coppermine Logistics, Inc.
# Agreement date 2026-03-31. No change orders recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
MONTHLY_FEE = 700000            # $7,000.00 in cents
INCLUDED_Q = 160                # 40 hours in quarter-hours
CARRY_CAP_Q = 160               # carried balance never exceeds 40 hours
OVERAGE_RATE = 17500            # $175 per hour in cents
QUARTERS = [                    # (quarter_end, months, month in which earned)
    ("2026-06-30", ["2026-04", "2026-05", "2026-06"], "2026-06"),
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"], "2026-09"),
]
QUARTER_ENDS = [q[0] for q in QUARTERS]
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        datetime.date(int(s[:4]), int(s[5:7]), 1)
        return s
    except Exception:
        return None


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _I(x):
    return z3.IntVal(int(x))


def _sum(vals):
    vals = [_I(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")

    # ------------------------------------------------------------------
    # Usage per month from approved, billable timecards (days <= as_of)
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        if tc.get("status") != "Approved" or tc.get("billable") is False:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            if not _int(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[d.strftime("%Y-%m")] += h

    carry = 0
    month_over = {}
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        if u > avail:
            month_over[m] = u - avail
            carry = 0
        else:
            month_over[m] = 0
            carry = min(CARRY_CAP_Q, avail - u)
    quarter_over_q = {qe: sum(month_over[m] for m in ms) for qe, ms, _ in QUARTERS}
    quarter_earn_month = {qe: em for qe, _, em in QUARTERS}
    quarter_due = {qe: (_date(qe) <= as_of) for qe in QUARTER_ENDS}

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    old_be = _list(ledger.get("billing_events"))
    new_be = _list(post.get("billing_events"))
    all_be = old_be + new_be

    be_ids = []
    retainer_bill = {m: [] for m in TERM_MONTHS}
    trueup_bill_amt = {qe: [] for qe in QUARTER_ENDS}
    trueup_bill_hrs = {qe: [] for qe in QUARTER_ENDS}

    for idx, be in enumerate(all_be):
        be = _dict(be)
        bid = be.get("id")
        tag = str(bid)
        be_ids.append(bid)
        bdate = _date(be.get("date"))
        if bdate is None:
            inv.append(("billing event %s has a valid date" % tag, F))
            continue
        inv.append(("billing event %s not dated after as_of" % tag,
                    _I(bdate.toordinal()) <= _I(as_of.toordinal())))
        items = be.get("items")
        if not isinstance(items, list):
            inv.append(("billing event %s has items" % tag, F))
            continue
        for j, it in enumerate(items):
            it = _dict(it)
            itag = "%s item %d" % (tag, j)
            cat = it.get("category")
            comp = it.get("component")
            amt = it.get("amount")
            if cat != "Miscellaneous Adjustment" or comp not in ("retainer_fee", "true_up"):
                inv.append(("%s: only retainer fee and true-up items allowed" % itag, F))
                continue
            if not _int(amt):
                inv.append(("%s: integer amount" % itag, F))
                continue
            if comp == "retainer_fee":
                m = _month(it.get("month"))
                if m is None or m not in TERM_MONTHS:
                    inv.append(("%s: retainer month within term" % itag, F))
                    continue
                inv.append(("%s: retainer invoiced on first day of month" % itag,
                            z3.BoolVal(bdate.strftime("%Y-%m-%d") == m + "-01")))
                retainer_bill[m].append(amt)
            else:
                qe = it.get("quarter_end")
                hq = it.get("hours_q")
                rate = it.get("rate")
                if qe not in QUARTER_ENDS:
                    inv.append(("%s: true-up quarter end is a Contract Quarter end" % itag, F))
                    continue
                if not _int(hq) or not _int(rate):
                    inv.append(("%s: true-up hours and rate are integers" % itag, F))
                    continue
                inv.append(("%s: true-up invoiced on last day of quarter" % itag,
                            z3.BoolVal(bdate.strftime("%Y-%m-%d") == qe)))
                inv.append(("%s: true-up rate is $175/hour" % itag,
                            _I(rate) == _I(OVERAGE_RATE)))
                inv.append(("%s: true-up amount equals hours x rate" % itag,
                            _I(amt) * 4 == _I(hq) * _I(rate)))
                trueup_bill_amt[qe].append(amt)
                trueup_bill_hrs[qe].append(hq)

    inv.append(("billing event ids unique",
                z3.BoolVal(len(be_ids) == len(set(map(str, be_ids))) and None not in be_ids)))

    for m in TERM_MONTHS:
        due = (m + "-01") <= as_of.strftime("%Y-%m-%d")
        target = MONTHLY_FEE if due else 0
        inv.append(("retainer fee for %s billed exactly once%s" % (m, "" if due else " (not yet due)"),
                    _sum(retainer_bill[m]) == _I(target)))

    for qe in QUARTER_ENDS:
        if quarter_due[qe]:
            oq = quarter_over_q[qe]
            inv.append(("true-up hours billed for quarter ending %s equal overage" % qe,
                        _sum(trueup_bill_hrs[qe]) == _I(oq)))
            inv.append(("true-up amount billed for quarter ending %s equals overage x $175" % qe,
                        _sum(trueup_bill_amt[qe]) * 4 == _I(oq) * _I(OVERAGE_RATE)))
        else:
            inv.append(("no true-up billed before quarter ending %s closes" % qe,
                        z3.And(_sum(trueup_bill_amt[qe]) == 0, _sum(trueup_bill_hrs[qe]) == 0)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    old_rec = _list(ledger.get("recognition"))
    new_rec = _list(post.get("recognition"))
    all_rec = [_dict(r) for r in old_rec + new_rec]

    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("recognition line ids unique",
                z3.BoolVal(len(rec_ids) == len(set(map(str, rec_ids))) and None not in rec_ids)))

    by_id = {}
    for pos, r in enumerate(all_rec):
        if r.get("id") is not None and str(r.get("id")) not in by_id:
            by_id[str(r.get("id"))] = (pos, r)

    retainer_rec = {m: [] for m in TERM_MONTHS}
    trueup_rec = {qe: [] for qe in QUARTER_ENDS}
    reversed_total = {}

    def key_of(r):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            m = _month(src.get("month"))
            if m in TERM_MONTHS:
                return ("R", m)
        if t == "true_up":
            qe = src.get("quarter_end")
            if qe in QUARTER_ENDS:
                return ("Q", qe)
        return None

    for pos, r in enumerate(all_rec):
        tag = str(r.get("id"))
        per = _month(r.get("period"))
        amt = r.get("amount")
        src = _dict(r.get("source"))
        t = src.get("type")
        if per is None or not _int(amt):
            inv.append(("recognition %s has valid period and amount" % tag, F))
            continue
        inv.append(("recognition %s period not after as_of month" % tag,
                    z3.BoolVal(per <= as_of_month)))
        if t not in ALLOWED_REC_TYPES:
            inv.append(("recognition %s: source type allowed by contract" % tag, F))
            continue
        if t == "retainer_fee":
            k = key_of(r)
            if k is None:
                inv.append(("recognition %s: retainer month within term" % tag, F))
                continue
            inv.append(("recognition %s: retainer earned in its month" % tag,
                        z3.BoolVal(per == k[1])))
            inv.append(("recognition %s: positive amount" % tag, _I(amt) > 0))
            retainer_rec[k[1]].append(amt)
        elif t == "true_up":
            k = key_of(r)
            if k is None:
                inv.append(("recognition %s: true-up quarter end valid" % tag, F))
                continue
            inv.append(("recognition %s: true-up earned in final month of quarter" % tag,
                        z3.BoolVal(per == quarter_earn_month[k[1]])))
            inv.append(("recognition %s: positive amount" % tag, _I(amt) > 0))
            trueup_rec[k[1]].append(amt)
        else:
            target_id = src.get("reverses")
            reason = src.get("reason")
            tgt = by_id.get(str(target_id)) if target_id is not None else None
            if tgt is None or tgt[0] >= pos:
                inv.append(("recognition %s: reverses an earlier line" % tag, F))
                continue
            tr = tgt[1]
            tsrc = _dict(tr.get("source"))
            tamt = tr.get("amount")
            tper = _month(tr.get("period"))
            k = key_of(tr)
            if tsrc.get("type") == "reversal" or k is None or not _int(tamt) or tper is None:
                inv.append(("recognition %s: reverses a valid revenue line" % tag, F))
                continue
            inv.append(("recognition %s: reversal has a stated reason" % tag,
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            inv.append(("recognition %s: reversal amount negative" % tag, _I(amt) < 0))
            inv.append(("recognition %s: reversal not before reversed line's period" % tag,
                        z3.BoolVal(per >= tper)))
            reversed_total.setdefault(str(target_id), [tamt, []])[1].append(amt)
            if k[0] == "R":
                retainer_rec[k[1]].append(amt)
            else:
                trueup_rec[k[1]].append(amt)

    for tid, (tamt, amts) in reversed_total.items():
        inv.append(("reversals of %s do not exceed the line" % tid,
                    _sum(amts) + _I(tamt) >= 0))

    for m in TERM_MONTHS:
        due = m <= as_of_month
        target = MONTHLY_FEE if due else 0
        inv.append(("retainer revenue for %s recognised exactly once%s" % (m, "" if due else " (not yet earned)"),
                    _sum(retainer_rec[m]) == _I(target)))

    for qe in QUARTER_ENDS:
        if quarter_due[qe]:
            oq = quarter_over_q[qe]
            inv.append(("true-up revenue for quarter ending %s equals overage x $175" % qe,
                        _sum(trueup_rec[qe]) * 4 == _I(oq) * _I(OVERAGE_RATE)))
        else:
            inv.append(("no true-up revenue before quarter ending %s closes" % qe,
                        _sum(trueup_rec[qe]) == 0))

    return {"invariants": inv, "unknown": unknown}
