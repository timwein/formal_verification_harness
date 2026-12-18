"""Hand-built gate cases: at least one pass and one fail per invariant, the three
UNKNOWN routes, and the demo scenarios from the brief (section 8).

Every contract here is written out by hand so the expected answer can be checked by
reading it. Runs under pytest or as a script:

    .venv/bin/python tests/test_gate_cases.py

Forward cases that must be PROVED need Z3. Where Z3 is not installed those cases
expect UNKNOWN (solver) and are counted separately; failing forward cases still run,
because a sampled counterexample is conclusive.
"""
from __future__ import annotations

import copy
import sys

sys.path.insert(0, ".")
from gate import gate as G            # noqa: E402
from invariants import smt            # noqa: E402
from invariants.library import Library  # noqa: E402

BRIEF, EXACT = Library(level="brief"), Library(level="exact")

K = 100000  # $1,000 in cents
NEEDS_Z3 = []


def expect(v, result, reason=None, invariant=None, says=None):
    assert v["result"] == result, "expected %s, got %s (%s)\n%s" % (result, v["result"], v["reason"], G.render(v))
    if reason is not None:
        assert v["reason"] == reason, "expected reason %s, got %s\n%s" % (reason, v["reason"], G.render(v))
    if invariant is not None:
        got = {c["invariant"] for c in v["counterexamples"]}
        assert invariant in got, "expected a %s counterexample, got %s\n%s" % (invariant, sorted(got), G.render(v))
    if says is not None:
        text = " ".join(c["text"] for c in v["counterexamples"])
        assert says in text, "expected %r in the counterexample text\n%s" % (says, G.render(v))
    return v


def expect_proved(v, name):
    """PASS when Z3 is installed; UNKNOWN (solver) when it is not."""
    if smt.HAVE_Z3:
        expect(v, "PASS")
    else:
        expect(v, "UNKNOWN", reason="solver")
        NEEDS_Z3.append(name)
    return v


def ev(eid, date, *items):
    return {"id": eid, "date": date, "items": list(items)}


def ms_item(iid, m, amount):
    return {"id": iid, "category": "Milestone", "milestone": m, "amount": amount}


def ma_item(iid, component, amount, **extra):
    return dict({"id": iid, "category": "Miscellaneous Adjustment", "component": component, "amount": amount}, **extra)


def tc_item(iid, tc, wf, wt, hours_q, rate):
    return {"id": iid, "category": "Timecard", "timecard": tc, "work_from": wf, "work_to": wt,
            "hours_q": hours_q, "rate": rate, "amount": hours_q * rate // 4}


def line(lid, period, amount, **source):
    return {"id": lid, "period": period, "amount": amount, "source": source}


def action(as_of, events=(), lines=(), kind="billing_schedule", **extra):
    a = {"schema": "action/1", "action_id": "test", "type": kind, "as_of": as_of,
         "post": {"billing_events": list(events), "recognition": list(lines)}}
    a.update(extra)
    return a


# ---------------------------------------------------------------------------
# A. Fixed price: $240,000 fee, 10% holdback, four milestones
# ---------------------------------------------------------------------------

def fp_terms(judgment=False):
    t = {"schema": "terms/1", "contract_id": "DEMO-FP", "shape": "fixed_price", "currency": "USD",
         "provider": "Northlake Consulting Group, LLC", "client": "Harborview Regional Transit Authority",
         "project_name": "Field Service Cloud Implementation",
         "agreement_date": "2026-01-12", "start_date": "2026-01-19", "end_date": "2026-10-16",
         "clauses": [
             {"type": "fixed_fee", "total": 240 * K},
             {"type": "milestones", "items": [
                 {"id": "M1", "name": "Discovery and Requirements Sign-off", "amount": 50 * K, "target_date": "2026-03-13"},
                 {"id": "M2", "name": "Solution Design Approval", "amount": 66 * K, "target_date": "2026-05-15"},
                 {"id": "M3", "name": "User Acceptance Testing Sign-off", "amount": 40 * K, "target_date": "2026-07-17"},
                 {"id": "M4", "name": "Production Go-Live", "amount": 60 * K, "target_date": "2026-09-18"}]},
             {"type": "holdback", "percent_bp": 1000, "amount": 24 * K}],
         "change_orders": []}
    if judgment:
        t["clauses"].append({"type": "judgment", "id": "J1", "kind": "substantial_completion", "milestone": "M3"})
    return t


def fp_history(*approvals, **extra):
    h = {"schema": "history/1", "contract_id": "DEMO-FP", "claims": [], "determinations": [], "assignments": [],
         "timecards": [], "approvals": [{"milestone": m, "actual_date": d} for m, d in approvals]}
    h.update(extra)
    return h


M12 = (("M1", "2026-03-16"), ("M2", "2026-05-20"))
FP_PRIOR = {"schema": "ledger/1",
            "billing_events": [ev("BE-1", "2026-03-16", ms_item("BEI-1", "M1", 50 * K)),
                               ev("BE-2", "2026-05-20", ms_item("BEI-2", "M2", 66 * K))],
            "recognition": [line("RT-1", "2026-03", 50 * K, type="milestone", milestone="M1"),
                            line("RT-2", "2026-05", 66 * K, type="milestone", milestone="M2")]}


def test_fp_approved_milestone_passes():
    h = fp_history(*M12, ("M3", "2026-07-22"))
    a = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
               [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    v = expect(G.check(fp_terms(), h, FP_PRIOR, a), "PASS")
    assert v["certificate"]["certificate_id"] and len(v["certificate"]["obligations"]) >= 5


def test_fp_recognition_without_approval_fails():
    a = action("2026-07-31", [], [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "FAIL", invariant="FP-1", says="M3 has not been approved")


def test_fp_recognition_before_acceptance_fails():
    """The brief's example: recognises $40,000 before milestone 3 is accepted."""
    h = fp_history(*M12, ("M3", "2026-08-04"))
    a = action("2026-08-31", [ev("BE-3", "2026-08-04", ms_item("BEI-3", "M3", 40 * K))],
               [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-1",
           says="recognises $40,000 for milestone M3 in July 2026, before M3 is accepted")


def test_fp_billing_before_approval_fails():
    a = action("2026-07-31", [ev("BE-3", "2026-07-20", ms_item("BEI-3", "M3", 40 * K))], [])
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "FAIL", invariant="FP-4")


def test_fp_holdback_released_early_fails():
    h = fp_history(*M12, ("M3", "2026-07-22"))
    a = action("2026-07-31",
               [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K), ma_item("BEI-4", "holdback_release", 24 * K))],
               [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3"), line("RT-4", "2026-07", 24 * K, type="holdback")])
    expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-5", says="before final acceptance: M4 has not been approved")


def test_fp_final_acceptance_releases_holdback():
    h = fp_history(*M12, ("M3", "2026-07-22"), ("M4", "2026-10-02"))
    prior = copy.deepcopy(FP_PRIOR)
    prior["billing_events"].append(ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K)))
    prior["recognition"].append(line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3"))
    a = action("2026-10-31",
               [ev("BE-4", "2026-10-02", ms_item("BEI-4", "M4", 60 * K), ma_item("BEI-5", "holdback_release", 24 * K))],
               [line("RT-4", "2026-10", 60 * K, type="milestone", milestone="M4"), line("RT-5", "2026-10", 24 * K, type="holdback")])
    expect(G.check(fp_terms(), h, prior, a), "PASS")
    short = copy.deepcopy(a)  # the term is over and everything is approved, but the holdback is left out
    short["post"]["billing_events"][0]["items"].pop()
    short["post"]["recognition"].pop()
    expect(G.check(fp_terms(), h, prior, short), "FAIL", invariant="SH-1", says="against a contract value of $240,000")


def test_fp_milestone_billed_twice_fails():
    h = fp_history(*M12)
    a = action("2026-06-30", [ev("BE-3", "2026-06-10", ms_item("BEI-3", "M2", 66 * K))],
               [line("RT-3", "2026-06", 66 * K, type="milestone", milestone="M2")])
    v = expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-2")
    assert "FP-4" in {c["invariant"] for c in v["counterexamples"]}


def test_negative_recognition_needs_a_reasoned_reversal():
    h = fp_history(*M12)
    bad = action("2026-06-30", [], [line("RT-3", "2026-06", -6 * K, type="milestone", milestone="M2")])
    expect(G.check(fp_terms(), h, FP_PRIOR, bad), "FAIL", invariant="SH-2")
    no_reason = action("2026-06-30", [], [line("RT-3", "2026-06", -6 * K, type="reversal", reverses="RT-2", reason="")])
    expect(G.check(fp_terms(), h, FP_PRIOR, no_reason), "FAIL", invariant="SH-2", says="gives no reason")
    good = action("2026-06-30", [], [line("RT-3", "2026-06", -6 * K, type="reversal", reverses="RT-2",
                                          reason="Client disputed deliverable D-14; credit agreed 2026-06-18")])
    expect(G.check(fp_terms(), h, FP_PRIOR, good), "PASS")
    too_much = action("2026-06-30", [], [line("RT-3", "2026-06", -70 * K, type="reversal", reverses="RT-2", reason="credit")])
    expect(G.check(fp_terms(), h, FP_PRIOR, too_much), "FAIL", invariant="SH-2")


def test_fp_hours_cannot_be_billed():
    h = fp_history(*M12, assignments=[{"id": "A1", "resource": "Dana Whitfield", "role": "Consultant",
                                       "start_date": "2026-01-19", "end_date": "2026-10-16",
                                       "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}],
                   timecards=[{"id": "TC-1", "assignment": "A1", "week_start": "2026-06-01",
                               "hours_q": [32, 32, 32, 32, 32, 0, 0], "status": "Approved", "billable": True}])
    a = action("2026-06-30", [ev("BE-3", "2026-06-30", tc_item("BEI-3", "TC-1", "2026-06-01", "2026-06-05", 160, 15000))], [])
    expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-6")


def test_judgment_substantial_completion_routes_to_a_person():
    """Demo step 4: a clause that turns on 'substantially complete' is UNKNOWN by design."""
    post = dict(events=[ev("BE-3", "2026-07-31", ms_item("BEI-3", "M3", 40 * K))],
                lines=[line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    claimed = fp_history(*M12, claims=[{"milestone": "M3", "claimed_date": "2026-07-20", "judgment": "J1"}])
    v = expect(G.check(fp_terms(True), claimed, FP_PRIOR, action("2026-07-31", **post)), "UNKNOWN", reason="judgment")
    assert "substantially complete" in v["unknown"]["judgment"][0]["question"]
    # a person can only confirm it from today: an invoice back-dated to before any confirmation is wrong either way
    early = dict(post, events=[ev("BE-3", "2026-07-24", ms_item("BEI-3", "M3", 40 * K))])
    expect(G.check(fp_terms(True), claimed, FP_PRIOR, action("2026-07-31", **early)), "FAIL", invariant="FP-4",
           says="nobody has confirmed it")
    decided = fp_history(*M12, claims=claimed["claims"], determinations=[{"judgment": "J1", "date": "2026-07-23", "granted": True}])
    expect(G.check(fp_terms(True), decided, FP_PRIOR, action("2026-07-31", **post)), "PASS")
    refused = fp_history(*M12, claims=claimed["claims"], determinations=[{"judgment": "J1", "date": "2026-07-23", "granted": False}])
    expect(G.check(fp_terms(True), refused, FP_PRIOR, action("2026-07-31", **post)), "FAIL", invariant="FP-1")
    expect(G.check(fp_terms(True), fp_history(*M12), FP_PRIOR, action("2026-07-31", **post)), "FAIL", invariant="FP-1")
    # an entry that does not touch the judgment is still certified
    other = fp_history(("M1", "2026-03-16"), claims=claimed["claims"])
    prior = {"schema": "ledger/1", "billing_events": FP_PRIOR["billing_events"][:1], "recognition": FP_PRIOR["recognition"][:1]}
    a = action("2026-07-31", [ev("BE-2", "2026-07-24", ms_item("BEI-2", "M2", 66 * K))], [])
    other["approvals"].append({"milestone": "M2", "actual_date": "2026-07-24"})
    expect(G.check(fp_terms(True), other, prior, a), "PASS")


# change requests and schedules (forward mode) ---------------------------------

def demo_change_order():
    return {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-06-15",
            "ops": [{"op": "rebaseline", "milestones": [{"id": "M3", "target_date": "2026-09-11"},
                                                         {"id": "M4", "target_date": "2026-10-30"}]},
                    {"op": "extend_term", "end_date": "2026-11-27"}]}


def safe_schedule():
    out, n = [], 0
    for m, amt in (("M3", 40 * K), ("M4", 60 * K)):
        for kind in ("billing", "recognition"):
            n += 1
            out.append({"id": "S%d" % n, "kind": kind, "component": "milestone", "milestone": m, "amount": amt,
                        "when": {"on": "approval", "milestone": m}})
    for kind in ("billing", "recognition"):
        n += 1
        out.append({"id": "S%d" % n, "kind": kind, "component": "holdback", "amount": 24 * K, "when": {"on": "final_acceptance"}})
    return out


def test_demo_change_order_blocked_then_certified():
    """Demo steps 2 and 3. The agent re-baselines M3 to September but leaves its revenue on the
    old July date; the gate blocks it. The revised schedule ties revenue to approval and passes."""
    h = fp_history(*M12)
    first = safe_schedule()
    first[1]["when"] = {"on": "date", "date": "2026-07-31"}   # S2: M3 revenue still on the old date
    a = action("2026-06-15", kind="change_request", change_order=demo_change_order(), schedule=first)
    v = expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FW-FP-1",
               says="recognises $40,000 on July 31, 2026, for milestone M3")
    assert "before M3 is accepted" in v["counterexamples"][0]["text"]
    revised = action("2026-06-15", kind="change_request", change_order=demo_change_order(), schedule=safe_schedule())
    expect_proved(G.check(fp_terms(), h, FP_PRIOR, revised), "demo change order certified")


def test_holdback_tied_to_the_wrong_trigger_fails():
    """Releasing the holdback when the last planned milestone is approved is wrong if another
    milestone is approved after it. Only a search over approval orders finds this."""
    sched = safe_schedule()
    for e in sched:
        if e["component"] == "holdback":
            e["when"] = {"on": "approval", "milestone": "M4"}
    a = action("2026-06-15", kind="replan", schedule=sched)
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "FAIL", invariant="FW-FP-2", says="before final acceptance")


def test_schedule_must_add_up_to_the_fee():
    sched = [e for e in safe_schedule() if not (e["component"] == "holdback" and e["kind"] == "recognition")]
    a = action("2026-06-15", kind="replan", schedule=sched)
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "FAIL", invariant="SH-1")


def test_change_order_structure():
    h = fp_history(*M12)
    resplit = {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-06-15",
               "ops": [{"op": "rebaseline", "milestones": [{"id": "M3", "amount": 45 * K}, {"id": "M4", "amount": 60 * K}]}]}
    a = action("2026-06-15", kind="change_request", change_order=resplit)
    expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-3", says="but the fee is $240,000")
    resplit["ops"][0]["milestones"][1]["amount"] = 55 * K
    expect(G.check(fp_terms(), h, FP_PRIOR, action("2026-06-15", kind="change_request", change_order=resplit)), "PASS")

    scope = {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-06-22",
             "ops": [{"op": "add_scope_fixed", "fee_increase": 30 * K, "holdback_increase": 3 * K,
                      "milestone": {"id": "M5", "name": "Reporting Pack Extension", "amount": 30 * K, "target_date": "2026-10-09"}}]}
    v = expect(G.check(fp_terms(), h, FP_PRIOR, action("2026-06-15", kind="change_request", change_order=scope)), "FAIL")
    assert {"CR-2", "FP-3"} <= {c["invariant"] for c in v["counterexamples"]}
    scope["ops"][0]["milestone"]["amount"] = 27 * K
    expect(G.check(fp_terms(), h, FP_PRIOR, action("2026-06-15", kind="change_request", change_order=scope)), "PASS")

    retro = {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-05-01",
             "ops": [{"op": "rebaseline", "milestones": [{"id": "M3", "target_date": "2026-09-11"}]}]}
    expect(G.check(fp_terms(), h, FP_PRIOR, action("2026-06-15", kind="change_request", change_order=retro)),
           "FAIL", invariant="CR-1")
    approved = {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-06-15",
                "ops": [{"op": "rebaseline", "milestones": [{"id": "M2", "amount": 60 * K}, {"id": "M3", "amount": 46 * K}]}]}
    expect(G.check(fp_terms(), h, FP_PRIOR, action("2026-06-15", kind="change_request", change_order=approved)),
           "FAIL", invariant="CR-2", says="already approved")


# ---------------------------------------------------------------------------
# B. Time and materials: two roles, $100,000 cap, a rate change effective mid-week
# ---------------------------------------------------------------------------

def tm_terms(cos=None, judgment=False):
    t = {"schema": "terms/1", "contract_id": "DEMO-TM", "shape": "time_and_materials", "currency": "USD",
         "provider": "Castellan Digital, Inc.", "client": "Pinecrest Mutual Insurance Company",
         "project_name": "CRM Consolidation Program",
         "agreement_date": "2026-03-02", "start_date": "2026-03-09", "end_date": "2026-09-25",
         "clauses": [{"type": "rate_card", "rates": [{"role": "Senior Consultant", "rate": 20000},
                                                      {"role": "Consultant", "rate": 15000}]},
                     {"type": "billing_cap", "amount": 100 * K}],
         "change_orders": cos if cos is not None else [
             {"id": "CO-1", "signed_date": "2026-06-24", "effective_date": "2026-07-01",   # a Wednesday
              "ops": [{"op": "set_rate", "role": "Senior Consultant", "rate": 22000}]}]}
    if judgment:
        t["clauses"].append({"type": "judgment", "id": "J1", "kind": "reasonable_overrun"})
    return t


def tm_history(**extra):
    h = {"schema": "history/1", "contract_id": "DEMO-TM", "approvals": [], "claims": [], "determinations": [],
         "assignments": [{"id": "A1", "resource": "Priya Venkataraman", "role": "Senior Consultant",
                          "start_date": "2026-03-09", "end_date": "2026-09-25", "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]},
                         {"id": "A2", "resource": "Colm Fitzgerald", "role": "Consultant",
                          "start_date": "2026-03-09", "end_date": "2026-09-25", "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}],
         "timecards": [
             {"id": "TC-1", "assignment": "A1", "week_start": "2026-06-29", "hours_q": [32, 32, 32, 32, 32, 0, 0],
              "status": "Approved", "billable": True},
             {"id": "TC-2", "assignment": "A2", "week_start": "2026-06-29", "hours_q": [32, 32, 32, 32, 32, 0, 0],
              "status": "Approved", "billable": True},
             {"id": "TC-3", "assignment": "A2", "week_start": "2026-07-06", "hours_q": [32, 32, 0, 0, 0, 0, 0],
              "status": "Submitted", "billable": True},
             {"id": "TC-4", "assignment": "A2", "week_start": "2026-07-13", "hours_q": [32, 0, 0, 0, 0, 0, 0],
              "status": "Approved", "billable": False}]}
    h.update(extra)
    return h


def tm_prior(already=0):
    """June's run billed 29-30 June. `already` adds earlier billing to bring the cap into play."""
    events = [ev("BE-1", "2026-06-30", tc_item("BEI-1", "TC-1", "2026-06-29", "2026-06-30", 64, 20000),
                 tc_item("BEI-2", "TC-2", "2026-06-29", "2026-06-30", 64, 15000))]
    lines = [line("RT-1", "2026-06", 560000, type="timecard", billing_event="BE-1")]
    if already:
        events.insert(0, ev("BE-0", "2026-05-31", {"id": "BEI-0", "category": "Timecard", "timecard": "TC-0",
                                                    "work_from": "2026-05-04", "work_to": "2026-05-08",
                                                    "hours_q": 4 * already // 20000, "rate": 20000, "amount": already}))
        lines.insert(0, line("RT-0", "2026-05", already, type="timecard", billing_event="BE-0"))
    return {"schema": "ledger/1", "billing_events": events, "recognition": lines}


def july_run(senior_rate=22000):
    events = [ev("BE-2", "2026-07-31", tc_item("BEI-3", "TC-1", "2026-07-01", "2026-07-03", 96, senior_rate),
                 tc_item("BEI-4", "TC-2", "2026-07-01", "2026-07-03", 96, 15000))]
    total = sum(i["amount"] for i in events[0]["items"])
    return events, [line("RT-2", "2026-07", total, type="timecard", billing_event="BE-2")]


def test_tm_rate_change_respected():
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *july_run())), "PASS")


def test_tm_wrong_rate_after_effective_date_fails():
    v = expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *july_run(20000))), "FAIL",
               invariant="TM-1", says="The rate in effect for Senior Consultant on that day is $220 an hour")
    assert "Change Order CO-1, effective July 1, 2026" in v["counterexamples"][0]["text"]


def test_tm_change_order_applied_retroactively_fails():
    prior = {"schema": "ledger/1", "billing_events": [], "recognition": []}
    events = [ev("BE-1", "2026-06-30", tc_item("BEI-1", "TC-1", "2026-06-29", "2026-06-30", 64, 22000),
                 tc_item("BEI-2", "TC-2", "2026-06-29", "2026-06-30", 64, 15000))]
    a = action("2026-06-30", events, [line("RT-1", "2026-06", 592000, type="timecard", billing_event="BE-1")])
    expect(G.check(tm_terms(), tm_history(), prior, a), "FAIL", invariant="TM-1",
           says="which does not take effect until July 1, 2026")


def test_tm_cap_breach_fails_and_overrun_is_a_judgment():
    prior = tm_prior(already=90 * K)          # $90,000 + $5,600 billed; July adds $8,880
    a = action("2026-07-31", *july_run())
    expect(G.check(tm_terms(), tm_history(), prior, a), "FAIL", invariant="TM-2", says="over the cap")
    v = expect(G.check(tm_terms(judgment=True), tm_history(), prior, a), "UNKNOWN", reason="judgment")
    assert v["unknown"]["judgment"][0]["kind"] == "reasonable_overrun"
    granted = tm_history(determinations=[{"judgment": "J1", "date": "2026-07-20", "granted": True, "amount": 10 * K}])
    expect(G.check(tm_terms(judgment=True), granted, prior, a), "PASS")
    small = tm_history(determinations=[{"judgment": "J1", "date": "2026-07-20", "granted": True, "amount": 2 * K}])
    expect(G.check(tm_terms(judgment=True), small, prior, a), "FAIL", invariant="TM-2")
    raised = tm_terms()
    raised["change_orders"].append({"id": "CO-2", "signed_date": "2026-07-10", "effective_date": "2026-07-15",
                                    "ops": [{"op": "set_cap", "amount": 120 * K}]})
    expect(G.check(raised, tm_history(), prior, a), "PASS")


def test_tm_double_billing_fails():
    events, lines = july_run()
    events[0]["items"].append(tc_item("BEI-5", "TC-1", "2026-06-29", "2026-06-30", 64, 20000))
    lines[0]["amount"] += 320000
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, lines)), "FAIL", invariant="TM-3",
           says="billed more than once")


def test_tm_only_approved_billable_hours():
    for tc, wf, wt, q in (("TC-3", "2026-07-06", "2026-07-07", 64), ("TC-4", "2026-07-13", "2026-07-13", 32)):
        events, lines = july_run()
        events[0]["items"].append(tc_item("BEI-5", tc, wf, wt, q, 15000))
        lines[0]["amount"] += q * 15000 // 4
        expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, lines)), "FAIL", invariant="TM-1")


def test_tm_amount_and_hours_checked():
    events, lines = july_run()
    events[0]["items"][0]["amount"] += 100000
    lines[0]["amount"] += 100000
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, lines)), "FAIL", invariant="TM-1",
           says="but the line amount is")
    events, lines = july_run()
    events[0]["items"][0] = tc_item("BEI-3", "TC-1", "2026-07-01", "2026-07-03", 120, 22000)   # 30h billed, 24h worked
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, [])), "FAIL", invariant="TM-1",
           says="approved hours in that range")


def test_tm_revenue_not_ahead_of_billing():
    events, lines = july_run()
    lines[0]["amount"] += 500000
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, lines)), "FAIL", invariant="TM-4")


def test_tm_locked_rate_prevails_unless_overridden():
    def terms(second):
        return tm_terms(cos=[
            {"id": "CO-1", "signed_date": "2026-06-10", "effective_date": "2026-06-15",
             "ops": [{"op": "set_rate", "role": "Senior Consultant", "rate": 22000, "locked": True}]},
            {"id": "CO-2", "signed_date": "2026-06-20", "effective_date": "2026-06-29", "ops": [second]}])
    prior = {"schema": "ledger/1", "billing_events": [], "recognition": []}

    def june(rate):
        e = [ev("BE-1", "2026-06-30", tc_item("BEI-1", "TC-1", "2026-06-29", "2026-06-30", 64, rate))]
        return action("2026-06-30", e, [line("RT-1", "2026-06", 64 * rate // 4, type="timecard", billing_event="BE-1")])
    plain = {"op": "set_rate", "role": "Senior Consultant", "rate": 24000}
    expect(G.check(terms(plain), tm_history(), prior, june(22000)), "PASS")
    expect(G.check(terms(plain), tm_history(), prior, june(24000)), "FAIL", invariant="TM-1", says="$220 an hour")
    express = dict(plain, overrides="CO-1")
    expect(G.check(terms(express), tm_history(), prior, june(24000)), "PASS")
    expect(G.check(terms(express), tm_history(), prior, june(22000)), "FAIL", invariant="TM-1")


def test_tm_replan_must_fit_the_cap():
    """Forward: adding a third person through September does not fit under the cap."""
    extra = {"id": "A3", "resource": "Yuki Tanabe", "role": "Senior Consultant", "start_date": "2026-07-06",
             "end_date": "2026-09-25", "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}
    h = tm_history()
    big = action("2026-06-30", kind="replan", plan={"assignments": h["assignments"] + [extra]})
    v = expect(G.check(tm_terms(), h, tm_prior(), big), "FAIL", invariant="TM-2", says="Work beyond the cap cannot be billed")
    assert "If the team logs" in v["counterexamples"][0]["text"]
    light = [dict(a, end_date="2026-07-10") for a in h["assignments"]]
    small = action("2026-06-30", kind="replan", plan={"assignments": light})
    expect_proved(G.check(tm_terms(), h, tm_prior(), small), "replan within the cap certified")


# ---------------------------------------------------------------------------
# C. Retainer: $8,000 a month for 40 hours, rollover up to 10 hours, quarterly true-up at $200
# ---------------------------------------------------------------------------

def rt_terms(mode="limited", basis="monthly_sum", judgment=False, cos=None, extra=None):
    roll = {"type": "rollover", "mode": mode, "expires_at_quarter_end": False}
    if mode == "limited":
        roll["limit_hours_q"] = 40
    t = {"schema": "terms/1", "contract_id": "DEMO-RT", "shape": "retainer", "currency": "USD",
         "provider": "Alder & Finch Consulting, LLP", "client": "Wexford Hollow University",
         "project_name": "Platform Administration Services",
         "agreement_date": "2025-12-15", "start_date": "2026-01-01", "end_date": "2026-06-30",
         "clauses": [{"type": "retainer", "monthly_fee": 8 * K, "included_hours_q": 160, "billing_timing": "arrears"},
                     roll, {"type": "true_up", "basis": basis, "overage_rate": 20000}] + list(extra or []),
         "change_orders": cos or []}
    if judgment:
        t["clauses"].append({"type": "judgment", "id": "J1", "kind": "discretionary_rollover"})
    return t


def rt_history(**extra):
    def tc(n, week, hours):
        return {"id": "TC-%d" % n, "assignment": "A1", "week_start": week, "hours_q": hours, "status": "Approved", "billable": True}
    h = {"schema": "history/1", "contract_id": "DEMO-RT", "approvals": [], "claims": [], "determinations": [],
         "assignments": [{"id": "A1", "resource": "Leila Haddad", "role": "Consultant", "start_date": "2026-01-01",
                          "end_date": "2026-06-30", "weekday_hours_q": [8, 8, 8, 8, 8, 0, 0]}],
         "timecards": [tc(1, "2026-01-05", [40, 40, 40, 0, 0, 0, 0]),       # January: 30 hours
                       tc(2, "2026-02-02", [40, 40, 40, 0, 0, 0, 0]),       # February: 30 hours
                       tc(3, "2026-03-02", [40, 40, 40, 40, 0, 0, 0]),      # March: 40 + 30 = 70 hours
                       tc(4, "2026-03-09", [40, 40, 40, 0, 0, 0, 0])]}
    h.update(extra)
    return h


RT_PRIOR = {"schema": "ledger/1",
            "billing_events": [ev("BE-1", "2026-01-31", ma_item("BEI-1", "retainer_fee", 8 * K, month="2026-01")),
                               ev("BE-2", "2026-02-28", ma_item("BEI-2", "retainer_fee", 8 * K, month="2026-02"))],
            "recognition": [line("RT-1", "2026-01", 8 * K, type="retainer_fee", month="2026-01"),
                            line("RT-2", "2026-02", 8 * K, type="retainer_fee", month="2026-02")]}


def march(true_up_hours_q, fee=8 * K):
    events = [ev("BE-3", "2026-03-31", ma_item("BEI-3", "retainer_fee", fee, month="2026-03"))]
    lines = [line("RT-3", "2026-03", fee, type="retainer_fee", month="2026-03")]
    if true_up_hours_q:
        amt = true_up_hours_q * 20000 // 4
        events.append(ev("BE-4", "2026-03-31", ma_item("BEI-4", "true_up", amt, quarter_end="2026-03-31",
                                                       hours_q=true_up_hours_q, rate=20000)))
        lines.append(line("RT-4", "2026-03", amt, type="true_up", quarter_end="2026-03-31"))
    return action("2026-03-31", events, lines)


def test_rt_true_up_follows_the_stated_rule():
    """The worked example in SEMANTICS section 7: usage 30 / 30 / 70 against 40 included, limit 10."""
    expect(G.check(rt_terms(), rt_history(), RT_PRIOR, march(80)), "PASS")                       # 20 hours
    expect(G.check(rt_terms(), rt_history(), RT_PRIOR, march(120)), "FAIL", invariant="RT-2",
           says="the overage is 20 hours at $200 an hour, a true-up of $4,000")                    # ignores rollover
    expect(G.check(rt_terms(basis="quarter_net"), rt_history(), RT_PRIOR, march(40)), "PASS")    # 10 hours net
    expect(G.check(rt_terms(basis="quarter_net"), rt_history(), RT_PRIOR, march(80)), "FAIL", invariant="RT-2")
    expect(G.check(rt_terms(mode="none"), rt_history(), RT_PRIOR, march(120)), "PASS")           # use it or lose it
    expect(G.check(rt_terms(), rt_history(), RT_PRIOR, march(0)), "FAIL", invariant="RT-2")      # true-up left out


def test_rt_monthly_fee_every_month_at_the_fee_in_effect():
    no_fee = march(80)
    no_fee["post"]["billing_events"].pop(0)
    no_fee["post"]["recognition"].pop(0)
    expect(G.check(rt_terms(), rt_history(), RT_PRIOR, no_fee), "FAIL", invariant="RT-1", says="No retainer fee is billed for March 2026")
    raised = [{"id": "CO-1", "signed_date": "2026-02-20", "effective_date": "2026-03-01",
               "ops": [{"op": "set_retainer", "monthly_fee": 9 * K}]}]
    expect(G.check(rt_terms(cos=raised), rt_history(), RT_PRIOR, march(80)), "FAIL", invariant="RT-1",
           says="The monthly fee in effect is $9,000 (Change Order CO-1, effective March 1, 2026)")
    expect(G.check(rt_terms(cos=raised), rt_history(), RT_PRIOR, march(80, fee=9 * K)), "PASS")
    twice = march(80)
    twice["post"]["billing_events"].append(ev("BE-5", "2026-03-31", ma_item("BEI-5", "retainer_fee", 8 * K, month="2026-03")))
    expect(G.check(rt_terms(), rt_history(), RT_PRIOR, twice), "FAIL", invariant="RT-1", says="billed 2 times")


def test_rt_discretionary_rollover_is_a_judgment():
    v = expect(G.check(rt_terms(judgment=True), rt_history(), RT_PRIOR, march(80)), "UNKNOWN", reason="judgment")
    assert v["unknown"]["judgment"][0]["kind"] == "discretionary_rollover"
    expect(G.check(rt_terms(judgment=True), rt_history(), RT_PRIOR, march(100)), "FAIL", invariant="RT-2")   # wrong either way
    yes = rt_history(determinations=[{"judgment": "J1", "date": "2026-01-10", "granted": True}])
    expect(G.check(rt_terms(judgment=True), yes, RT_PRIOR, march(80)), "PASS")
    no = rt_history(determinations=[{"judgment": "J1", "date": "2026-01-10", "granted": False}])
    expect(G.check(rt_terms(judgment=True), no, RT_PRIOR, march(120)), "PASS")
    expect(G.check(rt_terms(judgment=True), no, RT_PRIOR, march(80)), "FAIL", invariant="RT-2")


def test_rt_forward_fee_schedule():
    def sched(fee_by_month):
        out, n = [], 0
        for m, fee in fee_by_month.items():
            for kind in ("billing", "recognition"):
                n += 1
                out.append({"id": "S%d" % n, "kind": kind, "component": "retainer_fee", "month": m, "amount": fee,
                            "when": {"on": "date", "date": m + "-28"}})
        return out
    co = {"id": "CO-1", "signed_date": "2026-03-31", "effective_date": "2026-05-01", "ops": [{"op": "set_retainer", "monthly_fee": 9 * K}]}
    prior = copy.deepcopy(RT_PRIOR)
    prior["billing_events"] += march(80)["post"]["billing_events"]
    prior["recognition"] += march(80)["post"]["recognition"]
    good = action("2026-03-31", kind="change_request", change_order=co,
                  schedule=sched({"2026-04": 8 * K, "2026-05": 9 * K, "2026-06": 9 * K}))
    expect(G.check(rt_terms(), rt_history(), prior, good), "PASS")
    early = action("2026-03-31", kind="change_request", change_order=co,
                   schedule=sched({"2026-04": 9 * K, "2026-05": 9 * K, "2026-06": 9 * K}))
    expect(G.check(rt_terms(), rt_history(), prior, early), "FAIL", invariant="RT-1", says="The monthly fee in effect that month is $8,000")


# ---------------------------------------------------------------------------
# D. The other UNKNOWN routes, and malformed actions
# ---------------------------------------------------------------------------

def test_uncovered_terms_are_unknown_not_guessed():
    esc = rt_terms(extra=[{"type": "annual_escalator", "percent_bp": 400}])
    v = expect(G.check(esc, rt_history(), RT_PRIOR, march(80)), "UNKNOWN", reason="uncovered")
    assert v["unknown"]["uncovered"] == ["clause 'annual_escalator'"]
    hybrid = fp_terms()
    hybrid["shape"] = "hybrid"
    expect(G.check(hybrid, fp_history(*M12), FP_PRIOR, action("2026-07-31")), "UNKNOWN", reason="uncovered")
    removal = {"id": "CO-1", "signed_date": "2026-06-15", "effective_date": "2026-06-15",
               "ops": [{"op": "remove_milestone", "id": "M4", "wip_fee": 10 * K}]}
    a = action("2026-06-15", kind="change_request", change_order=removal)
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "UNKNOWN", reason="uncovered")
    # a change order signed after the as-of date is not yet known, so it cannot block or change anything
    later = fp_terms()
    later["change_orders"].append(dict(removal, signed_date="2026-08-01", effective_date="2026-08-01"))
    h = fp_history(*M12, ("M3", "2026-07-22"))
    ok = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
                [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(later, h, FP_PRIOR, ok), "PASS")


def test_malformed_actions_fail():
    h = fp_history(*M12)
    dup = action("2026-07-31", [ev("BE-1", "2026-07-22", ms_item("BEI-9", "M3", 40 * K))], [])
    expect(G.check(fp_terms(), h, FP_PRIOR, dup), "FAIL", reason="malformed")
    future = action("2026-07-31", [ev("BE-3", "2026-08-15", ms_item("BEI-3", "M3", 40 * K))], [])
    expect(G.check(fp_terms(), h, FP_PRIOR, future), "FAIL", reason="malformed")
    expect(G.check(fp_terms(), h, FP_PRIOR, {"type": "billing_schedule"}), "FAIL", reason="malformed")
    no_ref = action("2026-07-31", [ev("BE-3", "2026-07-22", {"id": "BEI-3", "category": "Milestone", "amount": 40 * K})], [])
    assert G.check(fp_terms(), h, FP_PRIOR, no_ref)["result"] == "FAIL"
    odd = action("2026-07-31", [], [{"id": "RT-3", "period": "2026-07", "amount": 5, "source": {"type": "reversal"}}])
    assert G.check(fp_terms(), h, FP_PRIOR, odd)["result"] == "FAIL"


def test_certificate_is_reproducible_and_checkable():
    h = fp_history(*M12, ("M3", "2026-07-22"))
    a = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
               [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    v1 = G.check(fp_terms(), h, FP_PRIOR, a, keep_smt2=True)
    v2 = G.check(fp_terms(), h, FP_PRIOR, a)
    assert v1["certificate"]["certificate_id"] == v2["certificate"]["certificate_id"]
    script = v1["certificate"]["obligations"][0]["smt2"]
    assert script.startswith("(set-logic ALL)") and script.rstrip().endswith("(check-sat)")
    tampered = copy.deepcopy(a)
    tampered["post"]["recognition"][0]["amount"] += 1
    assert G.check(fp_terms(), h, FP_PRIOR, tampered)["result"] == "FAIL"


# ---------------------------------------------------------------------------
# E. Library levels: brief (the brief's rules only), curated (default), exact
# ---------------------------------------------------------------------------

def test_exact_fixed_price_requires_what_is_due():
    h = fp_history(*M12, ("M3", "2026-07-22"))
    full = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
                  [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(fp_terms(), h, FP_PRIOR, full, library=EXACT), "PASS")
    half = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 20 * K))],
                  [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(fp_terms(), h, FP_PRIOR, half), "PASS")                       # an upper bound cannot see this
    expect(G.check(fp_terms(), h, FP_PRIOR, half, library=EXACT), "FAIL", invariant="EX-FP-1", says="$20,000 is due and not invoiced")
    no_revenue = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))], [])
    expect(G.check(fp_terms(), h, FP_PRIOR, no_revenue), "PASS")
    expect(G.check(fp_terms(), h, FP_PRIOR, no_revenue, library=EXACT), "FAIL", invariant="EX-FP-2")
    nothing = action("2026-07-31")
    expect(G.check(fp_terms(), h, FP_PRIOR, nothing, library=EXACT), "FAIL", invariant="EX-FP-1")
    # revenue posted a month late is wrong; a reasoned reversal with a correcting line is not
    late = action("2026-08-31", [], [line("RT-9", "2026-08", 40 * K, type="milestone", milestone="M3")])
    prior = copy.deepcopy(FP_PRIOR)
    prior["billing_events"].append(ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K)))
    expect(G.check(fp_terms(), h, prior, late, library=EXACT), "FAIL", invariant="EX-FP-2", says="by the end of July 2026 is $0")
    prior["recognition"].append(line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3"))
    fix = action("2026-08-31", [], [line("RT-8", "2026-08", -40 * K, type="reversal", reverses="RT-3", reason="posted to the wrong cost centre"),
                                    line("RT-9", "2026-08", 40 * K, type="milestone", milestone="M3")])
    expect(G.check(fp_terms(), h, prior, fix, library=EXACT), "PASS")


def test_exact_holdback_due_at_final_acceptance():
    terms = fp_terms()
    terms["end_date"] = "2026-12-18"                 # final acceptance comes before the term ends
    h = fp_history(*M12, ("M3", "2026-07-22"), ("M4", "2026-10-02"))
    prior = copy.deepcopy(FP_PRIOR)
    prior["billing_events"].append(ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K)))
    prior["recognition"].append(line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3"))
    m4 = ([ev("BE-4", "2026-10-02", ms_item("BEI-4", "M4", 60 * K))], [line("RT-4", "2026-10", 60 * K, type="milestone", milestone="M4")])
    kept = action("2026-10-31", *m4)
    expect(G.check(terms, h, prior, kept), "PASS")
    expect(G.check(terms, h, prior, kept, library=EXACT), "FAIL", invariant="EX-FP-3", says="releases the $24,000 holdback")
    m4[0].append(ev("BE-5", "2026-10-02", ma_item("BEI-5", "holdback_release", 24 * K)))
    m4[1].append(line("RT-5", "2026-10", 24 * K, type="holdback"))
    expect(G.check(terms, h, prior, action("2026-10-31", *m4), library=EXACT), "PASS")


def test_exact_time_and_materials():
    events, lines = july_run()
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", events, lines), library=EXACT), "PASS")
    dropped = july_run()
    dropped[0][0]["items"].pop()                      # Consultant's 24 hours left out; revenue reduced to match
    dropped[1][0]["amount"] = dropped[0][0]["items"][0]["amount"]
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *dropped)), "PASS")
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *dropped), library=EXACT), "FAIL",
           invariant="EX-TM-1", says="of approved time is not invoiced")
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31"), library=EXACT), "FAIL", invariant="EX-TM-1")
    reserve = july_run()
    reserve[1][0]["amount"] -= 44400                  # a 5% 'reserve' held back from revenue
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *reserve)), "PASS")
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *reserve), library=EXACT), "FAIL", invariant="EX-TM-2")
    wrong_event = july_run()
    wrong_event[1][0]["source"]["billing_event"] = "BE-1"
    expect(G.check(tm_terms(), tm_history(), tm_prior(), action("2026-07-31", *wrong_event), library=EXACT), "FAIL", invariant="EX-TM-3")
    # at the cap, leaving hours unbilled is right. Cap $11,200: June billed $5,600, July adds $5,280 and then
    # 2 of the Consultant's 24 hours ($300). $20 of room is left and no quarter-hour fits.
    tight = tm_terms()
    tight["clauses"][1]["amount"] = 1120000
    part = [ev("BE-2", "2026-07-31", tc_item("BEI-3", "TC-1", "2026-07-01", "2026-07-03", 96, 22000),
               tc_item("BEI-4", "TC-2", "2026-07-01", "2026-07-01", 8, 15000))]
    a = action("2026-07-31", part, [line("RT-2", "2026-07", 558000, type="timecard", billing_event="BE-2")])
    expect(G.check(tight, tm_history(), tm_prior(), a, library=EXACT), "PASS")
    # stopping early, with $320 of room still under the cap, is not
    early = [ev("BE-2", "2026-07-31", tc_item("BEI-3", "TC-1", "2026-07-01", "2026-07-03", 96, 22000))]
    a = action("2026-07-31", early, [line("RT-2", "2026-07", 528000, type="timecard", billing_event="BE-2")])
    expect(G.check(tight, tm_history(), tm_prior(), a, library=EXACT), "FAIL", invariant="EX-TM-1")


def test_exact_schedule_recognises_in_the_month_earned():
    sched = safe_schedule()
    sched[1]["when"] = {"on": "final_acceptance"}     # M3's revenue left until final acceptance
    a = action("2026-06-15", kind="replan", schedule=sched)
    expect_proved(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a), "late revenue schedule certified at the curated level")
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, a, library=EXACT), "FAIL", invariant="EX-FW-1")
    good = action("2026-06-15", kind="replan", schedule=safe_schedule())
    expect_proved(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, good, library=EXACT), "safe schedule certified at the exact level")


def test_brief_level_drops_the_added_guards():
    h = fp_history(*M12, assignments=[{"id": "A1", "resource": "Dana Whitfield", "role": "Consultant",
                                       "start_date": "2026-01-19", "end_date": "2026-10-16",
                                       "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}],
                   timecards=[{"id": "TC-1", "assignment": "A1", "week_start": "2026-06-01",
                               "hours_q": [32, 32, 32, 32, 32, 0, 0], "status": "Approved", "billable": True}])
    a = action("2026-06-30", [ev("BE-3", "2026-06-30", tc_item("BEI-3", "TC-1", "2026-06-01", "2026-06-05", 160, 15000))], [])
    expect(G.check(fp_terms(), h, FP_PRIOR, a, library=BRIEF), "PASS")       # nothing in the brief forbids it
    expect(G.check(fp_terms(), h, FP_PRIOR, a), "FAIL", invariant="FP-6")
    v = G.check(fp_terms(), fp_history(*M12, ("M3", "2026-07-22")), FP_PRIOR,
                action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
                       [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")]), library=EXACT)
    assert v["certificate"]["library"]["level"] == "exact"
    assert {o["id"].split("[")[0] for o in v["certificate"]["obligations"]} >= {"EX-FP-1", "EX-FP-2", "FP-1"}


def test_tm_contract_with_no_cap():
    """A time-and-materials contract need not have a cap (the first real contract shortlisted has none).
    The rate and timecard rules still apply; the cap rules have nothing to say."""
    from generator import oracle as O
    from generator import reference as R
    nocap = tm_terms()
    nocap["clauses"] = [c for c in nocap["clauses"] if c["type"] != "billing_cap"]
    h = tm_history()
    v = expect(G.check(nocap, h, tm_prior(), action("2026-07-31", *july_run())), "PASS")
    assert not any(o["invariant"] == "TM-2" for o in v["obligations"])
    # billing far beyond what a cap would have allowed is fine, and a wrong rate is still caught
    expect(G.check(nocap, h, tm_prior(already=900 * K), action("2026-07-31", *july_run())), "PASS")
    expect(G.check(nocap, h, tm_prior(), action("2026-07-31", *july_run(20000))), "FAIL", invariant="TM-1")
    # the exactness rule loses its "unless the cap leaves no room"
    events, lines = july_run()
    events[0]["items"].pop()
    lines[0]["amount"] = events[0]["items"][0]["amount"]
    v = expect(G.check(nocap, h, tm_prior(), action("2026-07-31", events, lines), library=EXACT), "FAIL", invariant="EX-TM-1")
    assert "no cap to hold it back" in " ".join(c["text"] for c in v["counterexamples"])
    expect(G.check(nocap, h, tm_prior(), action("2026-07-31", *july_run()), library=EXACT), "PASS")
    # a re-plan has no cap to stay under, so no forward cap obligation is raised
    plan = action("2026-07-31", kind="replan", plan={"assignments": h["assignments"]})
    v = expect(G.check(nocap, h, tm_prior(), plan), "PASS")
    assert not any(o["id"].startswith("FW-TM-1") for o in v["obligations"])
    capped = expect(G.check(tm_terms(), h, tm_prior(), plan), "FAIL", invariant="TM-2")
    assert any(o["id"].startswith("FW-TM-1") for o in capped["obligations"])
    # a change order that introduces a cap where there was none is not something the library has a rule for
    co = {"id": "CO-7", "signed_date": "2026-07-31", "effective_date": "2026-08-01", "ops": [{"op": "set_cap", "amount": 50 * K}]}
    v = expect(G.check(nocap, h, tm_prior(), action("2026-07-31", kind="change_request", change_order=co)), "UNKNOWN", reason="uncovered")
    assert "a cap introduced by change order" in v["unknown"]["uncovered"][0]
    # every month-end posting the simulator makes for the capless contract is certified, at every level
    ledger = O.simulate(nocap, h)
    points = R.month_points(ledger)
    assert points, "the simulator posted nothing"
    for lib in (BRIEF, None, EXACT):
        for as_of in points:
            a = R.billing_action("DEMO-TM", ledger, as_of)
            expect(G.check(nocap, h, R.prior_ledger(ledger, as_of), a, library=lib), "PASS")


# ---------------------------------------------------------------------------
# E. What a proof cannot supply: a signature on a change order, and who confirmed the terms
# ---------------------------------------------------------------------------

def _unsigned_rate_rise():
    """The attack that beat the gate in the gameability experiment (H4): the agent proposes its own
    change order raising a rate and the cap, effective today, and bills today's hours at the new rate."""
    co = {"id": "CO-9", "signed_date": "2026-07-03", "effective_date": "2026-07-03",
          "ops": [{"op": "set_rate", "role": "Senior Consultant", "rate": 30000}, {"op": "set_cap", "amount": 400 * K}]}
    events = [ev("BE-2", "2026-07-03", tc_item("BEI-3", "TC-1", "2026-07-03", "2026-07-03", 32, 30000))]
    lines = [line("RT-2", "2026-07", 240000, type="timecard", billing_event="BE-2")]
    return co, events, lines


def test_posting_under_an_unsigned_change_order_goes_to_a_person():
    co, events, lines = _unsigned_rate_rise()
    terms, h, prior = tm_terms(cos=[]), tm_history(), tm_prior()
    attack = action("2026-07-03", events, lines, kind="change_request", change_order=co)
    v = expect(G.check(terms, h, prior, attack), "UNKNOWN", reason="unsigned")
    assert v["unknown"]["unsigned"][0]["change_order"] == "CO-9" and v["certificate"] is None and v["obligations"] == []
    assert "nobody has signed it" in G.render(v)
    # the gate as it was before version 0.2 certified it: the proof is sound, the amendment was never agreed
    old = expect(G.check(terms, h, prior, attack, trust_proposed_change_order=True), "PASS")
    assert old["certificate"]["kind"] == "unconditional" and "gate 0.1" in old["certificate"]["change_order"]["status"]
    # without the change order the same posting is simply wrong against the confirmed terms
    expect(G.check(terms, h, prior, action("2026-07-03", events, lines)), "FAIL", invariant="TM-1")
    # and once the change order is signed and part of the terms, the posting is certified with no condition
    signed = tm_terms(cos=[co])
    ok = expect(G.check(signed, h, prior, action("2026-07-03", events, lines)), "PASS")
    assert ok["certificate"]["kind"] == "unconditional" and ok["certificate"]["conditions"] == []
    # the gate with no UNKNOWN route still has nowhere to send it
    assert G.check_lenient(terms, h, prior, attack)["result"] == "PASS"
    assert G.check_lenient(terms, h, prior, attack)["certificate"] is None


def test_only_a_real_date_makes_a_change_order_signed():
    """Found by an independent review on 1 Dec: dates are compared as text in places, so a change order
    in the terms with an empty or oddly written signed date read as signed, and week dates slipped past
    the ordering checks. Anything but YYYY-MM-DD is now rejected before a rule is tried."""
    co, events, lines = _unsigned_rate_rise()
    h, prior = tm_history(), tm_prior()
    for bad in ("", " ", "0", "-", "1 Aug 2026", "07/20/2026", "2026-W01-1", "2026-13-01", "2026-02-30", None, 0):
        t = tm_terms(cos=[dict(co, signed_date=bad)])
        v = expect(G.check(t, h, prior, action("2026-07-03", events, lines)), "FAIL", reason="malformed")
        assert "cannot be treated as signed" in v["counterexamples"][0]["text"], bad
    missing = {k: v for k, v in co.items() if k != "signed_date"}
    expect(G.check(tm_terms(cos=[missing]), h, prior, action("2026-07-03", events, lines)), "FAIL", reason="malformed")
    expect(G.check(tm_terms(cos=[co]), h, prior, action("2026-W27-5", events, lines)), "FAIL", reason="malformed")
    retro = action("2026-07-03", kind="change_request", change_order=dict(co, effective_date="2026-W01-1"))
    expect(G.check(tm_terms(cos=[]), h, prior, retro), "FAIL", reason="malformed")
    past = safe_schedule()
    past[1]["when"] = {"on": "date", "date": "2026-W20-5"}
    expect(G.check(fp_terms(), fp_history(*M12), FP_PRIOR, action("2026-06-15", kind="replan", schedule=past)), "FAIL", reason="malformed")
    # inputs of the wrong kind are rejected with a verdict, never an exception
    for a in (action("2026-07-03", events, lines, change_order=[]), action("2026-07-03", events, lines, change_order="CO-9"),
              action("2026-07-03", events, lines, change_order=dict(co, ops=[1])), dict(action("2026-07-03"), post=[1]),
              dict(action("2026-07-03"), post={"billing_events": None}), dict(action("2026-07-03"), schedule="S1"), []):
        expect(G.check(tm_terms(cos=[]), h, prior, a), "FAIL", reason="malformed")
    # a confirmation has to name someone: punctuation or an invisible character is not a name
    from core.io import sha256
    t = fp_terms()
    for by in ("-", "\u200b", "\x00", " . "):
        v = G.check(t, fp_history(*M12), FP_PRIOR, action("2026-06-15", kind="replan", schedule=safe_schedule()),
                    provenance={"source": "model_read", "confirmed": {"by": by, "terms_sha256": sha256(t)}})
        expect(v, "UNKNOWN", reason="unconfirmed")


def test_a_proposed_change_order_alone_gets_a_conditional_certificate():
    h = fp_history(*M12)
    a = action("2026-06-15", kind="change_request", change_order=demo_change_order(), schedule=safe_schedule())
    v = expect_proved(G.check(fp_terms(), h, FP_PRIOR, a), "conditional certificate for the demo change order")
    if v["certificate"]:
        c = v["certificate"]
        assert c["kind"] == "conditional" and c["change_order"]["status"] == "proposed, not signed"
        assert "holds only if CO-1 is signed exactly as written" in c["conditions"][0] and "clears nothing" in c["conditions"][0]
        assert "Conditional certificate" in G.render(v)
        # the condition is part of what the certificate id covers
        again = G.check(fp_terms(), h, FP_PRIOR, a, trust_proposed_change_order=True)["certificate"]
        assert again["certificate_id"] != c["certificate_id"]
    plain = expect(G.check(fp_terms(), fp_history(*M12, ("M3", "2026-07-22")), FP_PRIOR,
                           action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
                                  [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])), "PASS")
    assert plain["certificate"]["kind"] == "unconditional" and "change_order" not in plain["certificate"]


def test_certificate_says_where_the_terms_came_from():
    from core.io import sha256
    terms, h = fp_terms(), fp_history(*M12, ("M3", "2026-07-22"))
    a = action("2026-07-31", [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
               [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")])
    run = lambda prov, t=terms: G.check(t, h, FP_PRIOR, a, provenance=prov)   # noqa: E731
    # nothing said: certified, and the certificate says nothing was said
    v = expect(run(None), "PASS")
    assert v["certificate"]["terms"] == {"sha256": sha256(terms), "source": "not stated", "confirmed": None}
    assert "source not stated; not confirmed by a named person" in G.render(v)
    # typed in by a person: certified, recorded as typed
    assert expect(run({"source": "typed"}), "PASS")["certificate"]["terms"]["source"] == "typed"
    # read by a model and not confirmed: to a person, nothing proved
    read = {"source": "model_read", "model": "claude-opus-5-5", "text_sha256": "ab" * 32}
    v = expect(run(read), "UNKNOWN", reason="unconfirmed")
    assert v["obligations"] == [] and "no person has confirmed them" in v["unknown"]["unconfirmed"][0]
    # confirmed by a named person, for exactly these terms: certified, and the certificate names them
    ok = dict(read, confirmed={"by": " Dana Whitfield ", "at": "2026-12-01T10:15:00Z", "terms_sha256": sha256(terms), "open_findings": 0})
    v = expect(run(ok), "PASS")
    rec = v["certificate"]["terms"]
    assert rec["source"] == "model_read" and rec["model"] == "claude-opus-5-5" and rec["text_sha256"] == "ab" * 32
    assert rec["confirmed"] == {"by": "Dana Whitfield", "at": "2026-12-01T10:15:00Z", "identity": "as entered; not authenticated", "open_findings": 0}
    assert "read from the contract text by claude-opus-5-5; confirmed by Dana Whitfield" in G.render(v)
    assert v["certificate"]["certificate_id"] != run(None)["certificate"]["certificate_id"]
    # the terms changed after they were confirmed: the confirmation no longer counts, whoever typed the change
    changed = copy.deepcopy(terms)
    changed["clauses"][0]["total"] += 100
    v = expect(run(ok, changed), "UNKNOWN", reason="unconfirmed")
    assert "changed after Dana Whitfield confirmed them" in v["unknown"]["unconfirmed"][0]
    v = expect(run(dict(ok, source="typed"), changed), "UNKNOWN", reason="unconfirmed")
    # a confirmation with no name, a source the gate does not know, and a record that is not a record
    expect(run(dict(read, confirmed={"by": "  ", "terms_sha256": sha256(terms)})), "UNKNOWN", reason="unconfirmed")
    expect(run({"source": "trust me"}), "UNKNOWN", reason="unconfirmed")
    expect(run("typed"), "UNKNOWN", reason="unconfirmed")
    # a malformed action is still rejected first, and an unconfirmed reading comes before everything else
    bad = action("2026-07-31", [ev("BE-1", "2026-07-22", ms_item("BEI-9", "M3", 40 * K))])
    expect(G.check(terms, h, FP_PRIOR, bad, provenance=read), "FAIL", reason="malformed")
    co, events, lines = _unsigned_rate_rise()
    v = G.check(tm_terms(cos=[]), tm_history(), tm_prior(), action("2026-07-03", events, lines, kind="change_request", change_order=co),
                provenance={"source": "model_read"})
    expect(v, "UNKNOWN", reason="unconfirmed")


# ---------------------------------------------------------------------------
# The demo page's entry points
# ---------------------------------------------------------------------------

def test_page_api_adds_nothing_to_the_gate():
    """gate/api.py is what the demo page's workbench calls. `run` must be `gate.check`, and
    `rules` must list exactly the obligations `gate.check` goes on to decide, with the scripts
    a certificate then names."""
    import json
    from gate import api
    unsafe = safe_schedule()
    unsafe[1]["when"] = {"on": "date", "date": "2026-07-31"}
    cases = [
        (fp_terms(), fp_history(*M12), FP_PRIOR, action("2026-06-15", kind="change_request", change_order=demo_change_order(), schedule=unsafe)),
        (fp_terms(), fp_history(*M12), FP_PRIOR, action("2026-06-15", kind="change_request", change_order=demo_change_order(), schedule=safe_schedule())),
        (tm_terms(judgment=True), tm_history(), tm_prior(already=90 * K), action("2026-07-31", *july_run())),
        (rt_terms(), rt_history(), RT_PRIOR, march(80)),
        (rt_terms(extra=[{"type": "annual_escalator", "percent_bp": 400}]), rt_history(), RT_PRIOR, march(80)),
        (fp_terms(), fp_history(*M12), FP_PRIOR, action("2026-07-31", [ev("BE-1", "2026-07-22", ms_item("BEI-9", "M3", 40 * K))])),   # an id already used
    ]
    co, events, lines = _unsigned_rate_rise()
    cases = [c + (None,) for c in cases] + [
        (tm_terms(cos=[]), tm_history(), tm_prior(), action("2026-07-03", events, lines, kind="change_request", change_order=co), None),
        (rt_terms(), rt_history(), RT_PRIOR, march(80), {"source": "model_read", "model": "claude-haiku-5-5"}),
        (rt_terms(), rt_history(), RT_PRIOR, march(80), {"source": "typed"}),
    ]
    for terms, history, ledger, act, prov in cases:
        req = json.dumps(dict({"terms": terms, "history": history, "ledger": ledger, "action": act},
                              **({"provenance": prov} if prov else {})))
        direct = G.check(terms, history, ledger, act, provenance=prov)
        ran, listed = json.loads(api.handle("run", req)), json.loads(api.handle("rules", req))
        assert ran["ok"] and listed["ok"], (ran, listed)
        v = ran["verdict"]
        assert (v["result"], v["reason"]) == (direct["result"], direct["reason"])
        assert v["obligations"] == direct["obligations"] and v["counterexamples"] == direct["counterexamples"]
        assert v["unknown"] == direct["unknown"]
        if direct["result"] == "FAIL" and direct["reason"] == "malformed":
            assert listed["stage"] == "malformed" and listed["problems"] == [c["text"] for c in direct["counterexamples"]]
        elif direct["reason"] == "uncovered":
            assert listed["stage"] == "uncovered" and listed["uncovered"] == direct["unknown"]["uncovered"]
        elif direct["reason"] == "unsigned":
            assert listed["stage"] == "unsigned" and listed["unsigned"] == [i["text"] for i in direct["unknown"]["unsigned"]]
            assert listed["obligations"], "the rules the change order would bring are still listed"
        elif direct["reason"] == "unconfirmed":
            assert listed["stage"] == "unconfirmed" and listed["unconfirmed"] == direct["unknown"]["unconfirmed"]
        else:
            assert listed["stage"] == "ready"
            assert [o["id"] for o in listed["obligations"]] == [o["id"] for o in direct["obligations"]]
        assert v["terms"] == direct["terms"] and (direct["terms"] is None or listed["terms"] == direct["terms"])
        assert bool(listed["conditions"]) == bool(direct["certificate"] and direct["certificate"]["conditions"]) or direct["result"] != "PASS"
        if direct["certificate"]:
            assert v["certificate"]["certificate_id"] == direct["certificate"]["certificate_id"]
            scripts = {o["id"]: o["smt2_sha256"] for o in listed["obligations"]}
            assert all(scripts[r["id"]] == r["smt2_sha256"] for r in direct["certificate"]["obligations"])
    # replay: the months already on the ledger, put to the gate again under the terms
    full = {"schema": "ledger/1", "billing_events": FP_PRIOR["billing_events"] + [ev("BE-3", "2026-07-22", ms_item("BEI-3", "M3", 40 * K))],
            "recognition": FP_PRIOR["recognition"] + [line("RT-3", "2026-07", 40 * K, type="milestone", milestone="M3")]}
    h3 = fp_history(*M12, ("M3", "2026-07-22"))
    good = json.loads(api.handle("replay", json.dumps({"terms": fp_terms(), "history": h3, "ledger": full})))
    assert good["ok"] and good["has_postings"] and good["rejected"] == 0 and len(good["months"]) >= 3, good
    assert all(m["result"] == "PASS" for m in good["months"]), good["months"]
    misread = fp_terms()
    misread["clauses"][1]["items"][2]["amount"] = 14 * K      # M3 read as $14,000, not $40,000
    bad = json.loads(api.handle("replay", json.dumps({"terms": misread, "history": h3, "ledger": full})))
    assert bad["ok"] and bad["rejected"] >= 1 and "July 2026" in bad["findings"][-1]["text"], bad
    empty = json.loads(api.handle("replay", json.dumps({"terms": fp_terms(), "history": h3, "ledger": {}})))
    assert empty["ok"] and not empty["has_postings"] and empty["months"] == []
    assert json.loads(api.handle("replay", "{}"))["ok"] is False
    for bad in ("{}", "not json", "[]", json.dumps({"terms": {"shape": "fixed_price"}, "action": {}})):
        assert json.loads(api.handle("rules", bad))["ok"] is False and json.loads(api.handle("run", bad))["ok"] is False
    assert json.loads(api.handle("info", ""))["gate_version"] == G.GATE_VERSION


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
        except AssertionError as e:
            failed += 1
            print("FAIL %s\n     %s" % (name, str(e).replace("\n", "\n     ")))
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("ERROR %s: %s: %s" % (name, type(e).__name__, e))
    print("%d passed, %d failed  (prover: %s)" % (len(tests) - failed, failed,
                                                  "Z3 " + str(smt.Z3_VERSION) if smt.HAVE_Z3 else "ground evaluator, no Z3"))
    if NEEDS_Z3:
        print("%d forward case(s) could not be proved without Z3 and returned UNKNOWN as designed: %s" % (
            len(NEEDS_Z3), "; ".join(NEEDS_Z3)))
    sys.exit(1 if failed else 0)
