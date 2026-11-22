"""Regenerate the synthetic dataset.

    .venv/bin/python -m generator.cli --out data/v1
    .venv/bin/python -m generator.cli --out data/v1 --n 40 --seed 7

Writes, per contract, under <out>/contracts/<id>/:
    terms.json      ground-truth terms (the extraction answer key)
    history.json    delivery facts (approvals, timecards, determinations)
    ledger.json     the correct ledger, from the isolated simulator
    meta.json       shape, features, difficulty, library status, dev/test partition
    text/template.md  deterministic rendering of the terms (author = "template")

and <out>/manifest.json with the config, a row per contract and a content hash.
The same seed and config always produce byte-identical files.
"""
from __future__ import annotations

import argparse
import collections
import os
import platform
import sys
from typing import Any, Dict, List

from core import io
from generator import catalog as C
from generator import oracle, sampler, termsheet


def generate(out_dir: str, config: Dict[str, Any]) -> Dict[str, Any]:
    contracts_dir = os.path.join(out_dir, "contracts")
    # Files are overwritten in place. Nothing is deleted, so model-written text
    # (text/authored.md), which costs money to make, survives a regenerate.
    rows: List[Dict[str, Any]] = []
    for row in sampler.build_plan(config):
        c = sampler.sample_contract(config["seed"], row["index"], row, config)
        terms, history, meta = c["terms"], c["history"], c["meta"]
        ledger = oracle.simulate(terms, history)
        text = termsheet.render(terms)
        base = os.path.join(contracts_dir, terms["contract_id"])
        io.write_json(os.path.join(base, "terms.json"), terms)
        io.write_json(os.path.join(base, "history.json"), history)
        io.write_json(os.path.join(base, "ledger.json"), ledger)
        io.write_json(os.path.join(base, "meta.json"), meta)
        io.write_text(os.path.join(base, "text", "template.md"), text)
        rows.append({
            "contract_id": terms["contract_id"], "shape": meta["shape"], "features": meta["features"],
            "difficulty": meta["difficulty"], "library_status": meta["library_status"],
            "partition": meta["partition"], "has_judgment_clause": meta["has_judgment_clause"],
            "texts": [{"author": "template", "path": "text/template.md"}],
            "sha256": io.sha256({"terms": terms, "history": history, "ledger": ledger, "text": text}),
        })
    manifest = {
        "schema": "manifest/1", "config": config, "generator_version": sampler.GENERATOR_VERSION,
        "python": platform.python_version(), "n_contracts": len(rows),
        "dataset_sha256": io.sha256([r["sha256"] for r in rows]), "contracts": rows,
    }
    io.write_json(os.path.join(out_dir, "manifest.json"), manifest)
    return manifest


def summarize(manifest: Dict[str, Any]) -> str:
    rows = manifest["contracts"]
    lines = ["%d contracts, dataset hash %s" % (len(rows), manifest["dataset_sha256"][:16])]
    by = collections.Counter((r["shape"], r["library_status"], r["partition"]) for r in rows)
    for key in sorted(by):
        lines.append("  %-20s %-20s %-5s %3d" % (key + (by[key],)))
    lines.append("  judgment clause: %d   difficulty: %s" % (
        sum(r["has_judgment_clause"] for r in rows),
        dict(collections.Counter(r["difficulty"] for r in rows))))
    return "\n".join(lines)


def main(argv: List[str] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", default="data/v1")
    p.add_argument("--seed", type=int)
    p.add_argument("--n", type=int, help="number of contracts")
    p.add_argument("--judgment-rate", type=float)
    args = p.parse_args(argv)
    config = dict(C.DEFAULT_CONFIG)
    if args.seed is not None:
        config["seed"] = args.seed
    if args.n is not None:
        config["n_contracts"] = args.n
    if args.judgment_rate is not None:
        config["judgment_rate"] = args.judgment_rate
    print(summarize(generate(args.out, config)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
