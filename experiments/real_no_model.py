"""The part of the real-contract run that needs no model.     .venv/bin/python experiments/real_no_model.py

For each real contract with a proposed answer key (experiments/real/keys.json):

  1. the three no-model checks on a reading (extract/checks.py), with the proposed key as the
     reading and the downloaded contract as the text: does the key agree with itself, is every
     figure in it stated in the contract, and which figures in the contract does it not use;
  2. the gate on a made-up delivery history: the ledger simulator posts each month under the
     proposed key and the gate is asked to certify every month end, at each library level;
  3. the gate's answer when told the truth about where the key came from: a model wrote it from
     the contract and nobody has confirmed it.

The contract texts are not in this repository (data/real/ is excluded from git; download them
with experiments/real_fetch.py). Without a text, step 1 is skipped for that contract and the
rest still runs. The delivery histories are invented: real contracts come with no timecards.

Writes experiments/results/real/real_no_model.json and REAL_NO_MODEL.md. No model calls.
"""
from __future__ import annotations

import collections
import datetime
import json
import os
import sys

sys.path.insert(0, ".")
from core import io                                  # noqa: E402
from extract import checks as C                      # noqa: E402
from gate import gate as G                           # noqa: E402
from generator import oracle as O                    # noqa: E402
from generator import reference as R                 # noqa: E402
from invariants.library import Library               # noqa: E402

KEYS = os.path.join("experiments", "real", "keys.json")
OUT = os.path.join("experiments", "results", "real")
LEVELS = ("brief", "curated", "exact")


def weekly_timecards(assignment, first_monday, weeks, hours_q):
    day = datetime.date.fromisoformat(first_monday)
    return [{"id": "TC-%d" % (i + 1), "assignment": assignment, "week_start": (day + datetime.timedelta(weeks=i)).isoformat(),
             "hours_q": list(hours_q), "status": "Approved", "billable": True} for i in range(weeks)]


def history_for(entry):
    h = {"schema": "history/1", "contract_id": entry["terms"]["contract_id"], "approvals": [], "claims": [],
         "determinations": [], "assignments": [], "timecards": []}
    made = entry["made_up_history"]
    h["approvals"] = [{"milestone": m, "actual_date": d} for m, d in made.get("approvals", [])]
    for a in made.get("assignments", []):
        h["assignments"].append({k: a[k] for k in ("id", "resource", "role", "start_date", "end_date", "weekday_hours_q")})
        h["timecards"] += weekly_timecards(a["id"], a["first_monday"], a["weeks"], a["weekday_hours_q"])
    for i, tc in enumerate(h["timecards"]):
        tc["id"] = "TC-%d" % (i + 1)
    return h


def run(entry):
    terms, slug = entry["terms"], entry["slug"]
    row = {"slug": slug, "title": entry["title"], "shape": terms["shape"], "terms_sha256": io.sha256(terms)}
    path = os.path.join("data", "real", slug, "contract.txt")
    row["consistency"] = [f["rule"] for f in C.consistency(terms)]
    if os.path.exists(path):
        text = io.read_text(path)
        row["text"] = {"chars": len(text), "sha256": io.sha256(text)}
        row["not_in_text"] = [{"field": f["field"], "value": f["value"]} for f in C.grounding(terms, text)]
        unused = C.coverage(terms, text)
        row["in_text_unused"] = {"count": len(unused), "by_kind": dict(collections.Counter(f["kind"] for f in unused)),
                                 "values": [f["value"] for f in unused]}
    else:
        row["text"] = None
    history = history_for(entry)
    ledger = O.simulate(terms, history)
    points = R.month_points(ledger)
    row["months"] = len(points)
    row["billed"] = sum(i["amount"] for e in ledger["billing_events"] for i in e["items"])
    row["recognised"] = sum(ln["amount"] for ln in ledger["recognition"])
    row["gate"] = {}
    for level in LEVELS:
        lib, c, why = Library(level=level), collections.Counter(), set()
        for as_of in points:
            v = G.check(terms, history, R.prior_ledger(ledger, as_of), R.billing_action(terms["contract_id"], ledger, as_of), library=lib)
            c[v["result"]] += 1
            why.update((v.get("unknown") or {}).get("uncovered", []))
            why.update(x["text"] for x in v["counterexamples"][:1])
        row["gate"][level] = {"certified": c["PASS"], "blocked": c["FAIL"], "to_a_person": c["UNKNOWN"], "why": sorted(why)[:4]}
    # told the truth about the key: a model wrote it from the contract, and nobody has confirmed it
    first = points[0]
    v = G.check(terms, history, R.prior_ledger(ledger, first), R.billing_action(terms["contract_id"], ledger, first),
                provenance={"source": "model_read", "model": entry["key_written_by"], "text_sha256": (row["text"] or {}).get("sha256")})
    row["unconfirmed"] = {"result": v["result"], "reason": v["reason"], "text": (v["unknown"].get("unconfirmed") or [""])[0]}
    return row


def main() -> int:
    entries = io.read_json(KEYS)
    rows = [run(e) for e in entries]
    os.makedirs(OUT, exist_ok=True)
    io.write_json(os.path.join(OUT, "real_no_model.json"), {"contracts": rows})
    usd = lambda c: "$%s" % format(c / 100.0, ",.2f").replace(".00", "")   # noqa: E731
    L = ["# Real contracts: what can be checked without a model", "",
         "Proposed answer keys from `experiments/real/keys.json`, written by a model reading each contract and **not confirmed by a person**. "
         "Delivery histories are made up. Made by `experiments/real_no_model.py`; no model calls.", "",
         "## The proposed key against the contract text", "",
         "| Contract | Key agrees with itself | Figures in the key not stated in the text | Amounts, percentages and dates in the text the key does not use |", "|---|---|---|---|"]
    for r in rows:
        if r["text"] is None:
            L.append("| %s | %s | text not downloaded | text not downloaded |" % (r["title"], "yes" if not r["consistency"] else ", ".join(r["consistency"])))
            continue
        k = r["in_text_unused"]["by_kind"]
        L.append("| %s | %s | %s | %d (%s) |" % (
            r["title"], "yes" if not r["consistency"] else ", ".join(r["consistency"]),
            ", ".join("%s %s" % (f["field"], f["value"]) for f in r["not_in_text"]) or "none",
            r["in_text_unused"]["count"], ", ".join("%d %s" % (k[x], x) for x in sorted(k)) or "none"))
    L += ["", "## The gate on a made-up history under the proposed key", "",
          "| Contract | Shape | Months posted | Billed | Certified: brief / curated / exact | Blocked | Sent to a person |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        g = r["gate"]
        L.append("| %s | %s | %d | %s | %s | %s | %s |" % (
            r["title"], r["shape"].replace("_", " "), r["months"], usd(r["billed"]),
            " / ".join("%d of %d" % (g[lv]["certified"], r["months"]) for lv in LEVELS),
            " / ".join(str(g[lv]["blocked"]) for lv in LEVELS), " / ".join(str(g[lv]["to_a_person"]) for lv in LEVELS)))
    L += ["", "The simulator and the gate share the proposed key here, so a certified month shows that the library has rules for this contract's terms. "
          "It does not show that the key is the right reading of the contract.", "",
          "## The gate when told where the key came from", ""]
    for r in rows:
        L.append("- **%s:** %s (%s). %s" % (r["title"], r["unconfirmed"]["result"], r["unconfirmed"]["reason"], r["unconfirmed"]["text"]))
    with open(os.path.join(OUT, "REAL_NO_MODEL.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
