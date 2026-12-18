import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) - Data Warehouse Modernization
# Provider: Northlake Consulting Group, LLC   Client: Orchard Valley Health System
# Agreement date 2026-05-04; Term 2026-05-25 .. 2026-10-16
# Change Order No. 1: signed 2026-06-26, effective 2026-07-01 (adds M4, +$54,000)
# ---------------------------------------------------------------------------
TERM_START = "2026-05-25"
TERM_END = "2026-10-16"
CO1_EFFECTIVE = "2026-07-01"

# milestone -> (amount in cents, effective date from which it exists or None)
MILESTONES = {
    "M1": (15000000, None),           # System Integration Testing Complete
    "M2": (10000000, None),           # Production Go-Live
    "M3": (7500000, None),            # Hypercare Complete
    "M4": (5400000, CO1_EFFECTIVE),   # Mobile Access Enablement (CO1)
}
FEE_BEFORE_CO1 = 32500000
FEE_AFTER_CO1 = 37900000


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s).toordinal()
    except Exception:
        return None


def _month_ok(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:])
        if not (1 <= m <= 12):
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _month_of_ord(o):
    d = datetime.date.fromordinal(o)
    return d.year * 12 + (d.month - 1)


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _lst(x):
    return x if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_month = _month_of_ord(as_of)

    # Fee in force at as_of
    fee = FEE_AFTER_CO1 if as_of >= _d(CO1_EFFECTIVE) else FEE_BEFORE_CO1

    def active(m):
        if m not in MILESTONES:
            return False
        eff = MILESTONES[m][1]
        return eff is None or _d(eff) <= as_of

    # Written acceptances dated on or before as_of (and on/after the milestone exists)
    accepted = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        ad = _d(a.get("actual_date"))
        if m not in MILESTONES or ad is None or ad > as_of:
            continue
        eff = MILESTONES[m][1]
        if eff is not None and ad < _d(eff):
            continue
        if m not in accepted or ad < accepted[m]:
            accepted[m] = ad

    led_be = _lst(ledger.get("billing_events"))
    led_rt = _lst(ledger.get("recognition"))
    new_be = _lst(post.get("billing_events"))
    new_rt = _lst(post.get("recognition"))

    # ---------------- IDs: uniqueness / duplicates ----------------
    led_be_ids = set(b.get("id") for b in led_be if isinstance(b, dict))
    led_rt_ids = set(r.get("id") for r in led_rt if isinstance(r, dict))
    seen = set()
    for i, b in enumerate(new_be):
        if not isinstance(b, dict):
            inv.append(("billing event %d well formed" % i, F))
            continue
        bid = b.get("id")
        ok = isinstance(bid, str) and bid not in led_be_ids and bid not in seen
        seen.add(bid)
        inv.append(("billing event %s id unique" % bid, z3.BoolVal(ok)))
    seen = set()
    for i, r in enumerate(new_rt):
        if not isinstance(r, dict):
            inv.append(("recognition line %d well formed" % i, F))
            continue
        rid = r.get("id")
        ok = isinstance(rid, str) and rid not in led_rt_ids and rid not in seen
        seen.add(rid)
        inv.append(("recognition line %s id unique" % rid, z3.BoolVal(ok)))

    # ---------------- Billing ----------------
    billed = {m: [] for m in MILESTONES}

    for b in led_be:
        if not isinstance(b, dict):
            continue
        for it in _lst(b.get("items")):
            if isinstance(it, dict) and it.get("category") == "Milestone" \
                    and it.get("milestone") in MILESTONES and _isint(it.get("amount")):
                billed[it["milestone"]].append(it["amount"])

    for b in new_be:
        if not isinstance(b, dict):
            continue
        bid = b.get("id")
        bd = _d(b.get("date"))
        if bd is None:
            inv.append(("billing event %s has valid date" % bid, F))
            bd_ok = False
        else:
            inv.append(("billing event %s dated on/before as_of" % bid,
                        z3.IntVal(bd) <= z3.IntVal(as_of)))
            inv.append(("billing event %s dated in action month" % bid,
                        z3.IntVal(_month_of_ord(bd)) == z3.IntVal(as_of_month)))
            bd_ok = True
        items = b.get("items")
        if not isinstance(items, list):
            inv.append(("billing event %s items well formed" % bid, F))
            continue
        for j, it in enumerate(items):
            nm = "billing event %s item %d" % (bid, j)
            if not isinstance(it, dict):
                inv.append((nm + " well formed", F))
                continue
            cat = it.get("category")
            if cat != "Milestone":
                inv.append((nm + " category allowed (fixed fee: milestones only)", F))
                continue
            m = it.get("milestone")
            amt = it.get("amount")
            if m not in MILESTONES or not active(m):
                inv.append((nm + " milestone exists in contract at as_of", F))
                continue
            if not _isint(amt):
                inv.append((nm + " amount is integer cents", F))
                continue
            billed[m].append(amt)
            if m not in accepted:
                inv.append((nm + " milestone %s accepted in writing before billing" % m, F))
            elif bd_ok:
                inv.append((nm + " billed on/after acceptance of %s" % m,
                            z3.IntVal(bd) >= z3.IntVal(accepted[m])))

    for m, (amt, _eff) in MILESTONES.items():
        s = _zsum(billed[m])
        if m in accepted:
            inv.append(("milestone %s billed exactly its amount once accepted" % m,
                        s == z3.IntVal(amt)))
        else:
            inv.append(("milestone %s not billed before acceptance" % m,
                        s == z3.IntVal(0)))
    inv.append(("cumulative billing within fixed fee",
                _zsum([v for m in MILESTONES for v in billed[m]]) <= z3.IntVal(fee)))

    # ---------------- Recognition ----------------
    all_lines = {}
    for r in led_rt + new_rt:
        if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] not in all_lines:
            all_lines[r["id"]] = r

    def line_milestone(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "milestone" and src.get("milestone") in MILESTONES:
            return src["milestone"]
        return None

    recog = {m: [] for m in MILESTONES}
    rev_counts = {}
    for r in led_rt + new_rt:
        if not isinstance(r, dict) or not _isint(r.get("amount")):
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone":
            m = line_milestone(r)
            if m:
                recog[m].append(r["amount"])
        elif t == "reversal":
            tgt = all_lines.get(src.get("reverses"))
            rev_counts[src.get("reverses")] = rev_counts.get(src.get("reverses"), 0) + 1
            if isinstance(tgt, dict):
                m = line_milestone(tgt)
                if m:
                    recog[m].append(r["amount"])

    for r in new_rt:
        if not isinstance(r, dict):
            continue
        rid = r.get("id")
        nm = "recognition %s" % rid
        pm = _month_ok(r.get("period"))
        if pm is None:
            inv.append((nm + " valid period", F))
        else:
            inv.append((nm + " period is action month",
                        z3.IntVal(pm) == z3.IntVal(as_of_month)))
        amt = r.get("amount")
        if not _isint(amt):
            inv.append((nm + " amount is integer cents", F))
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES or not active(m):
                inv.append((nm + " milestone exists in contract at as_of", F))
                continue
            inv.append((nm + " positive amount (reductions must be explicit reversals)",
                        z3.IntVal(amt) > z3.IntVal(0)))
            if m not in accepted:
                inv.append((nm + " milestone %s accepted before recognition" % m, F))
            elif pm is not None:
                inv.append((nm + " recognised no earlier than acceptance month",
                            z3.IntVal(pm) >= z3.IntVal(_month_of_ord(accepted[m]))))
        elif t == "reversal":
            ref = src.get("reverses")
            tgt = all_lines.get(ref)
            reason = src.get("reason")
            inv.append((nm + " reversal has a reason",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            if not isinstance(tgt, dict) or ref == rid or not _isint(tgt.get("amount")):
                inv.append((nm + " reverses an existing line", F))
                continue
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            inv.append((nm + " does not reverse a reversal",
                        z3.BoolVal(tsrc.get("type") != "reversal")))
            inv.append((nm + " amount negates reversed line",
                        z3.IntVal(amt) == z3.IntVal(-tgt["amount"])))
            inv.append((nm + " line reversed at most once",
                        z3.IntVal(rev_counts.get(ref, 0)) <= z3.IntVal(1)))
        else:
            inv.append((nm + " source type allowed (milestone or reversal only)", F))

    for m, (amt, _eff) in MILESTONES.items():
        s = _zsum(recog[m])
        if m in accepted:
            inv.append(("milestone %s revenue equals its amount once accepted" % m,
                        s == z3.IntVal(amt)))
        else:
            inv.append(("milestone %s no revenue before acceptance" % m,
                        s == z3.IntVal(0)))

    total_rec = _zsum([v for r in led_rt + new_rt if isinstance(r, dict)
                       and _isint(r.get("amount")) for v in [r["amount"]]])
    inv.append(("cumulative revenue within transaction price",
                total_rec <= z3.IntVal(fee)))
    inv.append(("cumulative revenue not negative", total_rec >= z3.IntVal(0)))

    if not inv:
        inv.append(("no-op", T))
    return {"invariants": inv, "unknown": unknown}
