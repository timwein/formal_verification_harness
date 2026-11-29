import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Brightwater Advisory Partners, Inc. /
# Granite Basin Water District, "Professional Services Automation Rollout",
# Agreement Date 2025-11-11. All money in integer cents.
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Granite Basin Water District"
AGREEMENT_DATE = "2025-11-11"
TERM_START = "2025-11-24"
TERM_END = "2026-08-04"

BASE_MILESTONES = {
    "M1": 5350000,   # Discovery and Requirements Sign-off, target 2026-01-13
    "M2": 3200000,   # Solution Design Approval, target 2026-02-27
    "M3": 4300000,   # Configuration Complete, target 2026-03-27
    "M4": 4300000,   # Data Migration Dry Run Complete, target 2026-05-06
    "M5": 3200000,   # System Integration Testing Complete, target 2026-06-11
    "M6": 6510000,   # Production Go-Live, target 2026-07-14
}
BASE_FIXED_FEE = 31600000
BASE_HOLDBACK = 4740000          # 15% of fixed fee

# Change Order No. 1: signed 2026-04-16, effective 2026-04-27
CO1_SIGNED = "2026-04-16"
CO1_EFFECTIVE = "2026-04-27"
CO1_MILESTONES = {"M7": 6205000}  # Additional Integration: Payment Gateway, target 2026-06-29
CO1_FEE_INCREASE = 7300000
CO1_HOLDBACK_INCREASE = 1095000
CO1_FIXED_FEE = BASE_FIXED_FEE + CO1_FEE_INCREASE        # 38,900,000
CO1_HOLDBACK = BASE_HOLDBACK + CO1_HOLDBACK_INCREASE     # 5,835,000

ALL_MILESTONES = dict(BASE_MILESTONES)
ALL_MILESTONES.update(CO1_MILESTONES)

# Substantial completion clause applies only to M6 (Client's reasonable determination)
SUBSTANTIAL_MILESTONE = "M6"

HOLDBACK_COMPONENT = "holdback_release"
ALLOWED_REC_TYPES = ("milestone", "holdback", "reversal")


def _d(s):
    try:
        if not isinstance(s, str) or len(s) != 10:
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period_ok(p):
    try:
        if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
            return False
        datetime.date(int(p[:4]), int(p[5:7]), 1)
        return True
    except Exception:
        return False


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _dicts(container, key):
    """Returns (list of dict entries, malformed flag)."""
    if not isinstance(container, dict):
        return [], False
    v = container.get(key)
    if v is None:
        return [], False
    if not isinstance(v, list):
        return [], True
    good = [e for e in v if isinstance(e, dict)]
    return good, len(good) != len(v)


def check(history: dict, ledger: dict, action: dict) -> dict:
    I = z3.IntVal
    B = z3.BoolVal

    def AND(cs):
        return z3.And(cs) if cs else B(True)

    inv = []
    unknown = []

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", B(False))], "unknown": []}
    as_of_month = _month(as_of)
    co1 = _d(CO1_EFFECTIVE)
    co1_in_force = as_of >= co1

    in_force = dict(BASE_MILESTONES)
    if co1_in_force:
        in_force.update(CO1_MILESTONES)
    fee = CO1_FIXED_FEE if co1_in_force else BASE_FIXED_FEE

    # ------------------------------------------------------------------ history
    approvals, _ = _dicts(history, "approvals")
    claims, _ = _dicts(history, "claims")
    dets, _ = _dicts(history, "determinations")

    acc = {}
    for a in approvals:
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if m not in ALL_MILESTONES or d is None or d > as_of:
            continue
        if m in CO1_MILESTONES and d < co1:
            continue
        if m not in acc or d < acc[m]:
            acc[m] = d

    # Substantial completion of M6 (judgment of Client)
    m6_judgments = {}
    for c in claims:
        if c.get("milestone") != SUBSTANTIAL_MILESTONE:
            continue
        cd = _d(c.get("claimed_date"))
        if cd is None or cd > as_of:
            continue
        j = c.get("judgment")
        if j is None:
            continue
        if j not in m6_judgments or cd < m6_judgments[j]:
            m6_judgments[j] = cd
    granted_dates = []
    pending_claim_dates = []
    for j, cd in m6_judgments.items():
        decided = False
        for dt in dets:
            if dt.get("judgment") != j:
                continue
            dd = _d(dt.get("date"))
            if dd is None or dd > as_of:
                continue
            decided = True
            if dt.get("granted") is True:
                granted_dates.append(dd)
        if not decided:
            pending_claim_dates.append(cd)
    if granted_dates:
        gd = min(granted_dates)
        if SUBSTANTIAL_MILESTONE not in acc or gd < acc[SUBSTANTIAL_MILESTONE]:
            acc[SUBSTANTIAL_MILESTONE] = gd
    m6_pending = SUBSTANTIAL_MILESTONE not in acc and len(pending_claim_dates) > 0

    # ------------------------------------------------------------------ entries
    post = action.get("post")
    if not isinstance(post, dict):
        post = {}
    old_be, mal1 = _dicts(ledger, "billing_events")
    old_rl, mal2 = _dicts(ledger, "recognition")
    new_be, mal3 = _dicts(post, "billing_events")
    new_rl, mal4 = _dicts(post, "recognition")
    inv.append(("posting entries well-formed", B(not (mal3 or mal4))))

    all_rl = old_rl + new_rl
    rl_by_id = {}
    for r in all_rl:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rl_by_id:
            rl_by_id[rid] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    # Does the posting touch M6 or the holdback (which depends on M6)?
    def item_touches(it):
        cat = it.get("category")
        if cat == "Milestone" and it.get("milestone") == SUBSTANTIAL_MILESTONE:
            return True
        if cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
            return True
        return False

    def line_touches(r, depth=0):
        s = src(r)
        t = s.get("type")
        if t == "milestone" and s.get("milestone") == SUBSTANTIAL_MILESTONE:
            return True
        if t == "holdback":
            return True
        if t == "reversal" and depth < 3:
            tgt = rl_by_id.get(s.get("reverses"))
            if tgt is not None:
                return line_touches(tgt, depth + 1)
        return False

    touches = False
    for be in new_be:
        its = be.get("items")
        if isinstance(its, list):
            for it in its:
                if isinstance(it, dict) and item_touches(it):
                    touches = True
    for r in new_rl:
        if line_touches(r):
            touches = True

    if m6_pending and touches:
        unknown.append("M6 substantial completion claimed but no Client determination recorded; "
                       "M6 acceptance and Final Acceptance (holdback) depend on it")
        # provisional acceptance so other checks still screen amounts/duplicates
        acc[SUBSTANTIAL_MILESTONE] = min(pending_claim_dates)

    # Final Acceptance and holdback in force at that date
    fa = None
    holdback = None
    base_keys = list(BASE_MILESTONES.keys())
    if all(m in acc for m in base_keys):
        fa6 = max(acc[m] for m in base_keys)
        if fa6 < co1:
            fa, holdback = fa6, BASE_HOLDBACK
        elif all(m in acc for m in ALL_MILESTONES):
            fa, holdback = max(acc[m] for m in ALL_MILESTONES), CO1_HOLDBACK

    # ------------------------------------------------------------------ ids
    old_be_ids = [b.get("id") for b in old_be]
    new_be_ids = [b.get("id") for b in new_be]
    old_rl_ids = [r.get("id") for r in old_rl]
    new_rl_ids = [r.get("id") for r in new_rl]
    ids_ok = True
    for ids_new, ids_old in ((new_be_ids, old_be_ids), (new_rl_ids, old_rl_ids)):
        seen = set(x for x in ids_old if isinstance(x, str))
        for x in ids_new:
            if not isinstance(x, str) or x in seen:
                ids_ok = False
            else:
                seen.add(x)
    inv.append(("entry ids unique and new", B(ids_ok)))

    # ------------------------------------------------------------------ billing
    kind_ok = []
    ms_amt_ok = []
    ms_after_acc = []
    hb_amt_ok = []
    hb_after_fa = []
    date_ok = []
    billed_ms = {m: [] for m in ALL_MILESTONES}
    billed_ms_count = {m: [] for m in ALL_MILESTONES}
    billed_hb = []
    billed_hb_count = []
    billed_total = []
    amounts_ok = True

    for is_new, events in ((False, old_be), (True, new_be)):
        for be in events:
            bd = _d(be.get("date"))
            if is_new:
                date_ok.append(B(bd is not None and bd <= as_of and _month(bd) == as_of_month))
            its = be.get("items")
            if not isinstance(its, list):
                if is_new:
                    kind_ok.append(B(False))
                continue
            for it in its:
                if not isinstance(it, dict):
                    if is_new:
                        kind_ok.append(B(False))
                    continue
                amt = _int(it.get("amount"))
                if amt is None:
                    if is_new:
                        amounts_ok = False
                    amt = 0
                billed_total.append(I(amt))
                cat = it.get("category")
                if cat == "Milestone" and it.get("milestone") in ALL_MILESTONES:
                    m = it.get("milestone")
                    billed_ms[m].append(I(amt))
                    billed_ms_count[m].append(I(1))
                    if is_new:
                        kind_ok.append(B(m in in_force))
                        ms_amt_ok.append(I(amt) == I(ALL_MILESTONES[m]))
                        a = acc.get(m)
                        ms_after_acc.append(B(a is not None and bd is not None and a <= bd))
                elif cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
                    billed_hb.append(I(amt))
                    billed_hb_count.append(I(1))
                    if is_new:
                        kind_ok.append(B(True))
                        hb_amt_ok.append(I(amt) == I(holdback if holdback is not None else -1))
                        hb_after_fa.append(B(fa is not None and bd is not None and fa <= bd))
                else:
                    if is_new:
                        kind_ok.append(B(False))

    inv.append(("billing amounts are integer cents", B(amounts_ok)))
    inv.append(("billing event dated in posting month, not after as_of", AND(date_ok)))
    inv.append(("only milestone and holdback items billed", AND(kind_ok)))
    inv.append(("milestone billed at contract amount", AND(ms_amt_ok)))
    inv.append(("milestone billed only on or after acceptance", AND(ms_after_acc)))
    inv.append(("holdback billed at holdback amount", AND(hb_amt_ok)))
    inv.append(("holdback billed only after Final Acceptance", AND(hb_after_fa)))

    dup = []
    complete_bill = []
    for m in ALL_MILESTONES:
        cnt = z3.Sum(billed_ms_count[m]) if billed_ms_count[m] else I(0)
        tot = z3.Sum(billed_ms[m]) if billed_ms[m] else I(0)
        dup.append(cnt <= I(1))
        expected = ALL_MILESTONES[m] if (m in acc and m in in_force) else 0
        complete_bill.append(tot == I(expected))
    hcnt = z3.Sum(billed_hb_count) if billed_hb_count else I(0)
    htot = z3.Sum(billed_hb) if billed_hb else I(0)
    dup.append(hcnt <= I(1))
    inv.append(("each milestone and holdback billed at most once", AND(dup)))
    inv.append(("accepted milestones billed in full, others not billed", AND(complete_bill)))
    inv.append(("holdback billed iff Final Acceptance",
                 htot == I(holdback if fa is not None else 0)))
    btot = z3.Sum(billed_total) if billed_total else I(0)
    inv.append(("cumulative billing within fixed fee", btot <= I(fee)))

    # ------------------------------------------------------------------ recognition
    rec_kind_ok = []
    rec_period_ok = []
    rec_ms_ok = []
    rec_hb_ok = []
    rev_ok = []
    rec_amounts_ok = True

    def key_of(r, depth=0):
        s = src(r)
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in ALL_MILESTONES:
            return ("ms", s.get("milestone"))
        if t == "holdback":
            return ("hb",)
        if t == "reversal" and depth < 3:
            tgt = rl_by_id.get(s.get("reverses"))
            if tgt is not None and tgt is not r:
                return key_of(tgt, depth + 1)
            return ("bad",)
        return ("other",)

    new_ids = set(id(r) for r in new_rl)
    for r in new_rl:
        s = src(r)
        t = s.get("type")
        amt = _int(r.get("amount"))
        if amt is None:
            rec_amounts_ok = False
            amt = 0
        p = r.get("period")
        rec_period_ok.append(B(_period_ok(p) and p == as_of_month))
        if t not in ALLOWED_REC_TYPES:
            rec_kind_ok.append(B(False))
            continue
        rec_kind_ok.append(B(True))
        if t == "milestone":
            m = s.get("milestone")
            if m not in in_force:
                rec_ms_ok.append(B(False))
                continue
            a = acc.get(m)
            rec_ms_ok.append(z3.And(I(amt) == I(ALL_MILESTONES[m]),
                                    B(a is not None and _period_ok(p) and _month(a) <= p)))
        elif t == "holdback":
            rec_hb_ok.append(z3.And(I(amt) == I(holdback if holdback is not None else -1),
                                    B(fa is not None and _period_ok(p) and _month(fa) <= p)))
        else:  # reversal
            tgt = rl_by_id.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or tgt is r or src(tgt).get("type") == "reversal":
                rev_ok.append(B(False))
                continue
            tamt = _int(tgt.get("amount"))
            rev_ok.append(z3.And(B(tamt is not None and isinstance(reason, str) and reason.strip() != ""),
                                 I(amt) < I(0),
                                 I(amt) == I(-(tamt if tamt is not None else 0))))

    # each line reversed at most once (cumulative)
    rev_counts = {}
    for r in all_rl:
        s = src(r)
        if s.get("type") == "reversal":
            tid = s.get("reverses")
            rev_counts.setdefault(str(tid), []).append(I(1))
    for tid, lst in rev_counts.items():
        rev_ok.append(z3.Sum(lst) <= I(1))

    inv.append(("recognition amounts are integer cents", B(rec_amounts_ok)))
    inv.append(("recognition in the posting month", AND(rec_period_ok)))
    inv.append(("only milestone, holdback and reversal revenue", AND(rec_kind_ok)))
    inv.append(("milestone revenue at contract amount, after acceptance", AND(rec_ms_ok)))
    inv.append(("holdback revenue at holdback amount, after Final Acceptance", AND(rec_hb_ok)))
    inv.append(("reversals explicit, supported, exact and single", AND(rev_ok)))

    net = {}
    rec_total = []
    for r in all_rl:
        amt = _int(r.get("amount"))
        if amt is None:
            amt = 0
        k = key_of(r)
        net.setdefault(k, []).append(I(amt))
        rec_total.append(I(amt))

    ms_net = []
    for m in ALL_MILESTONES:
        lst = net.get(("ms", m), [])
        tot = z3.Sum(lst) if lst else I(0)
        expected = ALL_MILESTONES[m] if (m in acc and m in in_force) else 0
        ms_net.append(tot == I(expected))
    inv.append(("accepted milestones recognised in full, others not at all", AND(ms_net)))
    hl = net.get(("hb",), [])
    hnet = z3.Sum(hl) if hl else I(0)
    inv.append(("holdback recognised iff Final Acceptance",
                hnet == I(holdback if fa is not None else 0)))
    rtot = z3.Sum(rec_total) if rec_total else I(0)
    inv.append(("cumulative revenue within transaction price",
                z3.And(rtot <= I(fee), rtot >= I(0))))

    return {"invariants": inv, "unknown": unknown}
