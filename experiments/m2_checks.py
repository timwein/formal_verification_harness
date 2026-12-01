"""Run every milestone-2 check and write one results file.

    .venv/bin/python experiments/m2_checks.py

Output: experiments/results/m2_checks.json
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "tests")
from core import io                                  # noqa: E402
from invariants import smt                           # noqa: E402
from invariants.library import Library               # noqa: E402
import differential                                  # noqa: E402
import forward_differential                          # noqa: E402


def script(path):
    p = subprocess.run([sys.executable, path], capture_output=True, text=True)
    last = [line for line in p.stdout.strip().splitlines() if "passed" in line]
    return {"exit_code": p.returncode, "summary": last[-1] if last else p.stdout.strip()[-300:]}


LEVELS = ("brief", "curated", "exact")


def main():
    import redteam_run
    out = {"python": platform.python_version(), "z3": smt.Z3_VERSION,
           "libraries": {lv: Library(level=lv).describe() for lv in LEVELS}}
    if os.path.exists("data/v1/manifest.json"):
        out["dataset_sha256"] = io.read_json("data/v1/manifest.json")["dataset_sha256"]
    out["simulator_tests"] = script("tests/test_oracle.py")
    out["hand_built_gate_cases"] = script("tests/test_gate_cases.py")
    out["contract_reader"] = script("tests/test_reader.py")
    ok = all(out[k]["exit_code"] == 0 for k in ("simulator_tests", "hand_built_gate_cases", "contract_reader"))
    for k in ("simulator_tests", "hand_built_gate_cases", "contract_reader"):
        print("%-24s %s" % (k, out[k]["summary"]))
    out["ledger_differential"], out["forward_differential"], out["planted_errors"] = {}, {}, {}
    for lv in LEVELS:
        d = differential.run(level=lv)
        out["ledger_differential"][lv] = {"contracts": d["contracts"], "reference_actions": sum(d["tally"].values()),
                                          "by_library_status": {k: dict(v) for k, v in d["by_status"].items()},
                                          "disagreements": len(d["fails"]), "seconds": round(d["seconds"], 1)}
        ok = ok and not d["fails"]
        print("%-24s %-8s %d reference actions, %d disagreements" % ("ledger_differential", lv, sum(d["tally"].values()), len(d["fails"])))
    for lv in ("curated", "exact"):
        if smt.HAVE_Z3:
            tally, problems, secs = forward_differential.run(level=lv)
            out["forward_differential"][lv] = {"tally": dict(tally), "disagreements": len(problems), "seconds": round(secs, 1)}
            ok = ok and not problems
            print("%-24s %-8s %d actions, %d disagreements" % ("forward_differential", lv, sum(tally.values()), len(problems)))
        else:
            out["forward_differential"][lv] = {"skipped": "Z3 is not installed"}
    if os.path.exists("data/v1/redteam/planted.jsonl"):
        for lv in LEVELS:
            r = redteam_run.run(level=lv)
            io.write_json("experiments/results/m2_redteam_%s.json" % lv, r)
            wrong = [t for t in r["table"] if t["error_class"] != "clean_control"]
            row = {"wrong": sum(t["n"] for t in wrong), "blocked": sum(t["blocked"] for t in wrong),
                   "routed_to_human": sum(t["routed_to_human"] for t in wrong), "missed": sum(t["passed"] for t in wrong),
                   "controls": sum(t["n"] for t in r["table"] if t["error_class"] == "clean_control"),
                   "controls_wrongly_blocked": len(r["false_alarms"])}
            out["planted_errors"][lv] = row
            print("%-24s %-8s %s" % ("planted_errors", lv, row))
    io.write_json("experiments/results/m2_checks.json", out)
    print("wrote experiments/results/m2_checks.json")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
