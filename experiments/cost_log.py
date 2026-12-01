"""One cost table for every model call the harness has logged.   python3 experiments/cost_log.py

Reads every call log and writes experiments/results/cost_log_all.json and COST_LOG.md. Costs are
computed from the token usage each response reported; a reply lost in transit is billed by the
API but not logged, so the account's own figure can be slightly higher.
"""
from __future__ import annotations

import collections
import json
import os
import sys

sys.path.insert(0, ".")
from core import io                         # noqa: E402
from experiments import budget              # noqa: E402

R = os.path.join("experiments", "results")
LOGS = [("Model-written contract text", os.path.join("data", "v1", "logs", "author_calls.jsonl")),
        ("H1 and H2", os.path.join(R, "h1", "calls.jsonl")),
        ("Extraction (milestone 3)", budget.LOGS["m3"]),
        ("Extraction and proposing agent, forked session", budget.LOGS["runs"]),
        ("Language-model judge", budget.LOGS["judge"]),
        ("Adversarial agent (H4)", budget.LOGS["h4"]),
        ("Real contracts", budget.LOGS["real"]),
        ("Contracts read in the demo page's workbench", budget.LOGS["workbench"])]
WHAT = {("M3", "extract"): "Extraction agent", ("M4", "propose"): "Proposing agent", ("M4", "judge"): "Judge on the proposing agent's postings",
        ("H1", "c"): "H1 arm (c): judge with no solver", ("H1", "b"): "H1 arm (b): model-written rules",
        ("H4", "judge_gate"): "H4: the judge acting as a gate"}


def main():
    rows = collections.OrderedDict()
    for group, path in LOGS:
        if not os.path.exists(path):
            continue
        with open(path) as f:
            for line in filter(str.strip, f):
                r = json.loads(line)
                exp, arm = r.get("experiment"), r.get("arm")
                what = WHAT.get((exp, arm)) or ("H4: adversary against %s" % arm if exp == "H4" else group)
                key = (what, r.get("model") or "")
                d = rows.setdefault(key, {"item": what, "model": key[1], "calls": 0, "failed_calls": 0, "cost_usd": 0.0,
                                          "input_tokens": 0, "output_tokens": 0, "since_h1": group not in ("Model-written contract text", "H1 and H2")})
                d["calls"] += 1
                d["failed_calls"] += 0 if r.get("ok", True) else 1
                d["cost_usd"] += r.get("cost_usd") or 0.0
                u = r.get("usage") or {}
                d["input_tokens"] += (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                d["output_tokens"] += u.get("output_tokens") or 0
    out = list(rows.values())
    since = sum(r["cost_usd"] for r in out if r["since_h1"])
    total = sum(r["cost_usd"] for r in out)
    res = {"rows": out, "total_usd": total, "since_h1_usd": since, "cap_since_h1_usd": budget.NEW_CAP_USD,
           "note": "Two caps were approved for the work after H1: $120 in the main session and $75 in the forked session, which the user then stopped. "
                   "On 1 Dec 2026 the main cap was raised to $190 for more judge seeds, a stronger adversary and the real contracts."}
    io.write_json(os.path.join(R, "cost_log_all.json"), res)
    by_item = collections.OrderedDict()
    for r in out:
        d = by_item.setdefault(r["item"], {"calls": 0, "failed": 0, "cost": 0.0, "since": r["since_h1"]})
        d["calls"] += r["calls"]
        d["failed"] += r["failed_calls"]
        d["cost"] += r["cost_usd"]
    L = ["# Cost log\n", "| Item | Calls | Of which failed | Cost |", "|---|---|---|---|"]
    for k, d in by_item.items():
        L.append("| %s | %d | %d | $%.2f |" % (k, d["calls"], d["failed"], d["cost"]))
    L += ["| **Total since H1 (cap $%.0f)** | | | **$%.2f** |" % (budget.NEW_CAP_USD, since), "| **Total, everything** | | | **$%.2f** |" % total,
          "\n## By model\n", "| Item | Model | Calls | Cost |", "|---|---|---|---|"]
    for r in out:
        L.append("| %s | %s | %d | $%.2f |" % (r["item"], r["model"], r["calls"], r["cost_usd"]))
    io.write_text(os.path.join(R, "COST_LOG.md"), "\n".join(L) + "\n")
    print("\n".join(L[:len(by_item) + 5]))


if __name__ == "__main__":
    main()
