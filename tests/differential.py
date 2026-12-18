"""Differential test: the ledger simulator's own postings must pass the gate.

For every in-library contract and every month with activity, the reference action
(what the simulator says is correct) is put through the gate. A FAIL here is a
disagreement between two independently written readings of docs/SEMANTICS.md.

    .venv/bin/python tests/differential.py [n_contracts] [--verbose]
"""
from __future__ import annotations

import collections
import sys
import time

sys.path.insert(0, ".")
from gate import gate as G                      # noqa: E402
from generator import catalog as C              # noqa: E402
from generator import oracle as O               # noqa: E402
from generator import reference as R            # noqa: E402
from generator import sampler as S              # noqa: E402
from invariants.library import Library          # noqa: E402


def run(n=None, verbose=False, engine="auto", level="curated"):
    cfg = dict(C.DEFAULT_CONFIG)
    if n:
        cfg["n_contracts"] = n
    plan = S.build_plan(cfg)
    library = Library(level=level)
    tally = collections.Counter()
    by_status = collections.defaultdict(collections.Counter)
    fails = []
    t0 = time.time()
    for row in plan:
        c = S.sample_contract(cfg["seed"], row["index"], row, cfg)
        terms, history, meta = c["terms"], c["history"], c["meta"]
        ledger = O.simulate(terms, history)
        for as_of in R.month_points(ledger):
            action = R.billing_action(terms["contract_id"], ledger, as_of)
            v = G.check(terms, history, R.prior_ledger(ledger, as_of), action, engine=engine, library=library)
            key = v["result"] + ("" if v["result"] == "PASS" else ":" + str(v["reason"]))
            tally[key] += 1
            by_status[meta["library_status"]][key] += 1
            if v["result"] == "FAIL":
                fails.append((terms["contract_id"], as_of, meta["features"], v["counterexamples"][:2]))
            if verbose and v["result"] != "PASS":
                print(terms["contract_id"], as_of, G.render(v)[:400])
    return {"tally": tally, "by_status": by_status, "fails": fails, "seconds": time.time() - t0, "contracts": len(plan)}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    level = sys.argv[sys.argv.index("--level") + 1] if "--level" in sys.argv else "curated"
    args = [a for a in args if a != level]
    out = run(int(args[0]) if args else None, "--verbose" in sys.argv, level=level)
    print("library level:", level)
    print("contracts: %d   reference actions: %d   %.1fs" % (out["contracts"], sum(out["tally"].values()), out["seconds"]))
    for status in sorted(out["by_status"]):
        print("  %-20s %s" % (status, dict(out["by_status"][status])))
    print("disagreements (reference action FAILED the gate): %d" % len(out["fails"]))
    for cid, as_of, feats, ces in out["fails"][:25]:
        print(" ", cid, as_of, ",".join(feats))
        for ce in ces:
            print("     [%s] %s" % (ce["invariant"], ce["text"][:260]))
    sys.exit(1 if out["fails"] else 0)
