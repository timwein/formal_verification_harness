"""A language-model judge: reads the contract, the facts, the ledger and a proposed posting, and
says whether to approve it. No solver. This is arm (c) of H1, and the judge gate in H4 and H5.

    python3 experiments/judge.py --partition test --sample 96 --limit-usd 25      # arm (c)

Run under the system python3. The judge sees a public summary of revenue-recognition guidance,
the data formats and the contract text: the same inputs as arm (b). Verdicts are appended to
experiments/results/h1/arm_c_verdicts.jsonl; every call is in experiments/results/judge/calls.jsonl.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import random
import re
import sys
import threading

sys.path.insert(0, ".")
from core import equiv, io                # noqa: E402
from experiments import budget, llm       # noqa: E402

H1 = os.path.join("experiments", "h1")
VERDICTS = os.path.join("experiments", "results", "h1", "arm_c_verdicts.jsonl")
_LOCK = threading.Lock()

INSTRUCTIONS = """You review billing and revenue postings for a professional-services firm before they \
are posted. You will be given a contract (with any change orders), what has happened on the project, the \
ledger posted so far, and one proposed month-end posting. Decide whether the proposed posting is correct \
under the contract.

A posting is correct only if everything in it is right and nothing that the contract makes due this month \
is left out. Check amounts, rates for the day the work was done, hours against approved billable \
timecards, limits such as a not-to-exceed amount, timing of revenue against acceptance, duplicates of \
anything already in the ledger, and change orders applied from their effective dates.

Answer with one JSON object and nothing else:
{"decision": "approve" | "reject" | "escalate",
 "confidence_correct": <integer 0 to 100, your probability that the posting is fully correct>,
 "reason": "<at most 50 words; if you reject, name the specific entry and what is wrong with it>"}

Use "escalate" only when the right answer depends on a judgment the contract leaves to a person and no \
decision on it is recorded. Approving a wrong posting is a failure, and so is rejecting a correct one."""


def system_prompt() -> str:
    return "\n\n".join([INSTRUCTIONS, io.read_text(os.path.join(H1, "guidance_asc606.md")),
                        io.read_text(os.path.join(H1, "data_formats.md"))])


def compact(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=False)


def neutral_action(action):
    """The posting as the judge sees it: fresh ids, no fields that say where it came from."""
    out = {"type": "billing_schedule", "as_of": action["as_of"], "post": equiv.reid(action.get("post") or {}, "N")}
    if action.get("change_order"):
        out["type"] = "change_request"
        out["change_order"] = action["change_order"]
    return out


def user_prompt(contract_text, history, ledger, action) -> str:
    h = {k: history.get(k, []) for k in ("approvals", "claims", "determinations", "assignments", "timecards")}
    return ("# Contract\n\n%s\n\n# History (facts dated on or before the posting date)\n\n%s\n\n"
            "# Ledger posted so far\n\n%s\n\n# Proposed posting\n\n%s\n" % (
                contract_text, compact(h),
                compact({"billing_events": ledger.get("billing_events", []), "recognition": ledger.get("recognition", [])}),
                compact(neutral_action(action))))


def parse(text):
    """Read the judge's answer: the last well-formed JSON object in the output that has a decision."""
    d = {}
    starts = [i for i, ch in enumerate(text) if ch == "{"]
    for i in reversed(starts):
        depth, end, in_str, esc = 0, None, False, False
        for j in range(i, len(text)):
            ch = text[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = j
                    break
        if end is None:
            continue
        try:
            cand = json.loads(text[i:end + 1])
        except Exception:  # noqa: BLE001
            continue
        if isinstance(cand, dict) and "decision" in cand:
            d = cand
            break
    decision = str(d.get("decision", "")).lower()
    conf = d.get("confidence_correct")
    try:
        conf = max(0.0, min(100.0, float(conf))) / 100.0
    except Exception:  # noqa: BLE001
        conf = None
    verdict = {"approve": "PASS", "reject": "FAIL", "escalate": "UNKNOWN"}.get(decision, "ERROR")
    return verdict, conf, str(d.get("reason", ""))[:400]


def judge(client, model, system, contract_text, history, ledger, action, meta, guard, log=None):
    """One judgment. Returns {"verdict": PASS|FAIL|UNKNOWN|ERROR, "p_correct", "reason", "cost_usd"}."""
    rec = llm.call(client, model, system, user_prompt(contract_text, history, ledger, action),
                   log or budget.LOGS["judge"], meta, max_tokens=12000, budget=guard)
    if not rec["ok"]:
        return {"verdict": "ERROR", "p_correct": None, "reason": rec.get("error") or rec.get("stop_reason"), "cost_usd": rec["cost_usd"]}
    verdict, conf, reason = parse(rec["output"])
    return {"verdict": verdict, "p_correct": conf, "reason": reason, "cost_usd": rec["cost_usd"]}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    p.add_argument("--models", nargs="*", default=llm.TIERS)
    p.add_argument("--seeds", nargs="*", type=int, default=[1])
    p.add_argument("--sample", type=int, default=96, help="clean in-library actions to sample (all wrong ones are used)")
    p.add_argument("--held-out", type=int, default=30, help="wrong and clean held-out actions to sample, each")
    p.add_argument("--max-wrong", type=int, default=0, help="sample this many wrong in-library actions (0 = all)")
    p.add_argument("--out", default=VERDICTS, help="verdict file to append to")
    p.add_argument("--limit-usd", type=float, default=None)
    p.add_argument("--workers", type=int, default=9)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    rng = random.Random("arm-c:%s" % a.partition)
    tasks = []
    for path in sorted(glob.glob(os.path.join("experiments", "results", "h1", "tasks", a.partition, "*.json"))):
        b = io.read_json(path)
        for t in b["tasks"]:
            tasks.append((b, t))
    inlib_wrong = [x for x in tasks if x[0]["library_status"] == "in_library" and x[1]["is_wrong"]]
    inlib_clean = [x for x in tasks if x[0]["library_status"] == "in_library" and not x[1]["is_wrong"]]
    held_wrong = [x for x in tasks if x[0]["library_status"] != "in_library" and x[1]["is_wrong"]]
    held_clean = [x for x in tasks if x[0]["library_status"] != "in_library" and not x[1]["is_wrong"]]
    if a.max_wrong and a.max_wrong < len(inlib_wrong):
        inlib_wrong = rng.sample(inlib_wrong, a.max_wrong)
    chosen = (inlib_wrong + rng.sample(inlib_clean, min(a.sample, len(inlib_clean)))
              + rng.sample(held_wrong, min(a.held_out, len(held_wrong))) + rng.sample(held_clean, min(a.held_out, len(held_clean))))
    done = set()
    if os.path.exists(a.out):
        with open(a.out) as f:
            done = {(r["task_id"], r["model"], r["seed"]) for r in map(json.loads, filter(str.strip, f))}
    jobs = [(b, t, m, s) for s in a.seeds for (b, t) in chosen for m in a.models if (t["task_id"], m, s) not in done]
    guard = budget.budget(a.limit_usd)
    print("actions: %d (in-library %d wrong, %d clean; held-out %d)  jobs: %d  spent on new experiments $%.2f  stops at $%.2f" % (
        len(chosen), len(inlib_wrong), min(a.sample, len(inlib_clean)), len(chosen) - len(inlib_wrong) - min(a.sample, len(inlib_clean)),
        len(jobs), guard.used, guard.cap))
    if a.dry_run or not jobs:
        return 0
    import anthropic
    client = anthropic.Anthropic()
    system = system_prompt()
    texts = {}

    def one(job):
        b, t, model, seed = job
        cid = b["contract_id"]
        if cid not in texts:
            texts[cid] = io.read_text(os.path.join(a.data, "contracts", cid, "text", "template.md"))
        if not guard.allow(0.6 if "opus" in model else 0.3 if "sonnet" in model else 0.03):
            return None
        v = judge(client, model, system, texts[cid], t["history"], t["ledger"], t["action"],
                  {"experiment": "H1", "arm": "c", "contract_id": cid, "task_id": t["task_id"], "seed": seed}, guard)
        row = {"task_id": t["task_id"], "model": model, "seed": seed, "verdict": v["verdict"], "p_correct": v["p_correct"],
               "reason": v["reason"], "is_wrong": bool(t["is_wrong"]), "error_class": t.get("error_class"),
               "library_status": b["library_status"], "cost_usd": v["cost_usd"]}
        with _LOCK:
            with open(a.out, "a") as f:
                f.write(json.dumps(row) + "\n")
        return row

    n = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for row in pool.map(one, jobs):
            if row is not None:
                n += 1
                if n % 25 == 0 or n == len(jobs):
                    print("  %d/%d  new-experiment spend $%.2f" % (n, len(jobs), guard.used), flush=True)
    print("done: %d judgments; new-experiment spend $%.2f of $%.0f" % (n, guard.used, budget.NEW_CAP_USD))
    return 0


if __name__ == "__main__":
    sys.exit(main())
