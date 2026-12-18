"""Turn the H1 and H2 result files into Markdown tables.

    .venv/bin/python experiments/h1_report.py [--tag authored]

Reads experiments/results/h1/{h1_results,h2_model_swap_slope,cost_log}.json and the verdict
rows, and writes experiments/results/h1/H1_H2_TABLES.md. Numbers only; the reading of them is
in docs/H1_H2_RESULTS.md.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys

sys.path.insert(0, ".")
from core import io   # noqa: E402

OUT = os.path.join("experiments", "results", "h1")
NAMES = {"a:brief": "(a) Library, brief", "a:curated": "(a) Library, curated", "a:exact": "(a) Library, exact",
         "b:claude-haiku-5-5": "(b) Haiku 5.5 writes invariants", "b:claude-sonnet-5-5": "(b) Sonnet 5.5 writes invariants",
         "b:claude-opus-5-5": "(b) Opus 5.5 writes invariants",
         "c:claude-haiku-5-5": "(c) Haiku 5.5, judgment only", "c:claude-sonnet-5-5": "(c) Sonnet 5.5, judgment only",
         "c:claude-opus-5-5": "(c) Opus 5.5, judgment only"}
ORDER = list(NAMES)


def cell(s):
    if s is None:
        return "n/a"
    if s["n"] <= 1 or s["max"] - s["min"] < 0.005:
        return "%.0f%%" % (100 * s["mean"])
    return "%.0f%% (%.0f to %.0f)" % (100 * s["mean"], 100 * s["min"], 100 * s["max"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tag", default="")
    a = p.parse_args()
    tag = ("_" + a.tag) if a.tag else ""
    res = io.read_json(os.path.join(OUT, "h1_results%s.json" % tag))
    slope = io.read_json(os.path.join(OUT, "h2_model_swap_slope%s.json" % tag))
    cost = io.read_json(os.path.join(OUT, "cost_log.json"))
    arms = res["arms"]
    keys = [k for k in ORDER if k in arms]
    L = []
    L.append("# H1 and H2 tables%s\n" % ((" (%s text)" % a.tag) if a.tag else ""))
    L.append("%d %s-partition contracts, %d clean and %d wrong actions. Contract text: %s. Each cell is the mean over seeds, "
             "with the range across seeds in brackets where it is at least one point.\n" % (
                 res["contracts"], res["partition"], res["tasks"]["clean"], res["tasks"]["wrong"], res["text_source"]))

    for scope, title in (("in_library", "In-library contracts"), ("held_out", "Held-out contracts")):
        L.append("## %s\n" % title)
        L.append("| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |")
        L.append("|---|---|---|---|---|---|---|---|")
        for k in keys:
            sc = arms[k]["by_scope"].get(scope)
            if not sc or not sc["per_seed"]:
                continue
            o = sc["over_seeds"]
            L.append("| %s | %d | %s | %s | %s | %s | %s | %s |" % (
                NAMES[k], len(sc["per_seed"]), cell(o["catch"]), cell(o["false_alarm"]), cell(o["clean_certified"]),
                cell(o["correct"]), cell(o["unknown"]), cell(o["error"])))
        first = next(iter(arms[keys[0]]["by_scope"][scope]["per_seed"].values()))
        L.append("\n%d wrong and %d clean actions over %d contracts.\n" % (first["n_wrong"], first["n_clean"], first["contracts"]))

    L.append("## Stop rule\n")
    L.append("| Tier | Catch rate | Curated library | Within 10 points | False alarms at most 5% | UNKNOWN at most 10% | Comes close |")
    L.append("|---|---|---|---|---|---|---|")
    for r in res["stop_rule"]["per_tier"]:
        t = r["tests"]
        L.append("| %s | %.0f%% | %.0f%% | %s | %s (%.1f%%) | %s (%.1f%%) | %s |" % (
            r["model"], 100 * r["catch"], 100 * r["curated_catch"], "yes" if t["catch_within_10pp_of_curated"] else "no",
            "yes" if t["false_alarm_at_most_5pct"] else "no", 100 * r["false_alarm"],
            "yes" if t["unknown_at_most_10pct"] else "no", 100 * r["unknown"], "**yes**" if r["comes_close"] else "no"))
    L.append("\nTriggered: **%s**.\n" % ("yes" if res["stop_rule"]["triggered"] else "no"))

    L.append("## H2: gap between library and model-written invariants, by tier\n")
    L.append("Gap is the library's rate minus arm (b)'s, in percentage points, on in-library contracts. A positive catch gap means the library catches more.\n")
    L.append("| Tier | Arm (b) catch | Catch gap vs brief | vs curated | vs exact | Arm (b) false alarms | Arm (b) decisions right | Right-decision gap vs curated | vs exact |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in slope["tiers"]:
        L.append("| %s | %s | %+.0f | %+.0f | %+.0f | %s | %s | %+.0f | %+.0f |" % (
            r["tier"], cell(r["b_catch"]), 100 * r["gap_catch_vs_brief"], 100 * r["gap_catch_vs_curated"],
            100 * r["gap_catch_vs_exact"], cell(r["b_false_alarm"]), cell(r["b_correct"]),
            100 * r["gap_correct_vs_curated"], 100 * r["gap_correct_vs_exact"]))
    for step in slope.get("right_decision_gap_by_step_vs_curated", []):
        L.append("\nRight-decision gap against the curated library, %s to %s: %+.0f points." % (
            step["from"], step["to"], 100 * step["change"]))
    L.append("")

    for scope, title in (("in_library", "In-library contracts by shape"), ("held_out", "Held-out contracts by shape")):
        shapes = sorted({s.split(":", 1)[1] for k in keys for s in arms[k]["by_scope"]
                         if s.startswith(scope + ":") and arms[k]["by_scope"][s]["per_seed"]})
        if not shapes:
            continue
        L.append("## %s: catch rate / false-alarm rate\n" % title)
        L.append("| Arm | " + " | ".join(shapes) + " |")
        L.append("|---|" + "---|" * len(shapes))
        for k in keys:
            row = []
            for sh in shapes:
                sc = arms[k]["by_scope"].get("%s:%s" % (scope, sh))
                if sc and sc["per_seed"]:
                    row.append("%s / %s" % (cell(sc["over_seeds"]["catch"]), cell(sc["over_seeds"]["false_alarm"])))
                else:
                    row.append("n/a")
            L.append("| %s | %s |" % (NAMES[k], " | ".join(row)))
        L.append("")

    L.append("## Missed wrong actions by error class, in-library contracts\n")
    L.append("Counts are summed over seeds for arm (b): missed / planted.\n")
    classes = sorted({c for k in keys for c in res["by_error_class_in_library"].get(k, {})})
    show = [k for k in keys if k in ("a:brief", "a:curated", "a:exact") or k.startswith("b:")]
    L.append("| Error class | " + " | ".join(NAMES[k].replace(" writes invariants", "") for k in show) + " |")
    L.append("|---|" + "---|" * len(show))
    for c in classes:
        row = []
        for k in show:
            t = res["by_error_class_in_library"].get(k, {}).get(c)
            row.append("n/a" if not t else "%d / %d" % (t.get("PASS", 0), sum(t.values())))
        L.append("| %s | %s |" % (c.replace("_", " "), " | ".join(row)))
    L.append("")

    L.append("## Cost log\n")
    L.append("| Experiment | Arm | Model | Calls | Failed | Input tokens | Cached input | Output tokens | Mean latency | Cost |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in cost["experiments"]:
        L.append("| %s | %s | %s | %d | %d | %s | %s | %s | %ss | $%.2f |" % (
            r["experiment"], r["arm"], r["model"], r["calls"], r["failed_calls"], format(r["input_tokens"], ","),
            format(r["cache_read_input_tokens"], ","), format(r["output_tokens"], ","), r["mean_latency_s"], r["cost_usd"]))
    for o in cost["other_spend"]:
        L.append("| %s | | %s | %d | | | | | | $%.2f |" % (o["item"], o["model"], o["calls"], o["cost_usd"]))
    L.append("\nExperiments: $%.2f. Everything, including the contract-text pilot: $%.2f.\n" % (
        cost["total_experiments_usd"], cost["total_all_usd"]))
    L.append(cost["note"] + "\n")
    path = os.path.join(OUT, "H1_H2_TABLES%s.md" % tag)
    io.write_text(path, "\n".join(L))
    print("wrote", path)


if __name__ == "__main__":
    main()
