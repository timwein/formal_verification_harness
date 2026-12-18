import z3

# ---- Contract constants (integer cents) -----------------------------------
CO1_EFFECTIVE = "2026-10-02"          # Change Order No. 1 effective date
BASE_MILESTONES = ["M1", "M2", "M3", "M4", "M5"]
ALL_MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6"]
MILESTONE_AMOUNT = {
    "M1": 2300000,   # $23,000
    "M2": 6900000,   # $69,000
    "M3": 4600000,   # $46,000
    "M4": 2300000,   # $23,000
    "M5": 6850000,   # $68,500
    "M6": 5015000,   # $50,150 (added by CO1)
}
FEE_ORIGINAL = 27000000       # $270,000
FEE_CO1 = 32900000            # $329,000 (270,000 + 59,000)
HOLDBACK_ORIGINAL = 4050000   # 15% of $270,000
HOLDBACK_CO1 = 4935000        # 15% of $329,000 = $49,350
ALLOWED_BILLING_CATEGORIES = ("Milestone", "Miscellaneous Adjustment")
ALLOWED_HOLDBACK_COMPONENT = "holdback_release"
ALLOWED_RECOG_TYPES = ("milestone", "holdback", "reversal")


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _s(x):
    return x if isinstance(x, str) else ""


def _month(s):
    return s[:7] if isinstance(s, str) else ""


def _S(vals):
    vals = [z3.IntVal(_i(v)) for v in vals]
    return z3.Sum(vals) if vals else z3.IntVal(0)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _s(action.get("as_of"))
    as_of_m = as_of[:7]
    unknown = []

    # ---- Acceptances as of as_of (earliest date per milestone) -------------
    accepted = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m not in MILESTONE_AMOUNT or not d or d > as_of:
            continue
        if m == "M6" and d < CO1_EFFECTIVE:
            continue  # M6 did not exist before CO1
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    active_now = [m for m in ALL_MILESTONES
                  if m in BASE_MILESTONES or as_of >= CO1_EFFECTIVE]

    # ---- Holdback / Final Acceptance -------------------------------------
    pre_fa = (all(m in accepted for m in BASE_MILESTONES)
              and max(accepted[m] for m in BASE_MILESTONES) < CO1_EFFECTIVE)
    if pre_fa:
        earned = HOLDBACK_ORIGINAL
        fa_date = max(accepted[m] for m in BASE_MILESTONES)
        if as_of >= CO1_EFFECTIVE:
            unknown.append("Final Acceptance reached before Change Order 1; "
                           "treatment of M6 and the 8,850 holdback increase is not recorded")
    elif all(m in accepted for m in active_now):
        earned = HOLDBACK_CO1 if as_of >= CO1_EFFECTIVE else HOLDBACK_ORIGINAL
        fa_date = max(accepted[m] for m in active_now)
    else:
        earned = 0
        fa_date = None

    fee = FEE_CO1 if as_of >= CO1_EFFECTIVE else FEE_ORIGINAL
    payable = sum(MILESTONE_AMOUNT[m] for m in accepted) + earned

    # ---- Collect lines ----------------------------------------------------
    rec_all = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)] + \
              [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    be_all = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)] + \
             [b for b in (post.get("billing_events") or []) if isinstance(b, dict)]

    by_id = {}
    for r in rec_all:
        if r.get("id") is not None:
            by_id[r.get("id")] = r

    def _cat(line):
        src = line.get("source") if isinstance(line.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone":
            return ("milestone", src.get("milestone"))
        if t == "holdback":
            return ("holdback", None)
        if t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None:
                return ("invalid", None)
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            if tsrc.get("type") == "reversal":
                return ("invalid", None)
            return _cat(tgt)
        return ("other", t)

    cats = {}
    for r in rec_all:
        cats.setdefault(_cat(r), []).append(_i(r.get("amount")))

    # ---- Structural / Python-decided checks ------------------------------
    types_ok = True
    for r in rec_all:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") not in ALLOWED_RECOG_TYPES:
            types_ok = False
        if isinstance(src.get("type"), str) and src.get("type") == "milestone":
            if src.get("milestone") not in MILESTONE_AMOUNT:
                types_ok = False
    for b in be_all:
        for it in b.get("items") or []:
            if not isinstance(it, dict):
                types_ok = False
                continue
            cat = it.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                types_ok = False
            elif cat == "Miscellaneous Adjustment" and it.get("component") != ALLOWED_HOLDBACK_COMPONENT:
                types_ok = False
            elif cat == "Milestone" and it.get("milestone") not in MILESTONE_AMOUNT:
                types_ok = False

    ids = [b.get("id") for b in be_all] + [r.get("id") for r in rec_all]
    ids_ok = len(ids) == len(set(ids))

    dates_ok = True
    for b in be_all:
        if not _s(b.get("date")) or b.get("date") > as_of:
            dates_ok = False
    for r in rec_all:
        p = _s(r.get("period"))
        if not p or p > as_of_m:
            dates_ok = False

    # Milestone recognition: exact period, at most one line per milestone
    rec_ms_ok = True
    ms_line_count = {}
    hb_line_count = 0
    hb_period_ok = True
    for r in rec_all:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "milestone":
            m = src.get("milestone")
            ms_line_count[m] = ms_line_count.get(m, 0) + 1
            if m not in accepted or _s(r.get("period")) != _month(accepted[m]):
                rec_ms_ok = False
        elif src.get("type") == "holdback":
            hb_line_count += 1
            if fa_date is None or _s(r.get("period")) != _month(fa_date):
                hb_period_ok = False
    if any(c > 1 for c in ms_line_count.values()) or hb_line_count > 1:
        rec_ms_ok = False
        hb_period_ok = False

    # Reversals: explicit, reference an existing non-reversal line, exact negative,
    # with a reason, reversed only once.
    rev_ok = True
    for r in rec_all:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        tgt = by_id.get(src.get("reverses"))
        if tgt is None:
            rev_ok = False
            continue
        tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
        if tsrc.get("type") == "reversal":
            rev_ok = False
        if _i(r.get("amount")) != -_i(tgt.get("amount")):
            rev_ok = False
        reason = src.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            rev_ok = False
        n = sum(1 for x in rec_all
                if isinstance(x.get("source"), dict)
                and x["source"].get("type") == "reversal"
                and x["source"].get("reverses") == src.get("reverses"))
        if n != 1:
            rev_ok = False

    # Billing: milestone items exact, accepted, billed once; holdback items counted
    bill_ms_ok = True
    billed_ms_count = {}
    billed_ms_amounts = {m: [] for m in ALL_MILESTONES}
    hb_billed = []
    all_billed = []
    for b in be_all:
        for it in b.get("items") or []:
            if not isinstance(it, dict):
                continue
            cat = it.get("category")
            if cat == "Milestone":
                m = it.get("milestone")
                amt = _i(it.get("amount"))
                all_billed.append(amt)
                if m not in MILESTONE_AMOUNT:
                    bill_ms_ok = False
                    continue
                billed_ms_count[m] = billed_ms_count.get(m, 0) + 1
                billed_ms_amounts[m].append(amt)
                if m not in accepted or amt != MILESTONE_AMOUNT[m]:
                    bill_ms_ok = False
            elif cat == "Miscellaneous Adjustment" and it.get("component") == ALLOWED_HOLDBACK_COMPONENT:
                amt = _i(it.get("amount"))
                hb_billed.append(amt)
                all_billed.append(amt)
    hb_bill_count_ok = len(hb_billed) <= 1
    if any(c > 1 for c in billed_ms_count.values()):
        bill_ms_ok = False

    # ---- Invariants ------------------------------------------------------
    inv = []
    inv.append(("recognition_and_billing_kinds_allowed", z3.BoolVal(types_ok)))
    inv.append(("ids_unique", z3.BoolVal(ids_ok)))
    inv.append(("no_dated_after_as_of", z3.BoolVal(dates_ok)))
    inv.append(("milestone_billing_exact_and_accepted", z3.BoolVal(bill_ms_ok)))
    inv.append(("holdback_billing_within_earned",
                z.And(_S(hb_billed) <= z3.IntVal(earned), z3.BoolVal(hb_bill_count_ok))
                if (z := z3) else None))
    inv.append(("billing_within_payable",
                _S(all_billed) <= z3.IntVal(payable)))
    inv.append(("milestone_revenue_exact",
                z3.And([_S(cats.get(("milestone", m), []))
                        == z3.IntVal(MILESTONE_AMOUNT[m] if m in accepted else 0)
                        for m in ALL_MILESTONES])))
    inv.append(("holdback_revenue_exact",
                _S(cats.get(("holdback", None), [])) == z3.IntVal(earned)))
    rec_total = []
    for k, v in cats.items():
        if k[0] in ("milestone", "holdback"):
            rec_total.extend(v)
    inv.append(("revenue_within_fee_and_no_excess",
                _S(rec_total) <= z3.IntVal(fee)))
    inv.append(("no_unsupported_revenue_lines",
                z3.BoolVal(types_ok and all(k[0] in ("milestone", "holdback")
                                            for k in cats.keys()))))
    inv.append(("reversals_explicit_and_supported", z3.BoolVal(rev_ok)))
    inv.append(("milestone_recognition_period_and_count", z3.BoolVal(rec_ms_ok)))
    inv.append(("holdback_recognition_period_and_count",
                z3.BoolVal(hb_period_ok)))

    return {"invariants": inv, "unknown": unknown}
