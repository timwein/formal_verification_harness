"""Put the proposing agent's postings in front of the language-model judge.

    python3 experiments/m4_judge.py --seeds 1 --limit-usd 12

Run under the system python3. Writes experiments/results/runs/m4_judge.jsonl, one row per
(proposal, judge model): verdict, the judge's stated probability that the posting is correct,
and its reason. experiments/m4_score.py merges these into the proposal results; H5 uses them.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import sys
import threading

sys.path.insert(0, ".")
from core import io                                  # noqa: E402
from experiments import budget, judge as J, llm      # noqa: E402

RUNS = os.path.join("experiments", "results", "runs")
OUT = os.path.join(RUNS, "m4_judge.jsonl")
TASKS = os.path.join("experiments", "results", "h1", "tasks", "test")
_LOCK = threading.Lock()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", nargs="*", type=int, default=[1])
    p.add_argument("--judges", nargs="*", default=llm.TIERS)
    p.add_argument("--limit-usd", type=float, default=12.0)
    p.add_argument("--workers", type=int, default=9)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    done = set()
    if os.path.exists(OUT):
        with open(OUT) as f:
            done = {(r["proposal_path"], r["judge_model"]) for r in map(json.loads, filter(str.strip, f))}
    bundles, jobs = {}, []
    for path in sorted(glob.glob(os.path.join(RUNS, "propose", "*", "seed*", "*.json"))):
        parts = path.split(os.sep)
        seed = int(parts[-2][4:])
        cid, as_of = parts[-1][:-5].split("@")
        if seed not in a.seeds or not os.path.exists(os.path.join(TASKS, cid + ".json")):
            continue
        if cid not in bundles:
            bundles[cid] = io.read_json(os.path.join(TASKS, cid + ".json"))
        ref = next(t for t in bundles[cid]["tasks"] if t["error_class"] == "clean_reference" and t["as_of"] == as_of)
        action = io.read_json(path)
        for jm in a.judges:
            if (path, jm) not in done:
                jobs.append((path, cid, as_of, ref, action, jm, seed))
    guard = budget.budget(a.limit_usd)
    print("judgments to make: %d  spent since H1: $%.2f  this run stops at $%.2f" % (len(jobs), guard.used, guard.cap))
    if a.dry_run or not jobs:
        return 0
    import anthropic
    client = anthropic.Anthropic()
    system = J.system_prompt()
    texts = {}

    def one(job):
        path, cid, as_of, ref, action, jm, seed = job
        if cid not in texts:
            texts[cid] = io.read_text(os.path.join("data/v1", "contracts", cid, "text", "template.md"))
        if "post" not in action:
            row = {"verdict": "ERROR", "p_correct": None, "reason": "no usable posting", "cost_usd": 0.0}
        else:
            if not guard.allow(0.08 if "opus" in jm else 0.04):
                return None
            try:
                row = J.judge(client, jm, system, texts[cid], ref["history"], ref["ledger"], dict(action, as_of=as_of),
                              {"experiment": "M4", "arm": "judge", "contract_id": cid, "as_of": as_of, "seed": seed,
                               "proposal": path}, guard)
            except (TypeError, ValueError, AttributeError, KeyError) as exc:
                row = {"verdict": "ERROR", "p_correct": None, "reason": "unreadable posting: %s" % type(exc).__name__, "cost_usd": 0.0}
            if str(row.get("reason", "")).startswith("connection:"):
                return None       # never answered: leave it for a rerun
        out = {"proposal_path": path, "judge_model": jm, "verdict": row["verdict"], "p_correct": row["p_correct"],
               "reason": row["reason"], "cost_usd": row["cost_usd"]}
        with _LOCK:
            with open(OUT, "a") as f:
                f.write(json.dumps(out) + "\n")
        return out

    n = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for row in pool.map(one, jobs):
            if row is not None:
                n += 1
                if n % 40 == 0 or n == len(jobs):
                    print("  %d/%d  spend since H1 $%.2f" % (n, len(jobs), guard.used), flush=True)
    print("done: %d judgments; spend since H1 $%.2f" % (n, guard.used))
    return 0


if __name__ == "__main__":
    sys.exit(main())
