"""The contract reader behind the demo page's workbench.     .venv/bin/python tests/test_reader.py

No model is called: reads go through a stand-in. What is checked:

  - the reader's prompt is the one the extraction experiment measured;
  - extract/api.py's check() reports what extract/checks.py finds, no more and no less;
  - the positions it reports for a figure are where the text states that figure;
  - a read keeps the contract text and the reply out of its log, stops at its spending limit,
    and turns a refusal or an unreadable reply into a plain error;
  - the saved readings the public page shows were made from the text it shows.
"""
from __future__ import annotations

import copy
import glob
import json
import os
import sys
import tempfile

sys.path.insert(0, ".")
sys.path.insert(0, "tests")
sys.path.insert(0, "ui")
from core import io                         # noqa: E402
from experiments import llm                 # noqa: E402
from extract import agent                   # noqa: E402
from extract import api as X                # noqa: E402
from extract import checks as C             # noqa: E402
from generator import termsheet             # noqa: E402
import test_gate_cases as T                 # noqa: E402

M3_LOG = os.path.join("experiments", "results", "m3", "calls.jsonl")
TEXTS = sorted(glob.glob(os.path.join("data", "v1", "contracts", "*", "text", "*.md")))


def demo():
    return [(t, termsheet.render(t)) for t in (T.fp_terms(), T.tm_terms(judgment=True), T.rt_terms())]


def test_prompt_is_the_one_the_experiment_measured():
    with open(M3_LOG) as f:
        logged = {json.loads(line)["system_sha256"] for line in f if line.strip()}
    assert logged == {io.sha256(agent.system_prompt())}, "the reader's prompt differs from the prompt of the logged extraction calls"
    from experiments import m3_extract
    assert m3_extract.system_prompt is agent.system_prompt and m3_extract.parse_json is agent.parse_json


def test_figure_positions_match_the_figures_the_checks_use():
    assert len(TEXTS) >= 240
    for path in TEXTS:
        text = io.read_text(path)
        want, got = C.text_figures(text), {k: set() for k in ("money", "percent", "date", "hours", "count")}
        for kind, value, a, b in C.figure_spans(text):
            assert 0 <= a < b <= len(text), path
            got[kind].add(value)
        assert got == want, path
    text = "Fee: $1,250.50, due March 3, 2026. Holdback 7.5%."
    spans = {(k, text[a:b]) for k, _, a, b in C.figure_spans(text)}
    assert {("money", "$1,250.50"), ("date", "March 3, 2026"), ("percent", "7.5%")} <= spans


def test_check_reports_what_the_checks_find():
    for terms, text in demo():
        out = X.check({"terms": terms, "text": text})
        assert out["ok"] and out["open"] == 0 and [c["id"] for c in out["checks"]] == ["consistency", "grounding", "coverage"]
        for v in out["values"]:
            assert v["grounded"] and v["spans"], v
            if v["kind"] == "name":
                assert all(text[a:b].lower() == v["show"].lower() for a, b in v["spans"])
        figures = C.text_figures(text)
        assert {f["show"] for f in out["figures"] if f["kind"] == "money"} == {C._show("money", m) for m in figures["money"]}
        assert all(f["used"] for f in out["figures"])
    terms, text = demo()[0]
    wrong = copy.deepcopy(terms)
    wrong["clauses"][0]["total"] = 23400000                # the fee misread as $234,000
    out = X.check({"terms": wrong, "text": text})
    by = {c["id"]: c["findings"] for c in out["checks"]}
    assert len(by["consistency"]) == len(C.consistency(wrong)) == 2
    assert [f["path"] for f in by["grounding"]] == [f["field"] for f in C.grounding(wrong, text)] == ["clauses[fixed_fee].total"]
    assert [f["show"] for f in by["coverage"]] == [f["value"] for f in C.coverage(wrong, text)] == ["$240,000"]
    assert out["open"] == 4
    assert "$216,000" in by["consistency"][0]["detail"] and "does not equal" in by["consistency"][0]["detail"]
    fee = [v for v in out["values"] if v["path"] == "clauses[fixed_fee].total"][0]
    assert not fee["grounded"] and fee["spans"] == [] and fee["label"] == "Fixed fee · total"
    unused = [f for f in out["figures"] if not f["used"]]
    assert [text[f["start"]:f["end"]] for f in unused] == ["$240,000"]


def test_check_without_text_and_with_bad_terms():
    terms, _ = demo()[0]
    out = X.check({"terms": terms})
    assert out["ok"] and not out["has_text"] and [c["skipped"] for c in out["checks"]] == [False, True, True] and out["open"] == 0
    assert X.check({"text": "x"})["ok"] is False and X.check({"terms": {"shape": "fixed_price"}})["ok"] is False
    broken = {"shape": "fixed_price", "clauses": [{"type": "fixed_fee", "total": 10}, {"type": "milestones", "items": [{"id": "M1", "amount": "five"}]}]}
    out = X.check({"terms": broken, "text": "x"})          # an amount that is not a number: reported, not raised
    assert out["ok"] is False and "could not be checked" in out["error"]
    odd = {"shape": "fixed_price", "clauses": [None, 3, {"type": "fixed_fee", "total": "a lot"}], "change_orders": "none"}
    assert X.check({"terms": odd, "text": "x"})["open"] > 0   # junk the checks can step over shows up as findings
    for bad in ("not json", "[]"):
        assert json.loads(X.handle("check", bad))["ok"] is False and json.loads(X.handle("read", bad))["ok"] is False
    assert json.loads(X.handle("nothing", "{}"))["ok"] is False


def test_positions_count_as_the_page_counts():
    terms, text = demo()[0]
    shifted = "\U0001F4C4 " + text                         # a character a browser counts as two
    out = X.check({"terms": terms, "text": shifted})
    units = shifted.encode("utf-16-le")
    for f in out["figures"]:
        assert units[2 * f["start"]:2 * f["end"]].decode("utf-16-le") in shifted and f["start"] >= 3
    fee = [v for v in out["values"] if v["path"] == "clauses[fixed_fee].total"][0]
    assert all(units[2 * a:2 * b].decode("utf-16-le") == "$240,000" for a, b in fee["spans"])


def stand_in(output, ok=True, stop="end_turn", cost=0.01):
    def call(model, text, meta, guard):
        guard.add(cost)
        return {"ok": ok, "output": output, "usage": {"input_tokens": 100, "output_tokens": 50}, "cost_usd": cost, "latency_s": 0.2,
                "stop_reason": stop, "model_served": model}
    return call


def test_read_returns_terms_and_their_checks():
    terms, text = demo()[1]
    reply = "Here are the terms.\n```json\n" + json.dumps({k: v for k, v in terms.items() if k != "contract_id"}) + "\n```"
    guard = llm.Budget(1.0, 0.0)
    out = X.read({"text": text, "model": "claude-haiku-5-5"}, call=stand_in(reply), guard=guard)
    assert out["ok"] and out["terms"] == {k: v for k, v in terms.items() if k != "contract_id"}
    assert out["check"]["ok"] and out["check"]["open"] == 0
    r = out["reading"]
    assert r["model"] == "claude-haiku-5-5" and r["cost_usd"] == 0.01 and r["system_sha256"] == io.sha256(agent.system_prompt()) and r["text_sha256"] == io.sha256(text)
    assert guard.used == 0.01


def test_a_read_made_in_the_browser_is_the_same_read():
    """Where no server holds a key, the page makes the model call itself with the visitor's key.
    It must send what read() sends, and its reply must be handled as read() handles it."""
    terms, text = demo()[1]
    want = {k: v for k, v in terms.items() if k != "contract_id"}
    q = X.request({"text": text, "model": "claude-sonnet-5-5"})
    assert q["ok"] and q["system_sha256"] == io.sha256(agent.system_prompt()) and q["text_sha256"] == io.sha256(text)
    body = q["body"]
    assert body["model"] == "claude-sonnet-5-5" and body["max_tokens"] == X.MAX_OUTPUT_TOKENS and body["output_config"] == {"effort": "medium"}
    assert body["system"][0]["text"] == agent.system_prompt() and body["messages"] == [{"role": "user", "content": text}]
    assert "key" not in json.dumps(q).lower().replace("answer key", ""), "the request the page is handed carries no credential"
    assert X._PRICES == {m: llm.PRICES[m] for m in X._PRICES} and set(X._PRICES) == {m["id"] for m in X.MODELS}
    reply = {"model": "claude-sonnet-5-5", "stop_reason": "end_turn", "usage": {"input_tokens": 1000, "output_tokens": 500},
             "content": [{"type": "text", "text": "```json\n" + json.dumps(want) + "\n```"}]}
    out = X.parsed({"text": text, "model": "claude-sonnet-5-5", "response": reply, "latency_s": 3.2})
    same = X.read({"text": text, "model": "claude-sonnet-5-5"}, call=stand_in(reply["content"][0]["text"]), guard=llm.Budget(1.0, 0.0))
    assert out["ok"] and out["terms"] == want == same["terms"] and out["check"] == same["check"]
    r = out["reading"]
    assert r["via"] == "browser" and same["reading"]["via"] == "server" and r["latency_s"] == 3.2
    assert r["cost_usd"] == round(llm.cost_usd("claude-sonnet-5-5", reply["usage"]), 6) and r["text_sha256"] == io.sha256(text)
    # a refusal, a cut-off reply, an API error and nonsense each come back as a plain error
    assert "declined" in X.parsed({"text": text, "response": dict(reply, stop_reason="refusal")})["error"]
    assert "cut off" in X.parsed({"text": text, "response": dict(reply, stop_reason="max_tokens")})["error"]
    bad_key = X.parsed({"text": text, "response": {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}})
    assert bad_key["ok"] is False and "invalid x-api-key" in bad_key["error"]
    assert X.parsed({"text": text, "response": "nope"})["ok"] is False and X.parsed({"text": " ", "response": reply})["ok"] is False
    assert X.request({"text": "x" * (X.MAX_TEXT + 1)})["ok"] is False and X.request({"text": text, "model": "other"})["ok"] is False
    assert json.loads(X.handle("request", json.dumps({"text": text})))["body"]["model"] == X.DEFAULT_MODEL


def test_read_refuses_before_spending():
    _, text = demo()[0]
    spent = []
    call = lambda *a: spent.append(1) or {}                # noqa: E731
    assert X.read({"text": "   "}, call=call, guard=llm.Budget(1, 0))["ok"] is False
    assert X.read({"text": "x" * (X.MAX_TEXT + 1)}, call=call, guard=llm.Budget(1, 0))["ok"] is False
    assert X.read({"text": text, "model": "another-model"}, call=call, guard=llm.Budget(1, 0))["ok"] is False
    over = X.read({"text": text, "model": "claude-opus-5-5"}, call=call, guard=llm.Budget(0.05, 0.0))
    assert over["ok"] is False and "spending limit" in over["error"]
    assert not spent, "a refused read must not reach the model"


def test_read_reports_a_reply_it_cannot_use():
    _, text = demo()[0]
    g = llm.Budget(5.0, 0.0)
    assert "declined" in X.read({"text": text}, call=stand_in("", ok=False, stop="refusal"), guard=g)["error"]
    assert "cut off" in X.read({"text": text}, call=stand_in("{", ok=False, stop="max_tokens"), guard=g)["error"]
    out = X.read({"text": text}, call=stand_in("I could not find any terms."), guard=g)
    assert out["ok"] is False and out["raw"] == "I could not find any terms." and "terms" not in out
    assert X.read({"text": text}, call=stand_in('```json\n{"shape": "fixed_price"}\n```'), guard=g)["ok"] is False


def test_the_log_of_a_read_keeps_no_text():
    class Usage:
        input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens = 120, 40, 0, 0

    class Block:
        type, text = "text", '```json\n{"clauses": []}\n```'

    class Message:
        usage, content, model, stop_reason, _request_id = Usage(), [Block()], "claude-haiku-5-5", "end_turn", "req_test"

    class Client:
        def with_options(self, **kw):
            return self
        messages = property(lambda self: self)

        def create(self, **kw):
            return Message()

    secret = "CONFIDENTIAL: the fee is $987,654 and the client is Example Holdings."
    with tempfile.TemporaryDirectory() as d:
        kept, bare = os.path.join(d, "kept.jsonl"), os.path.join(d, "bare.jsonl")
        full = llm.call(Client(), "claude-haiku-5-5", "system", secret, kept, {"arm": "sample"})
        rec = llm.call(Client(), "claude-haiku-5-5", "system", secret, bare, {"arm": "read"}, keep_text=False)
        assert rec["output"] == full["output"] == Block.text and rec["user"] == secret        # the caller still gets the reply
        assert "987,654" in io.read_text(kept)
        line = io.read_text(bare)
        logged = json.loads(line)
        assert "987,654" not in line and "Example Holdings" not in line and "clauses" not in line
        assert "user" not in logged and "output" not in logged
        assert logged["user_sha256"] == io.sha256(secret) and logged["user_chars"] == len(secret) and logged["cost_usd"] == rec["cost_usd"]


def test_saved_readings_are_of_the_text_the_page_shows():
    import build_data as B
    reader = B.reader()
    assert reader["prompt_sha256"] == io.sha256(agent.system_prompt()) and reader["default_model"] in [m["id"] for m in reader["models"]]
    samples = {s["id"]: s for s in reader["samples"]}
    assert set(samples) >= {"demo-fp", "demo-tm", "demo-rt"}
    for t in B.workbench()["templates"]:
        assert t["sample"] in samples and samples[t["sample"]]["title"] == t["terms"]["project_name"]
    for s in reader["samples"]:
        for model, saved in s["readings"].items():
            assert saved["reading"]["text_sha256"] == io.sha256(s["text"]), (s["id"], model)
            assert saved["reading"]["system_sha256"] == io.sha256(agent.system_prompt()), (s["id"], model)
            assert X.check({"terms": saved["terms"], "text": s["text"]})["ok"], (s["id"], model)
    for d in B.demo_samples():                              # a saved reading of an example is that example's terms
        for model, saved in samples[d["id"]]["readings"].items():
            assert saved["terms"] == {k: v for k, v in d["terms"].items() if k != "contract_id"}, (d["id"], model)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
        except AssertionError as e:
            failed += 1
            print("FAIL %s\n     %s" % (name, str(e).replace("\n", "\n     ")))
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("ERROR %s: %s: %s" % (name, type(e).__name__, e))
    print("%d passed, %d failed" % (len(tests) - failed, failed))
    sys.exit(1 if failed else 0)
