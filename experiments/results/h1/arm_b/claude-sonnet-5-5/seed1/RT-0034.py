import z3
import datetime
import calendar

MONTHS = ["2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08",
          "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02"]
CARRY_CAP = 160 * 4


def _fee(m):
    if m >= "2026-09":
        return 2880000
    if m >= "2026-05":
        return 3970000
    return 3840000


def _incl(m):
    return (120 if m >= "2026-09" else 160) * 4


def _rate(qend):
    return 28000 if qend >= "2027-01-01" else 26000


def _qend(i):
    m = MONTHS[i]
    y, mo = int(m[:4]), int(m[5:])
    return "%s-%02d" % (m, calendar.monthrange(y, mo)[1])


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _first(m):
    return m + "-01"


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    aom = as_of[:7]

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # hours per month from approved billable timecards
    hours = {m: 0 for m in MONTHS}
    seen = set()
    asg = {}
    for tc in history.get("timecards") or []:
        tid = tc.get("id")
        if tid in seen:
            continue
        seen.add(tid)
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        try:
            ws = datetime.date.fromisoformat(tc["week_start"])
            for i, h in enumerate(tc["hours_q"][:7]):
                d = ws + datetime.timedelta(days=i)
                if d.isoformat() > as_of:
                    continue
                k = d.isoformat()[:7]
                if k in hours and isinstance(h, int):
                    hours[k] += h
        except Exception:
            pass

    # expected overage per quarter
    over = {}
    carry = 0
    ov_q = 0
    for i, m in enumerate(MONTHS):
        if i % 3 == 0:
            carry = 0
            ov_q = 0
        avail = _incl(m) + carry
        used = hours[m]
        ov_q += max(0, used - avail)
        carry = min(CARRY_CAP, max(0, avail - used))
        if i % 3 == 2 or i == len(MONTHS) - 1:
            over[i // 3] = ov_q

    inv = []
    bad_items = 0
    bad_recs = 0
    late = 0
    ret_bill = {}
    ret_bill_bad_date = 0
    tu_bill = {}
    tu_bad = 0
    for ev in events:
        edate = str(ev.get("date", ""))
        if edate > as_of or edate == "":
            late += 1
        for it in ev.get("items") or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if amt is None:
                bad_items += 1
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                ret_bill.setdefault(m, []).append(amt)
                if m not in MONTHS or edate != _first(str(m)):
                    ret_bill_bad_date += 1
            elif comp == "true_up":
                qe = it.get("quarter_end")
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                tu_bill.setdefault(qe, []).append((amt, h, r))
                if edate != qe:
                    tu_bad += 1
            else:
                bad_items += 1
    inv.append(("only retainer_fee and true_up billing items", z3.BoolVal(bad_items == 0)))
    inv.append(("billing not dated after as_of", z3.BoolVal(late == 0)))
    inv.append(("retainer invoice dated first of its month", z3.BoolVal(ret_bill_bad_date == 0)))
    inv.append(("true-up invoice dated quarter end", z3.BoolVal(tu_bad == 0)))

    qends = {_qend(q * 3 + 2 if q * 3 + 2 < len(MONTHS) else len(MONTHS) - 1): q for q in range(4)}

    # retainer billing
    ok_unknown_month = all(m in MONTHS for m in ret_bill)
    inv.append(("retainer billed only for term months", z3.BoolVal(ok_unknown_month)))
    for m in MONTHS:
        due = m <= aom
        lst = ret_bill.get(m, [])
        if due:
            e = z3.And(z3.BoolVal(len(lst) == 1),
                       z3.Sum([z3.IntVal(a) for a in lst] + [z3.IntVal(0)]) == z3.IntVal(_fee(m)))
        else:
            e = z3.BoolVal(len(lst) == 0)
        inv.append(("retainer fee billing " + m, e))

    # true-up billing
    inv.append(("true-up only for contract quarter ends", z3.BoolVal(all(k in qends for k in tu_bill))))
    for qe, q in qends.items():
        lst = tu_bill.get(qe, [])
        ended = qe <= as_of
        ov = over[q]
        rate = _rate(qe)
        if not ended:
            e = z3.BoolVal(len(lst) == 0)
        elif ov == 0:
            e = z3.BoolVal(all(a == 0 for a, h, r in lst) and len(lst) <= 1)
        else:
            if len(lst) == 1 and lst[0][1] is not None and lst[0][2] is not None:
                a, h, r = lst[0]
                e = z3.And(z3.IntVal(h) == ov, z3.IntVal(r) == rate,
                           z3.IntVal(a) == z3.IntVal(ov * rate // 4))
            else:
                e = z3.BoolVal(False)
        inv.append(("true-up billing " + qe, e))

    # recognition
    ret_rec = {}
    tu_rec = {}
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _int(r.get("amount"))
        per = str(r.get("period", ""))
        if amt is None or per > aom or per == "":
            bad_recs += 1
            continue
        if t == "retainer_fee":
            ret_rec.setdefault(src.get("month"), []).append((per, amt))
        elif t == "true_up":
            tu_rec.setdefault(src.get("quarter_end"), []).append((per, amt))
        else:
            bad_recs += 1
    inv.append(("only valid retainer_fee and true_up recognition", z3.BoolVal(bad_recs == 0)))
    inv.append(("recognition for known months only",
                z3.BoolVal(all(m in MONTHS for m in ret_rec) and all(k in qends for k in tu_rec))))
    for m in MONTHS:
        lst = ret_rec.get(m, [])
        if m <= aom:
            e = z3.And(z3.BoolVal(len(lst) == 1),
                       z3.BoolVal(all(p == m for p, a in lst)),
                       z3.Sum([z3.IntVal(a) for p, a in lst] + [z3.IntVal(0)]) == z3.IntVal(_fee(m)))
        else:
            e = z3.BoolVal(len(lst) == 0)
        inv.append(("retainer recognition " + m, e))
    for qe, q in qends.items():
        lst = tu_rec.get(qe, [])
        ov = over[q]
        fm = MONTHS[min(q * 3 + 2, len(MONTHS) - 1)]
        exp = ov * _rate(qe) // 4
        if qe > as_of:
            e = z3.BoolVal(len(lst) == 0)
        elif ov == 0:
            e = z3.BoolVal(all(a == 0 for p, a in lst) and len(lst) <= 1)
        else:
            e = z3.And(z3.BoolVal(len(lst) == 1),
                       z3.BoolVal(all(p == fm for p, a in lst)),
                       z3.Sum([z3.IntVal(a) for p, a in lst] + [z3.IntVal(0)]) == z3.IntVal(exp))
        inv.append(("true-up recognition " + qe, e))

    return {"invariants": inv, "unknown": []}
