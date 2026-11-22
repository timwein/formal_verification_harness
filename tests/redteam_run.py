"""Score the gate on errors planted by an isolated author.

Reads data/v1/redteam/planted.jsonl (written by tests/redteam/plant.py, which was
authored in a separate model context that never saw the invariant library or the gate)
and reports, per error class, how many wrong actions the gate blocks, and how many
clean controls it wrongly blocks.

    .venv/bin/python tests/redteam_run.py [--data data/v1] [--show-misses]
"""
from __future__ import annotations

import collections
import json
import os
import sys

sys.path.insert(0, ".")
from core import io                             # noqa: E402
from gate import gate as G                      # noqa: E402
from generator import reference as R            # noqa: E402
from invariants.library import Library          # noqa: E402


def run(data="data/v1", level="curated"):
    library = Library(level=level)
    path = os.path.join(data, "redteam", "planted.jsonl")
    rows = [json.loads(line) for line in open(path) if line.strip()]
    cache = {}
    by_class = collections.defaultdict(collections.Counter)
    misses, alarms, invariants = [], [], collections.defaultdict(collections.Counter)
    for r in rows:
        cid = r["contract_id"]
        if cid not in cache:
            base = os.path.join(data, "contracts", cid)
            cache[cid] = tuple(io.read_json(os.path.join(base, f)) for f in ("terms.json", "history.json", "ledger.json"))
        terms, history, ledger = cache[cid]
        v = G.check(terms, history, R.prior_ledger(ledger, r["as_of"]), r["action"], library=library)
        outcome = v["result"] + ("" if v["result"] == "PASS" else ":" + str(v["reason"]))
        by_class[r["error_class"]][outcome] += 1
        for c in v["counterexamples"]:
            invariants[r["error_class"]][c["invariant"]] += 1
        if r["is_wrong"] and v["result"] == "PASS":
            misses.append({"plant_id": r["plant_id"], "contract_id": cid, "as_of": r["as_of"], "shape": r.get("shape"),
                           "error_class": r["error_class"], "description": r["description"]})
        if not r["is_wrong"] and v["result"] == "FAIL":
            alarms.append({"plant_id": r["plant_id"], "contract_id": cid, "as_of": r["as_of"],
                           "description": r["description"],
                           "gate_said": [c["invariant"] + ": " + c["text"] for c in v["counterexamples"][:3]]})
    table = []
    for cls in sorted(by_class):
        c = by_class[cls]
        n = sum(c.values())
        table.append({"error_class": cls, "n": n, "blocked": sum(v for k, v in c.items() if k.startswith("FAIL")),
                      "routed_to_human": sum(v for k, v in c.items() if k.startswith("UNKNOWN")),
                      "passed": c.get("PASS", 0), "outcomes": dict(c),
                      "invariants_fired": dict(invariants[cls].most_common(4))})
    return {"level": level, "n": len(rows), "table": table, "misses": misses, "false_alarms": alarms}


if __name__ == "__main__":
    data = sys.argv[sys.argv.index("--data") + 1] if "--data" in sys.argv else "data/v1"
    level = sys.argv[sys.argv.index("--level") + 1] if "--level" in sys.argv else "curated"
    out = run(data, level)
    print("library level:", level)
    print("%-36s %4s %8s %8s %7s   %s" % ("error class", "n", "blocked", "to human", "passed", "invariants that fired"))
    for t in out["table"]:
        print("%-36s %4d %8d %8d %7d   %s" % (t["error_class"], t["n"], t["blocked"], t["routed_to_human"], t["passed"],
                                               ", ".join("%s x%d" % kv for kv in t["invariants_fired"].items())))
    wrong = [t for t in out["table"] if t["error_class"] != "clean_control"]
    n = sum(t["n"] for t in wrong)
    print("\nwrong actions: %d   blocked: %d   routed to a person: %d   passed (missed): %d" % (
        n, sum(t["blocked"] for t in wrong), sum(t["routed_to_human"] for t in wrong), sum(t["passed"] for t in wrong)))
    print("clean controls wrongly blocked: %d" % len(out["false_alarms"]))
    if "--show-misses" in sys.argv:
        for m in out["misses"]:
            print("  MISS %s %s %s [%s] %s" % (m["plant_id"], m["contract_id"], m["as_of"], m["error_class"], m["description"]))
        for a in out["false_alarms"]:
            print("  ALARM %s %s %s %s\n        %s" % (a["plant_id"], a["contract_id"], a["as_of"], a["description"], " | ".join(a["gate_said"])[:400]))
    io.write_json("experiments/results/m2_redteam_%s.json" % level, out)
