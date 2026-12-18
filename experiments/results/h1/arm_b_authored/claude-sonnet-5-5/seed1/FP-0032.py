import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


BASE = {"M1": 10600000, "M2": 10600000, "M3": 7000000}
CO1_EFF = "2026-06-22"
CO1 = {"M1": 11350000, "M3": 6250000, "M4": 4500000}
FINAL = {"M1": 11350000, "M2": 10600000, "M3": 6250000, "M4": 4500000}
TOTAL_FEE = 28200000 + 4500000


def _amt_at(m, date):
    # Milestone amount in force on a date
    if m not in FINAL:
        return None
    if date is not None and date >= _d(CO1_EFF):
        return FINAL[m]
    return BASE.get(m)


def check(history, ledger, action):
    inv = []
    unknown = []
    try:
        as_of_s = action.get("as_of")
        as_of = _d(as_of_s)
        post = action.get("post", {}) or {}
        pbe = list(post.get("billing_events", []) or [])
        prec = list(post.get("recognition", []) or [])
        lbe = list(ledger.get("billing_events", []) or [])
        lrec = list(ledger.get("recognition", []) or [])
        allbe = lbe + pbe
        allrec = lrec + prec
        period = as_of_s[:7] if as_of_s else ""

        approvals = {}
        for a in history.get("approvals", []) or []:
            d = _d(a.get("actual_date"))
            if d is not None and as_of is not None and d <= as_of:
                m = a.get("milestone")
                if m not in approvals or d < approvals[m]:
                    approvals[m] = d

        def amt_for(m):
            # amount applicable at acceptance/effective date, M1/M3 changes apply from CO1 effective
            if m not in approvals:
                return None
            d = approvals[m]
            eff = _d(CO1_EFF)
            # change applies from effective date; revenue earned on acceptance
            # for recognition/billing we use the amount in force at the later of acceptance and as-of posting
            return FINAL[m] if (d >= eff) else BASE.get(m)

        # Milestone items billing
        bill_bad = []
        bill_ms = {}
        other_bill_bad = []
        for be in allbe:
            bd = _d(be.get("date"))
            for it in be.get("items", []) or []:
                cat = it.get("category")
                if cat == "Milestone":
                    m = it.get("milestone")
                    a = it.get("amount")
                    bill_ms.setdefault(m, []).append(a)
                    if m not in approvals or bd is None or bd < approvals[m]:
                        bill_bad.append(1)
                    exp = _amt_at(m, bd)
                    # billing after acceptance: amount per approval date rule or current
                    ok_amts = set()
                    if m in approvals:
                        ok_amts.add(amt_for(m))
                        # accepted before CO1 effective but invoiced after: revised amount
                        # may apply only from effective date; accept either
                        if m in FINAL and bd is not None and bd >= _d(CO1_EFF):
                            ok_amts.add(FINAL[m])
                    if not isinstance(a, int) or a not in ok_amts:
                        bill_bad.append(1)
                else:
                    other_bill_bad.append(1)

        inv.append(("milestone billed only after acceptance at correct amount",
                    z3.BoolVal(len(bill_bad) == 0)))
        inv.append(("no non-milestone billing items",
                    z3.BoolVal(len(other_bill_bad) == 0)))
        inv.append(("milestone billed at most once",
                    z3.BoolVal(all(len(v) <= 1 for v in bill_ms.values()))))

        # Recognition
        rec_bad = []
        rec_ms = {}
        rec_sum = []
        for r in allrec:
            src = r.get("source", {}) or {}
            t = src.get("type")
            a = r.get("amount")
            if not isinstance(a, int):
                rec_bad.append(1)
                continue
            rec_sum.append(a)
            if t == "milestone":
                m = src.get("milestone")
                rec_ms.setdefault(m, []).append(a)
                if m not in approvals:
                    rec_bad.append(1)
                else:
                    ok = {amt_for(m)}
                    if m in FINAL:
                        ok.add(FINAL[m])
                    # recognition period must not precede acceptance month
                    p = r.get("period", "")
                    if a not in ok or p < approvals[m].isoformat()[:7]:
                        rec_bad.append(1)
            elif t == "reversal":
                rec_bad.append(1)
            else:
                rec_bad.append(1)
        # period of new recognition must be the action month
        per_bad = [1 for r in prec if r.get("period") != period]
        inv.append(("recognition only for accepted milestones at correct amount",
                    z3.BoolVal(len(rec_bad) == 0)))
        inv.append(("recognition once per milestone",
                    z3.BoolVal(all(len(v) <= 1 for v in rec_ms.values()))))
        inv.append(("recognition period matches posting month",
                    z3.BoolVal(len(per_bad) == 0)))
        cap = TOTAL_FEE if (as_of is not None and as_of >= _d(CO1_EFF)) else 28200000
        inv.append(("cumulative revenue within transaction price",
                    z3.Sum([z3.IntVal(x) for x in rec_sum] + [z3.IntVal(0)]) <= z3.IntVal(cap)))

        # Completeness: accepted milestones must be recognised by as_of month end
        miss = []
        for m in approvals:
            if m in FINAL and m not in rec_ms:
                miss.append(m)
        inv.append(("accepted milestones recognised (no omission)",
                    z3.BoolVal(len(miss) == 0)))
        missb = [m for m in approvals if m in FINAL and m not in bill_ms]
        inv.append(("accepted milestones invoiced (no omission)",
                    z3.BoolVal(len(missb) == 0)))
    except Exception:
        inv.append(("well-formed input", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": unknown}
