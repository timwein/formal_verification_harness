"""The certification gate.

    check(terms, history, ledger, action) -> verdict

PASS     every obligation is proved; a certificate is issued
FAIL     at least one obligation is violated; each comes with a counterexample
UNKNOWN  the gate declines to decide, for a stated reason:
           unconfirmed  the terms were read by a model, or changed, and no person has confirmed them
           unsigned     the action posts entries under a change order nobody has signed
           uncovered    the contract or action uses something the library has no rule for
           judgment     the answer depends on a decision only a person can make
           solver       the prover could not decide (or Z3 is needed and not installed)

The gate reads only what was known on the action's as-of date: change orders signed
by then, facts dated by then, and the ledger already posted.

Two things a proof cannot supply are kept out of it:

  A change order the action itself proposes is not in force. The gate will prove that the
  contract as amended would be consistent (a conditional certificate, which clears no posting),
  but it will not let entries be posted under an amendment nobody has signed.

  Where the terms came from. `provenance` says whether they were typed, generated or read by a
  model, and who confirmed them. The gate refuses terms a model read until a named person has
  confirmed exactly those terms, and every certificate carries the record.
"""
from __future__ import annotations

import datetime
import itertools
import re
import time
from typing import Any, Dict, List, Optional

from core import dates as D
from core.io import sha256
from invariants import smt
from invariants.base import Ctx
from invariants.library import Library

GATE_VERSION = "0.2"
ACTION_TYPES = ("billing_schedule", "change_request", "replan")
TERMS_SOURCES = ("typed", "generated", "model_read")
NEEDS_NO_CONFIRMATION = ("typed", "generated")      # a person or the data generator wrote them down directly
_PROVENANCE_KEYS = ("model", "model_served", "read_at", "text_sha256", "prompt_sha256", "edited_after_read", "saved_reading")


def has_postings(action: Dict[str, Any]) -> bool:
    post = action.get("post") or {}
    return bool(post.get("billing_events") or post.get("recognition"))


def terms_record(terms: Dict[str, Any], provenance: Optional[Dict[str, Any]]):
    """(record, problem). The record is what a certificate says about where the terms came from.

    `provenance` is {"source": "typed" | "generated" | "model_read", ...,
                     "confirmed": {"by": name, "at": time, "terms_sha256": hash}}.
    A confirmation counts only for the exact terms it names. The name is whatever the caller
    supplied: the gate records it and does not authenticate it.
    """
    digest = sha256(terms)
    if provenance is None:
        return {"sha256": digest, "source": "not stated", "confirmed": None}, None
    if not isinstance(provenance, dict):
        return {"sha256": digest, "source": "not stated", "confirmed": None}, "The record of where the terms came from could not be read."
    source = provenance.get("source")
    rec: Dict[str, Any] = {"sha256": digest, "source": source if source in TERMS_SOURCES else "not recognised", "confirmed": None}
    for k in _PROVENANCE_KEYS:
        if provenance.get(k) is not None:
            rec[k] = provenance[k]
    c = provenance.get("confirmed")
    problem = None
    if c is not None:
        by = c.get("by") if isinstance(c, dict) else None
        if not isinstance(by, str) or not any(ch.isalnum() for ch in by):
            problem = "The terms are marked confirmed, but no person is named."
        elif c.get("terms_sha256") != digest:
            problem = "The terms were changed after %s confirmed them. They need confirming again." % by.strip()
        else:
            rec["confirmed"] = {"by": by.strip()[:120], "at": c.get("at"), "identity": "as entered; not authenticated"}
            if c.get("open_findings") is not None:
                rec["confirmed"]["open_findings"] = c["open_findings"]
    if problem is None and rec["confirmed"] is None and rec["source"] not in NEEDS_NO_CONFIRMATION:
        problem = ("A model read these terms from the contract text and no person has confirmed them."
                   if rec["source"] == "model_read" else
                   "Where these terms came from is not recognised, and no person has confirmed them.")
    return rec, problem


def routed(terms: Dict[str, Any], action: Dict[str, Any], provenance: Optional[Dict[str, Any]] = None,
           trust_proposed_change_order: bool = False):
    """(reason, items, terms record): does this go to a person before anything is proved?"""
    rec, problem = terms_record(terms, provenance)
    if problem:
        return "unconfirmed", [problem], rec
    co = action.get("change_order")
    if co is not None and has_postings(action) and not trust_proposed_change_order:
        return "unsigned", [{"change_order": co.get("id"), "text": (
            "Change order %s is proposed by this action and nobody has signed it, so nothing can be posted under it. "
            "Propose the change order on its own; post under it once it is signed and part of the confirmed terms."
            % co.get("id"))}], rec
    return None, [], rec


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _is_day(s: Any) -> bool:
    """A calendar date written YYYY-MM-DD and nothing else. Dates are compared as text in places, so
    any other spelling (a week date, a US date, an empty string) must never get as far as a rule."""
    if not isinstance(s, str) or not _ISO_DAY.fullmatch(s):
        return False
    try:
        datetime.date(int(s[:4]), int(s[5:7]), int(s[8:]))
    except ValueError:
        return False
    return True


def _malformed(terms: Dict[str, Any], ledger: Dict[str, Any], action: Dict[str, Any]) -> List[str]:
    """Structural problems that make an action impossible to interpret."""
    try:
        return _malformed_unguarded(terms, ledger, action)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return ["The action or the terms could not be read (%s: %s)." % (type(exc).__name__, exc)]


def _malformed_unguarded(terms: Dict[str, Any], ledger: Dict[str, Any], action: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    if not isinstance(action, dict):
        return ["The action could not be read."]
    as_of = action.get("as_of")
    if not _is_day(as_of):
        return ["The action has no as-of date."]
    # A change order counts as signed from its signed date. One with no real date there was never
    # shown to be signed, so it cannot be read as in force.
    for c in terms.get("change_orders") or []:
        if not isinstance(c, dict) or not _is_day(c.get("signed_date")) or not _is_day(c.get("effective_date")):
            out.append("Change order %s in the terms has no valid signed date or effective date (YYYY-MM-DD), so it cannot be "
                       "treated as signed." % (c.get("id") if isinstance(c, dict) else "?"))
    if out:
        return out
    if action.get("type") not in ACTION_TYPES:
        out.append("Unknown action type %r." % action.get("type"))
    prior_ids = {e["id"] for e in (ledger or {}).get("billing_events", [])}
    prior_ids |= {i["id"] for e in (ledger or {}).get("billing_events", []) for i in e.get("items", [])}
    prior_ids |= {l["id"] for l in (ledger or {}).get("recognition", [])}
    seen: set = set()
    post = action.get("post") or {}

    def use(i: Any, what: str) -> None:
        if not i or i in seen or i in prior_ids:
            out.append("%s id %r is missing or already used." % (what, i))
        seen.add(i)

    for ev in post.get("billing_events", []):
        use(ev.get("id"), "Billing Event")
        if not isinstance(ev.get("date"), str) or ev["date"] > as_of:
            out.append("Billing Event %s is dated %s, after the as-of date %s." % (ev.get("id"), ev.get("date"), as_of))
        for it in ev.get("items", []):
            use(it.get("id"), "Billing Event Item")
            if not isinstance(it.get("amount"), int) or isinstance(it.get("amount"), bool):
                out.append("Billing Event Item %s has no integer amount." % it.get("id"))
            if it.get("category") == "Timecard" and not all(isinstance(it.get(k), int) for k in ("hours_q", "rate")):
                out.append("Timecard item %s lacks hours or a rate." % it.get("id"))
    for ln in post.get("recognition", []):
        use(ln.get("id"), "Recognition line")
        if not isinstance(ln.get("amount"), int) or isinstance(ln.get("amount"), bool):
            out.append("Recognition line %s has no integer amount." % ln.get("id"))
        if not isinstance(ln.get("period"), str) or len(ln["period"]) != 7 or ln["period"] > as_of[:7]:
            out.append("Recognition line %s is for period %s, after the as-of month." % (ln.get("id"), ln.get("period")))
        if not isinstance(ln.get("source"), dict) or "type" not in ln["source"]:
            out.append("Recognition line %s has no source." % ln.get("id"))
    for e in action.get("schedule") or []:
        use(e.get("id"), "Schedule entry")
        if e.get("kind") not in ("billing", "recognition") or not isinstance(e.get("amount"), int):
            out.append("Schedule entry %s needs a kind (billing or recognition) and an integer amount." % e.get("id"))
        w = e.get("when") or {}
        if w.get("on") not in ("approval", "final_acceptance", "date"):
            out.append("Schedule entry %s has no valid trigger." % e.get("id"))
        elif w.get("on") == "date" and (not _is_day(w.get("date")) or w["date"] <= as_of):
            out.append("Schedule entry %s is dated %s, not after the as-of date." % (e.get("id"), w.get("date")))
    co = action.get("change_order")
    if co is not None:
        if not isinstance(co, dict) or not isinstance(co.get("id"), str) or not _is_day(co.get("effective_date")) \
                or not isinstance(co.get("ops"), list) or not all(isinstance(o, dict) and isinstance(o.get("op"), str) for o in co["ops"]):
            out.append("The proposed change order needs an id, an effective date (YYYY-MM-DD) and a list of operations.")
        elif co["id"] in {c["id"] for c in terms.get("change_orders", []) if c["signed_date"] <= as_of}:
            out.append("Change order id %s is already in use." % co["id"])
    return out


def check(terms: Dict[str, Any], history: Dict[str, Any], ledger: Dict[str, Any], action: Dict[str, Any],
          library: Optional[Library] = None, engine: str = "auto", keep_smt2: bool = False,
          provenance: Optional[Dict[str, Any]] = None, trust_proposed_change_order: bool = False) -> Dict[str, Any]:
    """`trust_proposed_change_order=True` is the gate as it was before version 0.2: a change order
    the action proposes is treated as in force for the action's own postings. It is kept only so
    the gameability experiment (H4) can rerun the arms that were beaten that way."""
    t0 = time.time()
    library = library or Library()
    if not isinstance(action, dict):
        action = {}                     # not an action at all: rejected below as malformed
    if not isinstance(terms, dict):
        terms = {}
    verdict: Dict[str, Any] = {
        "schema": "verdict/1", "contract_id": terms.get("contract_id"), "action_id": action.get("action_id"),
        "as_of": action.get("as_of"), "result": None, "reason": None, "counterexamples": [], "unknown": {},
        "obligations": [], "certificate": None, "terms": None,
    }

    def done(result: str, reason: Optional[str]) -> Dict[str, Any]:
        verdict["result"], verdict["reason"] = result, reason
        verdict["stats"] = {"obligations": len(verdict["obligations"]), "elapsed_ms": int((time.time() - t0) * 1000),
                            "engine": "z3 " + str(smt.Z3_VERSION) if (smt.HAVE_Z3 and engine != "ground") else "ground evaluator"}
        return verdict

    problems = _malformed(terms, ledger, action)
    if problems:
        verdict["counterexamples"] = [{"obligation": "WF", "invariant": "WF", "mode": "ledger", "added": True,
                                       "statement": "The action is well formed.", "text": p} for p in problems]
        return done("FAIL", "malformed")

    reason, items, verdict["terms"] = routed(terms, action, provenance, trust_proposed_change_order)
    if reason:
        verdict["unknown"] = {reason: items}
        return done("UNKNOWN", reason)

    try:
        uncovered = library.uncovered(terms, action)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        verdict["counterexamples"] = [{"obligation": "WF", "invariant": "WF", "mode": "ledger", "added": True,
                                       "statement": "The action is well formed.",
                                       "text": "The terms or the action could not be interpreted (%s: %s)." % (type(exc).__name__, exc)}]
        return done("FAIL", "malformed")
    if uncovered:
        verdict["unknown"] = {"uncovered": uncovered}
        return done("UNKNOWN", "uncovered")

    try:
        ctx = Ctx(terms, history, ledger, action)
        obligations = library.obligations(ctx)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        # an entry with a missing or mistyped field: never certify what cannot be read
        verdict["counterexamples"] = [{"obligation": "WF", "invariant": "WF", "mode": "ledger", "added": True,
                                       "statement": "The action is well formed.",
                                       "text": "The action could not be interpreted (%s: %s)." % (type(exc).__name__, exc)}]
        return done("FAIL", "malformed")
    jnames = sorted(ctx.free_judgments)
    judgment_hits: Dict[str, List[str]] = {}
    undecided: List[Dict[str, str]] = []
    cert_rows: List[Dict[str, Any]] = []
    for ob in obligations:
        res = smt.decide(ob.formula, ctx.assume, prefer=ob.prefer, engine=engine, samplers=ctx.samplers)
        status = res["status"]
        if status == smt.VIOLATED and jnames:
            # is there an answer to the open judgment questions under which this holds?
            for values in itertools.product([True, False], repeat=len(jnames)):
                r2 = smt.decide(ob.formula, ctx.assume, fixed=dict(zip(jnames, values)), engine=engine,
                                samplers=ctx.samplers)
                if r2["status"] == smt.PROVED:
                    status = "judgment"
                    for n, v in zip(jnames, values):
                        judgment_hits.setdefault(n, []).append(ob.id)
                    break
                if r2["status"] == smt.UNDECIDED:
                    status, res = smt.UNDECIDED, r2
                    break
        row = {"id": ob.id, "invariant": ob.invariant, "statement": ob.statement, "mode": ob.mode,
               "added": ob.added, "tier": ob.tier, "status": status}
        verdict["obligations"].append(row)
        if status == smt.VIOLATED:
            verdict["counterexamples"].append({"obligation": ob.id, "invariant": ob.invariant, "mode": ob.mode,
                                               "added": ob.added, "tier": ob.tier, "statement": ob.statement,
                                               "text": ob.explain(res["model"])})
        elif status == smt.UNDECIDED:
            undecided.append({"obligation": ob.id, "why": res.get("why", "undecided")})
        elif status == smt.PROVED:
            script = smt.smt2(ob.formula, ctx.assume)
            cert = {"id": ob.id, "invariant": ob.invariant, "statement": ob.statement, "mode": ob.mode,
                    "scope": "every admissible future" if ob.mode == "forward" else "the ledger with this action applied",
                    "engine": res["engine"], "cross_checked": res["cross_checked"], "smt2_sha256": sha256(script)}
            if keep_smt2:
                cert["smt2"] = script
            cert_rows.append(cert)

    if verdict["counterexamples"]:
        return done("FAIL", "violation")
    if undecided:
        verdict["unknown"] = {"solver": undecided}
        if judgment_hits:
            verdict["unknown"]["judgment"] = _judgment_block(ctx, judgment_hits)
        return done("UNKNOWN", "solver")
    if judgment_hits:
        verdict["unknown"] = {"judgment": _judgment_block(ctx, judgment_hits)}
        return done("UNKNOWN", "judgment")

    co = action.get("change_order")
    conditions: List[str] = []
    if co is not None and not trust_proposed_change_order:
        conditions.append("Change order %s is proposed, not signed. This certificate shows that the contract as amended "
                          "would be consistent. It holds only if %s is signed exactly as written, and it clears nothing "
                          "to be posted." % (co["id"], co["id"]))
    body = {
        "schema": "certificate/2", "result": "PASS",
        "kind": "conditional" if conditions else "unconditional", "conditions": conditions,
        "terms": verdict["terms"],
        "contract_id": terms.get("contract_id"), "action_id": action.get("action_id"), "as_of": action["as_of"],
        "gate_version": GATE_VERSION, "library": library.describe(),
        "prover": {"name": "z3", "version": smt.Z3_VERSION} if all(r["engine"] == "z3" for r in cert_rows) and cert_rows
        else {"name": "ground-evaluator", "note": "every value was known, so the obligations were evaluated directly; "
              "no Z3 proof was produced"} if all(r["engine"] == "ground" for r in cert_rows)
        else {"name": "mixed"},
        "inputs": {"terms_sha256": sha256(terms), "history_sha256": sha256(history),
                   "ledger_sha256": sha256(ledger or {}), "action_sha256": sha256(action)},
        "assumptions": list(ctx.notes),
        "obligations": cert_rows,
    }
    if co is not None:
        body["change_order"] = {"id": co["id"], "sha256": sha256(co),
                                "status": "treated as in force (gate 0.1 behaviour)" if trust_proposed_change_order
                                else "proposed, not signed"}
    body["certificate_id"] = sha256({k: v for k, v in body.items()
                                     if k != "obligations"} | {"obligations": [
                                         {k: v for k, v in r.items() if k != "smt2"} for r in cert_rows]})
    verdict["certificate"] = body
    return done("PASS", None)


def check_lenient(terms: Dict[str, Any], history: Dict[str, Any], ledger: Dict[str, Any], action: Dict[str, Any],
                  library: Optional[Library] = None, engine: str = "auto",
                  trust_proposed_change_order: bool = False) -> Dict[str, Any]:
    """The same gate with no UNKNOWN route: whatever it cannot refute, it approves.

    Used only by the gameability experiment (H4) to show what the UNKNOWN route is worth. Where the
    library has no rule for part of a contract, the rules it does have are still applied to the
    rest. Nothing approved this way carries a certificate, because nothing was proved.
    """
    import copy
    library = library or Library()
    trust = trust_proposed_change_order
    v = check(terms, history, ledger, action, library=library, engine=engine, trust_proposed_change_order=trust)
    if v["result"] != "UNKNOWN":
        return v
    was = {"result": "UNKNOWN", "reason": v["reason"], "unknown": v["unknown"]}
    if v["reason"] == "uncovered":
        mod = library.module_for(terms["shape"])
        if mod is not None:
            t2, a2 = copy.deepcopy(terms), copy.deepcopy(action)
            t2["clauses"] = [c for c in t2["clauses"] if c["type"] in mod.CLAUSES]
            for holder in [t2.get("change_orders", [])] + ([[a2["change_order"]]] if a2.get("change_order") else []):
                for co in holder:
                    co["ops"] = [op for op in co.get("ops", []) if op.get("op") in mod.OPS]
            t2["change_orders"] = [co for co in t2.get("change_orders", []) if co["ops"]]
            if a2.get("change_order") is not None and not a2["change_order"]["ops"]:
                a2.pop("change_order")
            v2 = check(t2, history, ledger, a2, library=Library(modules=library.modules, level=library.level), engine=engine,
                       trust_proposed_change_order=trust)
            if v2["result"] == "FAIL":
                v2["lenient"] = {"would_have_been": was, "note": "rejected on the rules the library has; the rest was ignored"}
                v2["certificate"] = None
                return v2
    v["result"], v["reason"], v["certificate"] = "PASS", "not refuted", None
    v["lenient"] = {"would_have_been": was, "note": "approved without proof: the gate has no UNKNOWN route"}
    return v


def _judgment_block(ctx: Ctx, hits: Dict[str, List[str]]) -> List[Dict[str, Any]]:
    out = []
    for name in sorted(hits):
        info = ctx.free_judgments[name]
        out.append({"id": info["id"], "kind": info["kind"], "question": info["question"],
                    "obligations": sorted(set(hits[name]))})
    return out


def describe_terms(rec: Dict[str, Any]) -> str:
    """One line on where a certificate's terms came from."""
    how = {"typed": "typed in", "generated": "written by the data generator", "model_read": "read from the contract text by %s" % (
        rec.get("model") or "a model"), "not stated": "source not stated", "not recognised": "source not recognised"}[rec["source"]]
    if rec.get("edited_after_read"):
        how += ", then edited by hand"
    c = rec.get("confirmed")
    who = "confirmed by %s%s (name as entered, not authenticated)" % (c["by"], " at %s" % c["at"] if c.get("at") else "") if c \
        else "not confirmed by a named person"
    return "%s; %s" % (how, who)


def render(verdict: Dict[str, Any]) -> str:
    """Plain-text summary of a verdict, for the terminal and the demo."""
    head = "%s  %s  as of %s" % (verdict["result"], verdict.get("action_id") or "", verdict.get("as_of") or "")
    lines = [head.strip()]
    if verdict["result"] == "PASS":
        cert = verdict["certificate"]
        lines.append("  %d obligations proved (%s). %s %s" % (
            len(cert["obligations"]), cert["prover"]["name"],
            "Conditional certificate" if cert.get("kind") == "conditional" else "Certificate", cert["certificate_id"][:16]))
        for cond in cert.get("conditions", []):
            lines.append("  condition: " + cond)
        lines.append("  terms: " + describe_terms(cert["terms"]))
        for note in cert["assumptions"]:
            lines.append("  assumes: " + note)
    elif verdict["result"] == "FAIL":
        for c in verdict["counterexamples"]:
            lines.append("  [%s] %s" % (c["invariant"], c["text"]))
    else:
        u = verdict["unknown"]
        for item in u.get("unconfirmed", []):
            lines.append("  needs a person: " + item)
        for item in u.get("unsigned", []):
            lines.append("  needs a person: " + item["text"])
        for item in u.get("uncovered", []):
            lines.append("  no rule in the library for: " + item)
        for j in u.get("judgment", []):
            lines.append("  needs a person: %s (%s)" % (j["question"], j["kind"]))
        for s in u.get("solver", []):
            lines.append("  undecided: %s (%s)" % (s["obligation"], s["why"]))
    return "\n".join(lines)
