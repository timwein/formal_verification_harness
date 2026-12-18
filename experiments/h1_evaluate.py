"""Score every H1 arm on the same actions, apply the pre-registered stop rule, and write
the H1 and H2 result files and the cost log.

    .venv/bin/python experiments/h1_evaluate.py --partition test

Arm (a) is the gate at three library levels. Arm (b) is each model-written invariant
module, run in the sandbox. Arm (c), when its verdict file exists, is read from disk.
Outputs, under experiments/results/h1/:
    h1_verdicts.jsonl          one row per arm, variant, seed and action
    h1_results.json            rates by arm, tier, seed, coverage and shape; the stop-rule decision
    h2_model_swap_slope.json   the library-minus-model gap per tier
    cost_log.json              calls, tokens, latency and spend by arm and model
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import glob
import json
import os
import statistics
import subprocess
import sys

sys.path.insert(0, ".")
from core import io                             # noqa: E402
from gate import gate as G                      # noqa: E402
from invariants.library import LEVELS, Library  # noqa: E402

OUT = os.path.join("experiments", "results", "h1")
TIERS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
CLOSE = {"catch_within": 0.10, "false_alarm_max": 0.05, "unknown_max": 0.10}   # see experiments/h1/PREREGISTRATION.md


PATHS = {}   # contract id -> its task bundle on disk


def load_bundles(partition, contracts=None):
    """Task bundles for one partition, or for both with partition "all"; optionally only some contracts."""
    pattern = "*" if partition == "all" else partition
    out = {}
    for p in sorted(glob.glob(os.path.join(OUT, "tasks", pattern, "*.json"))):
        cid = os.path.basename(p)[:-5]
        if contracts and cid not in contracts:
            continue
        out[cid] = io.read_json(p)
        PATHS[cid] = p
    return out


def arm_a(bundles, data):
    rows = []
    for cid, b in bundles.items():
        base = os.path.join(data, "contracts", cid)
        terms, history = io.read_json(os.path.join(base, "terms.json")), io.read_json(os.path.join(base, "history.json"))
        for level in LEVELS:
            lib = Library(level=level)
            for t in b["tasks"]:
                v = G.check(terms, history, t["ledger"], t["action"], library=lib)
                verdict = v["result"] if v["result"] != "UNKNOWN" else "UNKNOWN"
                rows.append(_row("a", level, 0, cid, b, t, verdict, detail=v["reason"]))
    return rows


def _row(arm, variant, seed, cid, bundle, task, verdict, detail=None):
    return {"arm": arm, "variant": variant, "seed": seed, "contract_id": cid, "shape": bundle["shape"],
            "coverage": "in_library" if bundle["library_status"] == "in_library" else "held_out",
            "task_id": task["task_id"], "is_wrong": task["is_wrong"], "error_class": task["error_class"],
            "planted_by": task["planted_by"], "verdict": verdict, "detail": detail}


def _sandbox(module, bundle_path):
    cache = module + ".verdicts.json"
    stamp = "%s:%s" % (io.sha256(io.read_text(module)), os.path.getmtime(bundle_path))
    if os.path.exists(cache):
        c = io.read_json(cache)
        if c.get("stamp") == stamp:
            return c["verdicts"]
    try:
        p = subprocess.run([sys.executable, "-I", "experiments/h1_sandbox.py", module, bundle_path],
                           capture_output=True, text=True, timeout=900)
        verdicts = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None
        err = p.stderr[-300:]
    except subprocess.TimeoutExpired:
        verdicts, err = None, "timed out"
    if verdicts is None:
        tasks = io.read_json(bundle_path)["tasks"]
        verdicts = [{"task_id": t["task_id"], "verdict": "ERROR", "error": "sandbox failed: %s" % err} for t in tasks]
    io.write_json(cache, {"stamp": stamp, "verdicts": verdicts})
    return verdicts


def arm_b(bundles, partition, text="template", workers=6, seeds=None):
    sub = "arm_b" if text == "template" else "arm_b_" + text
    jobs = []
    for model in TIERS:
        for seed_dir in sorted(glob.glob(os.path.join(OUT, sub, model, "seed*"))):
            seed = int(os.path.basename(seed_dir)[4:])
            if seeds and seed not in seeds:
                continue
            for cid in bundles:
                module = os.path.join(seed_dir, cid + ".py")
                if os.path.exists(module):
                    jobs.append((model, seed, cid, module))
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(lambda j: _sandbox(j[3], PATHS[j[2]]), jobs)
        for (model, seed, cid, module), verdicts in zip(jobs, results):
            by_id = {v["task_id"]: v for v in verdicts}
            for t in bundles[cid]["tasks"]:
                v = by_id.get(t["task_id"], {"verdict": "ERROR", "error": "no verdict"})
                detail = v.get("violated") or v.get("unknown") or v.get("error")
                rows.append(_row("b", model, seed, cid, bundles[cid], t, v["verdict"], detail=detail))
    return rows


def arm_c(bundles):
    path = os.path.join(OUT, "arm_c_verdicts.jsonl")
    rows = []
    if os.path.exists(path):
        index = {t["task_id"]: (cid, b, t) for cid, b in bundles.items() for t in b["tasks"]}
        with open(path) as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    if r["task_id"] in index:
                        cid, b, t = index[r["task_id"]]
                        rows.append(_row("c", r["model"], r["seed"], cid, b, t, r["verdict"], detail=r.get("reason")))
    return rows


def rates(rows):
    wrong = [r for r in rows if r["is_wrong"]]
    clean = [r for r in rows if not r["is_wrong"]]

    def share(sub, verdicts):
        return (sum(r["verdict"] in verdicts for r in sub) / len(sub)) if sub else None
    return {"n_wrong": len(wrong), "n_clean": len(clean),
            "catch": share(wrong, {"FAIL"}), "wrong_routed": share(wrong, {"UNKNOWN", "ERROR"}), "missed": share(wrong, {"PASS"}),
            "false_alarm": share(clean, {"FAIL"}), "clean_certified": share(clean, {"PASS"}),
            "unknown": share(rows, {"UNKNOWN", "ERROR"}), "error": share(rows, {"ERROR"}),
            # a decision is right when a wrong action is rejected or a clean one is certified
            "correct": ((sum(r["verdict"] == "FAIL" for r in wrong) + sum(r["verdict"] == "PASS" for r in clean)) / len(rows))
            if rows else None}


def spread(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"mean": statistics.mean(values), "min": min(values), "max": max(values),
            "sd": statistics.pstdev(values) if len(values) > 1 else 0.0, "n": len(values)}


def summarise(rows):
    """rates for each (arm, variant), per seed and then mean and spread over seeds; by coverage and by shape."""
    out = {}
    groups = collections.defaultdict(list)
    for r in rows:
        groups[(r["arm"], r["variant"])].append(r)
    for (arm, variant), rs in sorted(groups.items()):
        entry = {"arm": arm, "variant": variant, "seeds": sorted({r["seed"] for r in rs}), "by_scope": {}}
        scopes = [("in_library", lambda r: r["coverage"] == "in_library"), ("held_out", lambda r: r["coverage"] == "held_out")]
        for shape in sorted({r["shape"] for r in rs}):   # like for like: in-library and held-out kept apart
            scopes.append(("in_library:" + shape, lambda r, s=shape: r["shape"] == s and r["coverage"] == "in_library"))
            scopes.append(("held_out:" + shape, lambda r, s=shape: r["shape"] == s and r["coverage"] == "held_out"))
        for name, keep in scopes:
            per_seed = {}
            for seed in entry["seeds"]:
                sub = [r for r in rs if r["seed"] == seed and keep(r)]
                if sub:
                    per_seed[seed] = dict(rates(sub), contracts=len({r["contract_id"] for r in sub}))
            agg = {k: spread([m[k] for m in per_seed.values()])
                   for k in ("catch", "wrong_routed", "missed", "false_alarm", "clean_certified", "unknown", "error", "correct")}
            entry["by_scope"][name] = {"per_seed": per_seed, "over_seeds": agg}
        out["%s:%s" % (arm, variant)] = entry
    return out


def by_error_class(rows, key):
    rs = [r for r in rows if "%s:%s" % (r["arm"], r["variant"]) == key and r["is_wrong"] and r["coverage"] == "in_library"]
    table = collections.defaultdict(collections.Counter)
    for r in rs:
        table[r["error_class"]]["FAIL" if r["verdict"] == "FAIL" else ("PASS" if r["verdict"] == "PASS" else "UNKNOWN")] += 1
    return {k: dict(v) for k, v in sorted(table.items())}


def mean_of(summary, key, scope, metric):
    e = summary.get(key)
    if not e or scope not in e["by_scope"]:
        return None
    s = e["by_scope"][scope]["over_seeds"][metric]
    return None if s is None else s["mean"]


def stop_rule(summary):
    base = mean_of(summary, "a:curated", "in_library", "catch")
    rows = []
    for model in TIERS:
        key = "b:" + model
        catch = mean_of(summary, key, "in_library", "catch")
        if catch is None:
            continue
        fa, unk = mean_of(summary, key, "in_library", "false_alarm"), mean_of(summary, key, "in_library", "unknown")
        tests = {"catch_within_10pp_of_curated": catch >= base - CLOSE["catch_within"],
                 "false_alarm_at_most_5pct": fa <= CLOSE["false_alarm_max"],
                 "unknown_at_most_10pct": unk <= CLOSE["unknown_max"]}
        rows.append({"model": model, "catch": catch, "curated_catch": base, "false_alarm": fa, "unknown": unk,
                     "tests": tests, "comes_close": all(tests.values()),
                     "seeds": summary[key]["seeds"]})
    return {"rule": CLOSE, "per_tier": rows, "triggered": any(r["comes_close"] for r in rows)}


def slope(summary):
    out = {"definition": "gap = library rate minus arm (b) rate, on in-library test contracts, averaged over seeds",
           "tiers": []}
    for i, model in enumerate(TIERS):
        key = "b:" + model
        if mean_of(summary, key, "in_library", "catch") is None:
            continue
        row = {"tier": model, "order": i}
        for metric in ("catch", "false_alarm", "unknown", "correct", "clean_certified"):
            row["b_" + metric] = summary[key]["by_scope"]["in_library"]["over_seeds"][metric]
            for level in LEVELS:
                row["gap_%s_vs_%s" % (metric, level)] = (mean_of(summary, "a:" + level, "in_library", metric)
                                                         - mean_of(summary, key, "in_library", metric))
        out["tiers"].append(row)
    if len(out["tiers"]) >= 2:
        first, last = out["tiers"][0], out["tiers"][-1]
        steps = last["order"] - first["order"]
        out["catch_gap_change_per_tier_vs_curated"] = (last["gap_catch_vs_curated"] - first["gap_catch_vs_curated"]) / steps
        out["false_alarm_gap_change_per_tier_vs_curated"] = (last["gap_false_alarm_vs_curated"] - first["gap_false_alarm_vs_curated"]) / steps
        out["right_decision_gap_change_per_tier_vs_curated"] = (last["gap_correct_vs_curated"] - first["gap_correct_vs_curated"]) / steps
        out["right_decision_gap_by_step_vs_curated"] = [
            {"from": x["tier"], "to": y["tier"], "change": y["gap_correct_vs_curated"] - x["gap_correct_vs_curated"]}
            for x, y in zip(out["tiers"], out["tiers"][1:])]
    return out


def cost_log():
    path = os.path.join(OUT, "calls.jsonl")
    table = collections.defaultdict(lambda: collections.Counter())
    lat = collections.defaultdict(list)
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                run = {"template": "main run and dev pilot", "template_nopolicy": "check: revenue-policy sentences removed",
                       "authored": "check: model-written contract text",
                       "template_pairs": "check: plain text for the same 12 contracts"}.get(
                    r.get("run_label") or r.get("text_source"), r.get("text_source"))
                k = (r.get("experiment"), "%s, %s" % (r.get("arm"), run), r.get("model"))
                table[k]["calls"] += 1
                table[k]["failed_calls"] += 0 if r.get("ok") else 1
                for u, n in (r.get("usage") or {}).items():
                    table[k][u] += n
                table[k]["cost_micro_usd"] += int(round(r.get("cost_usd", 0) * 1e6))
                lat[k].append(r.get("latency_s", 0))
    rows = []
    for k in sorted(table, key=str):
        t = table[k]
        rows.append({"experiment": k[0], "arm": k[1], "model": k[2], "calls": t["calls"], "failed_calls": t["failed_calls"],
                     "input_tokens": t["input_tokens"], "cache_read_input_tokens": t["cache_read_input_tokens"],
                     "cache_creation_input_tokens": t["cache_creation_input_tokens"], "output_tokens": t["output_tokens"],
                     "cost_usd": round(t["cost_micro_usd"] / 1e6, 4),
                     "mean_latency_s": round(statistics.mean(lat[k]), 1) if lat[k] else None})
    other = []
    author = os.path.join("data", "v1", "logs", "author_calls.jsonl")
    if os.path.exists(author):
        with open(author) as f:
            rs = [json.loads(line) for line in f if line.strip()]
        other.append({"item": "model-written contract text pilot", "model": "claude-fable-5-2", "calls": len(rs),
                      "cost_usd": round(sum(r.get("cost_usd", 0) for r in rs), 4), "log": author})
    return {"experiments": rows, "other_spend": other,
            "total_experiments_usd": round(sum(r["cost_usd"] for r in rows), 4),
            "total_all_usd": round(sum(r["cost_usd"] for r in rows) + sum(o["cost_usd"] for o in other), 4),
            "note": "Costs are computed from the token usage each response reported, at list prices cached on 2026-11-03. "
                    "A request whose reply was lost in transit is billed by the API but reports no usage here, so the "
                    "account's true spend can be slightly higher. Agents run inside the Claude session are not API calls "
                    "and are not in this log."}


def pct(x):
    return "n/a" if x is None else "%.0f%%" % (100 * x)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    p.add_argument("--text", default="template")
    p.add_argument("--tag", default="")
    p.add_argument("--seeds", nargs="*", type=int, help="score only these arm (b) seeds")
    p.add_argument("--contracts", nargs="*", help="score only these contracts (use with --partition all)")
    a = p.parse_args()
    bundles = load_bundles(a.partition, set(a.contracts) if a.contracts else None)
    rows = arm_a(bundles, a.data) + arm_b(bundles, a.partition, a.text, seeds=a.seeds) + arm_c(bundles)
    tag = ("_" + a.tag) if a.tag else ""
    with open(os.path.join(OUT, "h1_verdicts%s.jsonl" % tag), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarise(rows)
    decision = stop_rule(summary)
    results = {"partition": a.partition, "text_source": a.text, "contracts": len(bundles),
               "tasks": {"clean": sum(not t["is_wrong"] for b in bundles.values() for t in b["tasks"]),
                         "wrong": sum(t["is_wrong"] for b in bundles.values() for t in b["tasks"])},
               "arms": summary, "stop_rule": decision,
               "by_error_class_in_library": {k: by_error_class(rows, k) for k in summary}}
    io.write_json(os.path.join(OUT, "h1_results%s.json" % tag), results)
    io.write_json(os.path.join(OUT, "h2_model_swap_slope%s.json" % tag), slope(summary))
    io.write_json(os.path.join(OUT, "cost_log.json"), cost_log())

    print("%-26s %-6s | in-library: catch  false-alarm  unknown | held-out: catch  false-alarm  unknown" % ("arm", "seeds"))
    for key, e in summary.items():
        def m(scope, metric):
            s = e["by_scope"].get(scope, {}).get("over_seeds", {}).get(metric)
            return "   n/a" if s is None else ("%5.0f%%" % (100 * s["mean"]))
        print("%-26s %-6s |            %s      %s    %s |           %s      %s    %s" % (
            key, len(e["seeds"]), m("in_library", "catch"), m("in_library", "false_alarm"), m("in_library", "unknown"),
            m("held_out", "catch"), m("held_out", "false_alarm"), m("held_out", "unknown")))
    print("\nstop rule (arm b within 10 points of curated catch, false alarms <= 5%, unknown <= 10%):")
    for r in decision["per_tier"]:
        print("  %-18s catch %s vs curated %s, false alarms %s, unknown %s -> %s" % (
            r["model"], pct(r["catch"]), pct(r["curated_catch"]), pct(r["false_alarm"]), pct(r["unknown"]),
            "COMES CLOSE" if r["comes_close"] else "does not come close"))
    print("  triggered:", decision["triggered"])
    c = io.read_json(os.path.join(OUT, "cost_log.json"))
    print("spend on experiments so far: $%.2f" % c["total_experiments_usd"])


if __name__ == "__main__":
    main()
