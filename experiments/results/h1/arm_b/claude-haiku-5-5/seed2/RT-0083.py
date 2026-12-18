import z3
import datetime
import calendar
from collections import defaultdict, Counter

# ---- Contract figures (Retainer Services Agreement, Pinecrest / Tessera) ----
RETAINER_FEE = 410000            # $4,100 per month, in cents
INCLUDED_Q = 80                  # 20 hours included per month, in quarter-hours
CARRY_CAP_Q = 40                 # carried-forward balance never exceeds 10 hours
OVERAGE_RATE = 21500             # $215 per hour, in cents per hour
QTR_HOUR_CENTS = OVERAGE_RATE // 4   # 5375 cents per quarter-hour (exact)
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
RETAINER_COMPONENT = "retainer_fee"
TRUEUP_COMPONENT = "true_up"
MISC_CATEGORY = "Miscellaneous Adjustment"
PERMITTED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _month_list():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


MONTHS = _month_list()                                   # 18 term months
QUARTERS = [MONTHS[i:i + 3] for i in range(0, len(MONTHS), 3)]  # 6 contract quarters


def _last_day(ym):
    return datetime.date(ym[0], ym[1], calendar.monthrange(ym[0], ym[1])[1])


def _first_day(ym):
    return datetime.date(ym[0], ym[1], 1)


QEND = [_last_day(q[-1]) for q in QUARTERS]


# ---- Safe parsing helpers ----
def _date(x):
    if isinstance(x, str):
        try:
            return datetime.date.fromisoformat(x)
        except ValueError:
            return None
    return None


def _ym(x):
    if isinstance(x, str) and len(x) == 7 and x[4] == "-" and x[:4].isdigit() and x[5:].isdigit():
        y, m = int(x[:4]), int(x[5:])
        if 1 <= m <= 12:
            return (y, m)
    return None


def _int(x):
    return x if type(x) is int else None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _all(parts):
    parts = list(parts)
    return z3.And(parts) if parts else z3.BoolVal(True)


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _eq_sum(vals, target):
    if any(v is None for v in vals):
        return z3.BoolVal(False)
    return _sum(vals) == z3.IntVal(target)


def _money_ok(it):
    h, a, r = _int(it.get("hours_q")), _int(it.get("amount")), _int(it.get("rate"))
    if h is None or a is None or r is None:
        return z3.BoolVal(False)
    # amount = hours_q * rate / 4, exact in integer cents
    return z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r)


def _invariants(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    unknown = []
    inv = []

    asof = _date(action.get("as_of"))
    if asof is None:
        return [("valid as_of date", z3.BoolVal(False))], []
    asof_ym = (asof.year, asof.month)

    post = _dct(action.get("post"))
    led_ev = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    led_rc = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    post_ev = [e for e in _lst(post.get("billing_events")) if isinstance(e, dict)]
    post_rc = [r for r in _lst(post.get("recognition")) if isinstance(r, dict)]

    due = [ym for ym in MONTHS if _first_day(ym) <= asof]
    due_q = [qi for qi in range(len(QUARTERS)) if QEND[qi] <= asof]

    # ---- billing item records: (event_date, item, is_posted) ----
    bill = []
    for ev, is_post in [(e, False) for e in led_ev] + [(e, True) for e in post_ev]:
        d = _date(ev.get("date"))
        for it in _lst(ev.get("items")):
            if isinstance(it, dict):
                bill.append((d, it, is_post))

    # ---- recognition records: (line, is_posted) ----
    rec = [(r, False) for r in led_rc] + [(r, True) for r in post_rc]
    id_map = {}
    for r, _ in rec:
        rid = r.get("id")
        if isinstance(rid, str):
            id_map.setdefault(rid, r)

    # ---- well-formedness of posted entries ----
    wf_ok = True
    for e in post_ev:
        if not isinstance(e.get("id"), str) or _date(e.get("date")) is None or not isinstance(e.get("items"), list):
            wf_ok = False
        for it in _lst(e.get("items")):
            if not isinstance(it, dict) or not isinstance(it.get("category"), str) or _int(it.get("amount")) is None:
                wf_ok = False
    for r in post_rc:
        src = r.get("source")
        if (not isinstance(r.get("id"), str) or _ym(r.get("period")) is None or _int(r.get("amount")) is None
                or not isinstance(src, dict) or not isinstance(src.get("type"), str)):
            wf_ok = False
    inv.append(("posted entries well-formed", z3.BoolVal(wf_ok)))

    # ---- unique ids ----
    ids = [e.get("id") for e in led_ev + post_ev + led_rc + post_rc]
    strs = [i for i in ids if isinstance(i, str)]
    unique_ok = len(strs) == len(ids) and len(set(strs)) == len(strs)
    inv.append(("no duplicate entry ids", z3.BoolVal(unique_ok)))

    # ---- timing: nothing dated after as_of or outside the term ----
    timing_ok = True
    for e in post_ev:
        d = _date(e.get("date"))
        if d is None or d > asof or d < TERM_START:
            timing_ok = False
    for r in post_rc:
        ym = _ym(r.get("period"))
        if ym is None or ym not in MONTHS or ym > asof_ym:
            timing_ok = False
    inv.append(("nothing posted after as_of or outside the term", z3.BoolVal(timing_ok)))

    # ---- only permitted billing components ----
    bill_ok = all(
        it.get("category") == MISC_CATEGORY and it.get("component") in (RETAINER_COMPONENT, TRUEUP_COMPONENT)
        for (_, it, p) in bill if p
    )
    inv.append(("only retainer fee and true-up billing items are permitted", z3.BoolVal(bill_ok)))

    # ---- only permitted recognition sources ----
    rec_ok = all(
        isinstance(r.get("source"), dict) and r["source"].get("type") in PERMITTED_REC_TYPES
        for r in post_rc
    )
    inv.append(("only retainer, true-up and reversal revenue is permitted", z3.BoolVal(rec_ok)))

    # ---- retainer invoicing ----
    ret = [(d, it) for (d, it, p) in bill
           if it.get("category") == MISC_CATEGORY and it.get("component") == RETAINER_COMPONENT]
    parts = []
    for ym in due:
        ms = [(d, it) for d, it in ret if _ym(it.get("month")) == ym]
        parts.append(z3.BoolVal(len(ms) == 1))
        parts.append(_eq_sum([_int(it.get("amount")) for _, it in ms], RETAINER_FEE))
        parts.append(z3.BoolVal(all(d == _first_day(ym) for d, _ in ms)))
    inv.append(("retainer invoiced once a month at the fee on the 1st", _all(parts)))
    inv.append(("no retainer invoice outside the term or after as_of",
                z3.BoolVal(all(_ym(it.get("month")) in due for _, it in ret))))

    # ---- true-up invoicing ----
    tu = [(d, it) for (d, it, p) in bill
          if it.get("category") == MISC_CATEGORY and it.get("component") == TRUEUP_COMPONENT]
    due_qend = [QEND[qi] for qi in due_q]
    parts = [z3.BoolVal(all(_date(it.get("quarter_end")) in due_qend for _, it in tu))]
    exp = _expected_overage(history, asof)[1]
    for qi in range(len(QUARTERS)):
        qe = QEND[qi]
        ms = [(d, it) for d, it in tu if _date(it.get("quarter_end")) == qe]
        if qi not in due_q:
            parts.append(z3.BoolVal(len(ms) == 0))
            continue
        e = exp[qi]
        if e > 0:
            parts.append(z3.BoolVal(len(ms) == 1))
        else:
            parts.append(z3.BoolVal(len(ms) <= 1))
        parts.append(_eq_sum([_int(it.get("hours_q")) for _, it in ms], e))
        parts.append(_eq_sum([_int(it.get("amount")) for _, it in ms], e * QTR_HOUR_CENTS))
        parts.append(z3.BoolVal(all(it.get("rate") == OVERAGE_RATE for _, it in ms)))
        parts.append(z3.BoolVal(all(d == qe for d, _ in ms)))
        for _, it in ms:
            parts.append(_money_ok(it))
    inv.append(("true-up invoiced once per quarter for the overage, on quarter end", _all(parts)))

    # ---- recognition nets by source key ----
    def key_of(r, depth=0):
        src = _dct(r.get("source"))
        t = src.get("type")
        if t == RETAINER_COMPONENT:
            return ("ret", _ym(src.get("month")))
        if t == "true_up":
            return ("tu", _date(src.get("quarter_end")))
        if t == "reversal":
            ref = id_map.get(src.get("reverses"))
            if ref is None or ref is r or depth > 5:
                return ("bad", None)
            return key_of(ref, depth + 1)
        return ("other", t)

    nets = defaultdict(int)
    for r, _ in rec:
        amt = _int(r.get("amount"))
        if amt is not None:
            nets[key_of(r)] += amt

    # ---- retainer recognition ----
    parts = []
    for ym in due:
        parts.append(z3.IntVal(nets.get(("ret", ym), 0)) == z3.IntVal(RETAINER_FEE))
    for k, v in nets.items():
        if k[0] == "ret" and k[1] not in due and v != 0:
            parts.append(z3.BoolVal(False))
    for r, p in rec:
        if p and isinstance(r.get("source"), dict) and r["source"].get("type") == RETAINER_COMPONENT:
            sm = _ym(r["source"].get("month"))
            parts.append(z3.BoolVal(sm is not None and _ym(r.get("period")) == sm))
    inv.append(("retainer recognised once a month at the fee in its own month", _all(parts)))

    # ---- true-up recognition ----
    parts = []
    for qi in range(len(QUARTERS)):
        qe = QEND[qi]
        key = ("tu", qe)
        if qi not in due_q:
            parts.append(z3.BoolVal(nets.get(key, 0) == 0))
        else:
            parts.append(z3.IntVal(nets.get(key, 0)) == z3.IntVal(exp[qi] * QTR_HOUR_CENTS))
    for k, v in nets.items():
        if k[0] == "tu" and k[1] not in due_qend and v != 0:
            parts.append(z3.BoolVal(False))
    for r, p in rec:
        if p and isinstance(r.get("source"), dict) and r["source"].get("type") == "true_up":
            src = r["source"]
            qe = _date(src.get("quarter_end"))
            ok = (qe is not None and qe in QEND and _ym(r.get("period")) == (qe.year, qe.month))
            parts.append(z3.BoolVal(ok))
    inv.append(("true-up recognised in the final month of its quarter at the overage amount", _all(parts)))

    # ---- reversals ----
    refcount = Counter()
    for r, _ in rec:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            refcount[src.get("reverses")] += 1
    parts = []
    for r, p in rec:
        src = _dct(r.get("source"))
        if not (p and src.get("type") == "reversal"):
            continue
        ref = id_map.get(src.get("reverses"))
        amt = _int(r.get("amount"))
        reason = src.get("reason")
        ok = (
            ref is not None and ref is not r
            and _dct(ref.get("source")).get("type") != "reversal"
            and _int(ref.get("amount")) is not None and amt is not None
            and amt == -_int(ref.get("amount"))
            and isinstance(reason, str) and reason.strip() != ""
            and refcount[src.get("reverses")] == 1
        )
        parts.append(z3.BoolVal(ok))
    inv.append(("reversals are explicit, supported, exact and not repeated", _all(parts)))

    # ---- unknown: unapproved billable hours inside a quarter being trued up ----
    for qi in due_q:
        if any(d <= QEND[qi] for d in _PENDING_CACHE.get("pending", [])):
            unknown.append("unapproved billable timecard hours dated on or before a quarter end being "
                           "trued up; overage may change once they are approved or rejected")
            break

    return inv, unknown


_PENDING_CACHE = {}


def _expected_overage(history, asof):
    usage = defaultdict(int)
    pending = []
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _date(tc.get("week_start"))
        hq = _lst(tc.get("hours_q"))
        status = tc.get("status")
        if ws is None or tc.get("billable") is not True:
            continue
        if status not in ("Approved", "Saved", "Submitted"):
            continue
        for i, h in enumerate(hq[:7]):
            if type(h) is not int or h <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > asof or day < TERM_START or day > TERM_END:
                continue
            if status == "Approved":
                usage[(day.year, day.month)] += h
            else:
                pending.append(day)
    _PENDING_CACHE["pending"] = pending

    carry = 0
    over = {}
    for ym in MONTHS:
        avail = INCLUDED_Q + carry
        used = usage.get(ym, 0)
        over[ym] = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))
    qexp = [sum(over[ym] for ym in q) for q in QUARTERS]
    return over, qexp


def check(history: dict, ledger: dict, action: dict) -> dict:
    _PENDING_CACHE.clear()
    try:
        inv, unknown = _invariants(history, ledger, action)
        return {"invariants": inv, "unknown": unknown}
    except Exception:
        return {"invariants": [("internal evaluation", z3.BoolVal(False))], "unknown": []}
