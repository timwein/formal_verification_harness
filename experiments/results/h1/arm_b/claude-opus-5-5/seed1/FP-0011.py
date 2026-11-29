import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration, LLC / Harborview Regional
# Transit Authority, PSA Rollout, Fixed Fee SOW dated 2026-06-19.
# No change orders have been provided.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 6, 19)
# The deposit is invoiced on the Agreement Date. It is posted at the June
# month end, so an invoice dated up to 2026-06-30 is accepted.
DEPOSIT_LATEST_DATE = datetime.date(2026, 6, 30)
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 3, 12)

FIXED_FEE = 19400000          # $194,000.00
DEPOSIT = 4800000             # $48,000.00
MILESTONES = {
    "M1": 3700000,   # Solution Design Approval
    "M2": 5550000,   # Data Migration Dry Run Complete
    "M3": 2750000,   # System Integration Testing Complete
    "M4": 1850000,   # User Acceptance Testing Sign-off
    "M5": 1850000,   # Production Go-Live
    "M6": 3700000,   # Hypercare Complete
}

ALLOWED_REC_SOURCES = ("milestone", "reversal")


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _B(b):
    return z3.BoolVal(bool(b))


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    try:
        history = _dct(history)
        ledger = _dct(ledger)
        action = _dct(action)
        post = _dct(action.get("post"))

        as_of = _d(action.get("as_of"))
        if as_of is None:
            inv.append(("valid as_of date", z3.BoolVal(False)))
            return {"invariants": inv, "unknown": unknown}
        as_of_month = as_of.strftime("%Y-%m")

        # ---------------- acceptances known at as_of ----------------
        accepted = {}
        for a in _lst(history.get("approvals")):
            a = _dct(a)
            m = a.get("milestone")
            dt = _d(a.get("actual_date"))
            if dt is None or dt > as_of or m not in MILESTONES:
                continue
            if m not in accepted or dt < accepted[m]:
                accepted[m] = dt

        # Deposit credits in order of acceptance (ties by milestone id)
        credit = {}
        remaining = DEPOSIT
        for m in sorted(accepted, key=lambda k: (accepted[k], k)):
            c = min(remaining, MILESTONES[m])
            credit[m] = c
            remaining -= c

        old_events = [_dct(e) for e in _lst(ledger.get("billing_events"))]
        new_events = [_dct(e) for e in _lst(post.get("billing_events"))]
        old_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
        new_rec = [_dct(r) for r in _lst(post.get("recognition"))]
        all_events = old_events + new_events
        all_rec = old_rec + new_rec

        # ---------------- uniqueness ----------------
        be_ids = [e.get("id") for e in all_events]
        inv.append(("billing event ids unique",
                    _B(len(be_ids) == len(set(map(str, be_ids))) and all(isinstance(x, str) and x for x in be_ids))))
        rt_ids = [r.get("id") for r in all_rec]
        inv.append(("recognition ids unique",
                    _B(len(rt_ids) == len(set(map(str, rt_ids))) and all(isinstance(x, str) and x for x in rt_ids))))

        # ---------------- new billing events: per item checks ----------------
        for e in new_events:
            eid = str(e.get("id"))
            ed = _d(e.get("date"))
            inv.append(("billing date valid " + eid,
                        _B(ed is not None and AGREEMENT_DATE <= ed <= as_of)))
            items = [_dct(it) for it in _lst(e.get("items"))]
            inv.append(("billing event has items " + eid, _B(len(items) > 0)))
            has_ms = any(it.get("category") == "Milestone" for it in items)
            for k, it in enumerate(items):
                tag = "%s item %d" % (eid, k)
                cat = it.get("category")
                amt = _i(it.get("amount"))
                if cat == "Milestone":
                    m = it.get("milestone")
                    ok_m = m in MILESTONES
                    inv.append(("milestone exists " + tag, _B(ok_m)))
                    inv.append(("milestone accepted before billing " + tag,
                                _B(ok_m and m in accepted and ed is not None and accepted[m] <= ed)))
                    inv.append(("milestone amount positive " + tag,
                                z3.BoolVal(False) if amt is None else z3.IntVal(amt) > 0))
                elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                    if amt is None or amt == 0:
                        inv.append(("deposit amount valid " + tag, z3.BoolVal(False)))
                    elif amt > 0:
                        inv.append(("deposit invoice amount " + tag, _eq(amt, DEPOSIT)))
                        inv.append(("deposit invoiced on agreement date " + tag,
                                    _B(ed is not None and AGREEMENT_DATE <= ed <= DEPOSIT_LATEST_DATE)))
                        inv.append(("deposit invoice separate from milestones " + tag, _B(not has_ms)))
                    else:
                        inv.append(("deposit credit only on milestone invoice " + tag, _B(has_ms)))
                else:
                    inv.append(("billing item kind allowed by contract " + tag, z3.BoolVal(False)))

            # deposit credit applied on this milestone invoice
            if has_ms:
                ms_items = [it for it in items if it.get("category") == "Milestone"]
                D = 0
                d_ok = True
                for it in items:
                    if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                        a = _i(it.get("amount"))
                        if a is None:
                            d_ok = False
                        elif a < 0:
                            D += a
                C = sum(credit.get(it.get("milestone"), 0) for it in ms_items)
                opt1 = [z3.IntVal(D) == z3.IntVal(-C)]
                opt2 = [z3.IntVal(D) == z3.IntVal(0)]
                for it in ms_items:
                    m = it.get("milestone")
                    a = _i(it.get("amount"))
                    full = MILESTONES.get(m, 0)
                    opt1.append(_eq(a, full))
                    opt2.append(_eq(a, full - credit.get(m, 0)))
                inv.append(("deposit credited in acceptance order " + eid,
                            z3.And(_B(d_ok), z3.Or(z3.And(*opt1), z3.And(*opt2)))))

        # ---------------- aggregate billing checks ----------------
        dep_invoices = 0
        net_billed = 0
        ms_count = {m: 0 for m in MILESTONES}
        for e in all_events:
            for it in _lst(e.get("items")):
                it = _dct(it)
                a = _i(it.get("amount"))
                if a is not None:
                    net_billed += a
                if it.get("category") == "Milestone" and it.get("milestone") in ms_count:
                    ms_count[it.get("milestone")] += 1
                if (it.get("category") == "Miscellaneous Adjustment"
                        and it.get("component") == "deposit" and a is not None and a > 0):
                    dep_invoices += 1
        if as_of >= DEPOSIT_LATEST_DATE:
            inv.append(("deposit invoiced exactly once", z3.IntVal(dep_invoices) == z3.IntVal(1)))
        else:
            inv.append(("deposit invoiced at most once", z3.IntVal(dep_invoices) <= z3.IntVal(1)))
        for m in MILESTONES:
            exp = 1 if m in accepted else 0
            inv.append(("milestone %s billed once iff accepted" % m,
                        z3.IntVal(ms_count[m]) == z3.IntVal(exp)))
        inv.append(("cumulative billing within fixed fee",
                    z3.IntVal(net_billed) <= z3.IntVal(FIXED_FEE)))

        # ---------------- recognition ----------------
        rec_by_id = {}
        for r in all_rec:
            rid = r.get("id")
            if isinstance(rid, str) and rid not in rec_by_id:
                rec_by_id[rid] = r

        for k, r in enumerate(new_rec):
            tag = "%s" % (r.get("id") if isinstance(r.get("id"), str) else "line %d" % k)
            src = _dct(r.get("source"))
            st = src.get("type")
            amt = _i(r.get("amount"))
            inv.append(("recognition period is action month " + tag,
                        _B(r.get("period") == as_of_month)))
            inv.append(("recognition amount integer " + tag, _B(amt is not None)))
            if st not in ALLOWED_REC_SOURCES:
                inv.append(("recognition source allowed by contract " + tag, z3.BoolVal(False)))
                continue
            if st == "milestone":
                m = src.get("milestone")
                inv.append(("recognised milestone exists " + tag, _B(m in MILESTONES)))
                inv.append(("milestone accepted before recognition " + tag,
                            _B(m in accepted and accepted[m] <= as_of)))
                inv.append(("milestone revenue equals milestone amount " + tag,
                            _eq(amt, MILESTONES.get(m))))
            else:  # reversal
                tgt_id = src.get("reverses")
                tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
                ok = (tgt is not None and tgt_id != r.get("id")
                      and _dct(tgt.get("source")).get("type") != "reversal")
                inv.append(("reversal targets existing line " + tag, _B(ok)))
                tamt = _i(tgt.get("amount")) if ok else None
                inv.append(("reversal undoes full amount " + tag,
                            z3.And(_eq(amt, None if tamt is None else -tamt),
                                   z3.BoolVal(False) if amt is None else z3.IntVal(amt) < 0)))
                reason = src.get("reason")
                inv.append(("reversal has reason " + tag,
                            _B(isinstance(reason, str) and reason.strip() != "")))

        # each line reversed at most once
        rev_counts = {}
        for r in all_rec:
            src = _dct(r.get("source"))
            if src.get("type") == "reversal":
                t = src.get("reverses")
                rev_counts[str(t)] = rev_counts.get(str(t), 0) + 1
        for t, c in sorted(rev_counts.items()):
            inv.append(("line %s reversed at most once" % t, z3.IntVal(c) <= z3.IntVal(1)))

        # net revenue per milestone
        net_ms = {m: 0 for m in MILESTONES}
        total_rev = 0
        for r in all_rec:
            a = _i(r.get("amount"))
            if a is None:
                continue
            total_rev += a
            src = _dct(r.get("source"))
            st = src.get("type")
            if st == "milestone" and src.get("milestone") in net_ms:
                net_ms[src.get("milestone")] += a
            elif st == "reversal":
                tgt = rec_by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
                if tgt is not None:
                    ts = _dct(tgt.get("source"))
                    if ts.get("type") == "milestone" and ts.get("milestone") in net_ms:
                        net_ms[ts.get("milestone")] += a
        for m in MILESTONES:
            exp = MILESTONES[m] if m in accepted else 0
            inv.append(("milestone %s revenue recognised iff accepted" % m,
                        z3.IntVal(net_ms[m]) == z3.IntVal(exp)))
        inv.append(("cumulative revenue within fixed fee",
                    z3.And(z3.IntVal(total_rev) <= z3.IntVal(FIXED_FEE),
                           z3.IntVal(total_rev) >= z3.IntVal(0))))
    except Exception:
        inv.append(("input well formed", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": unknown}
