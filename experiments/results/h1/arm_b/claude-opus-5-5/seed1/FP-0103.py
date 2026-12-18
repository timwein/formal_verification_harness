import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Billing System Replacement
# Quorum Peak Technologies, Inc. / Tidewater Plains Credit Union
# SOW (Fixed Fee) dated 2026-03-13, with Change Orders 1-3
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 11, 20)

CO1_EFF = datetime.date(2026, 5, 1)    # M1/M3 revised, M7 added, fee +121,000, holdback +12,100
CO2_EFF = datetime.date(2026, 6, 26)   # M3 -> 107,000, M5 -> 135,500
CO3_EFF = datetime.date(2026, 8, 17)   # target dates only (no amount effect)

# Milestone amounts, in cents
MS_BASE = {"M1": 5650000, "M2": 11250000, "M3": 11250000, "M4": 8450000,
           "M5": 11250000, "M6": 8490000}
MS_CO1 = {"M1": 3900000, "M2": 11250000, "M3": 13000000, "M4": 8450000,
          "M5": 11250000, "M6": 8490000, "M7": 10890000}
MS_CO2 = {"M1": 3900000, "M2": 11250000, "M3": 10700000, "M4": 8450000,
          "M5": 13550000, "M6": 8490000, "M7": 10890000}
ALL_MS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]

HOLDBACK_BASE = 6260000
HOLDBACK_CO1 = 7470000
TOTAL_BASE = 62600000
TOTAL_CO1 = 74700000

ALLOWED_MISC = {"holdback_release"}
ALLOWED_REC = {"milestone", "holdback", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _ms_table(d):
    if d < CO1_EFF:
        return MS_BASE
    if d < CO2_EFF:
        return MS_CO1
    return MS_CO2


def _ms_amount(m, d):
    return _ms_table(d).get(m)


def _holdback_at(d):
    return HOLDBACK_BASE if d < CO1_EFF else HOLDBACK_CO1


def _total_at(d):
    return TOTAL_BASE if d < CO1_EFF else TOTAL_CO1


def _zsum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _lst(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _check(history, ledger, action):
    inv = []
    unknown = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    led_be = _lst(ledger.get("billing_events"))
    led_rec = _lst(ledger.get("recognition"))
    post_be = _lst(post.get("billing_events"))
    post_rec = _lst(post.get("recognition"))

    # ---- Acceptances (only facts dated on or before as_of) ----
    acc = {}
    for a in _lst(history.get("approvals")):
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if not isinstance(m, str) or d is None or d > as_of:
            continue
        if m not in acc or d < acc[m]:
            acc[m] = d
    # valid acceptance: milestone exists under the terms in force on acceptance date
    acc_valid = {}
    for m, d in acc.items():
        amt = _ms_amount(m, d)
        if amt is not None:
            acc_valid[m] = (d, amt)

    # ---- Final Acceptance: first date when every milestone then in force is accepted ----
    fa = None
    for d in sorted(set(v[0] for v in acc_valid.values())):
        req = _ms_table(d).keys()
        if all(m in acc_valid and acc_valid[m][0] <= d for m in req):
            fa = d
            break

    # ---- Kinds allowed in the proposed posting ----
    kinds_ok = True
    amounts_ok = True
    for be in post_be:
        items = be.get("items")
        if not isinstance(items, list):
            kinds_ok = False
            continue
        for it in items:
            if not isinstance(it, dict):
                kinds_ok = False
                continue
            if not _is_int(it.get("amount")):
                amounts_ok = False
            cat = it.get("category")
            if cat == "Milestone":
                if it.get("milestone") not in ALL_MS:
                    kinds_ok = False
            elif cat == "Miscellaneous Adjustment":
                if it.get("component") not in ALLOWED_MISC:
                    kinds_ok = False
            else:
                kinds_ok = False
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if not _is_int(r.get("amount")):
            amounts_ok = False
        if t not in ALLOWED_REC:
            kinds_ok = False
        elif t == "milestone" and src.get("milestone") not in ALL_MS:
            kinds_ok = False
    inv.append(("only milestone, holdback and reversal entries allowed", z3.BoolVal(kinds_ok)))
    inv.append(("amounts are integer cents", z3.BoolVal(amounts_ok)))

    # ---- Unique ids ----
    led_be_ids = set(be.get("id") for be in led_be)
    led_rec_ids = set(r.get("id") for r in led_rec)
    ids_ok = True
    seen = set()
    for be in post_be:
        i = be.get("id")
        if i is None or i in led_be_ids or i in seen:
            ids_ok = False
        seen.add(i)
    seen = set()
    for r in post_rec:
        i = r.get("id")
        if i is None or i in led_rec_ids or i in seen:
            ids_ok = False
        seen.add(i)
    inv.append(("new entry ids are unique (no duplicates)", z3.BoolVal(ids_ok)))

    # ---- Timing of the proposed posting ----
    be_time_ok = True
    item_time_ok = True
    for be in post_be:
        bd = _d(be.get("date"))
        if bd is None or bd > as_of or bd.strftime("%Y-%m") != as_of_month:
            be_time_ok = False
            bd = None
        for it in (be.get("items") if isinstance(be.get("items"), list) else []):
            if not isinstance(it, dict):
                continue
            if it.get("category") == "Milestone":
                m = it.get("milestone")
                if m not in acc_valid or bd is None or acc_valid[m][0] > bd:
                    item_time_ok = False
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                if fa is None or bd is None or fa > bd:
                    item_time_ok = False
    inv.append(("billing events dated within the posting month", z3.BoolVal(be_time_ok)))
    inv.append(("milestone/holdback billed only on or after acceptance", z3.BoolVal(item_time_ok)))

    rec_period_ok = all(r.get("period") == as_of_month for r in post_rec)
    inv.append(("recognition posted in the action month", z3.BoolVal(rec_period_ok)))

    rec_time_ok = True
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            if m not in acc_valid or acc_valid[m][0] > as_of:
                rec_time_ok = False
        elif t == "holdback":
            if fa is None or fa > as_of:
                rec_time_ok = False
    inv.append(("revenue recognised only after acceptance", z3.BoolVal(rec_time_ok)))

    # ---- Recognition keys, including reversals ----
    all_rec = led_rec + post_rec
    by_id = {}
    for r in all_rec:
        i = r.get("id")
        if i is not None and i not in by_id:
            by_id[i] = r

    def base_key(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone":
            return ("ms", src.get("milestone"))
        if t == "holdback":
            return ("hb",)
        return None

    def rec_key(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None:
                return None
            return base_key(tgt)
        return base_key(r)

    rev_ok = True
    reversal_targets = {}
    for r in all_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal":
            reversal_targets.setdefault(src.get("reverses"), 0)
            reversal_targets[src.get("reverses")] += 1
    for r in post_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        tgt = by_id.get(src.get("reverses"))
        reason = src.get("reason")
        if tgt is None or tgt is r:
            rev_ok = False
            continue
        tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
        if tsrc.get("type") == "reversal":
            rev_ok = False
        if not _is_int(r.get("amount")) or not _is_int(tgt.get("amount")) \
                or r.get("amount") != -tgt.get("amount") or r.get("amount") >= 0:
            rev_ok = False
        if reversal_targets.get(src.get("reverses"), 0) > 1:
            rev_ok = False
        if not isinstance(reason, str) or not reason.strip():
            rev_ok = False
    inv.append(("reversals are explicit, supported and exact", z3.BoolVal(rev_ok)))

    # ---- Cumulative billed and recognised per obligation ----
    bill = {}
    for be in led_be + post_be:
        for it in (be.get("items") if isinstance(be.get("items"), list) else []):
            if not isinstance(it, dict) or not _is_int(it.get("amount")):
                continue
            if it.get("category") == "Milestone":
                k = ("ms", it.get("milestone"))
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                k = ("hb",)
            else:
                k = ("other",)
            bill.setdefault(k, []).append(it.get("amount"))
    rec = {}
    for r in all_rec:
        if not _is_int(r.get("amount")):
            continue
        k = rec_key(r)
        if k is None:
            k = ("other",)
        rec.setdefault(k, []).append(r.get("amount"))

    for m in ALL_MS:
        exp = acc_valid[m][1] if m in acc_valid else 0
        inv.append(("%s cumulative billing equals amount earned" % m,
                    _zsum(bill.get(("ms", m), [])) == z3.IntVal(exp)))
        inv.append(("%s cumulative revenue equals amount earned" % m,
                    _zsum(rec.get(("ms", m), [])) == z3.IntVal(exp)))

    hb_exp = _holdback_at(fa) if fa is not None else 0
    inv.append(("holdback billed only and fully on Final Acceptance",
                _zsum(bill.get(("hb",), [])) == z3.IntVal(hb_exp)))
    inv.append(("holdback recognised only and fully on Final Acceptance",
                _zsum(rec.get(("hb",), [])) == z3.IntVal(hb_exp)))

    # unknown milestone names must carry nothing
    stray_bill = [v for k, vs in bill.items() if not (k == ("hb",) or (k[0] == "ms" and k[1] in ALL_MS)) for v in vs]
    stray_rec = [v for k, vs in rec.items() if not (k == ("hb",) or (k[0] == "ms" and k[1] in ALL_MS)) for v in vs]
    post_stray_bill = False
    for be in post_be:
        for it in (be.get("items") if isinstance(be.get("items"), list) else []):
            if isinstance(it, dict) and it.get("category") not in ("Milestone", "Miscellaneous Adjustment"):
                post_stray_bill = True
    _ = post_stray_bill  # already covered by kinds invariant

    total = _total_at(as_of)
    all_bill = [v for vs in bill.values() for v in vs]
    all_recv = [v for vs in rec.values() for v in vs]
    inv.append(("cumulative revenue within total fixed fee",
                z3.And(_zsum(all_recv) <= z3.IntVal(total), _zsum(all_recv) >= z3.IntVal(0))))
    inv.append(("cumulative billing within total fixed fee",
                z3.And(_zsum(all_bill) <= z3.IntVal(total), _zsum(all_bill) >= z3.IntVal(0))))
    _ = (stray_bill, stray_rec)

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
