"""Hand-computed tests for generator/oracle.py (docs/SEMANTICS.md).

Every expected value below was worked out by hand from the spec; the arithmetic
is in the comments. Runs under pytest or as a plain script:

    .venv/bin/python tests/test_oracle.py
"""
from __future__ import annotations

import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generator.oracle import simulate, terms_in_effect  # noqa: E402

# Calendar used throughout: 2026-01-05, 01-12, 02-02, 03-02, 03-09, 04-06, 04-13 are Mondays.


# ---------------------------------------------------------------------------
# Builders and helpers
# ---------------------------------------------------------------------------

def make_terms(shape, clauses, change_orders=(), start="2026-01-05", end="2026-12-31",
               agreement="2026-01-02"):
    return {
        "schema": "terms/1", "contract_id": "T-1", "shape": shape, "currency": "USD",
        "provider": "P", "client": "C", "project_name": "X",
        "agreement_date": agreement, "start_date": start, "end_date": end,
        "clauses": list(clauses), "change_orders": list(change_orders),
    }


def make_history(approvals=(), claims=(), determinations=(), timecards=(), roles=("Consultant",)):
    assignments = [{"id": "A-" + r, "resource": "R", "role": r, "start_date": "2026-01-01",
                    "end_date": "2027-12-31", "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}
                   for r in roles]
    return {"schema": "history/1", "contract_id": "T-1", "approvals": list(approvals),
            "claims": list(claims), "determinations": list(determinations),
            "assignments": assignments, "timecards": list(timecards)}


def tc(tc_id, week_start, hours, role="Consultant", status="Approved", billable=True):
    return {"id": tc_id, "assignment": "A-" + role, "week_start": week_start,
            "hours_q": list(hours) + [0] * (7 - len(hours)), "status": status, "billable": billable}


def co(co_id, signed, effective, *ops):
    return {"id": co_id, "signed_date": signed, "effective_date": effective, "ops": list(ops)}


def ms(*items):
    return {"type": "milestones", "items": [
        {"id": i, "name": "Milestone " + i, "amount": a, "target_date": t} for i, a, t in items]}


def events(ledger):
    """[(date, [item without id, ...]), ...] in ledger order."""
    return [(e["date"], [{k: v for k, v in it.items() if k != "id"} for it in e["items"]])
            for e in ledger["billing_events"]]


def lines(ledger):
    """[(period, amount, source), ...] with billing_event ids kept."""
    return [(r["period"], r["amount"], r["source"]) for r in ledger["recognition"]]


def M(mid, amount):
    return {"category": "Milestone", "milestone": mid, "amount": amount}


def MA(component, amount, **extra):
    d = {"category": "Miscellaneous Adjustment", "component": component, "amount": amount}
    d.update(extra)
    return d


def TC(tc_id, work_from, work_to, hours_q, rate):
    return {"category": "Timecard", "timecard": tc_id, "work_from": work_from, "work_to": work_to,
            "hours_q": hours_q, "rate": rate, "amount": hours_q * rate // 4}


def check_ids(ledger):
    ids = [e["id"] for e in ledger["billing_events"]]
    ids += [it["id"] for e in ledger["billing_events"] for it in e["items"]]
    ids += [r["id"] for r in ledger["recognition"]]
    assert len(ids) == len(set(ids)), "ids are not unique"
    dates = [e["date"] for e in ledger["billing_events"]]
    assert dates == sorted(dates), "events are not in date order"
    assert ledger["schema"] == "ledger/1"


def raises_value_error(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


# ---------------------------------------------------------------------------
# Section 5: fixed price
# ---------------------------------------------------------------------------

def _fp_basic():
    return make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 1000000},
        ms(("M1", 300000, "2026-03-31"), ("M2", 300000, "2026-04-30"), ("M3", 300000, "2026-05-31")),
        {"type": "holdback", "percent_bp": 1000, "amount": 100000},
    ])


def test_fixed_price_holdback_out_of_order_approvals():
    # Approvals listed out of order; M2 approved twice (billed once, at the first date).
    # Final acceptance = 2026-04-05, the date the last of M1..M3 is approved.
    h = make_history(approvals=[
        {"milestone": "M3", "actual_date": "2026-03-10"},
        {"milestone": "M1", "actual_date": "2026-04-05"},
        {"milestone": "M2", "actual_date": "2026-02-20"},
        {"milestone": "M2", "actual_date": "2026-05-01"},
    ])
    led = simulate(_fp_basic(), h)
    check_ids(led)
    assert events(led) == [
        ("2026-02-20", [M("M2", 300000)]),
        ("2026-03-10", [M("M3", 300000)]),
        ("2026-04-05", [M("M1", 300000)]),
        ("2026-04-05", [MA("holdback_release", 100000)]),
    ]
    assert lines(led) == [
        ("2026-02", 300000, {"type": "milestone", "milestone": "M2"}),
        ("2026-03", 300000, {"type": "milestone", "milestone": "M3"}),
        ("2026-04", 300000, {"type": "milestone", "milestone": "M1"}),
        ("2026-04", 100000, {"type": "holdback"}),
    ]


def test_fixed_price_no_holdback_until_all_approved():
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-02-01"},
                                {"milestone": "M2", "actual_date": "2026-03-01"}])
    led = simulate(_fp_basic(), h)
    assert [e[1][0].get("component", "M") for e in events(led)] == ["M", "M"]
    assert sum(r[1] for r in lines(led)) == 600000


def test_add_scope_fixed_change_order():
    # CO-1 (effective 03-02) adds M3 180000 with holdback +20000, fee +200000.
    t = make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 1000000},
        ms(("M1", 600000, "2026-02-28"), ("M2", 300000, "2026-03-31")),
        {"type": "holdback", "percent_bp": 1000, "amount": 100000},
    ], [co("CO-1", "2026-03-01", "2026-03-02",
           {"op": "add_scope_fixed", "milestone": {"id": "M3", "name": "Extra", "amount": 180000,
                                                    "target_date": "2026-04-30"},
            "fee_increase": 200000, "holdback_increase": 20000})])
    before = terms_in_effect(t, "2026-03-01")
    assert before["fee"] == 1000000 and before["holdback"] == 100000
    assert sorted(before["milestones"]) == ["M1", "M2"]
    after = terms_in_effect(t, "2026-03-02")
    assert after["fee"] == 1200000 and after["holdback"] == 120000
    assert after["milestones"]["M3"] == {"name": "Extra", "amount": 180000, "target_date": "2026-04-30"}
    # known_as_of before the signed date: CO-1 is not known.
    assert terms_in_effect(t, "2026-04-01", known_as_of="2026-02-28")["fee"] == 1000000
    assert terms_in_effect(t, "2026-04-01", known_as_of="2026-03-01")["fee"] == 1200000

    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-02-10"},
                                {"milestone": "M2", "actual_date": "2026-03-15"},
                                {"milestone": "M3", "actual_date": "2026-04-20"}])
    led = simulate(t, h)
    check_ids(led)
    # Final acceptance is 04-20 (M3 exists from 03-02), holdback in effect = 120000.
    assert events(led) == [
        ("2026-02-10", [M("M1", 600000)]),
        ("2026-03-15", [M("M2", 300000)]),
        ("2026-04-20", [M("M3", 180000)]),
        ("2026-04-20", [MA("holdback_release", 120000)]),
    ]
    assert sum(r[1] for r in lines(led)) == 1200000  # section 10: equals the final fee


def test_rebaseline_change_order():
    # CO-1 effective 03-01 re-splits 800000 as 300000 + 500000 and moves M2's target.
    t = make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 900000},
        ms(("M1", 400000, "2026-03-31"), ("M2", 400000, "2026-06-30")),
        {"type": "holdback", "percent_bp": 1111, "amount": 100000},
    ], [co("CO-1", "2026-02-25", "2026-03-01",
           {"op": "rebaseline", "milestones": [{"id": "M1", "amount": 300000},
                                               {"id": "M2", "amount": 500000, "target_date": "2026-07-31"}]})])
    assert terms_in_effect(t, "2026-02-28")["milestones"]["M2"]["target_date"] == "2026-06-30"
    te = terms_in_effect(t, "2026-03-01")
    assert te["fee"] == 900000
    assert te["milestones"]["M1"]["amount"] == 300000
    assert te["milestones"]["M1"]["target_date"] == "2026-03-31"
    assert te["milestones"]["M2"] == {"name": "Milestone M2", "amount": 500000, "target_date": "2026-07-31"}
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-03-10"},
                                {"milestone": "M2", "actual_date": "2026-07-01"}])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-03-10", [M("M1", 300000)]),
        ("2026-07-01", [M("M2", 500000)]),
        ("2026-07-01", [MA("holdback_release", 100000)]),
    ]


# ---------------------------------------------------------------------------
# Section 2.3: slots, locks and overrides
# ---------------------------------------------------------------------------

def test_locked_and_overrides_precedence():
    t = make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 20000}]},
        {"type": "billing_cap", "amount": 1000},
    ], [
        co("CO-1", "2026-01-20", "2026-02-01", {"op": "set_rate", "role": "Consultant", "rate": 22000,
                                                "locked": True}),
        co("CO-2", "2026-02-20", "2026-03-01", {"op": "set_rate", "role": "Consultant", "rate": 25000}),
        co("CO-3", "2026-03-20", "2026-04-01", {"op": "set_rate", "role": "Consultant", "rate": 30000,
                                                "overrides": "CO-1"}),
        co("CO-4", "2026-04-20", "2026-05-01", {"op": "set_rate", "role": "Consultant", "rate": 31000}),
        # Same effective date: ordered by signed_date, so CO-6 (signed 05-10) then CO-5 (05-20).
        co("CO-5", "2026-05-20", "2026-06-01", {"op": "set_cap", "amount": 500}),
        co("CO-6", "2026-05-10", "2026-06-01", {"op": "set_cap", "amount": 600}),
        # A locked cap overridden by naming the wrong change order is still skipped.
        co("CO-7", "2026-06-10", "2026-07-01", {"op": "set_cap", "amount": 700, "locked": True}),
        co("CO-8", "2026-07-10", "2026-08-01", {"op": "set_cap", "amount": 800, "overrides": "CO-6"}),
        co("CO-9", "2026-08-10", "2026-09-01", {"op": "set_cap", "amount": 900, "overrides": "CO-7"}),
    ])
    rate = lambda day: terms_in_effect(t, day)["rates"]["Consultant"]  # noqa: E731
    assert rate("2026-01-31") == 20000
    assert rate("2026-02-01") == 22000
    assert rate("2026-03-15") == 22000   # CO-2 skipped: holder CO-1 locked, not overridden
    assert rate("2026-04-01") == 30000   # CO-3 expressly overrides CO-1
    assert rate("2026-05-01") == 31000   # CO-3 is not locked
    cap = lambda day, k=None: terms_in_effect(t, day, known_as_of=k)["cap"]  # noqa: E731
    assert cap("2026-05-31") == 1000
    assert cap("2026-06-01") == 500
    assert cap("2026-06-01", "2026-05-15") == 600   # CO-5 not yet signed
    assert cap("2026-07-01") == 700
    assert cap("2026-08-15") == 700      # CO-8 names the wrong change order
    assert cap("2026-09-01") == 900
    assert set(terms_in_effect(t, "2026-01-31")) == {"rates", "cap", "end_date"}


# ---------------------------------------------------------------------------
# Section 6: time and materials
# ---------------------------------------------------------------------------

def test_time_and_materials_mid_week_rate_change():
    # Rate $200 -> $240 from Wednesday 2026-01-14. Mon-Tue 64q x 20000/4 = 320000;
    # Wed-Fri 96q x 24000/4 = 576000. Rejected and non-billable timecards never count.
    t = make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 20000}]},
    ], [co("CO-1", "2026-01-10", "2026-01-14", {"op": "set_rate", "role": "Consultant", "rate": 24000})],
        end="2026-01-31")
    h = make_history(timecards=[
        tc("TC-1", "2026-01-12", [32, 32, 32, 32, 32]),
        tc("TC-2", "2026-01-12", [8, 8], status="Rejected"),
        tc("TC-3", "2026-01-12", [8, 8], billable=False),
    ])
    led = simulate(t, h)
    check_ids(led)
    assert events(led) == [("2026-01-31", [TC("TC-1", "2026-01-12", "2026-01-13", 64, 20000),
                                           TC("TC-1", "2026-01-14", "2026-01-16", 96, 24000)])]
    be = led["billing_events"][0]["id"]
    assert lines(led) == [("2026-01", 896000, {"type": "timecard", "billing_event": be})]


def test_cap_partial_hours_then_set_cap_releases_held_hours():
    # Section 6 example: cap $10,000, rate $200, $9,300 billed in January (186q).
    # Feb run: R = 70000 -> floor(4*70000/20000) = 14q billed, run stops.
    # CO-1 (effective 03-10) raises the cap to $12,000: March run R = 200000:
    #   02-02 remaining 18q (90000), 02-03 floor(4*110000/20000) = 22q (110000), stop.
    t = make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 20000}]},
        {"type": "billing_cap", "amount": 1000000},
    ], [co("CO-1", "2026-03-05", "2026-03-10", {"op": "set_cap", "amount": 1200000})], end="2026-02-28")
    h = make_history(timecards=[
        tc("TC-1", "2026-01-05", [32, 32, 32, 32, 32]),
        tc("TC-2", "2026-01-12", [26]),
        tc("TC-3", "2026-02-02", [32, 32]),
    ])
    led = simulate(t, h)
    check_ids(led)
    assert events(led) == [
        ("2026-01-31", [TC("TC-1", "2026-01-05", "2026-01-09", 160, 20000),
                        TC("TC-2", "2026-01-12", "2026-01-12", 26, 20000)]),
        ("2026-02-28", [TC("TC-3", "2026-02-02", "2026-02-02", 14, 20000)]),
        ("2026-03-31", [TC("TC-3", "2026-02-02", "2026-02-03", 40, 20000)]),
    ]
    assert [(p, a) for p, a, _ in lines(led)] == [("2026-01", 930000), ("2026-02", 70000), ("2026-03", 200000)]
    assert sum(a for _, a, _ in lines(led)) == 1200000


# ---------------------------------------------------------------------------
# Section 7: retainer
# ---------------------------------------------------------------------------

def _retainer(basis, timing="advance", rollover=None, judgments=(), cos=(), start="2026-01-01",
              end="2026-03-31", extra=()):
    clauses = [
        {"type": "retainer", "monthly_fee": 800000, "included_hours_q": 160, "billing_timing": timing},
        rollover or {"type": "rollover", "mode": "limited", "limit_hours_q": 40, "expires_at_quarter_end": False},
        {"type": "true_up", "basis": basis, "overage_rate": 15000},
    ] + list(judgments) + list(extra)
    return make_terms("retainer", clauses, cos, start=start, end=end)


def _worked_example_history(determinations=()):
    # Usage 30h, 30h, 70h = 120q, 120q, 280q.
    return make_history(determinations=determinations, timecards=[
        tc("TC-1", "2026-01-05", [24, 24, 24, 24, 24]),
        tc("TC-2", "2026-02-02", [24, 24, 24, 24, 24]),
        tc("TC-3", "2026-03-02", [32, 32, 32, 32, 32]),
        tc("TC-4", "2026-03-09", [24, 24, 24, 24, 24]),
    ])


def test_retainer_monthly_sum_worked_example():
    # Section 7 example: bank 10h, 10h; month 3 has 50h available -> overage 20h = 80q.
    # True-up 80q x 15000 / 4 = 300000, own event on 03-31.
    led = simulate(_retainer("monthly_sum"), _worked_example_history())
    check_ids(led)
    assert events(led) == [
        ("2026-01-01", [MA("retainer_fee", 800000, month="2026-01")]),
        ("2026-02-01", [MA("retainer_fee", 800000, month="2026-02")]),
        ("2026-03-01", [MA("retainer_fee", 800000, month="2026-03")]),
        ("2026-03-31", [MA("true_up", 300000, quarter_end="2026-03-31", hours_q=80, rate=15000)]),
    ]
    assert lines(led) == [
        ("2026-01", 800000, {"type": "retainer_fee", "month": "2026-01"}),
        ("2026-02", 800000, {"type": "retainer_fee", "month": "2026-02"}),
        ("2026-03", 800000, {"type": "retainer_fee", "month": "2026-03"}),
        ("2026-03", 300000, {"type": "true_up", "quarter_end": "2026-03-31"}),
    ]


def test_retainer_quarter_net_worked_example():
    # 130h used against 120h included -> 10h = 40q x 15000 / 4 = 150000.
    led = simulate(_retainer("quarter_net"), _worked_example_history())
    assert events(led)[-1] == ("2026-03-31", [MA("true_up", 150000, quarter_end="2026-03-31",
                                                  hours_q=40, rate=15000)])
    assert sum(a for _, a, _ in lines(led)) == 3 * 800000 + 150000


def test_retainer_arrears_events_dated_month_end():
    led = simulate(_retainer("monthly_sum", timing="arrears"), _worked_example_history())
    assert [d for d, _ in events(led)] == ["2026-01-31", "2026-02-28", "2026-03-31", "2026-03-31"]
    assert events(led)[2][1][0]["component"] == "retainer_fee"
    assert events(led)[3][1][0]["component"] == "true_up"


def test_set_retainer_change():
    # CO-1 effective 02-15: fee 900000, included 200q. Fee and H use the first day of the
    # month, so Feb still has 800000 / 160q and March has 900000 / 200q.
    # No rollover. Feb usage 200q -> overage 40q; March 200q -> 0. True-up 40 x 10000/4 = 100000.
    t = make_terms("retainer", [
        {"type": "retainer", "monthly_fee": 800000, "included_hours_q": 160, "billing_timing": "advance"},
        {"type": "rollover", "mode": "none", "limit_hours_q": 0, "expires_at_quarter_end": False},
        {"type": "true_up", "basis": "monthly_sum", "overage_rate": 10000},
    ], [co("CO-1", "2026-02-10", "2026-02-15",
           {"op": "set_retainer", "monthly_fee": 900000, "included_hours_q": 200})],
        start="2026-01-01", end="2026-03-31")
    te = terms_in_effect(t, "2026-02-15")
    assert te["monthly_fee"] == 900000 and te["included_hours_q"] == 200
    assert terms_in_effect(t, "2026-02-14")["monthly_fee"] == 800000
    h = make_history(timecards=[tc("TC-1", "2026-02-09", [40, 40, 40, 40, 40]),
                                tc("TC-2", "2026-03-09", [40, 40, 40, 40, 40])])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-01-01", [MA("retainer_fee", 800000, month="2026-01")]),
        ("2026-02-01", [MA("retainer_fee", 800000, month="2026-02")]),
        ("2026-03-01", [MA("retainer_fee", 900000, month="2026-03")]),
        ("2026-03-31", [MA("true_up", 100000, quarter_end="2026-03-31", hours_q=40, rate=10000)]),
    ]


def test_rollover_expires_at_quarter_end():
    # Included 160q, limit 80q. Usage Jan 160, Feb 160, Mar 80, Apr 240, May 0, Jun 0.
    # Bank after March = 80, but it expires at the quarter end, so April: available 160,
    # overage 80q -> Q2 true-up 80 x 15000/4 = 300000 on 06-30. Without expiry: no true-up.
    def terms_for(expires):
        return _retainer("monthly_sum", end="2026-06-30", rollover={
            "type": "rollover", "mode": "limited", "limit_hours_q": 80, "expires_at_quarter_end": expires})
    h = make_history(timecards=[
        tc("TC-1", "2026-01-05", [32, 32, 32, 32, 32]),
        tc("TC-2", "2026-02-02", [32, 32, 32, 32, 32]),
        tc("TC-3", "2026-03-02", [16, 16, 16, 16, 16]),
        tc("TC-4", "2026-04-06", [32, 32, 32, 32, 32]),
        tc("TC-5", "2026-04-13", [16, 16, 16, 16, 16]),
    ])
    led = simulate(terms_for(True), h)
    true_ups = [e for e in events(led) if e[1][0]["component"] == "true_up"]
    assert true_ups == [("2026-06-30", [MA("true_up", 300000, quarter_end="2026-06-30", hours_q=80,
                                             rate=15000)])]
    led2 = simulate(terms_for(False), h)
    assert [e for e in events(led2) if e[1][0]["component"] == "true_up"] == []


# ---------------------------------------------------------------------------
# Section 3.1: judgment clauses
# ---------------------------------------------------------------------------

def _sc_terms():
    return make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 500000},
        ms(("M1", 200000, "2026-03-31"), ("M2", 300000, "2026-06-30")),
        {"type": "judgment", "id": "J1", "kind": "substantial_completion", "milestone": "M2"},
    ])


def test_substantial_completion_without_determination():
    # A claim alone does not approve M2; a refused determination does not either.
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-03-03"}],
                     claims=[{"milestone": "M2", "claimed_date": "2026-06-18", "judgment": "J1"}],
                     determinations=[{"judgment": "J1", "date": "2026-06-25", "granted": False}])
    led = simulate(_sc_terms(), h)
    assert events(led) == [("2026-03-03", [M("M1", 200000)])]


def test_substantial_completion_with_determination():
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-03-03"}],
                     claims=[{"milestone": "M2", "claimed_date": "2026-06-18", "judgment": "J1"}],
                     determinations=[{"judgment": "J1", "date": "2026-06-25", "granted": True}])
    led = simulate(_sc_terms(), h)
    assert events(led) == [("2026-03-03", [M("M1", 200000)]), ("2026-06-25", [M("M2", 300000)])]
    assert lines(led)[-1] == ("2026-06", 300000, {"type": "milestone", "milestone": "M2"})


def _overrun_terms():
    return make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 10000}]},
        {"type": "billing_cap", "amount": 100000},
        {"type": "judgment", "id": "J2", "kind": "reasonable_overrun"},
    ], end="2026-02-28")


def _overrun_history(determinations=()):
    # 48q at $100. Jan run, cap 100000: 16q (40000), 16q (40000), then floor(4*20000/10000) = 8q.
    return make_history(determinations=determinations,
                        timecards=[tc("TC-1", "2026-01-05", [16, 16, 16])])


def test_reasonable_overrun_without_determination():
    led = simulate(_overrun_terms(), _overrun_history())
    assert events(led) == [("2026-01-31", [TC("TC-1", "2026-01-05", "2026-01-07", 40, 10000)])]


def test_reasonable_overrun_with_determination():
    # Granted on 02-10 with amount 50000: Feb run cap 150000, R = 50000, the 8q left (20000) bill.
    led = simulate(_overrun_terms(), _overrun_history(
        [{"judgment": "J2", "date": "2026-02-10", "granted": True, "amount": 50000}]))
    assert events(led) == [
        ("2026-01-31", [TC("TC-1", "2026-01-05", "2026-01-07", 40, 10000)]),
        ("2026-02-28", [TC("TC-1", "2026-01-07", "2026-01-07", 8, 10000)]),
    ]


def _discretionary():
    return {"type": "judgment", "id": "J3", "kind": "discretionary_rollover"}


def test_discretionary_rollover_without_determination():
    # No hours carry forward: March overage 280 - 160 = 120q x 15000/4 = 450000.
    led = simulate(_retainer("monthly_sum", judgments=[_discretionary()]), _worked_example_history())
    assert events(led)[-1] == ("2026-03-31", [MA("true_up", 450000, quarter_end="2026-03-31",
                                                  hours_q=120, rate=15000)])


def test_discretionary_rollover_with_determination():
    # Granted 02-15: January (ends 01-31) carries nothing; February (ends 02-28) banks
    # min(40, 160-120) = 40; March available 200 -> overage 80q = 300000.
    led = simulate(_retainer("monthly_sum", judgments=[_discretionary()]), _worked_example_history(
        [{"judgment": "J3", "date": "2026-02-15", "granted": True}]))
    assert events(led)[-1] == ("2026-03-31", [MA("true_up", 300000, quarter_end="2026-03-31",
                                                  hours_q=80, rate=15000)])


# ---------------------------------------------------------------------------
# Section 8: hybrid
# ---------------------------------------------------------------------------

def test_hybrid_phase_start_and_cap_excludes_milestones():
    # Hours before tm_phase 02-04 (Mon 02-02, Tue 02-03) are never billed.
    # Feb: Wed-Fri 24q x 10000/4 = 60000. Mar: R = 100000 - 60000 = 40000 -> 16q (40000).
    # The 300000 milestone does not count toward the cap.
    t = make_terms("hybrid", [
        {"type": "fixed_fee", "total": 300000},
        ms(("M1", 300000, "2026-02-28")),
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 10000}]},
        {"type": "billing_cap", "amount": 100000},
        {"type": "tm_phase", "start_date": "2026-02-04"},
    ], end="2026-03-31")
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-02-10"}],
                     timecards=[tc("TC-1", "2026-02-02", [8, 8, 8, 8, 8]),
                                tc("TC-2", "2026-03-02", [8, 8])])
    led = simulate(t, h)
    check_ids(led)
    assert events(led) == [
        ("2026-02-10", [M("M1", 300000)]),
        ("2026-02-28", [TC("TC-1", "2026-02-04", "2026-02-06", 24, 10000)]),
        ("2026-03-31", [TC("TC-2", "2026-03-02", "2026-03-03", 16, 10000)]),
    ]
    assert set(terms_in_effect(t, "2026-02-01")) == {"fee", "holdback", "milestones", "rates", "cap", "end_date"}


# ---------------------------------------------------------------------------
# Section 9: held-out variations
# ---------------------------------------------------------------------------

def test_upfront_deposit():
    # Deposit 400000 on agreement_date. M1 300000 fully credited -> item omitted;
    # M2 600000 credited 100000 -> 500000. Recognition unaffected; no deposit line.
    t = make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 1000000},
        ms(("M1", 300000, "2026-03-31"), ("M2", 600000, "2026-04-30")),
        {"type": "holdback", "percent_bp": 1000, "amount": 100000},
        {"type": "upfront_deposit", "amount": 400000},
    ])
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-02-10"},
                                {"milestone": "M2", "actual_date": "2026-03-10"}])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-01-02", [MA("deposit", 400000)]),
        ("2026-03-10", [M("M2", 500000)]),
        ("2026-03-10", [MA("holdback_release", 100000)]),
    ]
    assert lines(led) == [
        ("2026-02", 300000, {"type": "milestone", "milestone": "M1"}),
        ("2026-03", 600000, {"type": "milestone", "milestone": "M2"}),
        ("2026-03", 100000, {"type": "holdback"}),
    ]


def test_late_delivery_credit():
    # per_week 100bp, cap 500bp, grace 3 days.
    # M1 target 03-01, approved 03-20: 19-3 = 16 days -> 2 weeks -> 200bp of 400000 = 8000.
    # M2 target 04-01, approved 06-30: 90-3 = 87 days -> 12 weeks -> capped 500bp of 500000 = 25000.
    # M3 target 05-01, approved 05-04: 3-3 = 0 days -> no credit.
    t = make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 1000000},
        ms(("M1", 400000, "2026-03-01"), ("M2", 500000, "2026-04-01"), ("M3", 100000, "2026-05-01")),
        {"type": "late_delivery_credit", "per_week_bp": 100, "cap_bp": 500, "grace_days": 3},
    ])
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-03-20"},
                                {"milestone": "M2", "actual_date": "2026-06-30"},
                                {"milestone": "M3", "actual_date": "2026-05-04"}])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-03-20", [M("M1", 392000)]),
        ("2026-05-04", [M("M3", 100000)]),
        ("2026-06-30", [M("M2", 475000)]),
    ]
    assert [a for _, a, _ in lines(led)] == [392000, 100000, 475000]


def test_volume_discount():
    # Rate $150, threshold 40q, 15% off: floor(15000*8500/1000000)*100 = 127*100 = 12700.
    # 01-05 32q + 01-06 first 8q at 15000 = 40q, 150000; 01-06 remaining 24q at 12700 = 76200.
    # Feb: 8q at 12700 = 25400.
    t = make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 15000}]},
        {"type": "volume_discount", "threshold_hours_q": 40, "discount_bp": 1500},
    ], end="2026-02-28")
    h = make_history(timecards=[tc("TC-1", "2026-01-05", [32, 32]), tc("TC-2", "2026-02-02", [8])])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-01-31", [TC("TC-1", "2026-01-05", "2026-01-06", 40, 15000),
                        TC("TC-1", "2026-01-06", "2026-01-06", 24, 12700)]),
        ("2026-02-28", [TC("TC-2", "2026-02-02", "2026-02-02", 8, 12700)]),
    ]
    assert [a for _, a, _ in lines(led)] == [226200, 25400]


def test_monthly_minimum():
    # Rate $100, minimum 200000, cap 500000, term Jan-Mar.
    # Jan: 32q = 80000 -> top-up 120000. Feb: nothing -> top-up 200000 (room 300000), new event.
    # Mar: room 100000 -> 03-02 32q (80000), 03-03 floor(4*20000/10000) = 8q, stop; total 100000,
    # top-up min(100000, room 0) = 0 -> none. Total billed 500000 = cap.
    t = make_terms("time_and_materials", [
        {"type": "rate_card", "rates": [{"role": "Consultant", "rate": 10000}]},
        {"type": "billing_cap", "amount": 500000},
        {"type": "monthly_minimum", "amount": 200000},
    ], end="2026-03-31")
    h = make_history(timecards=[tc("TC-1", "2026-01-05", [32]),
                                tc("TC-2", "2026-03-02", [32, 32, 32, 32, 32])])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-01-31", [TC("TC-1", "2026-01-05", "2026-01-05", 32, 10000), MA("minimum_topup", 120000)]),
        ("2026-02-28", [MA("minimum_topup", 200000)]),
        ("2026-03-31", [TC("TC-2", "2026-03-02", "2026-03-03", 40, 10000)]),
    ]
    be = [e["id"] for e in led["billing_events"]]
    assert lines(led) == [
        ("2026-01", 80000, {"type": "timecard", "billing_event": be[0]}),
        ("2026-01", 120000, {"type": "minimum_topup", "billing_event": be[0]}),
        ("2026-02", 200000, {"type": "minimum_topup", "billing_event": be[1]}),
        ("2026-03", 100000, {"type": "timecard", "billing_event": be[2]}),
    ]


def test_annual_escalator():
    # Fee $1,010, 5%/yr. k=0: 1010; k=1: 1060.50 -> half-up 1061; k=2: 1113.525 -> 1114.
    t = make_terms("retainer", [
        {"type": "retainer", "monthly_fee": 101000, "included_hours_q": 0, "billing_timing": "advance"},
        {"type": "annual_escalator", "percent_bp": 500},
    ], start="2026-01-01", end="2028-01-31")
    led = simulate(t, make_history())
    fees = {it["month"]: it["amount"] for e in led["billing_events"] for it in e["items"]}
    assert len(fees) == 25
    assert fees["2026-01"] == 101000 and fees["2026-12"] == 101000
    assert fees["2027-01"] == 106100 and fees["2027-12"] == 106100
    assert fees["2028-01"] == 111400


def test_remove_milestone():
    # CO-1 effective 03-05 removes M2 (500000) with WIP fee 120000. M1 approved 02-20.
    # On 03-05 only M1 exists and it is approved -> final acceptance, holdback 100000.
    t = make_terms("fixed_price", [
        {"type": "fixed_fee", "total": 1000000},
        ms(("M1", 400000, "2026-02-28"), ("M2", 500000, "2026-05-31")),
        {"type": "holdback", "percent_bp": 1000, "amount": 100000},
    ], [co("CO-1", "2026-03-01", "2026-03-05", {"op": "remove_milestone", "id": "M2", "wip_fee": 120000})])
    te = terms_in_effect(t, "2026-03-05")
    assert te["fee"] == 500000 and list(te["milestones"]) == ["M1"]
    assert terms_in_effect(t, "2026-03-04")["fee"] == 1000000
    h = make_history(approvals=[{"milestone": "M1", "actual_date": "2026-02-20"}])
    led = simulate(t, h)
    assert events(led) == [
        ("2026-02-20", [M("M1", 400000)]),
        ("2026-03-05", [MA("descope_wip", 120000)]),
        ("2026-03-05", [MA("holdback_release", 100000)]),
    ]
    assert lines(led) == [
        ("2026-02", 400000, {"type": "milestone", "milestone": "M1"}),
        ("2026-03", 120000, {"type": "descope_wip", "change_order": "CO-1"}),
        ("2026-03", 100000, {"type": "holdback"}),
    ]
    assert sum(a for _, a, _ in lines(led)) == 500000 + 120000  # section 10


# ---------------------------------------------------------------------------
# Validation, purity, determinism
# ---------------------------------------------------------------------------

def test_malformed_terms_raise_value_error():
    good = _fp_basic()
    bad_shape = dict(good, shape="subscription")
    bad_clause = dict(good, clauses=good["clauses"] + [{"type": "mystery"}])
    bad_op = dict(good, change_orders=[co("CO-1", "2026-02-01", "2026-02-01", {"op": "teleport"})])
    bad_kind = dict(good, clauses=good["clauses"] + [{"type": "judgment", "id": "J", "kind": "vibes"}])
    for t in (bad_shape, bad_clause, bad_op, bad_kind):
        assert raises_value_error(lambda: simulate(t, make_history()))
        assert raises_value_error(lambda: terms_in_effect(t, "2026-01-01"))


def test_inputs_not_mutated_and_output_deterministic():
    t = _retainer("monthly_sum", judgments=[_discretionary()])
    h = _worked_example_history([{"judgment": "J3", "date": "2026-02-15", "granted": True}])
    t0, h0 = copy.deepcopy(t), copy.deepcopy(h)
    a = simulate(t, h)
    b = simulate(t, h)
    assert a == b
    assert t == t0 and h == h0


# ---------------------------------------------------------------------------
# Plain-script runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL %s: %s: %s" % (name, type(exc).__name__, exc))
    print("%d passed, %d failed" % (len(tests) - failed, failed))
    sys.exit(1 if failed else 0)
