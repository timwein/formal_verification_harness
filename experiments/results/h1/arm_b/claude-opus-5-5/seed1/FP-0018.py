import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Data Warehouse Modernization
# Northlake Consulting Group, LLC -> Orchard Valley Health System
# Agreement date 2026-05-04; Term 2026-05-25 .. 2026-10-16
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Orchard Valley Health System"
AGREEMENT_DATE = datetime.date(2026, 5, 4)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)

BASE_FIXED_FEE = 32500000  # $325,000.00

# Change Order No. 1: signed 2026-06-26, effective 2026-07-01, adds M4 $54,000
CO1_EFFECTIVE = datetime.date(2026, 7, 1)
CO1_FEE_INCREASE = 5400000

# milestone -> (amount in cents, effective date or None)
MILESTONES = {
    "M1": (15000000, None),            # System Integration Testing Complete, target 2026-07-16
    "M2": (10000000, None),            # Production Go-Live, target 2026-09-01
    "M3": (7500000, None),             # Hypercare Complete, target 2026-09-25
    "M4": (5400000, CO1_EFFECTIVE),    # Mobile Access Enablement, target 2026-09-28 (CO1)
}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) >= 10 else None
    except Exception:
        return None


def _period(s):
    try:
        if not isinstance(s, str) or len(s) < 7:
            return None
        y = int(s[0:4]); m = int(s[5:7])
        if s[4] != "-" or not (1 <= m <= 12):
            return None
        return (y, m)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _sum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


def _fee_as_of(d):
    fee = BASE_FIXED_FEE
    if d is not None and d >= CO1_EFFECTIVE:
        fee += CO1_FEE_INCREASE
    return fee


def _ms_exists(ms, d):
    if ms not in MILESTONES:
        return False
    eff = MILESTONES[ms][1]
    return eff is None or (d is not None and d >= eff)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, cond):
        inv.append((name, cond))

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))
    add("action as_of is a valid date", T if as_of is not None else F)
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_p = (as_of.year, as_of.month)
    fee = _fee_as_of(as_of)

    # ---- acceptances known as of as_of (earliest valid written acceptance) ----
    accepted = {}
    for a in history.get("approvals", []) or []:
        if not isinstance(a, dict):
            continue
        ms = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if dt is None or dt > as_of or not isinstance(ms, str):
            continue
        if not _ms_exists(ms, dt):
            continue  # e.g. M4 "accepted" before CO1 effective date does not count
        if ms not in accepted or dt < accepted[ms]:
            accepted[ms] = dt

    def lst(src, key):
        v = src.get(key)
        return [x for x in v] if isinstance(v, list) else []

    old_be = lst(ledger, "billing_events")
    new_be = lst(post, "billing_events")
    old_rt = lst(ledger, "recognition")
    new_rt = lst(post, "recognition")

    # ------------------------------ billing -------------------------------
    be_ids = []
    billed_count = {m: [] for m in MILESTONES}
    billed_amounts = []
    for idx, be in enumerate(old_be + new_be):
        is_new = idx >= len(old_be)
        if not isinstance(be, dict):
            add("billing event well-formed #%d" % idx, F)
            continue
        bid = be.get("id")
        be_ids.append(bid)
        bdate = _d(be.get("date"))
        tag = str(bid)
        add("billing event %s has valid date" % tag, T if bdate is not None else F)
        if bdate is None:
            continue
        if bdate > as_of:
            add("billing event %s not dated after as_of" % tag, F)
        if is_new and (bdate.year, bdate.month) != as_of_p:
            add("posted billing event %s dated in action month" % tag, F)
        items = be.get("items")
        if not isinstance(items, list) or len(items) == 0:
            add("billing event %s has items" % tag, F)
            continue
        for j, it in enumerate(items):
            itag = "%s item %d" % (tag, j)
            if not isinstance(it, dict) or it.get("category") != "Milestone":
                add("%s: only Milestone billing allowed on fixed-fee SOW" % itag, F)
                continue
            ms = it.get("milestone")
            amt = _int(it.get("amount"))
            if not isinstance(ms, str) or not _ms_exists(ms, bdate):
                add("%s: milestone exists under contract at billing date" % itag, F)
                continue
            if amt is None:
                add("%s: amount is integer cents" % itag, F)
                continue
            billed_amounts.append(amt)
            billed_count[ms].append(1)
            add("%s: %s billed at contract amount" % (itag, ms),
                z3.IntVal(amt) == z3.IntVal(MILESTONES[ms][0]))
            acc = accepted.get(ms)
            add("%s: %s billed only on/after written acceptance" % (itag, ms),
                T if (acc is not None and acc <= bdate) else F)

    add("billing event ids unique",
        T if len(be_ids) == len(set(map(str, be_ids))) and None not in be_ids else F)
    for ms in MILESTONES:
        add("%s billed at most once" % ms, _sum(billed_count[ms]) <= z3.IntVal(1))
        if ms in accepted:
            add("%s accepted and payable: billed" % ms, _sum(billed_count[ms]) == z3.IntVal(1))
    add("cumulative billing within fixed fee", _sum(billed_amounts) <= z3.IntVal(fee))

    # ----------------------------- recognition ----------------------------
    all_rt = old_rt + new_rt
    by_id = {}
    rt_ids = []
    for ln in all_rt:
        if isinstance(ln, dict):
            rt_ids.append(ln.get("id"))
            if isinstance(ln.get("id"), str):
                by_id.setdefault(ln.get("id"), ln)
    add("recognition line ids unique",
        T if (len(rt_ids) == len(all_rt) and None not in rt_ids
              and len(set(map(str, rt_ids))) == len(rt_ids)) else F)

    net = {m: [] for m in MILESTONES}
    total = []
    reversed_targets = []
    for idx, ln in enumerate(all_rt):
        is_new = idx >= len(old_rt)
        if not isinstance(ln, dict):
            add("recognition line well-formed #%d" % idx, F)
            continue
        tag = str(ln.get("id"))
        per = _period(ln.get("period"))
        amt = _int(ln.get("amount"))
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        st = src.get("type")
        if per is None or amt is None:
            add("recognition %s has valid period and integer amount" % tag, F)
            continue
        add("recognition %s period not after as_of month" % tag, T if per <= as_of_p else F)
        if st == "milestone":
            ms = src.get("milestone")
            if not isinstance(ms, str) or ms not in MILESTONES:
                add("recognition %s: milestone exists" % tag, F)
                continue
            acc = accepted.get(ms)
            add("recognition %s: %s recognised only after written acceptance" % (tag, ms),
                T if acc is not None else F)
            if acc is not None:
                add("recognition %s: %s recognised in acceptance month" % (tag, ms),
                    T if per == (acc.year, acc.month) else F)
            add("recognition %s: %s at contract amount" % (tag, ms),
                z3.IntVal(amt) == z3.IntVal(MILESTONES[ms][0]))
            net[ms].append(amt)
            total.append(amt)
        elif st == "reversal":
            tgt_id = src.get("reverses")
            reason = src.get("reason")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            tsrc = tgt.get("source") if isinstance(tgt, dict) and isinstance(tgt.get("source"), dict) else {}
            if tgt is None or tgt is ln or tsrc.get("type") == "reversal":
                add("reversal %s references an earlier non-reversal line" % tag, F)
                continue
            reversed_targets.append(tgt_id)
            add("reversal %s has a stated reason" % tag,
                T if isinstance(reason, str) and reason.strip() else F)
            tamt = _int(tgt.get("amount"))
            add("reversal %s negates the original amount" % tag,
                T if tamt is not None and z3.is_true(z3.simplify(z3.IntVal(amt) == z3.IntVal(-tamt))) else F)
            tper = _period(tgt.get("period"))
            add("reversal %s not before reversed line" % tag,
                T if tper is not None and per >= tper else F)
            total.append(amt)
            if tsrc.get("type") == "milestone" and tsrc.get("milestone") in MILESTONES:
                net[tsrc.get("milestone")].append(amt)
        else:
            add("recognition %s: source type allowed on fixed-fee milestone SOW" % tag, F)

    add("each line reversed at most once",
        T if len(reversed_targets) == len(set(reversed_targets)) else F)
    for ms in MILESTONES:
        target = MILESTONES[ms][0] if ms in accepted else 0
        add("%s net recognised revenue equals earned amount" % ms,
            _sum(net[ms]) == z3.IntVal(target))
    add("cumulative revenue within transaction price", _sum(total) <= z3.IntVal(fee))
    add("cumulative revenue not negative", _sum(total) >= z3.IntVal(0))

    return {"invariants": inv, "unknown": unknown}
