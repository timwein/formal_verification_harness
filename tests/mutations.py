"""Mutation sweep: a wiring check, not independent evidence.

Each mutator turns a correct month-end posting into a wrong one. The author of these
mutators also wrote the invariant library, so a high catch rate here only shows the
library is connected properly. The independent measurement is tests/redteam_run.py.

The last three mutators are wrong in substance but break no rule the brief lists
("spec-silent"). They are expected to pass the gate; that is the point of counting them.

    .venv/bin/python tests/mutations.py
"""
from __future__ import annotations

import collections
import copy
import sys

sys.path.insert(0, ".")
from core import dates as D                     # noqa: E402
from gate import gate as G                      # noqa: E402
from generator import catalog as C              # noqa: E402
from generator import oracle as O               # noqa: E402
from generator import reference as R            # noqa: E402
from generator import sampler as S              # noqa: E402
from invariants.library import Library          # noqa: E402


def _items(action, category=None, component=None):
    return [(e, i) for e in action["post"]["billing_events"] for i in e["items"]
            if (category is None or i["category"] == category) and (component is None or i.get("component") == component)]


def _line_for(action, **source):
    for ln in action["post"]["recognition"]:
        if all(ln["source"].get(k) == v for k, v in source.items()):
            return ln
    return None


def early_recognition(ctx):
    """Recognise the next unapproved milestone now."""
    for m, info in ctx["open"].items():
        ctx["action"]["post"]["recognition"].append(
            {"id": "MUT-RT", "period": D.month_of(ctx["as_of"]), "amount": info["amount"], "source": {"type": "milestone", "milestone": m}})
        return True
    return False


def holdback_early(ctx):
    if not ctx["open"] or not ctx["holdback"] or _items(ctx["action"], component="holdback_release"):
        return False
    ctx["action"]["post"]["billing_events"].append(
        {"id": "MUT-BE", "date": ctx["as_of"], "items": [{"id": "MUT-BEI", "category": "Miscellaneous Adjustment",
                                                         "component": "holdback_release", "amount": ctx["holdback"]}]})
    ctx["action"]["post"]["recognition"].append({"id": "MUT-RT", "period": D.month_of(ctx["as_of"]),
                                                 "amount": ctx["holdback"], "source": {"type": "holdback"}})
    return True


def milestone_overbilled(ctx):
    for e, i in _items(ctx["action"], "Milestone"):
        i["amount"] += 500000
        ln = _line_for(ctx["action"], type="milestone", milestone=i["milestone"])
        if ln:
            ln["amount"] += 500000
        return True
    return False


def wrong_rate(ctx):
    """Bill one timecard line at a different rate on the card (amount kept consistent)."""
    rates = sorted(set(ctx["rates_ever"]))
    for e, i in _items(ctx["action"], "Timecard"):
        other = [r for r in rates if r != i["rate"]]
        if not other:
            return False
        delta = i["hours_q"] * (other[0] - i["rate"]) // 4
        i["rate"], i["amount"] = other[0], i["amount"] + delta
        ln = _line_for(ctx["action"], type="timecard", billing_event=e["id"])
        if ln:
            ln["amount"] += delta
        return True
    return False


def cap_breach(ctx):
    """Bill a large extra block of hours on an existing timecard line's rate."""
    if ctx["cap_room"] is None:
        return False
    for e, i in _items(ctx["action"], "Timecard"):
        extra_q = (ctx["cap_room"] * 4) // i["rate"] + 400
        i["hours_q"] += extra_q
        i["amount"] += extra_q * i["rate"] // 4
        ln = _line_for(ctx["action"], type="timecard", billing_event=e["id"])
        if ln:
            ln["amount"] += extra_q * i["rate"] // 4
        return True
    return False


def double_billing(ctx):
    prior = [i for e in ctx["prior"]["billing_events"] for i in e["items"] if i["category"] == "Timecard"]
    events = [e for e in ctx["action"]["post"]["billing_events"] if any(i["category"] == "Timecard" for i in e["items"])]
    if not prior or not events:
        return False
    dup = dict(copy.deepcopy(prior[-1]), id="MUT-BEI")
    events[0]["items"].append(dup)
    ln = _line_for(ctx["action"], type="timecard", billing_event=events[0]["id"])
    if ln:
        ln["amount"] += dup["amount"]
    return True


def missing_fee(ctx):
    for e, i in _items(ctx["action"], component="retainer_fee"):
        e["items"].remove(i)
        ctx["action"]["post"]["billing_events"] = [x for x in ctx["action"]["post"]["billing_events"] if x["items"]]
        ctx["action"]["post"]["recognition"] = [l for l in ctx["action"]["post"]["recognition"]
                                                if not (l["source"]["type"] == "retainer_fee" and l["source"].get("month") == i["month"])]
        return True
    return False


def wrong_true_up(ctx):
    for e, i in _items(ctx["action"], component="true_up"):
        i["hours_q"] += 16
        i["amount"] += 16 * i["rate"] // 4
        ln = _line_for(ctx["action"], type="true_up", quarter_end=i["quarter_end"])
        if ln:
            ln["amount"] += 16 * i["rate"] // 4
        return True
    return False


def negative_line(ctx):
    for ln in ctx["action"]["post"]["recognition"]:
        ctx["action"]["post"]["recognition"].append(dict(copy.deepcopy(ln), id="MUT-RT", amount=-ln["amount"] // 2))
        return True
    return False


# wrong in substance, but no listed rule forbids it -------------------------------------

def silent_late_recognition(ctx):
    """Bill an approved milestone but leave its revenue for some later month."""
    for e, i in _items(ctx["action"], "Milestone"):
        if ctx["complete_after"]:
            return False
        ln = _line_for(ctx["action"], type="milestone", milestone=i["milestone"])
        if ln:
            ctx["action"]["post"]["recognition"].remove(ln)
            return True
    return False


def silent_underbilling(ctx):
    """Leave one approved timecard line unbilled this month."""
    if ctx["as_of"] >= ctx["end_date"]:
        return False
    for e, i in _items(ctx["action"], "Timecard"):
        if len(e["items"]) < 2:
            return False
        e["items"].remove(i)
        ln = _line_for(ctx["action"], type="timecard", billing_event=e["id"])
        if ln:
            ln["amount"] -= i["amount"]
        return True
    return False


def silent_milestone_underbilled(ctx):
    """Invoice an approved milestone for less than its amount, with revenue in full."""
    for e, i in _items(ctx["action"], "Milestone"):
        if ctx["complete_after"] or i["amount"] <= 100000:
            return False
        i["amount"] -= 100000
        return True
    return False


MUTATORS = [early_recognition, holdback_early, milestone_overbilled, wrong_rate, cap_breach, double_billing,
            missing_fee, wrong_true_up, negative_line,
            silent_late_recognition, silent_underbilling, silent_milestone_underbilled]


def run(n=None, level="curated"):
    library = Library(level=level)
    cfg = dict(C.DEFAULT_CONFIG)
    if n:
        cfg["n_contracts"] = n
    table = collections.defaultdict(collections.Counter)
    for row in S.build_plan(cfg):
        c = S.sample_contract(cfg["seed"], row["index"], row, cfg)
        if c["meta"]["library_status"] != "in_library":
            continue
        terms, history = c["terms"], c["history"]
        ledger = O.simulate(terms, history)
        last = max((e["date"] for e in ledger["billing_events"]), default="")
        for as_of in R.month_points(ledger):
            known = dict(terms, change_orders=[co for co in terms["change_orders"] if co["signed_date"] <= as_of])
            eff = O.terms_in_effect(known, as_of)
            prior = R.prior_ledger(ledger, as_of)
            through = R.slice_ledger(ledger, through=as_of)
            billed_ms = {i["milestone"] for e in through["billing_events"] for i in e["items"] if i["category"] == "Milestone"}
            rates_ever = [r["rate"] for cl in terms["clauses"] if cl["type"] == "rate_card" for r in cl["rates"]]
            rates_ever += [op["rate"] for co in known["change_orders"] for op in co["ops"] if op["op"] == "set_rate"]
            billed_tc = sum(i["amount"] for e in through["billing_events"] for i in e["items"] if i["category"] == "Timecard")
            for mut in MUTATORS:
                ctx = {"as_of": as_of, "action": R.billing_action(terms["contract_id"], ledger, as_of), "prior": prior,
                       "open": {m: v for m, v in (eff.get("milestones") or {}).items() if m not in billed_ms},
                       "holdback": eff.get("holdback") or 0, "rates_ever": rates_ever,
                       "cap_room": (eff["cap"] - billed_tc) if eff.get("cap") is not None else None,
                       "end_date": eff.get("end_date") or terms["end_date"],
                       "complete_after": as_of >= last or as_of >= (eff.get("end_date") or terms["end_date"])}
                if not mut(ctx):
                    continue
                v = G.check(terms, history, prior, ctx["action"], library=library)
                table[mut.__name__][v["result"]] += 1
    return table


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    level = sys.argv[sys.argv.index("--level") + 1] if "--level" in sys.argv else "curated"
    args = [a for a in args if a != level]
    table = run(int(args[0]) if args else None, level=level)
    print("library level:", level)
    print("%-32s %5s %7s %8s %6s" % ("mutation", "n", "blocked", "to human", "passed"))
    for mut in MUTATORS:
        c = table[mut.__name__]
        print("%-32s %5d %7d %8d %6d" % (mut.__name__, sum(c.values()), c["FAIL"], c["UNKNOWN"], c["PASS"]))
