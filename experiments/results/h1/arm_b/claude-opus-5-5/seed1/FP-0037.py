import z3

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Fixed Fee), Data Warehouse Modernization
# Provider: Meridian Ridge Solutions, LLC   Client: Wexford Hollow University
# Agreement Date 2025-09-09. Change Order No. 1 effective 2025-12-05.
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Wexford Hollow University"
AGREEMENT_DATE = "2025-09-09"
TERM_START = "2025-09-29"
TERM_END_ORIGINAL = "2026-01-19"
CO1_EFFECTIVE = "2025-12-05"
TERM_END_CO1 = "2026-03-05"

TOTAL_FIXED_FEE = 61000000          # $610,000.00 in cents
MILESTONES = {                      # earned and payable on written acceptance
    "M1": 23200000,                 # Solution Design Approval
    "M2": 17400000,                 # System Integration Testing Complete
    "M3": 17350000,                 # Production Go-Live
}
MILESTONE_TARGETS = {"M1": "2025-10-22", "M2": "2025-11-28", "M3": "2025-12-29"}
MILESTONE_TARGETS_CO1 = {"M3": "2026-01-30"}
HOLDBACK = 3050000                  # 5% of fixed fee, earned on Final Acceptance
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"   # client's reasonable determination

ALLOWED_REC_SOURCES = ("milestone", "holdback", "reversal")


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _valid_date(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        import datetime
        datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
        return s[4] == "-" and s[7] == "-"
    except Exception:
        return False


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = action.get("as_of")
    as_of_ok = _valid_date(as_of)
    invariants.append(("action as_of is a valid date", z3.BoolVal(as_of_ok)))
    if not as_of_ok:
        as_of = "0000-00-00"
    period = as_of[:7]

    # ------------------------------------------------------------ acceptance
    acc = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m, d = a.get("milestone"), a.get("actual_date")
        if m in MILESTONES and _valid_date(d) and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d

    dets = [_dct(d) for d in _lst(history.get("determinations"))]
    dets = [d for d in dets if _valid_date(d.get("date")) and d.get("date") <= as_of]
    pending = False
    for c in _lst(history.get("claims")):
        c = _dct(c)
        if c.get("milestone") != SUBSTANTIAL_COMPLETION_MILESTONE:
            continue
        cd = c.get("claimed_date")
        if not (_valid_date(cd) and cd <= as_of):
            continue
        j = c.get("judgment")
        mine = [d for d in dets if d.get("judgment") == j]
        granted = [d for d in mine if d.get("granted") is True]
        if granted:
            gd = min(d["date"] for d in granted)
            m = SUBSTANTIAL_COMPLETION_MILESTONE
            if m not in acc or gd < acc[m]:
                acc[m] = gd
        elif not mine:
            pending = True
    if pending and SUBSTANTIAL_COMPLETION_MILESTONE not in acc:
        unknown.append("M2 substantial completion claimed but Client has not recorded a determination")

    final_date = max(acc.values()) if all(m in acc for m in MILESTONES) else None

    # ------------------------------------------------------------ billing
    old_be = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_be = [_dct(e) for e in _lst(post.get("billing_events"))]
    old_ids = set(e.get("id") for e in old_be)
    seen = set()
    ids_ok = True
    for e in new_be:
        i = e.get("id")
        if i is None or i in old_ids or i in seen:
            ids_ok = False
        seen.add(i)
    invariants.append(("billing event ids unique", z3.BoolVal(ids_ok)))

    ms_bill_count = {m: 0 for m in MILESTONES}
    hb_bill_count = 0
    all_bill_amounts = []
    for e in old_be + new_be:
        for it in _lst(e.get("items")):
            it = _dct(it)
            amt = it.get("amount")
            if _is_int(amt):
                all_bill_amounts.append(amt)
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                ms_bill_count[it.get("milestone")] += 1
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_bill_count += 1

    for idx, e in enumerate(new_be):
        ed = e.get("date")
        date_ok = _valid_date(ed) and ed <= as_of and ed[:7] == period
        invariants.append(("billing event %d dated within the posting month" % idx, z3.BoolVal(date_ok)))
        items = _lst(e.get("items"))
        invariants.append(("billing event %d has items" % idx, z3.BoolVal(len(items) > 0)))
        for k, it in enumerate(items):
            it = _dct(it)
            cat = it.get("category")
            amt = it.get("amount")
            name = "billing event %d item %d" % (idx, k)
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                m = it.get("milestone")
                if not _is_int(amt):
                    invariants.append((name + " amount is integer cents", z3.BoolVal(False)))
                    continue
                invariants.append((name + " milestone %s billed at contract amount" % m,
                                   z3.IntVal(amt) == z3.IntVal(MILESTONES[m])))
                accepted_ok = m in acc and _valid_date(ed) and acc[m] <= ed
                invariants.append((name + " milestone %s billed only after acceptance" % m,
                                   z3.BoolVal(accepted_ok)))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                if not _is_int(amt):
                    invariants.append((name + " amount is integer cents", z3.BoolVal(False)))
                    continue
                invariants.append((name + " holdback billed at contract amount",
                                   z3.IntVal(amt) == z3.IntVal(HOLDBACK)))
                fa_ok = final_date is not None and _valid_date(ed) and final_date <= ed
                invariants.append((name + " holdback billed only after Final Acceptance",
                                   z3.BoolVal(fa_ok)))
            else:
                invariants.append((name + " is a billing item this contract allows", z3.BoolVal(False)))

    for m in MILESTONES:
        cnt = z3.IntVal(ms_bill_count[m])
        invariants.append(("milestone %s billed at most once" % m, cnt <= 1))
        if m in acc:
            invariants.append(("accepted milestone %s has been billed" % m, cnt == 1))
        else:
            invariants.append(("unaccepted milestone %s not billed" % m, cnt == 0))
    hbc = z3.IntVal(hb_bill_count)
    invariants.append(("holdback billed at most once", hbc <= 1))
    if final_date is not None:
        invariants.append(("holdback billed after Final Acceptance", hbc == 1))
    else:
        invariants.append(("holdback not billed before Final Acceptance", hbc == 0))
    invariants.append(("cumulative billing within fixed fee",
                       _sum(all_bill_amounts) <= z3.IntVal(TOTAL_FIXED_FEE)))

    # ------------------------------------------------------------ recognition
    old_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rec = [_dct(r) for r in _lst(post.get("recognition"))]
    all_rec = old_rec + new_rec
    by_id = {}
    for r in all_rec:
        if r.get("id") is not None and r.get("id") not in by_id:
            by_id[r.get("id")] = r

    old_rids = set(r.get("id") for r in old_rec)
    seen = set()
    rids_ok = True
    for r in new_rec:
        i = r.get("id")
        if i is None or i in old_rids or i in seen:
            rids_ok = False
        seen.add(i)
    invariants.append(("recognition line ids unique", z3.BoolVal(rids_ok)))

    def key_of(r, depth=0):
        s = _dct(r.get("source"))
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            return ("milestone", m) if m in MILESTONES else None
        if t == "holdback":
            return ("holdback",)
        if t == "reversal" and depth == 0:
            tgt = by_id.get(s.get("reverses"))
            if tgt is None:
                return None
            return key_of(tgt, 1)
        return None

    reversed_count = {}
    for r in all_rec:
        s = _dct(r.get("source"))
        if s.get("type") == "reversal":
            t = s.get("reverses")
            reversed_count[t] = reversed_count.get(t, 0) + 1

    for idx, r in enumerate(new_rec):
        name = "recognition line %d" % idx
        s = _dct(r.get("source"))
        t = s.get("type")
        amt = r.get("amount")
        invariants.append((name + " posted in the action month", z3.BoolVal(r.get("period") == period)))
        if t not in ALLOWED_REC_SOURCES:
            invariants.append((name + " source type allowed by contract", z3.BoolVal(False)))
            continue
        if not _is_int(amt):
            invariants.append((name + " amount is integer cents", z3.BoolVal(False)))
            continue
        k = key_of(r)
        invariants.append((name + " relates to a contract obligation", z3.BoolVal(k is not None)))
        if t == "milestone" and k is not None:
            invariants.append((name + " milestone recognised at contract amount",
                               z3.IntVal(amt) == z3.IntVal(MILESTONES[k[1]])))
        elif t == "holdback":
            invariants.append((name + " holdback recognised at contract amount",
                               z3.IntVal(amt) == z3.IntVal(HOLDBACK)))
        elif t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            tgt_amt = tgt.get("amount") if tgt is not None else None
            ok = (tgt is not None and _is_int(tgt_amt) and tgt_amt > 0
                  and _dct(tgt.get("source")).get("type") != "reversal"
                  and reversed_count.get(s.get("reverses"), 0) == 1)
            invariants.append((name + " reverses a single existing line", z3.BoolVal(ok)))
            invariants.append((name + " reversal is supported by a reason",
                               z3.BoolVal(isinstance(s.get("reason"), str) and s.get("reason").strip() != "")))
            if ok:
                invariants.append((name + " reversal equals negative of reversed line",
                                   z3.IntVal(amt) == z3.IntVal(-tgt_amt)))

    nets = {}
    total = []
    for r in all_rec:
        amt = r.get("amount")
        if not _is_int(amt):
            continue
        total.append(amt)
        k = key_of(r)
        if k is not None:
            nets.setdefault(k, []).append(amt)

    for m, a in MILESTONES.items():
        net = _sum(nets.get(("milestone", m), []))
        expected = a if m in acc else 0
        invariants.append(("milestone %s cumulative revenue matches acceptance status" % m,
                           net == z3.IntVal(expected)))
    hb_net = _sum(nets.get(("holdback",), []))
    invariants.append(("holdback cumulative revenue matches Final Acceptance status",
                       hb_net == z3.IntVal(HOLDBACK if final_date is not None else 0)))
    invariants.append(("cumulative revenue within fixed fee",
                       _sum(total) <= z3.IntVal(TOTAL_FIXED_FEE)))
    invariants.append(("cumulative revenue not negative", _sum(total) >= 0))

    return {"invariants": invariants, "unknown": unknown}
