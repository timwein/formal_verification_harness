"""Differential tests for the forward ("every future") proofs. Needs Z3.

Fixed price
  1. At each month-end before final acceptance, the safe schedule (bill and recognise each
     open milestone on approval, the holdback at final acceptance) must be PROVED.
  2. The same schedule with one milestone's revenue moved to a fixed date must FAIL.
  3. At each change order's signing date, proposing that change order with the safe schedule
     under the amended terms must be PROVED.

Time and materials
  4. For a plan (the recorded assignments), the gate says the plan fits the cap exactly when
     the ledger simulator, run on the future in which everyone logs their scheduled hours,
     never leaves approved hours unbilled at a month-end run. The two answers come from
     different code: a Z3 proof over all futures, and one simulated future.

    .venv/bin/python tests/forward_differential.py [n_contracts]
"""
from __future__ import annotations

import collections
import copy
import sys
import time

sys.path.insert(0, ".")
from core import dates as D                     # noqa: E402
from gate import gate as G                      # noqa: E402
from generator import catalog as C              # noqa: E402
from generator import oracle as O               # noqa: E402
from generator import reference as R            # noqa: E402
from generator import sampler as S              # noqa: E402
from invariants import smt                      # noqa: E402
from invariants.library import Library          # noqa: E402

LIB = Library()

FAR = "2999-12-31"


def _known(terms, as_of):
    t = copy.deepcopy(terms)
    t["change_orders"] = [c for c in terms["change_orders"] if c["signed_date"] <= as_of]
    return t


def _approved(ledger_slice):
    return sorted({i["milestone"] for e in ledger_slice["billing_events"] for i in e["items"] if i["category"] == "Milestone"})


def _schedule_action(cid, as_of, terms_for_schedule, approved, kind="billing_schedule", **extra):
    eff = O.terms_in_effect(terms_for_schedule, FAR)
    sched = R.fixed_price_schedule(eff["milestones"], eff.get("holdback") or 0, approved)
    a = {"schema": "action/1", "action_id": "%s@%s:schedule" % (cid, as_of), "contract_id": cid, "type": kind,
         "as_of": as_of, "post": {"billing_events": [], "recognition": []}, "schedule": sched}
    a.update(extra)
    return a


def fixed_price(contract, tally, problems):
    terms, history = contract["terms"], contract["history"]
    cid = terms["contract_id"]
    ledger = O.simulate(terms, history)
    final = max((e["date"] for e in ledger["billing_events"]), default=None)
    points = [p for p in R.month_points(ledger) if p < final] if final else []
    first_month_end = D.month_end(D.month_of(terms["start_date"]))
    for as_of in sorted(set(points + [first_month_end])):
        if final and as_of >= final:
            continue
        prior = R.slice_ledger(ledger, through=as_of)
        approved = _approved(prior)
        a = _schedule_action(cid, as_of, _known(terms, as_of), approved)
        if not a["schedule"]:
            continue
        v = G.check(terms, history, prior, a, library=LIB)
        tally["fp safe schedule: " + v["result"] + (":" + str(v["reason"]) if v["result"] != "PASS" else "")] += 1
        if v["result"] != "PASS" and v["reason"] != "judgment":
            problems.append((cid, as_of, "safe schedule not proved", G.render(v)[:500]))
        rec = [e for e in a["schedule"] if e["kind"] == "recognition" and e["component"] == "milestone"]
        if rec:
            bad = copy.deepcopy(a)
            target = next(e for e in bad["schedule"] if e["id"] == rec[0]["id"])
            target["when"] = {"on": "date", "date": D.add_days(as_of, 1)}
            v = G.check(terms, history, prior, bad, library=LIB)
            tally["fp date-based revenue: " + v["result"]] += 1
            if v["result"] != "FAIL":
                problems.append((cid, as_of, "date-based revenue not rejected", G.render(v)[:500]))
    for co in terms["change_orders"]:
        as_of = co["signed_date"]
        before = R.terms_before(terms, co["id"])
        prior = R.slice_ledger(ledger, through=as_of)
        with_co = copy.deepcopy(before)
        with_co["change_orders"].append(copy.deepcopy(co))
        a = _schedule_action(cid, as_of, with_co, _approved(prior), kind="change_request", change_order=copy.deepcopy(co))
        v = G.check(before, history, prior, a, library=LIB)
        tally["fp change request: " + v["result"] + (":" + str(v["reason"]) if v["result"] != "PASS" else "")] += 1
        if v["result"] != "PASS" and v["reason"] != "judgment":
            problems.append((cid, as_of, "reference change order not proved", G.render(v)[:500]))


def time_and_materials(contract, tally, problems):
    terms, history = contract["terms"], contract["history"]
    cid = terms["contract_id"]
    if any(c["type"] == "judgment" for c in terms["clauses"]):
        return
    ledger = O.simulate(terms, history)
    for as_of in R.month_points(ledger)[:-1:2]:
        known = _known(terms, as_of)
        rates_then = set(O.terms_in_effect(known, FAR)["rates"])
        plan = [a for a in history["assignments"] if a["role"] in rates_then]
        if not any(a["end_date"] > as_of for a in plan):
            continue
        # the future in which everyone logs exactly their scheduled hours
        cards = []
        for t in history["timecards"]:
            t2 = copy.deepcopy(t)
            t2["hours_q"] = [q if D.add_days(t["week_start"], i) <= as_of else 0 for i, q in enumerate(t["hours_q"])]
            if sum(t2["hours_q"]):
                cards.append(t2)
        n = 0
        for a in plan:
            week = D.monday_of(max(a["start_date"], D.add_days(as_of, 1)))
            while week <= a["end_date"]:
                hours = [a["weekday_hours_q"][i] if max(a["start_date"], D.add_days(as_of, 1)) <= D.add_days(week, i) <= a["end_date"]
                         else 0 for i in range(7)]
                if sum(hours):
                    n += 1
                    cards.append({"id": "FUT-%04d" % n, "assignment": a["id"], "week_start": week, "hours_q": hours,
                                  "status": "Approved", "billable": True})
                week = D.add_days(week, 7)
        future = dict(copy.deepcopy(history), timecards=cards, assignments=plan)
        sim = O.simulate(known, future)
        roles = {a["id"]: a["role"] for a in plan}
        stranded = False
        for run in sorted({e["date"] for e in sim["billing_events"]} | {D.month_end(m) for m in D.months_between(as_of, max(a["end_date"] for a in plan))}):
            if run <= as_of:
                continue
            worked = sum(q for t in cards if t["status"] == "Approved" and t["billable"] and t["assignment"] in roles
                         for i, q in enumerate(t["hours_q"]) if D.add_days(t["week_start"], i) <= run)
            billed = sum(i["hours_q"] for e in sim["billing_events"] if e["date"] <= run for i in e["items"] if i["category"] == "Timecard")
            if billed < worked:
                stranded = True
                break
        action = {"schema": "action/1", "action_id": "%s@%s:replan" % (cid, as_of), "contract_id": cid, "type": "replan",
                  "as_of": as_of, "plan": {"assignments": plan}}
        v = G.check(terms, dict(history, assignments=plan), R.slice_ledger(ledger, through=as_of), action, library=LIB)
        gate_says_over = v["result"] == "FAIL"
        key = "tm plan: gate %s / simulator %s" % (v["result"], "strands hours" if stranded else "bills everything")
        tally[key] += 1
        if v["result"] not in ("PASS", "FAIL") or gate_says_over != stranded:
            problems.append((cid, as_of, key, G.render(v)[:500]))


def run(n=None, level="curated"):
    global LIB
    LIB = Library(level=level)
    cfg = dict(C.DEFAULT_CONFIG)
    if n:
        cfg["n_contracts"] = n
    tally, problems = collections.Counter(), []
    t0 = time.time()
    for row in S.build_plan(cfg):
        c = S.sample_contract(cfg["seed"], row["index"], row, cfg)
        if c["meta"]["library_status"] != "in_library":
            continue
        if c["meta"]["shape"] == "fixed_price":
            fixed_price(c, tally, problems)
        elif c["meta"]["shape"] == "time_and_materials":
            time_and_materials(c, tally, problems)
    return tally, problems, time.time() - t0


if __name__ == "__main__":
    if not smt.HAVE_Z3:
        print("Z3 is not installed: forward proofs cannot be checked. Skipping.")
        sys.exit(0)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    level = sys.argv[sys.argv.index("--level") + 1] if "--level" in sys.argv else "curated"
    args = [a for a in args if a != level]
    tally, problems, secs = run(int(args[0]) if args else None, level=level)
    print("library level:", level)
    for k in sorted(tally):
        print("  %4d  %s" % (tally[k], k))
    print("disagreements: %d   (%.1fs, Z3 %s)" % (len(problems), secs, smt.Z3_VERSION))
    for cid, as_of, what, text in problems[:15]:
        print(" ", cid, as_of, what)
        print("     " + text.replace("\n", "\n     "))
    sys.exit(1 if problems else 0)
