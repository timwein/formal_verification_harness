"""Model-written contract text, one fresh context per contract.

Each contract gets a single model call whose prompt holds only: writing
instructions, the style digest distilled from real public contracts, and the
contract's term sheet. Nothing about the checker, the experiments or how the
text will be used is ever in the prompt. That isolation is the point: the
author must not share a context with anything downstream.

The author model defaults to claude-fable-5-2 so it is not one of the three
tiers under test. Refusal fallbacks are deliberately NOT enabled: a fallback
could hand the writing to a model under test.

    python3 -m generator.author data/v1 --dry-run          # no calls, no spend
    python3 -m generator.author data/v1 --pilot 12 --budget 10

Needs the `anthropic` package and ANTHROPIC_API_KEY. Resumable: contracts with
an accepted authored text are skipped, and earlier spend in the log counts
toward the budget.
"""
from __future__ import annotations

import argparse
import datetime
import os
import random
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from core import io
from generator import fidelity, termsheet

DEFAULT_MODEL = "claude-fable-5-2"
TESTED_MODELS = {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"}
# USD per million tokens (input, output). Cached 2026-11-03; cache reads/writes priced below.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00), "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50),
}
MAX_TOKENS = 32000
STYLE_PATH = os.path.join(os.path.dirname(__file__), "style", "real_contract_style_digest.md")
MARK = "=== DOCUMENT: %s ==="
_MARK_RE = re.compile(r"^=== DOCUMENT: ([A-Za-z0-9-]+) ===\s*$", re.M)

INSTRUCTIONS = """You are an experienced commercial lawyer at a professional-services firm. You draft \
statements of work, retainer agreements and change orders for consulting and software-implementation \
engagements.

You will be given a term sheet for one engagement: the base agreement and, where there are any, each \
change order. Draft the actual contract documents a firm would send for signature.

Commercial terms
- Every commercial term in the term sheet must appear in your documents with exactly the same meaning and \
exactly the same figures: every dollar amount, rate, percentage, number of hours, limit and date, every \
milestone with its identifier (for example M3) and its name, every role name, the party names and the \
project name.
- Do not add, drop or change any commercial term. Do not state any dollar amount that is not in the term \
sheet. Do not compute or restate totals, subtotals, balances or revised contract values that the term \
sheet does not itself state. Do not add fees, discounts, credits, interest, expenses or percentages.
- Where the term sheet says how something works (when an amount becomes payable or earned, how unused \
hours carry forward, how overage is measured, which change order prevails), keep that mechanism intact.

Style
- Write like the real documents described in the style notes below, not like a summary. Use the genre's \
structure: parties and recitals, defined terms, numbered sections, exhibits or schedules, signature blocks.
- Be realistically untidy in the ways the style notes describe. Put some figures in an exhibit or table \
away from the clause that governs them and cross-refer to it. Use defined terms, sometimes before they \
are defined. Surround the commercial terms with ordinary boilerplate (confidentiality, ownership of work \
product, warranties, limitation of liability, governing law, notices).
- Boilerplate may use words such as "commercially reasonable efforts", "material breach" or "reasonable \
notice", but only where they do not alter any commercial term from the term sheet. Where the term sheet \
itself makes something depend on a reasonable determination or discretion, keep that dependence exactly.
- A change order is its own document, drafted the way real amendments are: it identifies the agreement it \
amends, states its number, the date it is signed and its effective date, and changes named provisions. \
Keep the change order numbers from the term sheet.
- Length: a base agreement of roughly 1,200 to 2,200 words; a change order of roughly 250 to 600 words.

Output format
- Output only the documents, each preceded by a line of exactly this form, using the document ids given \
with the term sheet:
=== DOCUMENT: <id> ===
- No commentary before, between or after the documents."""


def system_prompt() -> str:
    if not os.path.exists(STYLE_PATH):
        raise FileNotFoundError("style digest missing: %s" % STYLE_PATH)
    return INSTRUCTIONS + "\n\n# Style notes drawn from real, public services contracts\n\n" + io.read_text(STYLE_PATH)


def user_prompt(terms: Dict[str, Any]) -> str:
    docs = termsheet.render_documents(terms)
    parts = ["Term sheet for one engagement. Draft one document for each of the following, in this order, "
             "with these document ids: %s.\n" % ", ".join(d["doc_id"] for d in docs)]
    for d in docs:
        parts.append("----- term sheet for document id %s (%s) -----\n%s\n" % (d["doc_id"], d["title"], d["text"]))
    return "\n".join(parts)


def split_documents(output: str, terms: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Return (text, problem). The text keeps the document markers as section rules."""
    want = [d["doc_id"] for d in termsheet.render_documents(terms)]
    found = _MARK_RE.findall(output)
    if found != want:
        return None, "documents returned %s, expected %s" % (found, want)
    return output.strip() + "\n", ""


def cost_usd(model: str, usage: Dict[str, int]) -> float:
    pin, pout = PRICES[model]
    return (usage.get("input_tokens", 0) * pin
            + usage.get("cache_creation_input_tokens", 0) * pin * 1.25
            + usage.get("cache_read_input_tokens", 0) * pin * 0.1
            + usage.get("output_tokens", 0) * pout) / 1e6


def choose_pilot(manifest: Dict[str, Any], n: int) -> List[str]:
    """Spread the pilot over shape x difficulty, lowest contract id first in each cell."""
    cells: Dict[Tuple[str, str], List[str]] = {}
    for row in manifest["contracts"]:
        cells.setdefault((row["shape"], row["difficulty"]), []).append(row["contract_id"])
    picks: List[str] = []
    depth = 0
    while len(picks) < n and any(depth < len(v) for v in cells.values()):
        for key in sorted(cells):
            if depth < len(cells[key]) and len(picks) < n:
                picks.append(sorted(cells[key])[depth])
        depth += 1
    return picks


def _spent(log_path: str) -> float:
    if not os.path.exists(log_path):
        return 0.0
    import json
    total = 0.0
    with open(log_path) as f:
        for line in f:
            if line.strip():
                total += json.loads(line).get("cost_usd", 0.0)
    return total


def _append_jsonl(path: str, row: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(io.canonical(row) + "\n")


def call_model(client: Any, model: str, system: str, user: str, tries: int = 6) -> Dict[str, Any]:
    """One streamed request with backoff for a poor connection. Thinking is left at
    the model's default; nothing but the two prompt parts is sent."""
    import anthropic
    delay = 5.0
    for attempt in range(1, tries + 1):
        t0 = time.time()
        try:
            with client.messages.stream(
                model=model, max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
            ) as stream:
                msg = stream.get_final_message()
            usage = {k: getattr(msg.usage, k, 0) or 0 for k in
                     ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
            text = "".join(b.text for b in msg.content if b.type == "text")
            return {"ok": msg.stop_reason == "end_turn", "stop_reason": msg.stop_reason, "text": text,
                    "usage": usage, "latency_s": round(time.time() - t0, 2), "model_served": msg.model,
                    "request_id": getattr(msg, "_request_id", None), "attempts": attempt}
        except anthropic.RateLimitError as e:
            err = "rate limited: %s" % e
        except anthropic.APIConnectionError as e:
            err = "connection: %s" % e
        except anthropic.APIStatusError as e:
            if e.status_code < 500:
                raise
            err = "server %s" % e.status_code
        if attempt == tries:
            return {"ok": False, "stop_reason": "error", "text": "", "usage": {}, "error": err,
                    "latency_s": round(time.time() - t0, 2), "attempts": attempt}
        print("    %s; retrying in %.0fs" % (err, delay), flush=True)
        time.sleep(delay + random.random())
        delay = min(delay * 2, 120.0)
    raise AssertionError("unreachable")


def run(root: str, model: str, pilot: int, budget: float, dry_run: bool, attempts: int = 2,
        only: Optional[List[str]] = None) -> Dict[str, Any]:
    manifest = io.read_json(os.path.join(root, "manifest.json"))
    ids = only or choose_pilot(manifest, pilot)
    log_path = os.path.join(root, "logs", "author_calls.jsonl")
    system = system_prompt()
    spent = _spent(log_path)
    worst = MAX_TOKENS * PRICES[model][1] / 1e6 + 0.10   # most one call can cost
    summary: Dict[str, Any] = {"model": model, "selected": ids, "accepted": [], "rejected": [], "skipped": [],
                               "not_run": [], "spent_before_usd": round(spent, 4)}
    if model in TESTED_MODELS:
        print("WARNING: %s is a model under test; the author should not be." % model)
    if dry_run:
        chars = len(system)
        print("author model: %s   budget $%.2f   already spent $%.2f" % (model, budget, spent))
        print("system prompt: %d chars (instructions + style digest)" % chars)
        for cid in ids:
            terms = io.read_json(os.path.join(root, "contracts", cid, "terms.json"))
            print("  %-8s %-20s docs=%d  term sheet %5d chars" % (
                cid, terms["shape"], 1 + len(terms["change_orders"]), len(user_prompt(terms))))
        print("worst case per call $%.2f; no calls made" % worst)
        return summary

    import anthropic
    client = anthropic.Anthropic(max_retries=2, timeout=900.0)
    for cid in ids:
        base = os.path.join(root, "contracts", cid)
        out_path, side_path = os.path.join(base, "text", "authored.md"), os.path.join(base, "text", "authored.json")
        if os.path.exists(out_path) and os.path.exists(side_path) and io.read_json(side_path)["fidelity"]["pass"]:
            summary["skipped"].append(cid)
            continue
        terms = io.read_json(os.path.join(base, "terms.json"))
        user = user_prompt(terms)
        accepted = False
        for attempt in range(1, attempts + 1):
            if spent + worst > budget:
                print("budget guard: $%.2f spent, next call could exceed $%.2f; stopping" % (spent, budget))
                summary["not_run"] = [c for c in ids if c not in summary["accepted"] + summary["rejected"]
                                      + summary["skipped"]]
                summary["spent_usd"] = round(spent, 4)
                return summary
            print("%s attempt %d ..." % (cid, attempt), flush=True)
            res = call_model(client, model, system, user)
            cost = cost_usd(model, res["usage"]) if res["usage"] else 0.0
            spent += cost
            text, problem = (split_documents(res["text"], terms) if res["ok"] else (None, res.get("error")
                             or "stop_reason=%s" % res["stop_reason"]))
            report = fidelity.check(terms, text) if text else None
            _append_jsonl(log_path, {
                "ts": datetime.datetime.utcnow().isoformat() + "Z", "role": "contract_author",
                "contract_id": cid, "attempt": attempt, "model": model, "model_served": res.get("model_served"),
                "request_id": res.get("request_id"), "system": system, "user": user, "output": res["text"],
                "stop_reason": res["stop_reason"], "latency_s": res["latency_s"], "usage": res["usage"],
                "cost_usd": round(cost, 6), "running_cost_usd": round(spent, 6), "problem": problem,
                "fidelity_pass": bool(report and report["pass"]), "http_attempts": res["attempts"]})
            side = {"schema": "provenance/1", "contract_id": cid, "author": "model", "model": model,
                    "model_served": res.get("model_served"), "date": datetime.date.today().isoformat(),
                    "attempt": attempt, "prompt_sha256": io.sha256(system + "\n" + user),
                    "style_digest_sha256": io.sha256(io.read_text(STYLE_PATH)),
                    "terms_sha256": io.sha256(terms), "cost_usd": round(cost, 6),
                    "fidelity": report or {"pass": False, "problem": problem}}
            if report and report["pass"]:
                io.write_text(out_path, text)
                io.write_json(side_path, side)
                for stale in ("authored.rejected.md", "authored.rejected.json"):
                    if os.path.exists(os.path.join(base, "text", stale)):
                        os.remove(os.path.join(base, "text", stale))
                summary["accepted"].append(cid)
                accepted = True
                print("    accepted  $%.3f  %ss" % (cost, res["latency_s"]))
                break
            # a failing text is kept only under a name no loader reads, for inspection
            if text:
                io.write_text(os.path.join(base, "text", "authored.rejected.md"), text)
            io.write_json(os.path.join(base, "text", "authored.rejected.json"), side)
            print("    rejected: %s" % (problem or report["missing"][:3] or report["unexpected"][:3]))
        if not accepted:
            summary["rejected"].append(cid)
    summary["spent_usd"] = round(spent, 4)
    done = len(summary["accepted"]) + len(summary["rejected"])
    summary["fidelity_pass_rate"] = (len(summary["accepted"]) / float(done)) if done else None
    io.write_json(os.path.join(root, "logs", "author_summary.json"), summary)
    return summary


def main(argv: List[str] = None) -> int:
    p = argparse.ArgumentParser(description="Write realistic contract text with an isolated model call per contract.")
    p.add_argument("root", nargs="?", default="data/v1")
    p.add_argument("--model", default=DEFAULT_MODEL, choices=sorted(PRICES))
    p.add_argument("--pilot", type=int, default=12, help="number of contracts, spread over shapes and difficulties")
    p.add_argument("--budget", type=float, default=10.0, help="hard stop in USD, counting earlier logged spend")
    p.add_argument("--only", nargs="*", help="specific contract ids instead of the pilot selection")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    s = run(a.root, a.model, a.pilot, a.budget, a.dry_run, only=a.only)
    if not a.dry_run:
        print("accepted %d, rejected %d, skipped %d, not run %d; spent $%.2f" % (
            len(s["accepted"]), len(s["rejected"]), len(s["skipped"]), len(s["not_run"]), s.get("spent_usd", 0)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
