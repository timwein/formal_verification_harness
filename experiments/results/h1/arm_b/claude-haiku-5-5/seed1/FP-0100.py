import z3
import datetime

FEE_CENTS = 56100000          # total fixed fee $561,000
HOLDBACK_CENTS = 5610000      # 10% holdback $56,100, earned on Final Acceptance
CO1_EFFECTIVE = datetime.date(2026, 2, 20)

# milestone id: (amount before Change Order 1, amount from its effective date)
MILESTONE_AMOUNTS = {
    "M1": (21650000, 21650000),
    "M2": (7200000, 10750000),
    "M3": (21640000, 18090000),
}
ALLOWED_REC_TYPES = {"milestone", "holdback", "reversal"}
ALLOWED_MISC_COMPONENTS = {"holdback_release"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except ValueError:
        return None
    if 1 <= m <= 12:
        return (y, m)
    return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _conj(xs):
    items = [x if z3.is_expr(x) else z3.BoolVal(bool(x)) for x in xs]
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def _zsum(ints):
    total = z3.IntVal(0)
    for a in ints:
        total = total + z3.IntVal(int(a))
    return total


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}
    as_of_p = (as_of.year, as_of.month)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    bill_events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    rec_lines = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- acceptances known as of the action date (earliest acceptance per milestone)
    approved = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if isinstance(m, str) and m in MILESTONE_AMOUNTS and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    def earned(m):
        if not isinstance(m, str) or m not in approved:
            return None
        before, after = MILESTONE_AMOUNTS[m]
        return after if approved[m] >= CO1_EFFECTIVE else before

    final = None
    if all(m in approved for m in MILESTONE_AMOUNTS):
        final = max(approved.values())

    # ---- billing checks
    kind_ok = []
    event_ok = []
    ids = []
    ms_bill_ok = []
    ms_counts = {m: 0 for m in MILESTONE_AMOUNTS}
    hb_checks = []
    hb_count = 0
    amounts = []

    for ev in bill_events:
        if not isinstance(ev, dict):
            kind_ok.append(False)
            continue
        ids.append(repr(ev.get("id")))
        d = _date(ev.get("date"))
        event_ok.append(d is not None and d <= as_of)
        items = ev.get("items")
        if not isinstance(items, list):
            kind_ok.append(False)
            continue
        for it in items:
            if not isinstance(it, dict):
                kind_ok.append(False)
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is not None:
                amounts.append(amt)
            if cat == "Milestone":
                kind_ok.append(True)
                m = it.get("milestone")
                e = earned(m)
                ok = (e is not None and amt == e and d is not None and d >= approved[m])
                ms_bill_ok.append(ok)
                if isinstance(m, str) and m in ms_counts:
                    ms_counts[m] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_MISC_COMPONENTS \
                    and it.get("component") == "holdback_release":
                kind_ok.append(True)
                hb_count += 1
                hb_checks.append(amt == HOLDBACK_CENTS and final is not None
                                 and d is not None and d >= final)
            else:
                kind_ok.append(False)

    unique_bill_ids = len(set(ids)) == len(ids)

    # ---- recognition checks
    by_id = {}
    for ln in rec_lines:
        if isinstance(ln, dict):
            by_id.setdefault(repr(ln.get("id")), []).append(ln)
    line_ids = [repr(ln.get("id")) for ln in rec_lines if isinstance(ln, dict)]
    unique_rec_ids = len(set(line_ids)) == len(line_ids)

    def key_of(ln, depth=0):
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        typ = src.get("type")
        if typ == "milestone":
            m = src.get("milestone")
            return ("ms", m) if isinstance(m, str) else ("bad", repr(ln.get("id")))
        if typ == "holdback":
            return ("hb",)
        if typ == "reversal" and depth == 0:
            tg = by_id.get(repr(src.get("reverses")), [])
            if len(tg) == 1 and tg[0] is not ln and isinstance(tg[0], dict):
                tsrc = tg[0].get("source") if isinstance(tg[0].get("source"), dict) else {}
                if tsrc.get("type") != "reversal":
                    return key_of(tg[0], 1)
        return ("bad", repr(ln.get("id")))

    rec_kind_ok = []
    period_ok = []
    pos_ok = []
    ms_rec_ok = []
    hb_rec_ok = []
    rev_ok = []
    rev_counts = {}
    rec_amounts = []
    key_lines = {}

    for ln in rec_lines:
        if not isinstance(ln, dict):
            rec_kind_ok.append(False)
            continue
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        typ = src.get("type")
        per = _period(ln.get("period"))
        amt = _int(ln.get("amount"))
        if amt is not None:
            rec_amounts.append(amt)
        rec_kind_ok.append(typ in ALLOWED_REC_TYPES)
        period_ok.append(per is not None and per <= as_of_p)

        if typ == "reversal":
            tid = repr(src.get("reverses"))
            tg = by_id.get(tid, [])
            target = tg[0] if len(tg) == 1 else None
            ok = False
            if target is not None and target is not ln and isinstance(target, dict):
                tsrc = target.get("source") if isinstance(target.get("source"), dict) else {}
                tamt = _int(target.get("amount"))
                reason = src.get("reason")
                ok = (tsrc.get("type") != "reversal" and amt is not None and tamt is not None
                      and amt == -tamt and isinstance(reason, str) and reason.strip() != "")
                rev_counts[tid] = rev_counts.get(tid, 0) + 1
            rev_ok.append(ok)
        else:
            pos_ok.append(amt is not None and amt > 0)
            if typ == "milestone":
                m = src.get("milestone")
                e = earned(m)
                ok = (e is not None and amt == e and per is not None
                      and per == (approved[m].year, approved[m].month))
                ms_rec_ok.append(ok)
            elif typ == "holdback":
                ok = (final is not None and amt == HOLDBACK_CENTS and per is not None
                      and per == (final.year, final.month))
                hb_rec_ok.append(ok)

        k = key_of(ln)
        key_lines.setdefault(k, []).append((amt if amt is not None else 0, typ != "reversal"))

    rev_once = all(c <= 1 for c in rev_counts.values())

    # per-key net bounds
    key_invariants = []
    for k, lst in key_lines.items():
        if k[0] == "bad":
            key_invariants.append(z3.BoolVal(False))
            continue
        if k[0] == "ms":
            e = earned(k[1])
            hi = e if e is not None else 0
            lo = 0
        else:
            hi = HOLDBACK_CENTS if final is not None else 0
            lo = 0
        total = _zsum([a for a, _ in lst])
        positives = sum(1 for _, nonrev in lst if nonrev)
        key_invariants.append(z3.And(total >= z3.IntVal(lo), total <= z3.IntVal(hi),
                                     z3.BoolVal(positives <= 1)))

    # ---- assemble invariants
    ms_count_ok = [z3.BoolVal(ms_counts[m] <= 1) for m in MILESTONE_AMOUNTS]
    billed_total = _zsum(amounts)
    recognised_total = _zsum(rec_amounts)

    invariants = [
        ("billing items limited to milestone and holdback release",
         _conj(kind_ok)),
        ("billing event ids unique and dated on or before as_of",
         _conj([z3.BoolVal(unique_bill_ids)] + event_ok)),
        ("each milestone billed at most once", _conj(ms_count_ok)),
        ("milestone billed only after acceptance, at its earned amount",
         _conj(ms_bill_ok)),
        ("holdback billed once, after Final Acceptance, at holdback amount",
         _conj([z3.BoolVal(hb_count <= 1)] + hb_checks)),
        ("billed total within fixed fee", billed_total <= z3.IntVal(FEE_CENTS)),
        ("recognition types limited to milestone, holdback and reversal",
         _conj(rec_kind_ok)),
        ("recognition line ids unique", z3.BoolVal(unique_rec_ids)),
        ("recognition periods valid and not after as_of", _conj(period_ok)),
        ("non-reversal recognition amounts positive", _conj(pos_ok)),
        ("milestone revenue equals earned amount in acceptance month",
         _conj(ms_rec_ok)),
        ("holdback revenue only after Final Acceptance, at holdback amount",
         _conj(hb_rec_ok)),
        ("reversals undo an existing line exactly, once, with a reason",
         _conj(rev_ok + [z3.BoolVal(rev_once)])),
        ("recognised per milestone or holdback within earned amount, not doubled",
         _conj(key_invariants)),
        ("total recognised within transaction price",
         recognised_total <= z3.IntVal(FEE_CENTS)),
    ]

    return {"invariants": invariants, "unknown": []}
