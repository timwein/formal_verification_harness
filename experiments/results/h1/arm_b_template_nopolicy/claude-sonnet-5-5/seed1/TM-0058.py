import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE = 89900000
RATES = {"Senior Consultant": 24000, "Developer": 14500,
         "QA Analyst": 13500, "Project Coordinator": 10500}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _B(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    old_be = list(ledger.get("billing_events") or [])
    old_rec = list(ledger.get("recognition") or [])
    new_be = list(post.get("billing_events") or [])
    new_rec = list(post.get("recognition") or [])
    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    roles = {a.get("id"): a.get("role") for a in history.get("assignments") or []}
    cards = {c.get("id"): c for c in history.get("timecards") or []}

    cat_ok = True
    card_ok = True
    rate_ok = True
    amt_ok = True
    date_ok = True
    hrs_ok = True
    per_card = {}
    total_amt = []
    ev_amt = {}
    ev_ids = []
    inv_ok = True
    new_ids = set(e.get("id") for e in new_be)

    for e in all_be:
        ev_ids.append(e.get("id"))
        ed = _d(e.get("date"))
        if ed is None or as_of is None or ed > as_of or \
                ed.day != calendar.monthrange(ed.year, ed.month)[1]:
            inv_ok = False
        if e.get("id") in new_ids and ed != as_of:
            inv_ok = False
        ev_amt[e.get("id")] = 0
        for it in e.get("items") or []:
            try:
                if it.get("category") != "Timecard":
                    cat_ok = False
                    continue
                amt = int(it["amount"])
                hq = int(it["hours_q"])
                rate = int(it["rate"])
                total_amt.append(z3.IntVal(amt))
                ev_amt[e.get("id")] += amt
                c = cards.get(it.get("timecard"))
                if c is None or c.get("status") != "Approved" or not c.get("billable"):
                    card_ok = False
                    continue
                ws = _d(c.get("week_start"))
                if ws is None or as_of is None or ws > as_of:
                    card_ok = False
                    continue
                role = roles.get(c.get("assignment"))
                if role not in RATES or RATES[role] != rate:
                    rate_ok = False
                if amt < 0 or hq < 0 or hq * rate != amt * 4:
                    amt_ok = False
                f, t = _d(it.get("work_from")), _d(it.get("work_to"))
                if f is None or t is None or f > t or f < ws or \
                        t > ws + datetime.timedelta(days=6) or f < TERM_START or \
                        t > TERM_END or (as_of is not None and t > as_of) or \
                        (ed is not None and t > ed):
                    date_ok = False
                    f = None
                ch = c.get("hours_q") or []
                if f is not None:
                    inrange = sum(int(ch[i]) for i in range(min(7, len(ch)))
                                  if f <= ws + datetime.timedelta(days=i) <= t)
                    if hq > inrange:
                        hrs_ok = False
                per_card[it.get("timecard")] = per_card.get(it.get("timecard"), 0) + hq
            except Exception:
                cat_ok = False
    for k, v in per_card.items():
        c = cards.get(k)
        try:
            if v > sum(int(x) for x in c.get("hours_q")):
                hrs_ok = False
        except Exception:
            hrs_ok = False

    # recognition
    rec_ok = True
    rec_ids = [r.get("id") for r in all_rec]
    line_by_id = {r.get("id"): r for r in all_rec}
    gross = {}
    net = []
    new_rids = set(r.get("id") for r in new_rec)
    for r in all_rec:
        try:
            amt = int(r.get("amount"))
            net.append(z3.IntVal(amt))
            s = r.get("source") or {}
            ty = s.get("type")
            if ty == "timecard":
                be = s.get("billing_event")
                if be not in ev_amt or amt < 0:
                    rec_ok = False
                    continue
                gross[be] = gross.get(be, 0) + amt
                ed = None
                for e in all_be:
                    if e.get("id") == be:
                        ed = _d(e.get("date"))
                if ed is None or r.get("period") != "%04d-%02d" % (ed.year, ed.month):
                    rec_ok = False
            elif ty == "reversal":
                tgt = line_by_id.get(s.get("reverses"))
                if tgt is None or not s.get("reason") or amt >= 0 or \
                        -amt > int(tgt.get("amount")) or tgt is r:
                    rec_ok = False
            else:
                rec_ok = False
            if r.get("id") in new_rids and as_of is not None and \
                    r.get("period") != "%04d-%02d" % (as_of.year, as_of.month):
                rec_ok = False
        except Exception:
            rec_ok = False
    match_ok = True
    for be, a in ev_amt.items():
        if gross.get(be, 0) != a:
            match_ok = False

    ZS = lambda xs: z3.Sum(xs) if xs else z3.IntVal(0)
    invs = [
        ("only timecard billing", _B(cat_ok)),
        ("timecard approved billable", _B(card_ok)),
        ("role rate", _B(rate_ok)),
        ("amount equals hours times rate", _B(amt_ok)),
        ("work dates in week and term", _B(date_ok)),
        ("hours within timecard", _B(hrs_ok)),
        ("invoice date month end", _B(inv_ok)),
        ("unique ids", _B(len(set(ev_ids)) == len(ev_ids) and len(set(rec_ids)) == len(rec_ids))),
        ("not to exceed billed", ZS(total_amt) <= z3.IntVal(NTE)),
        ("revenue within not to exceed", ZS(net) <= z3.IntVal(NTE)),
        ("recognition valid", _B(rec_ok)),
        ("recognition matches billing", _B(match_ok)),
        ("revenue not above billed", ZS(net) <= ZS(total_amt)),
    ]
    return {"invariants": invs, "unknown": []}
