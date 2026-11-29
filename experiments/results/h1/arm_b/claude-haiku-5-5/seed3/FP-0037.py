import z3

# ---------------------------------------------------------------------------
# Contract constants (integer cents)
# Statement of Work (Fixed Fee), Wexford Hollow University / Meridian Ridge
# Change Order No. 1 (effective 2025-12-05): M3 target date and Term end only.
# Neither change alters any amount, so the fee schedule below holds throughout.
# ---------------------------------------------------------------------------
FEE_C = 61000000                      # $610,000 total fixed fee
MILESTONE_AMT = {                     # M1 $232,000, M2 $174,000, M3 $173,500
    "M1": 23200000,
    "M2": 17400000,
    "M3": 17350000,
}
HOLDBACK_C = 3050000                  # $30,500, 5% of fee, payable on Final Acceptance
SUBSTANTIAL_COMPLETION_MS = "M2"      # only judgment clause: Client-determined substantial completion of M2
CO1_EFFECTIVE = "2025-12-05"          # Change Order No. 1 effective date
TERM_START = "2025-09-29"
TERM_END_ORIGINAL = "2026-01-19"
TERM_END_CO1 = "2026-03-05"           # applies from CO1_EFFECTIVE; informational only here

ALLOWED_BILLING_MISC = {"holdback_release"}
ALLOWED_REC_SOURCES = {"milestone", "holdback", "reversal"}
HOLDBACK_KEY = "HB"


def _s(x):
    return x if isinstance(x, str) else ""


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    if not isinstance(x, list):
        return []
    return [v for v in x if isinstance(v, dict)]


def _and(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    return z3.And(xs)


def _key(line, by_id, depth=0):
    src = line.get("source") if isinstance(line.get("source"), dict) else {}
    t = src.get("type")
    if t == "milestone":
        return str(src.get("milestone"))
    if t == "holdback":
        return HOLDBACK_KEY
    if t == "reversal":
        if depth > 0:
            return "INVALID"
        ref = src.get("reverses")
        tgt = by_id.get(ref) if isinstance(ref, str) else None
        if tgt is None:
            return "INVALID"
        return _key(tgt, by_id, depth + 1)
    return "OTHER:" + str(t)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _s(action.get("as_of"))
    month = as_of[:7]
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    old_be = _list(ledger.get("billing_events"))
    old_rt = _list(ledger.get("recognition"))
    new_be_raw = post.get("billing_events")
    new_rt_raw = post.get("recognition")
    new_be = _list(new_be_raw)
    new_rt = _list(new_rt_raw)
    well_formed = (
        isinstance(new_be_raw, list) and isinstance(new_rt_raw, list)
        and len(new_be) == len(new_be_raw) and len(new_rt) == len(new_rt_raw)
    )

    unknown = []

    # ------------------------------------------------------------------
    # Acceptance state as of the action date (facts dated on/before as_of)
    # ------------------------------------------------------------------
    acc = {}  # milestone -> earliest acceptance date (str)

    approvals = [a for a in _list(history.get("approvals"))
                 if _s(a.get("actual_date")) and _s(a.get("actual_date")) <= as_of]
    for a in approvals:
        m = a.get("milestone")
        if isinstance(m, str) and m in MILESTONE_AMT:
            d = _s(a.get("actual_date"))
            acc[m] = min(acc[m], d) if m in acc else d

    dets = [d for d in _list(history.get("determinations"))
            if _s(d.get("date")) and _s(d.get("date")) <= as_of]
    claims = [c for c in _list(history.get("claims"))
              if c.get("milestone") == SUBSTANTIAL_COMPLETION_MS
              and _s(c.get("claimed_date")) and _s(c.get("claimed_date")) <= as_of]
    pending = False
    for c in claims:
        matching = [d for d in dets if d.get("judgment") == c.get("judgment")]
        grants = [_s(d.get("date")) for d in matching if d.get("granted") is True]
        if grants:
            # Client has determined substantial completion; M2 treated as accepted.
            g = min(grants)
            m2 = SUBSTANTIAL_COMPLETION_MS
            acc[m2] = min(acc[m2], g) if m2 in acc else g
        elif not matching:
            pending = True
    if pending and SUBSTANTIAL_COMPLETION_MS not in acc:
        unknown.append("M2 substantial completion claimed but no Client determination recorded by as_of")

    final = None
    if all(m in acc for m in MILESTONE_AMT):
        final = max(acc[m] for m in MILESTONE_AMT)

    invariants = []
    invariants.append(("entries_well_formed", z3.BoolVal(well_formed)))

    # ------------------------------------------------------------------
    # Billing
    # ------------------------------------------------------------------
    new_items = []  # (event date, item)
    for e in new_be:
        d = _s(e.get("date"))
        for it in _list(e.get("items")):
            new_items.append((d, it))
        if not isinstance(e.get("items"), list):
            new_items.append((d, {}))

    kinds_ok = []
    exact_pairs = []
    timing_ok = []
    for d, it in new_items:
        cat = it.get("category")
        if cat == "Milestone":
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            is_ms = isinstance(m, str) and m in MILESTONE_AMT
            kinds_ok.append(is_ms)
            exp = MILESTONE_AMT[m] if is_ms else -1
            exact_pairs.append((amt if amt is not None else 0, exp))
            timing_ok.append(is_ms and m in acc and acc[m] <= d)
        elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_BILLING_MISC:
            amt = _int(it.get("amount"))
            kinds_ok.append(True)
            exact_pairs.append((amt if amt is not None else 0, HOLDBACK_C))
            timing_ok.append(final is not None and final <= d)
        else:
            kinds_ok.append(False)
            exact_pairs.append((0, -1))
            timing_ok.append(False)

    invariants.append(("billing_items_are_contract_kinds",
                       _and([z3.BoolVal(b) for b in kinds_ok])))
    invariants.append(("billing_amounts_exact",
                       _and([z3.IntVal(a) == z3.IntVal(e) for a, e in exact_pairs])))
    invariants.append(("billed_only_after_acceptance",
                       _and([z3.BoolVal(b) for b in timing_ok])))

    # Billing events dated within the action month and not after as_of
    ev_ok = [(_s(e.get("date")).startswith(month) and month != ""
              and _s(e.get("date")) <= as_of) for e in new_be]
    invariants.append(("billing_events_dated_in_action_month",
                       _and([z3.BoolVal(b) for b in ev_ok])))

    # Count billing items across ledger and proposed
    all_items = []
    for e in old_be + new_be:
        for it in _list(e.get("items")):
            all_items.append(it)

    ms_count = {m: 0 for m in MILESTONE_AMT}
    hb_count = 0
    billed_total = 0
    bad_billed_amt = False
    for it in all_items:
        cat = it.get("category")
        if cat == "Milestone":
            m = it.get("milestone")
            if isinstance(m, str) and m in ms_count:
                ms_count[m] += 1
        elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            hb_count += 1
        amt = _int(it.get("amount"))
        if amt is None:
            bad_billed_amt = True
        else:
            billed_total += amt

    invariants.append(("each_milestone_billed_at_most_once",
                       _and([z3.IntVal(ms_count[m]) <= z3.IntVal(1) for m in MILESTONE_AMT])))
    invariants.append(("holdback_billed_at_most_once",
                       z3.IntVal(hb_count) <= z3.IntVal(1)))
    invariants.append(("billed_amounts_are_integers", z3.BoolVal(not bad_billed_amt)))
    invariants.append(("billed_total_within_fee",
                       z3.IntVal(billed_total) <= z3.IntVal(FEE_C)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    all_lines = old_rt + new_rt
    by_id = {}
    for l in all_lines:
        lid = l.get("id")
        if isinstance(lid, str):
            by_id[lid] = l

    # Source kinds allowed on new lines
    src_ok = []
    period_ok = []
    for l in new_rt:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        src_ok.append(src.get("type") in ALLOWED_REC_SOURCES)
        period_ok.append(_s(l.get("period")) == month and month != "")
    invariants.append(("recognition_sources_are_contract_kinds",
                       _and([z3.BoolVal(b) for b in src_ok])))
    invariants.append(("recognition_lines_in_action_month",
                       _and([z3.BoolVal(b) for b in period_ok])))

    # Unique line ids
    id_counts = {}
    for l in all_lines:
        lid = l.get("id")
        if isinstance(lid, str):
            id_counts[lid] = id_counts.get(lid, 0) + 1
    new_ids = [l.get("id") for l in new_rt if isinstance(l.get("id"), str)]
    uniq_ok = [id_counts.get(i, 0) <= 1 for i in new_ids]
    invariants.append(("recognition_ids_unique",
                       _and([z3.IntVal(id_counts[i]) <= z3.IntVal(1) for i in new_ids]
                            + [z3.BoolVal(b) for b in uniq_ok])))

    # Reversal counts per target across ledger and proposed
    rev_targets = {}
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            rev_targets[src["reverses"]] = rev_targets.get(src["reverses"], 0) + 1

    # Each new reversal must undo exactly one earlier, non-reversal line, with a reason
    rev_exprs = []
    for l in new_rt:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        ref = src.get("reverses")
        tgt = by_id.get(ref) if isinstance(ref, str) else None
        amt = _int(l.get("amount"))
        conds = (
            isinstance(ref, str) and tgt is not None
            and isinstance(tgt.get("source"), dict)
            and tgt["source"].get("type") != "reversal"
            and l.get("id") != ref
            and isinstance(src.get("reason"), str) and src.get("reason").strip() != ""
            and rev_targets.get(ref, 0) <= 1
        )
        tgt_amt = _int(tgt.get("amount")) if tgt is not None else None
        if conds and amt is not None and tgt_amt is not None:
            rev_exprs.append(z3.BoolVal(True) & (z3.IntVal(amt) == z3.IntVal(-tgt_amt)))
        else:
            rev_exprs.append(z3.BoolVal(False))
    invariants.append(("reversals_explicit_and_supported", _and(rev_exprs)))

    # Net recognition by key
    net = {}
    bad_rec_amt = False
    total_net = 0
    for l in all_lines:
        amt = _int(l.get("amount"))
        if amt is None:
            bad_rec_amt = True
            continue
        k = _key(l, by_id)
        net[k] = net.get(k, 0) + amt
        total_net += amt
    invariants.append(("recognition_amounts_are_integers", z3.BoolVal(not bad_rec_amt)))

    # Each milestone recognised exactly when accepted, and in full
    for m, amount in MILESTONE_AMT.items():
        expected = amount if m in acc else 0
        invariants.append((
            "revenue_%s_matches_acceptance" % m,
            z3.IntVal(net.get(m, 0)) == z3.IntVal(expected),
        ))

    # Holdback recognised in full only on Final Acceptance
    hb_expected = HOLDBACK_C if final is not None else 0
    invariants.append((
        "holdback_revenue_matches_final_acceptance",
        z3.IntVal(net.get(HOLDBACK_KEY, 0)) == z3.IntVal(hb_expected),
    ))

    # No revenue under any other source or unresolvable key
    other_keys = [k for k in net if k not in MILESTONE_AMT and k != HOLDBACK_KEY]
    invariants.append(("no_revenue_outside_contract_kinds",
                       _and([z3.IntVal(net[k]) == z3.IntVal(0) for k in other_keys])))

    invariants.append(("recognised_total_within_fee",
                       z3.IntVal(total_net) <= z3.IntVal(FEE_C)))

    return {"invariants": invariants, "unknown": unknown}
