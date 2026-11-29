import z3

# ---- Contract constants (Statement of Work and Change Orders 1-3) ----
CO1_EFF = "2026-05-01"   # Change Order No. 1 effective date
CO2_EFF = "2026-06-26"   # Change Order No. 2 effective date
# Change Order No. 3 (effective 2026-08-17) changes only target dates, not amounts or fees.

FEE_PRE = 626000         # total fixed fee before CO1
FEE_POST = 747000        # total fixed fee after CO1 (+121,000)
HOLD_PRE = 62600         # 10% holdback before CO1
HOLD_POST = 74700        # 10% holdback after CO1 (+12,100)

MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
BASE_AMOUNTS = {"M1": 56500, "M2": 112500, "M3": 112500,
                "M4": 84500, "M5": 112500, "M6": 84900}
M7_AMOUNT = 108900
CO1_M1 = 39000
CO1_M3 = 130000
CO2_M3 = 107000
CO2_M5 = 135500

REV_TARGETS = {"milestone", "holdback"}


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _and(items):
    items = list(items)
    return z3.And(items) if items else z3.BoolVal(True)


def _src(ln):
    s = ln.get("source")
    return s if isinstance(s, dict) else {}


def _milestone_amount(m, d):
    """Amount payable for milestone m when accepted on date d (amount in effect then)."""
    if m not in MILESTONES or not isinstance(d, str):
        return None
    if m == "M7":
        return M7_AMOUNT if d >= CO1_EFF else None
    amt = BASE_AMOUNTS[m]
    if d >= CO1_EFF:
        if m == "M1":
            amt = CO1_M1
        elif m == "M3":
            amt = CO1_M3
    if d >= CO2_EFF:
        if m == "M3":
            amt = CO2_M3
        elif m == "M5":
            amt = CO2_M5
    return amt


def _fee_at(d):
    return FEE_POST if d >= CO1_EFF else FEE_PRE


def _holdback_at(final_d):
    return HOLD_POST if final_d >= CO1_EFF else HOLD_PRE


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = action.get("as_of")
    as_of = as_of if isinstance(as_of, str) else ""
    as_month = as_of[:7]
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # ---- combine ledger and proposed postings ----
    events = []
    for src in (ledger.get("billing_events"), post.get("billing_events")):
        if isinstance(src, list):
            events.extend(e for e in src if isinstance(e, dict))
    lines = []
    for src in (ledger.get("recognition"), post.get("recognition")):
        if isinstance(src, list):
            lines.extend(e for e in src if isinstance(e, dict))

    # ---- acceptances known as of as_of (earliest written acceptance per milestone) ----
    appr = {}
    apprs = history.get("approvals")
    if isinstance(apprs, list):
        for a in apprs:
            if not isinstance(a, dict):
                continue
            m = a.get("milestone")
            d = a.get("actual_date")
            if not isinstance(m, str) or not isinstance(d, str) or d > as_of:
                continue
            if m not in appr or d < appr[m]:
                appr[m] = d

    # ---- final acceptance: every milestone in force has been accepted ----
    required = ["M1", "M2", "M3", "M4", "M5", "M6"]
    if as_of >= CO1_EFF:
        required.append("M7")
    final_d = None
    if all(m in appr for m in required):
        final_d = max(appr[m] for m in required)
    H = _holdback_at(final_d) if final_d is not None else None

    # ---- billing events ----
    bad_cat = 0
    ms_bill_bad = 0
    ms_bill_count = {m: 0 for m in MILESTONES}
    billed_total = 0
    hold_bills = []
    date_bad = 0
    event_ids = []
    for ev in events:
        ed = ev.get("date")
        if not isinstance(ed, str) or ed > as_of:
            date_bad += 1
        event_ids.append(ev.get("id"))
        items = ev.get("items")
        if not isinstance(items, list):
            bad_cat += 1
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_cat += 1
                continue
            cat = it.get("category")
            amt = it.get("amount")
            if cat == "Milestone":
                m = it.get("milestone")
                if _is_int(amt):
                    billed_total += amt
                ok = (isinstance(m, str) and m in MILESTONES and m in appr
                      and _is_int(amt) and isinstance(ed, str)
                      and ed >= appr[m]
                      and _milestone_amount(m, appr[m]) == amt)
                if not ok:
                    ms_bill_bad += 1
                if isinstance(m, str) and m in ms_bill_count:
                    ms_bill_count[m] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hold_bills.append((ed, amt))
                if _is_int(amt):
                    billed_total += amt
            else:
                # Timecard, retainer, true-up, deposit, minimum top-up, descope, etc.
                bad_cat += 1
    for m in MILESTONES:
        if ms_bill_count[m] > 1:
            ms_bill_bad += ms_bill_count[m] - 1

    hb_bill_bad = 0
    if final_d is None:
        hb_bill_bad += len(hold_bills)
    else:
        if len(hold_bills) > 1:
            hb_bill_bad += len(hold_bills) - 1
        for ed, amt in hold_bills:
            if not (_is_int(amt) and amt == H and isinstance(ed, str)
                    and final_d <= ed <= as_of):
                hb_bill_bad += 1

    # ---- recognition lines ----
    by_id = {}
    line_ids = []
    rev_count = {}
    for ln in lines:
        lid = ln.get("id")
        line_ids.append(lid)
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = ln
        src = _src(ln)
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            if isinstance(tgt, str):
                rev_count[tgt] = rev_count.get(tgt, 0) + 1

    net = {m: 0 for m in MILESTONES}
    net_hold = 0
    rec_total = 0
    bad_src = 0
    ln_bad = 0
    hold_lines = []
    for ln in lines:
        src = _src(ln)
        typ = src.get("type")
        amt = ln.get("amount")
        per = ln.get("period")
        if _is_int(amt):
            rec_total += amt
        if not isinstance(per, str) or per > as_month:
            date_bad += 1
        if typ == "milestone":
            m = src.get("milestone")
            if isinstance(m, str) and m in net and _is_int(amt):
                net[m] += amt
                expected = _milestone_amount(m, appr[m]) if m in appr else None
                if expected is None or amt != expected:
                    ln_bad += 1
                if not (m in appr and isinstance(per, str)
                        and appr[m][:7] <= per <= as_month):
                    ln_bad += 1
            else:
                ln_bad += 1
        elif typ == "holdback":
            hold_lines.append(ln)
            if _is_int(amt):
                net_hold += amt
        elif typ == "reversal":
            pass
        else:
            bad_src += 1

    hb_rec_bad = 0
    for ln in hold_lines:
        amt = ln.get("amount")
        per = ln.get("period")
        if not (final_d is not None and _is_int(amt) and amt == H
                and isinstance(per, str) and final_d[:7] <= per <= as_month):
            hb_rec_bad += 1

    rev_bad = 0
    for ln in lines:
        src = _src(ln)
        if src.get("type") != "reversal":
            continue
        amt = ln.get("amount")
        per = ln.get("period")
        tgt_id = src.get("reverses")
        reason = src.get("reason")
        tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
        ok = (tgt is not None and _is_int(amt) and isinstance(per, str)
              and per <= as_month)
        ttyp = None
        if ok:
            tsrc = _src(tgt)
            ttyp = tsrc.get("type")
            tamt = tgt.get("amount")
            ok = (ttyp in REV_TARGETS and _is_int(tamt) and amt == -tamt
                  and rev_count.get(tgt_id, 0) == 1
                  and isinstance(reason, str) and reason.strip() != "")
        if not ok:
            rev_bad += 1
        else:
            if ttyp == "milestone":
                m = _src(tgt).get("milestone")
                if isinstance(m, str) and m in net:
                    net[m] += amt
            elif ttyp == "holdback":
                net_hold += amt

    # ---- duplicates and missing ids ----
    dup = 0
    ev_ids = [i for i in event_ids if isinstance(i, str)]
    dup += len(event_ids) - len(set(ev_ids))
    dup += sum(1 for i in event_ids if not isinstance(i, str))
    ln_ids = [i for i in line_ids if isinstance(i, str)]
    dup += len(line_ids) - len(set(ln_ids))
    dup += sum(1 for i in line_ids if not isinstance(i, str))

    # ---- build Z3 invariants ----
    ms_checks = []
    for m in MILESTONES:
        if m in appr:
            exp = _milestone_amount(m, appr[m])
            if exp is None:
                ms_checks.append(z3.BoolVal(False))
            else:
                ms_checks.append(z3.IntVal(net[m]) == z3.IntVal(exp))
        else:
            ms_checks.append(z3.IntVal(net[m]) == z3.IntVal(0))

    exp_hold = H if final_d is not None else 0
    fee = _fee_at(as_of)

    invs = [
        ("billing kinds permitted by the statement of work",
         z3.BoolVal(bad_cat == 0)),
        ("milestone billing: accepted milestones only, at the amount in effect on acceptance, once",
         z3.BoolVal(ms_bill_bad == 0)),
        ("holdback billing: only after final acceptance, once, at the holdback amount",
         z3.BoolVal(hb_bill_bad == 0)),
        ("recognition sources permitted by the statement of work",
         z3.BoolVal(bad_src == 0)),
        ("milestone recognition equals earned amount, once, from acceptance period",
         _and(ms_checks + [z3.BoolVal(ln_bad == 0)])),
        ("holdback recognition: only after final acceptance, once, at the holdback amount",
         _and([z3.BoolVal(hb_rec_bad == 0),
               z3.IntVal(net_hold) == z3.IntVal(exp_hold)])),
        ("reversals explicit, matching a milestone or holdback line, with a reason",
         z3.BoolVal(rev_bad == 0)),
        ("billed total within the fixed fee in effect",
         z3.IntVal(billed_total) <= z3.IntVal(fee)),
        ("recognised total within the fixed fee in effect",
         z3.IntVal(rec_total) <= z3.IntVal(fee)),
        ("recognised total not negative",
         z3.IntVal(rec_total) >= z3.IntVal(0)),
        ("unique entry identifiers",
         z3.BoolVal(dup == 0)),
        ("no entries dated after as_of",
         z3.BoolVal(date_bad == 0)),
    ]

    return {"invariants": invs, "unknown": []}
