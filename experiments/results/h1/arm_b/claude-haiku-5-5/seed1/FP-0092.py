import datetime
import z3

# ---- Contract figures -------------------------------------------------------
# Milestone name -> (contract amount in cents, earliest date it can be earned)
# M1-M4: original SOW (Agreement Date 2026-02-26).
# M5: Change Order No. 1, effective 2026-04-10.
# M6: Change Order No. 2, effective 2026-05-06.
# Change Order No. 2 target-date revisions do not change any amount or earning rule.
MILESTONES = {
    "M1": (112000, "2026-02-26"),
    "M2": (168000, "2026-02-26"),
    "M3": (140000, "2026-02-26"),
    "M4": (84000, "2026-02-26"),
    "M5": (60000, "2026-04-10"),
    "M6": (99000, "2026-05-06"),
}
FIXED_FEE = sum(a for a, _ in MILESTONES.values())  # 663000 after both change orders
DEPOSIT_AMOUNT = 126000
DEPOSIT_DATE = "2026-02-26"

PERMITTED_SOURCES = {"milestone", "reversal"}


# ---- Helpers ----------------------------------------------------------------
def _date(v):
    try:
        return datetime.date.fromisoformat(str(v))
    except Exception:
        return None


def _ym(d):
    return f"{d.year:04d}-{d.month:02d}"


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _sum(xs):
    return z3.Sum(xs) if xs else z3.IntVal(0)


def _and(xs):
    return z3.And(xs) if xs else z3.BoolVal(True)


def _dicts(xs):
    """Return (dict entries, count of malformed entries)."""
    if not isinstance(xs, list):
        return [], 1
    good = [x for x in xs if isinstance(x, dict)]
    return good, len(xs) - len(good)


def _items(ev):
    its = ev.get("items")
    return _dicts(its if isinstance(its, list) else [])


# ---- Main ---------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    as_m = _ym(as_of)

    unknown = []
    invariants = []

    # Facts known as of the action date: earliest written acceptance per milestone.
    first_acc = {}
    approvals, _ = _dicts(history.get("approvals") if isinstance(history.get("approvals"), list) else [])
    for a in approvals:
        d = _date(a.get("actual_date"))
        m = a.get("milestone")
        if d is None or d > as_of:
            continue
        if m not in first_acc or d < first_acc[m]:
            first_acc[m] = d

    # ---- Billing events ----
    be_l, bad_l = _dicts(ledger.get("billing_events") if isinstance(ledger.get("billing_events"), list) else [])
    be_p, bad_p = _dicts(post.get("billing_events") if isinstance(post.get("billing_events"), list) else [])
    all_be = be_l + be_p
    bad_shape = bad_l + bad_p

    bad_event = 0
    ids = []
    for ev in all_be:
        d = _date(ev.get("date"))
        if d is None or d > as_of:
            bad_event += 1
        ids.append(ev.get("id"))
    dup_ids = len(ids) - len(set(map(str, ids)))
    invariants.append(("billing events well-formed, dated on or before as_of, unique ids",
                       z3.BoolVal(bad_shape == 0 and bad_event == 0 and dup_ids == 0)))

    bad_cat = 0
    ms_conds = []
    ms_amounts = []
    ms_count = {}
    dep_conds = []
    dep_amounts = []
    dep_pos_count = 0

    for ev in all_be:
        ev_d = _date(ev.get("date"))
        for it in _items(ev)[0]:
            cat = it.get("category")
            if cat == "Milestone":
                name = it.get("milestone")
                amt = _int(it.get("amount"))
                if name not in MILESTONES or amt is None:
                    bad_cat += 1
                    continue
                contract_amt, frm = MILESTONES[name]
                ms_count[name] = ms_count.get(name, 0) + 1
                ms_amounts.append(z3.IntVal(amt))
                ms_conds.append(z3.IntVal(amt) == z3.IntVal(contract_amt))
                frm_d = _date(frm)
                acc = first_acc.get(name)
                ok = (ev_d is not None and ev_d <= as_of and frm_d is not None
                      and ev_d >= frm_d and acc is not None and ev_d >= acc)
                ms_conds.append(z3.BoolVal(ok))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                amt = _int(it.get("amount"))
                if amt is None:
                    bad_cat += 1
                    continue
                dep_amounts.append(z3.IntVal(amt))
                if amt > 0:
                    dep_pos_count += 1
                    dep_conds.append(z3.IntVal(amt) == z3.IntVal(DEPOSIT_AMOUNT))
                    dep_conds.append(z3.BoolVal(_date(DEPOSIT_DATE) is not None
                                                and ev_d == _date(DEPOSIT_DATE)))
                elif amt < 0:
                    # Credits against milestone invoices: must not exceed deposit overall (checked below).
                    pass
            else:
                # Timecard, retainer, true-up, holdback, minimum top-up, descope, and anything unknown
                # are not billable under this fixed-fee SOW.
                bad_cat += 1

    invariants.append(("billing categories permitted by fixed-fee SOW",
                       z3.BoolVal(bad_cat == 0 and bad_shape == 0)))
    invariants.append(("milestone invoices at contract amount, only after acceptance",
                       _and(ms_conds)))
    invariants.append(("each milestone invoiced at most once",
                       z3.BoolVal(all(c <= 1 for c in ms_count.values()))))
    invariants.append(("milestone invoicing within fixed fee",
                       _sum(ms_amounts) <= z3.IntVal(FIXED_FEE)))
    invariants.append(("deposit invoiced once at contract amount on agreement date",
                       z3.And(_and(dep_conds), z3.BoolVal(dep_pos_count <= 1))))
    invariants.append(("deposit credits between zero and deposit amount",
                       z3.And(_sum(dep_amounts) >= z3.IntVal(0),
                              _sum(dep_amounts) <= z3.IntVal(DEPOSIT_AMOUNT))))

    # ---- Recognition lines ----
    rl, bad_rl = _dicts(ledger.get("recognition") if isinstance(ledger.get("recognition"), list) else [])
    rp, bad_rp = _dicts(post.get("recognition") if isinstance(post.get("recognition"), list) else [])
    all_rec = rl + rp
    rec_shape_bad = bad_rl + bad_rp

    rec_src_bad = 0
    rec_malformed = 0
    rec_ids = []
    rec_lines_ok = []
    ms_line_count = {}
    amounts = []
    by_id = {}

    for ln in all_rec:
        rec_ids.append(ln.get("id"))
        if ln.get("id") is not None:
            by_id.setdefault(str(ln.get("id")), ln)
        amt = _int(ln.get("amount"))
        if amt is None:
            rec_malformed += 1
        else:
            amounts.append(z3.IntVal(amt))
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        stype = src.get("type")
        if stype not in PERMITTED_SOURCES:
            rec_src_bad += 1
            continue
        p = ln.get("period")
        pd = _date(f"{p}-01") if isinstance(p, str) else None
        period_ok = pd is not None and _ym(pd) == p and p <= as_m
        if stype == "milestone":
            name = src.get("milestone")
            if name not in MILESTONES or amt is None:
                rec_lines_ok.append(z3.BoolVal(False))
                continue
            contract_amt, frm = MILESTONES[name]
            ms_line_count[name] = ms_line_count.get(name, 0) + 1
            acc = first_acc.get(name)
            frm_d = _date(frm)
            ok = (period_ok and acc is not None and frm_d is not None and acc >= frm_d
                  and p == _ym(acc))
            rec_lines_ok.append(z3.And(z3.IntVal(amt) == z3.IntVal(contract_amt), z3.BoolVal(ok)))
        elif stype == "reversal":
            rec_lines_ok.append(z3.BoolVal(period_ok))

    invariants.append(("recognition sources permitted by fixed-fee SOW",
                       z3.BoolVal(rec_src_bad == 0 and rec_shape_bad == 0)))
    invariants.append(("recognition lines well-formed, with unique ids and valid periods",
                       z3.BoolVal(rec_malformed == 0
                                  and len(rec_ids) == len(set(map(str, rec_ids)))
                                  and all(True for _ in [0]))))
    invariants.append(("milestone revenue at contract amount, in acceptance month, after acceptance",
                       _and(rec_lines_ok)))
    invariants.append(("each milestone recognised at most once",
                       z3.BoolVal(all(c <= 1 for c in ms_line_count.values()))))

    # Completeness: every accepted milestone recognised in its acceptance month.
    comp = []
    for name, (amt, frm) in MILESTONES.items():
        if name not in first_acc:
            continue
        frm_d = _date(frm)
        acc = first_acc[name]
        if frm_d is None or acc < frm_d:
            comp.append(z3.BoolVal(False))
            continue
        has = False
        for ln in all_rec:
            src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
            if src.get("type") == "milestone" and src.get("milestone") == name \
                    and ln.get("period") == _ym(acc):
                has = True
        comp.append(z3.BoolVal(has))
    invariants.append(("every accepted milestone recognised in its acceptance month", _and(comp)))

    # Reversals: explicit, reference an existing line, exact negative amount, reason, not reversed twice.
    rev_conds = []
    rev_targets = {}
    for ln in all_rec:
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        tgt_id = src.get("reverses")
        reason = src.get("reason")
        amt = _int(ln.get("amount"))
        tgt = by_id.get(str(tgt_id)) if tgt_id is not None else None
        if tgt is None or tgt is ln or amt is None:
            rev_conds.append(z3.BoolVal(False))
            continue
        tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
        tamt = _int(tgt.get("amount"))
        rev_targets[str(tgt_id)] = rev_targets.get(str(tgt_id), 0) + 1
        ok_reason = isinstance(reason, str) and reason.strip() != ""
        ok_type = tsrc.get("type") != "reversal" and tamt is not None
        rev_conds.append(z3.BoolVal(ok_reason and ok_type))
        if tamt is not None:
            rev_conds.append(z3.IntVal(amt) == z3.IntVal(-tamt))
    rev_conds.append(z3.BoolVal(all(c <= 1 for c in rev_targets.values())))
    invariants.append(("reversals explicit, supported and match an earlier line", _and(rev_conds)))

    # Billing events and deposit handled above; recognition cumulative cap.
    total = _sum(amounts)
    invariants.append(("cumulative recognition between zero and transaction price",
                       z3.And(z3.BoolVal(rec_malformed == 0),
                              total <= z3.IntVal(FIXED_FEE),
                              total >= z3.IntVal(0))))

    return {"invariants": invariants, "unknown": unknown}
