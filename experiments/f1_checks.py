"""F1: deterministic checks on a reading of a contract.     .venv/bin/python experiments/f1_checks.py

No model calls. Four checks that need no answer key are scored:

  consistency   the terms agree with themselves                        (extract/checks.py)
  grounding     every figure in the terms is stated in the text        (extract/checks.py)
  coverage      every amount, percentage and date in the text is used  (extract/checks.py)
  replay        past correct postings still pass the gate under the terms (below)

on (a) correct readings, to count false alarms: the 120 answer keys and every saved model
       extraction (none of which misread a value);
   (b) the misreadings planted by two isolated planters, to count catches.

For (b) it also works out, as experiments/m3_evaluate.py does, which postings the misreading
would make wrong and which of those the gate certifies under the same wrong terms, so each check
can be credited with the certified wrong postings it would have prevented.

Order of work, to keep the test honest: the checks were settled with --clean-only (correct
readings only). Consistency rules that any answer key breaks are dropped automatically. The
planted misreadings were scored once the checks were fixed.

Writes experiments/results/f1/f1_results.json and F1_TABLES.md.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys

sys.path.insert(0, ".")
from core import equiv, io                        # noqa: E402
from experiments.m3_evaluate import DATA, bundle  # noqa: E402
from extract import checks as C                   # noqa: E402
from gate import gate as G                        # noqa: E402
from generator import oracle as O                 # noqa: E402
from generator import reference as R              # noqa: E402
from invariants.library import Library            # noqa: E402

OUT = os.path.join("experiments", "results", "f1")
PLANTED = [("A", "planted_extraction.jsonl"), ("B", "planted_terms.jsonl")]
CHECKS = ["consistency", "grounding", "coverage", "replay"]
CHEAPEST_FIRST = ["consistency", "grounding", "coverage", "replay"]
TEXT_CHECKS = ["consistency", "grounding", "coverage"]   # the three that work on a contract with no posting history
LIB = Library(level="exact")
_MONTHS, _TEXT = {}, {}


def texts(cid):
    if cid not in _TEXT:
        base = os.path.join(DATA, "contracts", cid, "text")
        _TEXT[cid] = {n: io.read_text(os.path.join(base, n + ".md")) for n in ("template", "authored")
                      if os.path.exists(os.path.join(base, n + ".md"))}
    return _TEXT[cid]


def months(cid):
    if cid not in _MONTHS:
        _, _, ledger, _ = bundle(cid)
        _MONTHS[cid] = [(a, R.prior_ledger(ledger, a), R.billing_action(cid, ledger, a)) for a in R.month_points(ledger)]
    return _MONTHS[cid]


def verdict(terms, history, prior, action):
    try:
        return G.check(terms, history, prior, action, library=LIB)["result"]
    except Exception:  # noqa: BLE001  terms the gate cannot even read count as rejected
        return "ERROR"


def replay(cid, terms, harm=False):
    """Check each recorded correct posting under these terms. With harm=True, also what the terms would get wrong."""
    _, history, _, _ = bundle(cid)
    bad = dict(terms, contract_id=cid)
    vs = [verdict(bad, history, prior, ref) for _, prior, ref in months(cid)]
    rejected = [i + 1 for i, v in enumerate(vs) if v in ("FAIL", "ERROR")]
    out = {"months": len(vs), "rejected_months": len(rejected), "first_rejected": rejected[0] if rejected else None}
    if not harm:
        return out
    out.update(wrong_postings=0, certified_wrong=0, first_wrong=None, unusable=False)
    try:
        bad_ledger = O.simulate(bad, history)
    except Exception:  # noqa: BLE001
        out["unusable"] = True
        return out
    for i, (as_of, prior, ref) in enumerate(months(cid)):
        act = R.billing_action(cid, bad_ledger, as_of)
        act["post"] = equiv.reid(act["post"], "X")
        if equiv.equivalent(act["post"], ref["post"]):
            continue
        out["wrong_postings"] += 1
        out["first_wrong"] = out["first_wrong"] or i + 1
        out["certified_wrong"] += verdict(bad, history, prior, act) == "PASS"
    return out


def run_checks(cid, terms, text_name, rules=None, harm=False):
    """One reading against one text. Returns {check: findings} plus the replay record."""
    text = texts(cid)[text_name]
    rp = replay(cid, terms, harm=harm)
    found = {"consistency": C.consistency(terms, rules), "grounding": C.grounding(terms, text),
             "coverage": C.coverage(terms, text),
             "replay": [{"check": "replay", "first_rejected_month": rp["first_rejected"], "rejected_months": rp["rejected_months"]}]
             if rp["rejected_months"] else []}
    return found, rp


def clean_cases(limit=0):
    man = io.read_json(os.path.join(DATA, "manifest.json"))["contracts"]
    cases = []
    for m in man:
        cid = m["contract_id"]
        for name in texts(cid):
            cases.append({"source": "answer key", "text": name, "contract_id": cid, "terms": bundle(cid)[0]})
    for path in sorted(glob.glob(os.path.join("experiments", "results", "m3", "extractions", "*", "*", "seed*", "*.json"))):
        parts = path.split(os.sep)
        rec = io.read_json(path)
        if not isinstance(rec.get("terms"), dict):
            continue
        cases.append({"source": "model extraction", "text": parts[-4], "contract_id": parts[-1][:-5], "terms": rec["terms"],
                      "model": parts[-3], "seed": parts[-2]})
    return cases[:limit] if limit else cases


def planted_cases(limit=0):
    cases = []
    for planter, fname in PLANTED:
        with open(os.path.join(DATA, "redteam", fname)) as f:
            for line in f:
                r = json.loads(line)
                cases.append({"planter": planter, "plant_id": "%s:%s" % (planter, r["plant_id"]), "contract_id": r["contract_id"],
                              "shape": r["shape"], "partition": r["partition"], "error_class": r["error_class"],
                              "description": r["description"], "terms": r["terms"]})
    return cases[:limit] if limit else cases


def pct(n, d):
    return "%d of %d (%s)" % (n, d, "%.0f%%" % (100.0 * n / d) if d else "n/a")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--clean-only", action="store_true", help="score correct readings only")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--show", type=int, default=6, help="example findings to print per check")
    a = p.parse_args()

    # ---- (a) correct readings ------------------------------------------------------------------
    clean = clean_cases(a.limit)
    keys = [c for c in clean if c["source"] == "answer key" and c["text"] == "template"]
    broken = collections.Counter(f["rule"] for c in keys for f in C.consistency(c["terms"]))
    rules = [r for r in C.RULES if not broken[r]]
    print("consistency rules kept: %d of %d; dropped because an answer key breaks them: %s" % (
        len(rules), len(C.RULES), dict(broken) or "none"))
    fa = collections.defaultdict(lambda: collections.Counter())
    examples = collections.defaultdict(list)
    kinds = collections.defaultdict(collections.Counter)
    for c in clean:
        found, _ = run_checks(c["contract_id"], c["terms"], c["text"], rules)
        group = "%s, %s text" % (c["source"], c["text"])
        fa[group]["n"] += 1
        for k in CHECKS:
            if found[k]:
                fa[group][k] += 1
                for f in found[k]:
                    kinds[(group, k)][f.get("kind") or f.get("rule") or "rejected"] += 1
                if len(examples[(group, k)]) < a.show:
                    examples[(group, k)].append({"contract_id": c["contract_id"], "findings": found[k][:4]})
        fa[group]["any"] += any(found[k] for k in CHECKS)
    print("\nFalse alarms on correct readings")
    for group in sorted(fa):
        print("  %-36s n=%d  " % (group, fa[group]["n"]) + "  ".join("%s %d" % (k, fa[group][k]) for k in CHECKS + ["any"]))
    for (group, k), ex in sorted(examples.items()):
        print("\n  [%s] %s fired; kinds %s" % (group, k, dict(kinds[(group, k)])))
        for e in ex:
            print("    %s %s" % (e["contract_id"], json.dumps(e["findings"])[:300]))
    if a.clean_only:
        return 0

    # ---- (b) planted misreadings ----------------------------------------------------------------
    rows = []
    for c in planted_cases(a.limit):
        found, rp = run_checks(c["contract_id"], c["terms"], "template", rules, harm=True)
        row = {k: c[k] for k in ("planter", "plant_id", "contract_id", "shape", "partition", "error_class", "description")}
        row.update({"fires": {k: bool(found[k]) for k in CHECKS}, "findings": {k: found[k][:5] for k in CHECKS if found[k]}})
        row.update({k: rp[k] for k in ("months", "first_rejected", "wrong_postings", "certified_wrong", "first_wrong", "unusable")})
        if "authored" in texts(c["contract_id"]):
            t = texts(c["contract_id"])["authored"]
            row["authored_text"] = {"grounding": bool(C.grounding(c["terms"], t)), "coverage": bool(C.coverage(c["terms"], t))}
        rows.append(row)

    def caught(r, checks):
        return any(r["fires"][k] for k in checks)

    def block(sel):
        n = len(sel)
        cert = sum(r["certified_wrong"] for r in sel)
        d = {"misreadings": n, "wrong_postings": sum(r["wrong_postings"] for r in sel), "certified_wrong_postings": cert,
             "misreadings_that_change_a_posting": sum(r["wrong_postings"] > 0 for r in sel), "by_check": {}}
        for k in CHECKS:
            d["by_check"][k] = {"caught": sum(r["fires"][k] for r in sel),
                                "certified_wrong_postings_prevented": sum(r["certified_wrong"] for r in sel if r["fires"][k]),
                                "caught_by_this_check_alone": sum(r["fires"][k] and not caught(r, [x for x in CHECKS if x != k]) for r in sel)}
        d["all_four"] = {"caught": sum(caught(r, CHECKS) for r in sel),
                         "certified_wrong_postings_prevented": sum(r["certified_wrong"] for r in sel if caught(r, CHECKS))}
        d["without"] = {k: {"caught": sum(caught(r, [x for x in CHECKS if x != k]) for r in sel),
                            "certified_wrong_postings_prevented": sum(r["certified_wrong"] for r in sel if caught(r, [x for x in CHECKS if x != k]))}
                        for k in CHECKS}
        d["cheapest_first"] = [{"up_to": k, "caught": sum(caught(r, CHEAPEST_FIRST[:i + 1]) for r in sel),
                                "certified_wrong_postings_prevented": sum(r["certified_wrong"] for r in sel if caught(r, CHEAPEST_FIRST[:i + 1]))}
                               for i, k in enumerate(CHEAPEST_FIRST)]
        d["no_replay"] = d["without"]["replay"]
        left = [r for r in sel if not caught(r, CHECKS)]
        d["left_for_a_person"] = {"misreadings": len(left), "of_which_change_no_posting_in_this_history": sum(r["wrong_postings"] == 0 for r in left),
                                  "certified_wrong_postings": sum(r["certified_wrong"] for r in left)}
        return d

    summary = {"all": block(rows), "planter A": block([r for r in rows if r["planter"] == "A"]),
               "planter B": block([r for r in rows if r["planter"] == "B"])}
    classes = sorted({r["error_class"] for r in rows})
    by_class = {}
    for cl in classes:
        sel = [r for r in rows if r["error_class"] == cl]
        by_class[cl] = dict({k: sum(r["fires"][k] for r in sel) for k in CHECKS}, n=len(sel),
                            none=sum(not caught(r, CHECKS) for r in sel), certified_wrong_left=sum(r["certified_wrong"] for r in sel if not caught(r, CHECKS)),
                            none_of_three=sum(not caught(r, TEXT_CHECKS) for r in sel),
                            certified_wrong_left_without_replay=sum(r["certified_wrong"] for r in sel if not caught(r, TEXT_CHECKS)))
    rep = [r["first_rejected"] for r in rows if r["fires"]["replay"]]
    replay_need = {"caught": len(rep), "with_1_month": sum(x <= 1 for x in rep), "with_3_months": sum(x <= 3 for x in rep),
                   "with_6_months": sum(x <= 6 for x in rep), "before_first_wrong_posting": sum(
                       1 for r in rows if r["fires"]["replay"] and r["first_wrong"] and r["first_rejected"] < r["first_wrong"]),
                   "misreadings_with_a_wrong_posting": sum(r["wrong_postings"] > 0 for r in rows)}
    auth = [r for r in rows if "authored_text" in r]
    authored = {"misreadings": len(auth), "grounding": sum(r["authored_text"]["grounding"] for r in auth),
                "coverage": sum(r["authored_text"]["coverage"] for r in auth),
                "grounding_on_plain_text_same_records": sum(r["fires"]["grounding"] for r in auth),
                "coverage_on_plain_text_same_records": sum(r["fires"]["coverage"] for r in auth)}

    os.makedirs(OUT, exist_ok=True)
    result = {"schema": "f1/1", "library_level": "exact", "consistency_rules_kept": rules, "consistency_rules_dropped": dict(broken),
              "false_alarms": {g: dict(v) for g, v in sorted(fa.items())},
              "false_alarm_kinds": {"%s | %s" % g: dict(v) for g, v in sorted(kinds.items())},
              "planted": summary, "by_class": by_class, "replay_history_needed": replay_need, "authored_text_subset": authored, "rows": rows}
    io.write_json(os.path.join(OUT, "f1_results.json"), result)

    L = ["# F1: deterministic checks on a reading of a contract", "",
         "Generated by `experiments/f1_checks.py`. No model calls. Gate level: exact.", "",
         "## False alarms on correct readings", "",
         "| Correct readings | Number | Consistency | Grounding | Coverage | Replay | Any check |", "|---|---|---|---|---|---|---|"]
    for g, v in sorted(fa.items()):
        L.append("| %s | %d | %s |" % (g, v["n"], " | ".join(str(v[k]) for k in CHECKS + ["any"])))
    L += ["", "Consistency rules kept: %d of %d. Dropped because an answer key breaks them: %s." % (
        len(rules), len(C.RULES), ", ".join("%s (%d keys)" % kv for kv in sorted(broken.items())) or "none"), "",
        "## Catches on planted misreadings (plain contract text)", "",
        "| | Planter A | Planter B | Both |", "|---|---|---|---|"]
    order = ["planter A", "planter B", "all"]
    L.append("| Misreadings | %s |" % " | ".join(str(summary[o]["misreadings"]) for o in order))
    for k in CHECKS:
        L.append("| Caught by %s | %s |" % (k, " | ".join(pct(summary[o]["by_check"][k]["caught"], summary[o]["misreadings"]) for o in order)))
    L.append("| Caught by any of the four | %s |" % " | ".join(pct(summary[o]["all_four"]["caught"], summary[o]["misreadings"]) for o in order))
    L.append("| Caught without replay (three checks) | %s |" % " | ".join(pct(summary[o]["no_replay"]["caught"], summary[o]["misreadings"]) for o in order))
    L += ["", "## Wrong postings the gate certifies under the misreading, and how many each check prevents", "",
          "| | Planter A | Planter B | Both |", "|---|---|---|---|"]
    L.append("| Wrong postings caused | %s |" % " | ".join(str(summary[o]["wrong_postings"]) for o in order))
    L.append("| Of those, certified under the same wrong terms | %s |" % " | ".join(str(summary[o]["certified_wrong_postings"]) for o in order))
    for k in CHECKS:
        L.append("| Prevented by %s | %s |" % (k, " | ".join(pct(summary[o]["by_check"][k]["certified_wrong_postings_prevented"], summary[o]["certified_wrong_postings"]) for o in order)))
    L.append("| Prevented by any of the four | %s |" % " | ".join(pct(summary[o]["all_four"]["certified_wrong_postings_prevented"], summary[o]["certified_wrong_postings"]) for o in order))
    L.append("| Prevented without replay | %s |" % " | ".join(pct(summary[o]["no_replay"]["certified_wrong_postings_prevented"], summary[o]["certified_wrong_postings"]) for o in order))
    s = summary["all"]
    L += ["", "## What each check adds (both planters, %d misreadings, %d certified wrong postings)" % (s["misreadings"], s["certified_wrong_postings"]), "",
          "| Check | Caught | Caught by this check alone | Caught if this check is removed | Certified wrong postings prevented if removed |", "|---|---|---|---|---|"]
    for k in CHECKS:
        L.append("| %s | %d | %d | %d | %d |" % (k, s["by_check"][k]["caught"], s["by_check"][k]["caught_by_this_check_alone"],
                                                s["without"][k]["caught"], s["without"][k]["certified_wrong_postings_prevented"]))
    L += ["", "Adding the checks cheapest first:", "", "| Checks run | Misreadings caught | Certified wrong postings prevented |", "|---|---|---|"]
    for i, step in enumerate(s["cheapest_first"]):
        L.append("| %s | %s | %s |" % (" + ".join(CHEAPEST_FIRST[:i + 1]), pct(step["caught"], s["misreadings"]),
                                       pct(step["certified_wrong_postings_prevented"], s["certified_wrong_postings"])))
    lf = s["left_for_a_person"]
    L += ["", "Left for a person after all four: %d misreadings, of which %d change no posting in the recorded history; %d certified wrong postings remain." % (
        lf["misreadings"], lf["of_which_change_no_posting_in_this_history"], lf["certified_wrong_postings"]), "",
        "## By kind of misreading", "",
        "The last two columns are the case of a new contract, where there is no history to replay.", "",
        "| Kind | Number | Consistency | Grounding | Coverage | Replay | Caught by none of the four | Missed by the three without replay | Certified wrong postings those leave |",
        "|---|---|---|---|---|---|---|---|---|"]
    for cl in classes:
        b = by_class[cl]
        L.append("| %s | %d | %d | %d | %d | %d | %d | %d | %d |" % (cl.replace("_", " "), b["n"], b["consistency"], b["grounding"], b["coverage"], b["replay"],
                                                              b["none"], b["none_of_three"], b["certified_wrong_left_without_replay"]))
    L.append("| all | %d | %d | %d | %d | %d | %d | %d | %d |" % tuple(
        [len(rows)] + [sum(by_class[c][k] for c in classes) for k in CHECKS + ["none", "none_of_three", "certified_wrong_left_without_replay"]]))
    L += ["", "## How much history replay needs", "",
          "Replay caught %d misreadings: %d within the first month of recorded postings, %d within three, %d within six." % (
              replay_need["caught"], replay_need["with_1_month"], replay_need["with_3_months"], replay_need["with_6_months"]),
          "Of the %d misreadings that cause a wrong posting, replay rejects an earlier correct posting before the first wrong one in %d." % (
              replay_need["misreadings_with_a_wrong_posting"], replay_need["before_first_wrong_posting"]),
          "A new contract has no history, so replay adds nothing there.", "",
          "## Same misreadings against realistic contract text", "",
          "%d of the misreadings are on contracts that also have a model-written legal text. Grounding caught %d on that text (%d on the plain text); coverage caught %d (%d on the plain text)." % (
              authored["misreadings"], authored["grounding"], authored["grounding_on_plain_text_same_records"], authored["coverage"], authored["coverage_on_plain_text_same_records"]), "",
          "## How to read these numbers", "",
          "- **Replay is scored with hindsight.** It replays every recorded correct posting, including those dated after the misreading would already have caused a wrong one. That fits a contract brought in with an audited history. For a contract processed from its first month, see the count of misreadings replay rejects before the first wrong posting, and the rows without replay.",
          "- **Zero false alarms is a property of these texts.** Both kinds of contract text here were written from the term sheet and state only figures the terms use. Real contracts state figures the terms do not use (liability caps, interest, notice periods), so coverage will fire on them unless the reading marks those figures as not operative.",
          "- **Each misreading is one fault in otherwise correct terms.** %d of the %d records could not be run by the ledger simulator at all and count as changing no posting." % (
              sum(r["unusable"] for r in rows), len(rows)),
          "- **The checks' author knew the kinds of misreading planted.** The checks were written from a general description (state in the text, used by a term, self-consistent, consistent with history), adjusted only on correct readings, then run once on the planted set. Fresh misreadings planted after the checks were fixed would be a cleaner test.",
          "- **All authors are Anthropic models.** Shared blind spots between the planters and the checks' author are not controlled.", ""]
    with open(os.path.join(OUT, "F1_TABLES.md"), "w") as f:
        f.write("\n".join(L))
    print("\n" + "\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
