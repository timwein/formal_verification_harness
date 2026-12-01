"""Saved readings of the demo page's example contracts.     .venv/bin/python experiments/workbench_samples.py

The public page has no language model, so for its sample contracts it shows readings made
earlier. The long-form samples already have readings from the extraction experiment. The three
example contracts do not: this script reads each of them once per model with the workbench's own
reader (extract/api.py, which uses the prompt in extract/agent.py), and saves what came back.

    --models ...      default: the three the workbench offers
    --limit-usd 1     stop after spending this much (the shared cap in experiments/budget.py also applies)
    --force           read again even if a saved reading matches the current text
    --dry-run         say what would be read, and stop

Writes experiments/results/workbench/samples/<sample>/<model>.json. Calls are logged in full in
experiments/results/workbench/calls.jsonl: these texts are synthetic. Then run ui/build_data.py.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "ui")
from core import io                       # noqa: E402
from experiments import budget, llm       # noqa: E402
from extract import agent                 # noqa: E402
from extract import api as X              # noqa: E402
import build_data as B                    # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--models", nargs="*", default=[m["id"] for m in X.MODELS])
    p.add_argument("--limit-usd", type=float, default=1.0)
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    jobs = []
    for s in B.demo_samples():
        for m in a.models:
            path = os.path.join(B.SAMPLE_READINGS, s["id"], m + ".json")
            saved = B.load(path)
            if a.force or not saved or saved.get("text_sha256") != io.sha256(s["text"]):
                jobs.append((s, m, path))
    guard = budget.budget(a.limit_usd)
    print("to read: %s  spent on new experiments: $%.2f  this run stops at: $%.2f" % (
        [(s["id"], m) for s, m, _ in jobs], guard.used, guard.cap))
    if a.dry_run or not jobs:
        return 0
    import anthropic
    client = anthropic.Anthropic()

    def call(model, text, meta, g):       # as the workbench calls the model, but logged in full
        return llm.call(client, model, agent.system_prompt(), text, budget.LOGS["workbench"], dict(meta, arm="sample"),
                        max_tokens=X.MAX_OUTPUT_TOKENS, tries=3, timeout=240.0, budget=g)

    for s, m, path in jobs:
        out = X.read({"text": s["text"], "model": m}, call=call, guard=guard)
        if not out["ok"]:
            print("  %s %s: NOT SAVED: %s" % (s["id"], m, out["error"]))
            continue
        io.write_json(path, {"sample": s["id"], "model": m, "text_sha256": io.sha256(s["text"]), "terms": out["terms"], "reading": out["reading"]})
        same = {k: v for k, v in s["terms"].items() if k != "contract_id"} == out["terms"]
        print("  %s %s: %.1fs $%.4f, %d open findings, %s" % (s["id"], m, out["reading"]["latency_s"], out["reading"]["cost_usd"], out["check"]["open"],
                                                             "the example's terms exactly" if same else "DIFFERS from the example's terms"))
    print("spent on new experiments: $%.2f of $%.0f" % (guard.used, budget.NEW_CAP_USD))
    return 0


if __name__ == "__main__":
    sys.exit(main())
