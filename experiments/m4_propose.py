"""Milestone 4: run the proposing agent on month-end decision points.

    python3 experiments/m4_propose.py --points-per-contract 3 --seeds 1

Run under the system python3. Decision points are month ends on the in-library test
contracts (the task bundles from experiments/h1_tasks.py supply the records and ledger).
Proposals go to experiments/results/runs/propose/<model>/seed<k>/<contract>@<as_of>.json.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import os
import sys

sys.path.insert(0, ".")
from agent import proposer                # noqa: E402
from core import io                       # noqa: E402
from experiments import budget as shared_budget, llm     # noqa: E402

OUT = os.path.join("experiments", "results", "runs")
LOG = os.path.join(OUT, "calls.jsonl")
TASKS = os.path.join("experiments", "results", "h1", "tasks")


def points(partition, per_contract):
    """Evenly spaced month ends with something due, on in-library contracts."""
    out = []
    for path in sorted(glob.glob(os.path.join(TASKS, partition, "*.json"))):
        b = io.read_json(path)
        if b["library_status"] != "in_library":
            continue
        refs = [t for t in b["tasks"] if t["error_class"] == "clean_reference"]
        n = len(refs)
        picks = sorted({min(n - 1, int(round((i + 0.5) * n / per_contract - 0.5))) for i in range(per_contract)})
        for i in picks:
            out.append((b["contract_id"], refs[i]["as_of"], refs[i]))
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    p.add_argument("--points-per-contract", type=int, default=3)
    p.add_argument("--models", nargs="*", default=llm.TIERS)
    p.add_argument("--seeds", nargs="*", type=int, default=[1])
    p.add_argument("--contracts", nargs="*")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--limit-usd", type=float, default=20.0, help="stop this run after spending this much")
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    pts = points(a.partition, a.points_per_contract)
    if a.contracts:
        pts = [x for x in pts if x[0] in set(a.contracts)]
    if a.limit:
        pts = pts[:a.limit]
    system = proposer.system_prompt()
    jobs = []
    for seed in a.seeds:
        for cid, as_of, task in pts:
            for model in a.models:
                out = os.path.join(OUT, "propose", model, "seed%d" % seed, "%s@%s.json" % (cid, as_of))
                if not os.path.exists(out):
                    jobs.append((seed, cid, as_of, task, model, out))
    budget = shared_budget.budget(a.limit_usd)
    print("decision points: %d  jobs: %d  spent since H1 (both sessions): $%.2f  this run stops at $%.2f" % (len(pts), len(jobs), budget.used, budget.cap))
    if a.dry_run or not jobs:
        return 0
    import anthropic
    client = anthropic.Anthropic()

    def one(job):
        seed, cid, as_of, task, model, out = job
        if not budget.allow(0.6 if "opus" in model else 0.3):
            return job, None
        base = os.path.join(a.data, "contracts", cid)
        user = proposer.user_prompt(io.read_text(os.path.join(base, "text", "template.md")),
                                    io.read_json(os.path.join(base, "terms.json")), task["history"], task["ledger"], as_of)
        rec = llm.call(client, model, system, user, LOG,
                       {"experiment": "M4", "arm": "propose", "contract_id": cid, "as_of": as_of, "seed": seed}, budget=budget)
        action, why = proposer.parse(rec["output"], as_of) if rec["ok"] else (None, rec.get("error") or rec.get("stop_reason"))
        io.write_json(out, action if action is not None else {"error": why})
        return job, rec

    done = skipped = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for job, rec in pool.map(one, jobs):
            if rec is None:
                skipped += 1
                continue
            done += 1
            if done % 15 == 0 or done == len(jobs):
                print("  %3d/%d  total $%.2f" % (done, len(jobs), budget.used), flush=True)
    print("done: %d calls, %d skipped by the budget guard, spent since H1 (both sessions) $%.2f" % (done, skipped, budget.used))
    return 0


if __name__ == "__main__":
    sys.exit(main())
