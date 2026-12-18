import z3

# ---- Contract constants (Statement of Work, Larkspur / Sablewood, dated Aug 22, 2025) ----
FEE_CENTS = 39600000  # $396,000 fixed fee
MILESTONES = {
    "M1": 10800000,  # $108,000 Solution Design Approval
    "M2": 9000000,   # $90,000 Configuration Complete
    "M3": 9000000,   # $90,000 System Integration Testing Complete
    "M4": 10800000,  # $108,000 Production Go-Live
}
TERM_START = "2025-09-01"
TERM_END = "2026-02-03"
# No Change Orders are recorded for this contract, so none are applied.
ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _s(x):
    return x if isinstance(x, str) else ""


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _and(exprs):
    exprs = list(exprs)
    return z3.And(exprs) if exprs else z3.BoolVal(True)


def _sum(vals):
    vals = [z3.IntVal(int(v)) for v in vals]
    return z3.Sum(vals) if vals else z3.IntVal(0)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _s(action.get("as_of"))
    as_of_month = as_of[:7]
    post = _dct(action.get("post"))

    all_events = [e for e in _lst(ledger.get("billing_events")) + _lst(post.get("billing_events"))]
    all_lines = [r for r in _lst(ledger.get("recognition")) + _lst(post.get("recognition"))]

    # Earliest written acceptance per milestone, only where dated on or before as_of.
    approvals = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in MILESTONES and d and as_of and d <= as_of:
            approvals[m] = min(approvals.get(m, d), d)

    # Flatten billing items with their event dates.
    bitems = []
    well_formed = True
    for ev in all_events:
        if not isinstance(ev, dict):
            well_formed = False
            continue
        if not isinstance(ev.get("items"), list) or not _s(ev.get("id")):
            well_formed = False
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                well_formed = False
                continue
            if _int(it.get("amount")) is None:
                well_formed = False
            bitems.append((_s(ev.get("date")), it))
        if not _s(ev.get("date")):
            well_formed = False

    # Recognition lines.
    rlines = []
    for r in all_lines:
        if not isinstance(r, dict):
            well_formed = False
            continue
        src = r.get("source")
        if _int(r.get("amount")) is None or not isinstance(src, dict) or not _s(r.get("id")) or not _s(r.get("period")):
            well_formed = False
        rlines.append(r)

    rec_by_id = {}
    for r in rlines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rec_by_id:
            rec_by_id[rid] = r

    invariants = []
    unknown = []

    # 0. Well-formed entries.
    invariants.append(("well_formed_entries", z3.BoolVal(well_formed)))

    # ---------- Billing ----------
    kinds_ok = all(
        it.get("category") in ALLOWED_BILLING_CATEGORIES and it.get("milestone") in MILESTONES
        for _, it in bitems
    )
    invariants.append(("billing_only_milestone_items", z3.BoolVal(kinds_ok)))

    amounts_ok = all(
        it.get("category") == "Milestone" and it.get("milestone") in MILESTONES
        and _int(it.get("amount")) == MILESTONES[it.get("milestone")]
        for _, it in bitems
    )
    invariants.append(("billing_amount_equals_milestone_amount", z3.BoolVal(amounts_ok)))

    billed_count = {m: [] for m in MILESTONES}
    for _, it in bitems:
        if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
            billed_count[it["milestone"]].append(1)
    once_ok = _and([z3.Sum([z3.IntVal(v) for v in billed_count[m]]) <= 1
                    if billed_count[m] else z3.BoolVal(True) for m in MILESTONES])
    invariants.append(("milestone_billed_at_most_once", once_ok))

    billed_after_accept = []
    for d, it in bitems:
        m = it.get("milestone")
        if it.get("category") == "Milestone" and m in MILESTONES:
            ok = (m in approvals) and d != "" and approvals[m] <= d
            billed_after_accept.append(z3.BoolVal(ok))
        else:
            billed_after_accept.append(z3.BoolVal(False))
    invariants.append(("milestone_billed_only_after_written_acceptance", _and(billed_after_accept)))

    invariants.append(("billing_dates_not_after_as_of",
                       _and([z3.BoolVal(d != "" and as_of != "" and d <= as_of) for d, _ in bitems])))

    bill_total = _sum([_int(it.get("amount")) or 0 for _, it in bitems])
    invariants.append(("billing_total_within_fixed_fee", z3.And(bill_total <= FEE_CENTS, bill_total >= 0)))

    # ---------- Recognition ----------
    src_ok = all(
        isinstance(r.get("source"), dict) and r["source"].get("type") in ALLOWED_RECOGNITION_SOURCES
        for r in rlines
    )
    invariants.append(("recognition_only_milestone_and_reversal", z3.BoolVal(src_ok)))

    ms_lines = {m: [] for m in MILESTONES}
    for r in rlines:
        src = _dct(r.get("source"))
        if src.get("type") == "milestone" and src.get("milestone") in MILESTONES:
            ms_lines[src["milestone"]].append(r)

    rec_amount_ok = []
    for m, lines in ms_lines.items():
        for r in lines:
            rec_amount_ok.append(z3.BoolVal(_int(r.get("amount")) == MILESTONES[m]))
    invariants.append(("recognition_amount_equals_milestone_amount", _and(rec_amount_ok)))

    once_rec = _and([z3.Sum([z3.IntVal(1) for _ in ms_lines[m]]) <= 1 if ms_lines[m] else z3.BoolVal(True)
                     for m in MILESTONES])
    invariants.append(("milestone_recognized_at_most_once", once_rec))

    accept_ok = []
    for m, lines in ms_lines.items():
        for r in lines:
            p = _s(r.get("period"))
            ok = (m in approvals and len(p) == 7 and as_of_month != ""
                  and approvals[m][:7] <= p <= as_of_month)
            accept_ok.append(z3.BoolVal(ok))
    invariants.append(("milestone_recognized_only_from_acceptance_month", _and(accept_ok)))

    periods_ok = [z3.BoolVal(len(_s(r.get("period"))) == 7 and as_of_month != ""
                             and _s(r.get("period")) <= as_of_month) for r in rlines]
    invariants.append(("recognition_periods_not_after_as_of_month", _and(periods_ok)))

    # Reversals.
    rev_ok = []
    reversed_count = {}
    for r in rlines:
        src = _dct(r.get("source"))
        if src.get("type") != "reversal":
            continue
        tgt_id = src.get("reverses")
        tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
        valid = (
            tgt is not None
            and isinstance(tgt.get("source"), dict)
            and tgt["source"].get("type") == "milestone"
            and tgt["source"].get("milestone") in MILESTONES
            and _int(tgt.get("amount")) is not None
            and _int(r.get("amount")) == -_int(tgt.get("amount"))
            and _s(src.get("reason")).strip() != ""
        )
        rev_ok.append(z3.BoolVal(valid))
        if isinstance(tgt_id, str):
            reversed_count[tgt_id] = reversed_count.get(tgt_id, 0) + 1
    invariants.append(("reversal_exactly_undoes_existing_milestone_line", _and(rev_ok)))
    invariants.append(("line_reversed_at_most_once",
                       _and([z3.BoolVal(c <= 1) for c in reversed_count.values()])))

    # Net recognition per milestone within its amount and non-negative.
    nets = {m: [] for m in MILESTONES}
    for m, lines in ms_lines.items():
        for r in lines:
            nets[m].append(_int(r.get("amount")) or 0)
    for r in rlines:
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            tgt = rec_by_id.get(src.get("reverses"))
            if tgt is not None and isinstance(tgt.get("source"), dict):
                tm = tgt["source"].get("milestone")
                if tgt["source"].get("type") == "milestone" and tm in MILESTONES:
                    nets[tm].append(_int(r.get("amount")) or 0)
    per_ms = [z3.And(_sum(nets[m]) >= 0, _sum(nets[m]) <= MILESTONES[m]) for m in MILESTONES]
    invariants.append(("recognized_per_milestone_within_price", _and(per_ms)))

    rec_total = _sum([_int(r.get("amount")) or 0 for r in rlines])
    invariants.append(("recognized_total_within_fixed_fee",
                       z3.And(rec_total >= 0, rec_total <= FEE_CENTS)))

    # ---------- Identity ----------
    ev_ids = [_s(e.get("id")) for e in all_events if isinstance(e, dict)]
    invariants.append(("billing_event_ids_unique", z3.BoolVal(len(ev_ids) == len(set(ev_ids)))))
    rl_ids = [_s(r.get("id")) for r in rlines]
    invariants.append(("recognition_line_ids_unique", z3.BoolVal(len(rl_ids) == len(set(rl_ids)))))

    return {"invariants": invariants, "unknown": unknown}
