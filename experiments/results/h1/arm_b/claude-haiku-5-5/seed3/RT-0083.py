import datetime
import calendar
from collections import defaultdict

import z3

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement (Tessera / Pinecrest)
# Money in integer cents; hours in integer quarter-hours.
# No Change Orders are in the record, so none are applied.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
RETAINER_CENTS = 410000          # $4,100 per month, invoiced 1st, earned in month
INCLUDED_Q = 80                  # 20 hours included per month
CARRY_CAP_Q = 40                 # carried-forward balance never exceeds 10 hours
RATE = 21500                     # $215 per hour, in cents
assert RATE % 4 == 0
Q_CENTS = RATE // 4              # cents per quarter-hour (5375)
NM = 18                          # months in the Term

# Term months, index 0 = 2025-11 ... 17 = 2027-04
MONTHS = []
_y, _m = 2025, 11
for _ in range(NM):
    MONTHS.append((_y, _m))
    _m += 1
    if _m > 12:
        _m = 1
        _y += 1


def _ym(y, m):
    return "%04d-%02d" % (y, m)


MONTH_STR = [_ym(y, m) for y, m in MONTHS]
MONTH_IDX = {s: i for i, s in enumerate(MONTH_STR)}


def _month_first(i):
    y, m = MONTHS[i]
    return datetime.date(y, m, 1)


def _month_last(i):
    y, m = MONTHS[i]
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


# Contract Quarters: 3 months each from the start of the Term
QUARTERS = [(3 * q, 3 * q + 2) for q in range(NM // 3)]
QEND = [_month_last(b) for _, b in QUARTERS]
QEND_STR = [d.isoformat() for d in QEND]
QEND_IDX = {s: q for q, s in enumerate(QEND_STR)}


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ii(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _sget(d, k):
    v = d.get(k)
    return v if isinstance(v, str) else None


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


def check(history: dict, ledger: dict, action: dict) -> dict:
    unknown = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_valid", z3.BoolVal(False))], "unknown": []}
    as_of_ym = as_of.isoformat()[:7]

    state = {"wf": True}

    def lst(x):
        if x is None:
            return []
        if isinstance(x, list):
            return x
        state["wf"] = False
        return []

    post = action.get("post")
    post = post if isinstance(post, dict) else {}
    if action.get("post") is not None and not isinstance(action.get("post"), dict):
        state["wf"] = False

    be_all = lst(ledger.get("billing_events")) + lst(post.get("billing_events"))
    rec_all = lst(ledger.get("recognition")) + lst(post.get("recognition"))

    for ev in be_all:
        if not isinstance(ev, dict) or not isinstance(ev.get("items", []), list):
            state["wf"] = False
    for ln in rec_all:
        if not isinstance(ln, dict) or not isinstance(ln.get("source", {}), dict):
            state["wf"] = False
    be_all = [e for e in be_all if isinstance(e, dict) and isinstance(e.get("items", []), list)]
    rec_all = [l for l in rec_all if isinstance(l, dict) and isinstance(l.get("source", {}), dict)]

    # ---------------- Timecard-derived hours (Approved + billable only) -------
    used = [0] * NM           # quarter-hours used per term month
    pending = [0] * (NM // 3) # saved/submitted billable quarter-hours per quarter
    for tc in lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _pdate(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        billable = tc.get("billable") is True
        status = tc.get("status")
        for i, h in enumerate(hrs[:7]):
            if not _ii(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            mi = (d.year - 2025) * 12 + d.month - 11
            if not (0 <= mi < NM):
                continue
            if billable and status == "Approved":
                used[mi] += h
            elif billable and status in ("Saved", "Submitted"):
                pending[mi // 3] += h

    # ---------------- Monthly carry-forward and overage ----------------------
    over = [0] * NM
    carry = 0
    for i in range(NM):
        if _month_first(i) > as_of:
            break
        avail = INCLUDED_Q + carry
        u = used[i]
        over[i] = max(0, u - avail)
        carry = min(max(0, avail - u), CARRY_CAP_Q)
    qover = [sum(over[a:b + 1]) for a, b in QUARTERS]
    q_due = [QEND[q] <= as_of for q in range(len(QUARTERS))]

    for q in range(len(QUARTERS)):
        if q_due[q] and pending[q] > 0:
            unknown.append(
                "Saved or submitted billable hours in quarter ending %s are not approved; "
                "the true-up may change once they are decided" % QEND_STR[q])

    # ---------------- Expected figures per obligation ------------------------
    exp_rec = {}
    exp_bill = {}
    exp_bill_hours = {}
    for i in range(NM):
        k = "ret:" + MONTH_STR[i]
        v = RETAINER_CENTS if MONTH_STR[i] <= as_of_ym else 0
        exp_rec[k] = v
        exp_bill[k] = v
    for q in range(len(QUARTERS)):
        k = "tu:" + QEND_STR[q]
        if q_due[q]:
            exp_rec[k] = qover[q] * Q_CENTS
            exp_bill[k] = qover[q] * Q_CENTS
            exp_bill_hours[k] = qover[q]
        else:
            exp_rec[k] = 0
            exp_bill[k] = 0
            exp_bill_hours[k] = 0

    # ---------------- Recognition lines ---------------------------------------
    rec_by_id = {}
    for ln in rec_all:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in rec_by_id:
            rec_by_id[lid] = ln

    def key_of(line, depth=0):
        if not isinstance(line, dict):
            return None
        src = line.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            m = _sget(src, "month")
            return ("ret:" + m) if (m is not None and m in MONTH_IDX) else None
        if t == "true_up":
            qe = _sget(src, "quarter_end")
            return ("tu:" + qe) if (qe is not None and qe in QEND_IDX) else None
        if t == "reversal":
            if depth > 0:
                return None
            ref = _sget(src, "reverses")
            if ref is None:
                return None
            tgt = rec_by_id.get(ref)
            if tgt is None:
                return None
            tsrc = tgt.get("source")
            if not isinstance(tsrc, dict) or tsrc.get("type") not in ("retainer_fee", "true_up"):
                return None
            return key_of(tgt, depth + 1)
        return None

    rec_net = defaultdict(int)
    rec_active = defaultdict(int)
    reversed_ids = defaultdict(int)
    for ln in rec_all:
        src = ln.get("source")
        if isinstance(src, dict) and src.get("type") == "reversal":
            ref = _sget(src, "reverses")
            if ref is not None:
                reversed_ids[ref] += 1
    for ln in rec_all:
        k = key_of(ln)
        if k is None:
            continue
        amt = ln.get("amount")
        if _ii(amt):
            rec_net[k] += amt
        src = ln.get("source")
        if isinstance(src, dict) and src.get("type") in ("retainer_fee", "true_up"):
            lid = ln.get("id")
            if not (isinstance(lid, str) and reversed_ids.get(lid, 0) > 0):
                rec_active[k] += 1

    # Recognition invariants
    kinds_rec_ok = all(
        isinstance(ln.get("source"), dict)
        and ln["source"].get("type") in ("retainer_fee", "true_up", "reversal")
        for ln in rec_all)

    period_ok = True
    for ln in rec_all:
        per = ln.get("period")
        if not isinstance(per, str) or per > as_of_ym:
            period_ok = False
            continue
        src = ln["source"]
        t = src.get("type")
        if t == "retainer_fee":
            if per != _sget(src, "month"):
                period_ok = False
        elif t == "true_up":
            qe = _sget(src, "quarter_end")
            if qe not in QEND_IDX:
                period_ok = False
            else:
                q = QEND_IDX[qe]
                if per != MONTH_STR[QUARTERS[q][1]]:
                    period_ok = False

    reversal_ok = True
    rev_targets = defaultdict(int)
    for ln in rec_all:
        src = ln.get("source")
        if not isinstance(src, dict) or src.get("type") != "reversal":
            continue
        ref = _sget(src, "reverses")
        tgt = rec_by_id.get(ref) if ref is not None else None
        if tgt is None or key_of(tgt) is None:
            reversal_ok = False
            continue
        rev_targets[ref] += 1
        if not _ii(ln.get("amount")) or not _ii(tgt.get("amount")):
            reversal_ok = False
        elif ln["amount"] != -tgt["amount"]:
            reversal_ok = False
        r = src.get("reason")
        if not isinstance(r, str) or not r.strip():
            reversal_ok = False
    for ref, n in rev_targets.items():
        if n > 1:
            reversal_ok = False

    # Billing items
    def bill_key(item):
        if item.get("category") != "Miscellaneous Adjustment":
            return None
        comp = item.get("component")
        if comp == "retainer_fee":
            m = _sget(item, "month")
            return ("ret:" + m) if (m is not None and m in MONTH_IDX) else None
        if comp == "true_up":
            qe = _sget(item, "quarter_end")
            return ("tu:" + qe) if (qe is not None and qe in QEND_IDX) else None
        return None

    def item_ok(ev_date, item):
        cat = item.get("category")
        comp = item.get("component")
        if cat != "Miscellaneous Adjustment" or ev_date is None:
            return False
        amt = item.get("amount")
        if comp == "retainer_fee":
            m = _sget(item, "month")
            if m is None or m not in MONTH_IDX:
                return False
            return _ii(amt) and amt == RETAINER_CENTS and ev_date == _month_first(MONTH_IDX[m])
        if comp == "true_up":
            qe = _sget(item, "quarter_end")
            if qe is None or qe not in QEND_IDX:
                return False
            hrs = item.get("hours_q")
            rate = item.get("rate")
            if not (_ii(hrs) and _ii(rate) and _ii(amt)):
                return False
            return hrs > 0 and rate == RATE and 4 * amt == hrs * rate and ev_date == QEND[QEND_IDX[qe]]
        return False

    bill_net = defaultdict(int)
    bill_hours = defaultdict(int)
    item_terms = []
    kinds_bill_ok = True
    dates_ok = True
    for ev in be_all:
        ev_date = _pdate(ev.get("date"))
        if ev_date is None or ev_date > as_of:
            dates_ok = False
        for item in ev.get("items", []):
            if not isinstance(item, dict):
                kinds_bill_ok = False
                continue
            if item.get("category") != "Miscellaneous Adjustment" or item.get("component") not in (
                    "retainer_fee", "true_up"):
                kinds_bill_ok = False
            item_terms.append(z3.BoolVal(item_ok(ev_date, item)))
            k = bill_key(item)
            if k is None:
                continue
            amt = item.get("amount")
            if _ii(amt):
                bill_net[k] += amt
            if k.startswith("tu:") and _ii(item.get("hours_q")):
                bill_hours[k] += item["hours_q"]

    # Event IDs and line IDs unique
    ev_ids = [e.get("id") for e in be_all if isinstance(e.get("id"), str)]
    ln_ids = [l.get("id") for l in rec_all if isinstance(l.get("id"), str)]
    ids_ok = len(set(ev_ids)) == len(ev_ids) and len(set(ln_ids)) == len(ln_ids)

    # ---------------- Build Z3 invariants --------------------------------------
    rec_keys = sorted(set(exp_rec) | set(rec_net))
    rec_terms = [z3.IntVal(rec_net.get(k, 0)) == z3.IntVal(exp_rec.get(k, 0)) for k in rec_keys]
    active_terms = [z3.BoolVal(rec_active.get(k, 0) <= 1) for k in exp_rec]

    bill_keys = sorted(set(exp_bill) | set(bill_net))
    bill_terms = [z3.IntVal(bill_net.get(k, 0)) == z3.IntVal(exp_bill.get(k, 0)) for k in bill_keys]
    hours_terms = [z3.IntVal(bill_hours.get(k, 0)) == z3.IntVal(v) for k, v in exp_bill_hours.items()]

    future_ok = True
    for ev in be_all:
        d = _pdate(ev.get("date"))
        if d is None or d > as_of:
            future_ok = False
    if any(not isinstance(l.get("period"), str) or l.get("period") > as_of_ym for l in rec_all):
        future_ok = False

    invariants = [
        ("well_formed_records", z3.BoolVal(state["wf"])),
        ("no_postings_after_as_of", z3.BoolVal(future_ok and dates_ok)),
        ("billing_items_allowed_for_this_contract", z3.BoolVal(kinds_bill_ok)),
        ("recognition_sources_allowed_for_this_contract", z3.BoolVal(kinds_rec_ok)),
        ("billing_item_amounts_terms_and_dates", _conj(item_terms)),
        ("billing_net_per_obligation_and_month", _conj(bill_terms)),
        ("billing_true_up_hours_match_overage", _conj(hours_terms)),
        ("recognition_net_per_obligation", _conj(rec_terms)),
        ("recognition_period_matches_obligation", z3.BoolVal(period_ok)),
        ("one_active_line_per_obligation", _conj(active_terms)),
        ("reversals_explicit_and_matched", z3.BoolVal(reversal_ok)),
        ("unique_event_and_line_ids", z3.BoolVal(ids_ok)),
    ]

    return {"invariants": invariants, "unknown": unknown}
