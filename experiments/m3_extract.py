"""Milestone 3: the extraction agent. Contract text in, structured terms out.

    python3 experiments/m3_extract.py --partition test --seeds 1 --limit-usd 12
    python3 experiments/m3_extract.py --contracts FP-0018 --text authored --dry-run

Run under the system python3 (needs `anthropic`). One call per contract, model and seed.
The model sees the format guide (extract/schema.md) and the contract text, nothing else.
Outputs: experiments/results/m3/extractions/<text>/<model>/seed<k>/<contract>.json, and
every call in experiments/results/m3/calls.jsonl.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys

sys.path.insert(0, ".")
from core import io                       # noqa: E402
from experiments import budget, llm       # noqa: E402

OUT = os.path.join("experiments", "results", "m3")

INSTRUCTIONS = """You are setting up a professional-services contract in a billing system. Read the \
contract documents you are given (a base agreement and, where there are any, its change orders) and \
record the commercial terms in the JSON format described below.

Be exact. Transcribe every amount, rate, date, number of hours and percentage from the text; do not round, \
estimate or compute values the documents do not state. Record each change order separately, with its own \
signed and effective dates, and do not fold its changes into the base terms. If the format asks for a value \
the documents do not give, use null."""


def system_prompt() -> str:
    return INSTRUCTIONS + "\n\n" + io.read_text(os.path.join("extract", "schema.md"))


def parse_json(text: str):
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, flags=re.S)
    cand = max(blocks, key=len) if blocks else text
    try:
        return json.loads(cand), None
    except Exception as exc:  # noqa: BLE001
        start, end = cand.find("{"), cand.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(cand[start:end + 1]), None
            except Exception as exc2:  # noqa: BLE001
                return None, str(exc2)[:200]
        return None, str(exc)[:200]


def out_path(text: str, model: str, seed: int, cid: str) -> str:
    return os.path.join(OUT, "extractions", text, model, "seed%d" % seed, cid + ".json")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    p.add_argument("--contracts", nargs="*")
    p.add_argument("--models", nargs="*", default=llm.TIERS)
    p.add_argument("--seeds", nargs="*", type=int, default=[1])
    p.add_argument("--text", default="template")
    p.add_argument("--limit-usd", type=float, default=None, help="stop this run after spending this much")
    p.add_argument("--workers", type=int, default=9)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    manifest = io.read_json(os.path.join(a.data, "manifest.json"))
    ids = a.contracts or [r["contract_id"] for r in manifest["contracts"] if a.partition in ("all", r["partition"])]
    system = system_prompt()
    jobs = []
    for seed in a.seeds:
        for cid in ids:
            src = os.path.join(a.data, "contracts", cid, "text", a.text + ".md")
            if os.path.exists(src):
                jobs += [(seed, cid, m, src) for m in a.models if not os.path.exists(out_path(a.text, m, seed, cid))]
    guard = budget.budget(a.limit_usd)
    print("contracts: %d  jobs: %d  spent on new experiments: $%.2f  this run stops at: $%.2f" % (
        len(ids), len(jobs), guard.used, guard.cap))
    if a.dry_run or not jobs:
        return 0
    import anthropic
    client = anthropic.Anthropic()

    def one(job):
        seed, cid, model, src = job
        if not guard.allow(20000 * llm.PRICES[model][1] / 1e6):
            return job, None
        rec = llm.call(client, model, system, io.read_text(src), budget.LOGS["m3"],
                       {"experiment": "M3", "arm": "extract", "contract_id": cid, "seed": seed, "text_source": a.text},
                       max_tokens=20000, budget=guard)
        terms, err = parse_json(rec["output"]) if rec["ok"] else (None, rec.get("error") or rec.get("stop_reason"))
        io.write_json(out_path(a.text, model, seed, cid), {"terms": terms, "parse_error": err, "stop_reason": rec["stop_reason"]})
        return job, rec

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for job, rec in pool.map(one, jobs):
            if rec is None:
                continue
            done += 1
            if done % 10 == 0 or done == len(jobs):
                print("  %d/%d  total on new experiments $%.2f" % (done, len(jobs), guard.used), flush=True)
    print("done: %d calls; new-experiment spend $%.2f of $%.0f" % (done, guard.used, budget.NEW_CAP_USD))
    return 0


if __name__ == "__main__":
    sys.exit(main())
