"""H3: does the library compound or accumulate?

    .venv/bin/python experiments/h3_growth.py

No model calls. The library is rebuilt one unit at a time (invariants.library.UNITS: a shape's
core terms, an optional clause, or one kind of change). After each addition, every correct
month-end posting on the fixed test contracts goes through the gate; the certification rate is
the share that come back PASS. The order of additions is chosen on the dev contracts only.

Three orders are reported: most-needed-first (by how many dev postings need the unit), greedy
(the unit that raises the dev certification rate most), and 1,000 random orders. The tail beyond
today's library (the held-out variations and the hybrid shape, for which no rules exist) is
reported as an upper bound: the postings each would unlock if its rules were written and right.

Writes experiments/results/h3/h3_results.json and H3_TABLES.md.
"""
from __future__ import annotations

import collections
import json
import os
import random
import statistics
import sys

sys.path.insert(0, ".")
from core import io                                  # noqa: E402
from gate import gate as G                           # noqa: E402
from generator import reference as R                 # noqa: E402
from invariants.library import UNITS, Library        # noqa: E402

OUT = os.path.join("experiments", "results", "h3")
DATA = "data/v1"
LEVEL = "curated"
RANDOM_ORDERS = 1000
SEED = 20261128


def scalars(x) -> int:
    if isinstance(x, dict):
        return sum(scalars(v) for k, v in x.items() if k not in ("type", "op", "id", "name", "role_name"))
    if isinstance(x, list):
        return sum(scalars(v) for v in x)
    return 1


def load():
    """Every correct month-end posting, with the units it needs and the full library's verdict."""
    full = Library(level=LEVEL)
    acts, contracts = [], {}
    unit_fields = collections.defaultdict(list)
    for m in io.read_json(os.path.join(DATA, "manifest.json"))["contracts"]:
        cid = m["contract_id"]
        base = os.path.join(DATA, "contracts", cid)
        terms, history, ledger = (io.read_json(os.path.join(base, f)) for f in ("terms.json", "history.json", "ledger.json"))
        contracts[cid] = (terms, history, ledger, m)
        # values a reviewer confirms for each unit present in this contract
        for uid, (shape, clauses, ops, _) in UNITS.items():
            if shape != terms["shape"]:
                continue
            n = sum(scalars(c) for c in terms["clauses"] if c["type"] in clauses)
            n += sum(scalars(op) + 2 for co in terms.get("change_orders", []) for op in co["ops"] if op["op"] in ops)
            if n:
                unit_fields[uid].append(n)
        for as_of in R.month_points(ledger):
            action = R.billing_action(cid, ledger, as_of)
            v = G.check(terms, history, R.prior_ledger(ledger, as_of), action, library=full)
            acts.append({"contract_id": cid, "as_of": as_of, "partition": m["partition"], "status": m["library_status"],
                         "shape": m["shape"], "need": set(Library.required_units(terms, action)),
                         "full": v["result"], "reason": v["reason"],
                         "blockers": sorted((v.get("unknown") or {}).get("uncovered", [])),
                         "invariants": sorted({o["invariant"] for o in v["obligations"]})})
    return acts, contracts, unit_fields


def rate(acts, have) -> float:
    return sum(1 for a in acts if a["full"] == "PASS" and a["need"] <= have) / float(len(acts))


def contract_rate(acts, have) -> float:
    by = collections.defaultdict(list)
    for a in acts:
        by[a["contract_id"]].append(a["full"] == "PASS" and a["need"] <= have)
    return sum(all(v) for v in by.values()) / float(len(by))


def curve(acts, order):
    have, out = set(), [rate(acts, set())]
    for u in order:
        have.add(u)
        out.append(rate(acts, have))
    return out


def main():
    acts, contracts, unit_fields = load()
    dev = [a for a in acts if a["partition"] == "dev"]
    test = [a for a in acts if a["partition"] == "test"]
    units = list(UNITS)

    need_dev = collections.Counter(u for a in dev for u in a["need"])
    need_test = collections.Counter(u for a in test for u in a["need"])
    common_first = sorted(units, key=lambda u: (-need_dev[u], u))

    greedy, have = [], set()
    while len(greedy) < len(units):
        best = max((u for u in units if u not in have), key=lambda u: (rate(dev, have | {u}), need_dev[u], u))
        greedy.append(best)
        have.add(best)

    rng = random.Random(SEED)
    rand_curves = []
    for _ in range(RANDOM_ORDERS):
        o = units[:]
        rng.shuffle(o)
        rand_curves.append(curve(test, o))
    rand = [{"mean": statistics.mean(c[k] for c in rand_curves),
             "p10": sorted(c[k] for c in rand_curves)[int(0.10 * RANDOM_ORDERS)],
             "p90": sorted(c[k] for c in rand_curves)[int(0.90 * RANDOM_ORDERS)]} for k in range(len(units) + 1)]

    # check the bookkeeping against the real gate: rebuild the library at every step of the
    # most-needed-first order and put every test posting through it
    checked, have = 0, set()
    real_curve = []
    for step in range(len(units) + 1):
        if step:
            have.add(common_first[step - 1])
        lib = Library(level=LEVEL, coverage=set(have))
        ok = 0
        for a in test:
            terms, history, ledger, _ = contracts[a["contract_id"]]
            v = G.check(terms, history, R.prior_ledger(ledger, a["as_of"]),
                        R.billing_action(a["contract_id"], ledger, a["as_of"]), library=lib)
            ok += v["result"] == "PASS"
            checked += 1
        real_curve.append(ok / float(len(test)))
    book_curve = curve(test, common_first)
    assert all(abs(x - y) < 1e-12 for x, y in zip(real_curve, book_curve)), "bookkeeping disagrees with the gate"

    # rules attributable to each unit (approximate): rules seen on postings that need the unit
    # and never on same-shape postings that do not
    inv_by_unit = {}
    for u, (shape, _, _, _) in UNITS.items():
        with_u = set().union(*[set(a["invariants"]) for a in acts if a["shape"] == shape and a["full"] != "UNKNOWN" and u in a["need"]] or [set()])
        without = set().union(*[set(a["invariants"]) for a in acts if a["shape"] == shape and a["full"] != "UNKNOWN" and u not in a["need"]] or [set()])
        inv_by_unit[u] = sorted(with_u if u.endswith(".core") else with_u - without)

    steps, prev, have = [], rate(test, set()), set()
    dev_prev = rate(dev, set())
    for i, u in enumerate(common_first, 1):
        have.add(u)
        r, d = rate(test, have), rate(dev, have)
        steps.append({"step": i, "unit": u, "label": UNITS[u][3], "test_rate": r, "test_gain": r - prev,
                      "dev_rate": d, "dev_gain": d - dev_prev, "test_contract_rate": contract_rate(test, have),
                      "dev_postings_needing_it": need_dev[u], "test_postings_needing_it": need_test[u],
                      "values_to_confirm_per_contract": round(statistics.mean(unit_fields[u]), 1) if unit_fields[u] else None,
                      "rules": inv_by_unit[u]})
        prev, dev_prev = r, d

    # the tail: what today's library still cannot cover on the test set
    tail = collections.Counter()
    tail_contracts = collections.defaultdict(set)
    for a in test:
        if a["full"] == "UNKNOWN" and a["reason"] == "uncovered":
            key = " + ".join(b.split(" (CO-")[0] for b in a["blockers"])
            tail[key] += 1
            tail_contracts[key].add(a["contract_id"])
    tail_rows = [{"missing": k, "test_postings": v, "test_contracts": len(tail_contracts[k]),
                  "gain_if_written": v / float(len(test))} for k, v in tail.most_common()]

    # arm (b) for comparison: cost of one model-written spec per contract, from the H1 call log
    spec_cost = {}
    log = os.path.join("experiments", "results", "h1", "calls.jsonl")
    if os.path.exists(log):
        agg = collections.defaultdict(list)
        with open(log) as f:
            for line in f:
                r = json.loads(line)
                if r.get("text_source") == "template":
                    agg[r["model"]].append(r.get("cost_usd", 0.0))
        spec_cost = {m: {"calls": len(v), "mean_usd_per_contract": statistics.mean(v)} for m, v in agg.items()}

    half = len(units) // 2
    results = {
        "library_level": LEVEL, "units": len(units),
        "test": {"contracts": len({a["contract_id"] for a in test}), "postings": len(test),
                 "postings_in_library_contracts": sum(a["status"] == "in_library" for a in test)},
        "dev": {"contracts": len({a["contract_id"] for a in dev}), "postings": len(dev)},
        "most_needed_first": {"order": common_first, "steps": steps, "test_curve": book_curve,
                              "gate_runs_checked": checked},
        "greedy_on_dev": {"order": greedy, "test_curve": curve(test, greedy), "dev_curve": curve(dev, greedy)},
        "random_orders": {"n": RANDOM_ORDERS, "seed": SEED, "test_curve": rand},
        "final_test_rate": book_curve[-1], "final_test_contract_rate": contract_rate(test, set(units)),
        "gain_first_half_of_units": book_curve[half] - book_curve[0],
        "gain_second_half_of_units": book_curve[-1] - book_curve[half],
        "tail": tail_rows, "model_written_spec_cost": spec_cost,
    }
    io.write_json(os.path.join(OUT, "h3_results.json"), results)

    L = ["# H3: library growth\n",
         "Fixed test set: %d contracts, %d correct month-end postings (%d on contracts whose terms the finished library covers)."
         % (results["test"]["contracts"], len(test), results["test"]["postings_in_library_contracts"]),
         "Order chosen on the %d dev contracts. Library level: %s.\n" % (results["dev"]["contracts"], LEVEL),
         "## Units added most-needed-first\n",
         "| Step | Unit added | Dev postings needing it | Test certification rate | Gain | Test contracts fully certified | Values to confirm | Rules |",
         "|---|---|---|---|---|---|---|---|"]
    for s in steps:
        L.append("| %d | %s | %d | %.1f%% | %+.1f pts | %.0f%% | %s | %s |" % (
            s["step"], s["label"], s["dev_postings_needing_it"], 100 * s["test_rate"], 100 * s["test_gain"],
            100 * s["test_contract_rate"], s["values_to_confirm_per_contract"] if s["values_to_confirm_per_contract"] is not None else "n/a",
            ", ".join(s["rules"]) or "none of its own"))
    L += ["\n## The same growth in other orders (test certification rate after k units)\n",
          "| Units in library | Most needed first | Greedy on dev | Random orders: mean | Random: 10th to 90th percentile |", "|---|---|---|---|---|"]
    g = results["greedy_on_dev"]["test_curve"]
    for k in range(len(units) + 1):
        L.append("| %d | %.1f%% | %.1f%% | %.1f%% | %.1f%% to %.1f%% |" % (
            k, 100 * book_curve[k], 100 * g[k], 100 * rand[k]["mean"], 100 * rand[k]["p10"], 100 * rand[k]["p90"]))
    L += ["\n## The tail: what the finished library still cannot certify on the test set\n",
          "No rules exist for these. The gain is an upper bound: it assumes the rules were written and were right.\n",
          "| Missing from the library | Test postings blocked | Test contracts | Gain if written |", "|---|---|---|---|"]
    for t in tail_rows:
        L.append("| %s | %d | %d | %+.1f pts |" % (t["missing"], t["test_postings"], t["test_contracts"], 100 * t["gain_if_written"]))
    L += ["\n## For comparison: a model-written spec per contract (H1 arm b)\n", "| Model | Mean cost per contract |", "|---|---|"]
    for m in sorted(spec_cost):
        L.append("| %s | $%.2f |" % (m, spec_cost[m]["mean_usd_per_contract"]))
    io.write_text(os.path.join(OUT, "H3_TABLES.md"), "\n".join(L) + "\n")
    print("\n".join(L))
    print("\nchecked against the real gate: %d gate runs, curves identical" % checked)


if __name__ == "__main__":
    main()
