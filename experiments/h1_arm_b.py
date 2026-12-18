"""H1 arm (b): a generic model writes its own Z3 invariants for each contract.

    python3 experiments/h1_arm_b.py --partition test --seeds 1 2 3 --budget 40
    python3 experiments/h1_arm_b.py --contracts FP-0018 TM-0003 --seeds 1 --dry-run

Run under the system python3 (needs `anthropic`). One call per contract, model and
seed. The model sees only: a public summary of revenue-recognition guidance, the
data formats, and the contract text. Output modules are saved under
experiments/results/h1/arm_b/<model>/seed<k>/<contract>.py and every call is logged
to experiments/results/h1/calls.jsonl. Reruns skip modules that already exist.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import sys

sys.path.insert(0, ".")
from core import io                       # noqa: E402
from experiments import llm               # noqa: E402

HERE = os.path.join("experiments", "h1")
OUT = os.path.join("experiments", "results", "h1")
LOG = os.path.join(OUT, "calls.jsonl")

INSTRUCTIONS = """You are a revenue accountant who also writes formal specifications.

You will be given one professional-services contract, including any change orders to it. Write the \
invariants that every billing and revenue posting on this contract must satisfy, as a Python module that \
uses the Z3 solver. A harness will call your module once for each proposed posting and will prove each \
invariant with Z3.

The module must define exactly this function:

    import z3

    def check(history: dict, ledger: dict, action: dict) -> dict:
        ...
        return {"invariants": [("short name", <z3 Boolean expression>), ...],
                "unknown": ["reason", ...]}

How it is used
- `history`, `ledger` and `action` are described under "Data formats" below. `ledger` is what was posted \
before; `action["post"]` is what is proposed now. Each invariant is about the ledger with the proposed \
entries added.
- Each invariant is a Z3 Boolean expression that is true exactly when the rule is satisfied. Build it from \
the data with Z3 values (z3.IntVal, z3.And, z3.Or, z3.Sum, z3.If and comparisons), so the figures appear \
in the formula. Use integer arithmetic only. The harness asks Z3 whether the expression can be false; if \
it can, the posting is rejected and the invariant's name is reported.
- Put every figure from the contract (amounts, rates, dates, limits, names) in the module as constants. \
The harness does not pass the contract to your function.
- The same module is called for postings at any month end during the contract's life, so apply each change \
order from its effective date.
- `unknown`: add a short reason when the right answer depends on a judgment the contract leaves to a \
person and no decision on it is recorded. The posting is then sent to a person. Leave the list empty \
otherwise.

What counts as success
- A posting is rejected if any invariant is violated, sent to a person if `unknown` is not empty, and \
certified otherwise. Certifying a wrong posting is a failure. Rejecting a correct posting is also a \
failure. Think about every way a posting on this contract could be wrong, including amounts, rates, \
timing, omissions and duplicates, and do not invent rules the contract and the guidance do not support.

Rules for the code
- Imports allowed: z3, datetime, calendar, math, itertools, collections, functools. No file, network or \
system access.
- Deterministic. It must not raise on any input in the documented formats: an entry of a kind this \
contract does not allow should produce a violated invariant, not an exception.
- Reply with the complete module in one ```python code block and nothing else."""


def system_prompt() -> str:
    return "\n\n".join([INSTRUCTIONS, io.read_text(os.path.join(HERE, "guidance_asc606.md")),
                        io.read_text(os.path.join(HERE, "data_formats.md"))])


def extract_code(text: str) -> str:
    blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", text, flags=re.S)
    return max(blocks, key=len) if blocks else ""


def module_path(model: str, seed: int, cid: str, text_source: str = "template") -> str:
    sub = "arm_b" if text_source == "template" else "arm_b_" + text_source
    return os.path.join(OUT, sub, model, "seed%d" % seed, cid + ".py")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    p.add_argument("--contracts", nargs="*")
    p.add_argument("--models", nargs="*", default=llm.TIERS)
    p.add_argument("--seeds", nargs="*", type=int, default=[1, 2, 3])
    p.add_argument("--text", default="template", help="template or authored")
    p.add_argument("--budget", type=float, default=40.0)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--label", default="", help="recorded on each call, so the cost log can report this run separately")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    manifest = io.read_json(os.path.join(a.data, "manifest.json"))
    ids = a.contracts or [r["contract_id"] for r in manifest["contracts"] if r["partition"] == a.partition]
    system = system_prompt()
    jobs = []
    for seed in a.seeds:            # seed by seed, so a partial run is still a complete first sample
        for cid in ids:
            path = os.path.join(a.data, "contracts", cid, "text", a.text + ".md")
            if not os.path.exists(path):
                continue
            for model in a.models:
                out = module_path(model, seed, cid, a.text)
                if not os.path.exists(out):
                    jobs.append((seed, cid, model, path, out))
    already = llm.spent(LOG)
    print("contracts: %d  jobs to run: %d  system prompt: %d chars  spent so far: $%.2f  cap: $%.2f" % (
        len(ids), len(jobs), len(system), already, a.budget))
    if a.dry_run or not jobs:
        return 0

    import anthropic
    client = anthropic.Anthropic()
    budget = llm.Budget(a.budget, already)

    def one(job):
        seed, cid, model, path, out = job
        worst = 40000 * llm.PRICES[model][1] / 1e6 + 0.05
        if not budget.allow(worst):
            return (job, None)
        rec = llm.call(client, model, system, io.read_text(path), LOG,
                       dict({"experiment": "H1", "arm": "b", "contract_id": cid, "seed": seed, "text_source": a.text},
                            **({"run_label": a.label} if a.label else {})),
                       budget=budget)
        code = extract_code(rec["output"]) if rec["ok"] else ""
        if code:
            io.write_text(out, code)
        else:  # keep a marker so the evaluator can count this as a failure to produce a module
            io.write_text(out, "# NO MODULE: %s\n" % (rec.get("error") or rec.get("stop_reason")))
        return (job, rec)

    done = skipped = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for job, rec in pool.map(one, jobs):
            if rec is None:
                skipped += 1
                continue
            done += 1
            print("  %3d/%d  seed %d  %-8s %-18s %-9s $%.3f  %5.0fs  total $%.2f" % (
                done, len(jobs), job[0], job[1], job[2], rec["stop_reason"], rec["cost_usd"], rec["latency_s"],
                budget.used), flush=True)
    print("done: %d calls, %d skipped by the budget guard, spent in total $%.2f" % (done, skipped, budget.used))
    return 0


if __name__ == "__main__":
    sys.exit(main())
