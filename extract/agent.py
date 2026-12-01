"""The extraction agent: one model call reads a contract and returns terms/1.

The prompt holds the terms format (extract/schema.md) and nothing about how terms are billed or
checked. It is the prompt the extraction experiment measured (experiments/m3_extract.py takes it
from here) and the one the demo page's workbench uses to read a contract (extract/api.py).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))

INSTRUCTIONS = """You are setting up a professional-services contract in a billing system. Read the \
contract documents you are given (a base agreement and, where there are any, its change orders) and \
record the commercial terms in the JSON format described below.

Be exact. Transcribe every amount, rate, date, number of hours and percentage from the text; do not round, \
estimate or compute values the documents do not state. Record each change order separately, with its own \
signed and effective dates, and do not fold its changes into the base terms. If the format asks for a value \
the documents do not give, use null."""


def system_prompt() -> str:
    with open(os.path.join(HERE, "schema.md")) as f:
        return INSTRUCTIONS + "\n\n" + f.read()


def parse_json(text: str) -> Tuple[Any, Optional[str]]:
    """The JSON value in a reply, or (None, why not). Takes the longest code block, else the whole reply."""
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, flags=re.S)
    cand = max(blocks, key=len) if blocks else text
    try:
        return json.loads(cand), None
    except Exception as exc:  # noqa: BLE001
        start, end = cand.find("{"), cand.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(cand[start:end + 1]), None
            except Exception as exc2:  # noqa: BLE001
                return None, str(exc2)[:200]
        return None, str(exc)[:200]


def parse(output: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """The terms in a reply, or (None, why not): a JSON object with a list of clauses."""
    obj, err = parse_json(output)
    if obj is None:
        return None, "not valid JSON: %s" % err
    if not isinstance(obj, dict) or not isinstance(obj.get("clauses"), list):
        return None, "missing the clauses list"
    obj.setdefault("change_orders", [])
    if not isinstance(obj["change_orders"], list):
        return None, "change_orders is not a list"
    return obj, ""
