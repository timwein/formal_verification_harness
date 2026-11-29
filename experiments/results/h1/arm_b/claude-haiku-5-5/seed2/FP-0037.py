import z3
import datetime
import calendar

CONTRACT_FEE = 610000
MILESTONE_AMOUNT = {"M1": 232000, "M2": 174000, "M3": 173500}
MILESTONES = ["M1", "M2", "M3"]
HOLDBACK = 30500
ALLOWED_BILL_CATEGORIES = {"Milestone", "Miscellaneous Adjustment"}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}
ALLOWED_REC_TYPES = {"milestone", "holdback", "reversal"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except ValueError:
        return None
    if 1 <= m <= 12 and 1 <= y <= 9999:
        return (y, m)
    return None


def _period_end(p):
    y, m = p
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _list(d, key):
    if not isinstance(d, dict):
        return []
    v = d.get(key)
    return v if isinstance(v, list) else []


def _and(terms):
    if not terms:
        return z3.BoolVal(True)
    return z3.And(*terms)


def _sum(terms):
    if not terms:
        return z3.IntVal(0)
    return z3.Sum(*terms)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}
    asof_period = (as_of.year, as_of.month)

    # ---- Acceptance facts as of the action date -------------------------
    acc = {m: [] for m in MILESTONES}
    for a in _list(history, "approvals"):
        if not isinstance(a, dict):
            continue
        d = _date(a.get("actual_date"))
        m = a.get("milestone")
        if m in acc and d is not None and d <= as_of:
            acc[m].append(d)

    claims = [c for c in _list(history, "claims") if isinstance(c, dict)]
    dets = [x for x in _list(history, "determinations") if isinstance(x, dict)]

    # Only the M2 substantial-completion judgment is a Client determination
    # the contract provides for.
    m2_judgments = set()
    for c in claims:
        if c.get("milestone") == "M2":
            cd = _date(c.get("claimed_date"))
            if cd is not None and cd <= as_of:
                m2_judgments.add(c.get("judgment"))
    decided = set()
    for x in dets:
        j = x.get("judgment")
        dd = _date(x.get("date"))
        if j in m2_judgments and dd is not None and dd <= as_of:
            decided.add(j)
            if x.get("granted") is True:
                acc["M2"].append(dd)
    pending_m2 = m2_judgments - decided

    acc_date = {m: (min(acc[m]) if acc[m] else None) for m in MILESTONES}
    if all(acc_date[m] is not None for m in MILESTONES):
        final_date = max(acc_date[m] for m in MILESTONES)
    else:
        final_date = None

    wf = True  # well-formedness flag

    # ---- Collect billing items ------------------------------------------
    bill = []  # (event_date, item, is_post)
    event_ids = []
    for src, is_post in ((ledger, False), (post, True)):
        for ev in _list(src, "billing_events"):
            if not isinstance(ev, dict):
                wf = False
                continue
            event_ids.append(ev.get("id"))
            ed = _date(ev.get("date"))
            if ed is None or ed > as_of:
                wf = False
            items = ev.get("items")
            if not isinstance(items, list):
                wf = False
                continue
            for it in items:
                if not isinstance(it, dict):
                    wf = False
                    continue
                bill.append((ed, it, is_post))

    # ---- Collect recognition lines --------------------------------------
    recs = []  # (line, is_post)
    rec_ids = []
    for src, is_post in ((ledger, False), (post, True)):
        for line in _list(src, "recognition"):
            if not isinstance(line, dict):
                wf = False
                continue
            rec_ids.append(line.get("id"))
            recs.append((line, is_post))

    all_ids = [i for i in event_ids + rec_ids]
    if len(set(map(repr, all_ids))) != len(all_ids):
        wf = False

    # Map of recognition ids to (key, amount, type)
    id_map = {}
    for line, _ in recs:
        src = line.get("source") if isinstance(line.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(line.get("amount"))
        if typ == "milestone":
            key = ("milestone", src.get("milestone"))
        elif typ == "holdback":
            key = ("holdback", None)
        else:
            key = None
        if line.get("id") is not None and typ != "reversal":
            id_map[line.get("id")] = (key, amt, typ)

    # ---- Billing invariants ---------------------------------------------
    bill_item_ok = True
    milestone_bill_timing = True
    milestone_bill_counts = {m: 0 for m in MILESTONES}
    holdback_bill_count = 0
    holdback_timing = True
    milestone_bill_amounts = []
    fee_terms = []
    m2_post_touch = False

    for ed, it, is_post in bill:
        cat = it.get("category")
        amt = _int(it.get("amount"))
        if cat == "Milestone":
            m = it.get("milestone")
            if m not in MILESTONE_AMOUNT or amt != MILESTONE_AMOUNT[m]:
                bill_item_ok = False
            else:
                milestone_bill_counts[m] += 1
                if acc_date[m] is None or ed is None or ed < acc_date[m]:
                    milestone_bill_timing = False
                fee_terms.append(z3.IntVal(amt))
                if m == "M2" and is_post:
                    m2_post_touch = True
        elif cat == "Miscellaneous Adjustment":
            comp = it.get("component")
            if comp not in ALLOWED_MISC_COMPONENTS or amt != HOLDBACK:
                bill_item_ok = False
            else:
                holdback_bill_count += 1
                if final_date is None or ed is None or ed < final_date:
                    holdback_timing = False
                fee_terms.append(z3.IntVal(amt))
        else:
            bill_item_ok = False

    # ---- Recognition invariants -----------------------------------------
    rec_type_ok = True
    rec_line_ok = True
    rec_timing_ok = True
    reversal_ok = True
    reversal_targets = {}
    net_terms = {("milestone", m): [] for m in MILESTONES}
    net_terms[("holdback", None)] = []
    all_line_terms = []
    m_touch_post = False

    for line, is_post in recs:
        src = line.get("source") if isinstance(line.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(line.get("amount"))
        per = _period(line.get("period"))
        if per is None or per > asof_period:
            wf = False
            continue
        pend = _period_end(per)
        all_line_terms.append(z3.IntVal(amt if amt is not None else 0))

        if typ not in ALLOWED_REC_TYPES:
            rec_type_ok = False
            continue

        if typ == "milestone":
            m = src.get("milestone")
            if m not in MILESTONE_AMOUNT or amt != MILESTONE_AMOUNT[m]:
                rec_line_ok = False
                continue
            if acc_date[m] is None or pend < acc_date[m]:
                rec_timing_ok = False
            net_terms[("milestone", m)].append(z3.IntVal(amt))
            if is_post and m == "M2":
                m_touch_post = True
            if is_post and m:
                m_touch_post = True if m == "M2" else m_touch_post

        elif typ == "holdback":
            if amt != HOLDBACK:
                rec_line_ok = False
                continue
            if final_date is None or pend < final_date:
                rec_timing_ok = False
            net_terms[("holdback", None)].append(z3.IntVal(amt))

        elif typ == "reversal":
            rid = src.get("reverses")
            target = id_map.get(rid)
            reason = src.get("reason")
            if target is None or target[0] is None or target[1] is None:
                reversal_ok = False
                continue
            if amt != -target[1]:
                reversal_ok = False
                continue
            if not isinstance(reason, str) or not reason.strip():
                reversal_ok = False
                continue
            reversal_targets[rid] = reversal_targets.get(rid, 0) + 1
            if reversal_targets[rid] > 1:
                reversal_ok = False
            key = target[0]
            net_terms[key].append(z3.IntVal(amt))

    # Net per key checks
    net_ok_exprs = []
    for m in MILESTONES:
        net = _sum(net_terms[("milestone", m)])
        amt = MILESTONE_AMOUNT[m]
        if acc_date[m] is not None:
            net_ok_exprs.append(z3.And(net >= 0, net <= z3.IntVal(amt)))
        else:
            net_ok_exprs.append(net == 0)
    hb_net = _sum(net_terms[("holdback", None)])
    if final_date is not None:
        hb_net_expr = z3.And(hb_net >= 0, hb_net <= z3.IntVal(HOLDBACK))
    else:
        hb_net_expr = hb_net == 0

    # Duplicate-check for reversal targets: a milestone or holdback should
    # not be recognised twice net of reversals.
    fee_expr = z3.Sum(*fee_terms) if fee_terms else z3.IntVal(0)
    total_rec = _sum(all_line_terms)

    invariants = []
    invariants.append(("well-formed postings and dates",
                       z3.BoolVal(wf)))
    invariants.append(("billing items are contract-permitted amounts",
                       z3.BoolVal(bill_item_ok)))
    invariants.append(("milestone billed only after written or substantial acceptance",
                       z3.BoolVal(milestone_bill_timing)))
    invariants.append(("each milestone billed at most once",
                       z3.BoolVal(all(c <= 1 for c in milestone_bill_counts.values()))))
    invariants.append(("holdback billed at most once and only after final acceptance",
                       z3.And(z3.BoolVal(holdback_bill_count <= 1),
                              z3.BoolVal(holdback_timing))))
    invariants.append(("billed milestones and holdback within fixed fee",
                       z3.And(fee_expr >= 0, fee_expr <= z3.IntVal(CONTRACT_FEE))))
    invariants.append(("recognition types permitted by this contract",
                       z3.BoolVal(rec_type_ok)))
    invariants.append(("recognition amounts match contract milestone and holdback amounts",
                       z3.BoolVal(rec_line_ok)))
    invariants.append(("recognition not before acceptance",
                       z3.BoolVal(rec_timing_ok)))
    invariants.append(("reversals explicit, exact and supported",
                       z3.BoolVal(reversal_ok)))
    invariants.append(("net milestone recognition within price and acceptance",
                       _and(net_ok_exprs)))
    invariants.append(("net holdback recognition within amount and final acceptance",
                       hb_net_expr))
    invariants.append(("total recognition within fixed fee",
                       z3.And(total_rec <= z3.IntVal(CONTRACT_FEE),
                              total_rec >= 0)))

    unknown = []
    if pending_m2 and (m2_post_touch or m_touch_post):
        unknown.append("M2 substantial completion claim has no recorded Client determination")

    return {"invariants": invariants, "unknown": unknown}
