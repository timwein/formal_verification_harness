"""The extraction agent: one model call reads a contract and returns terms/1.

The prompt holds the terms format and nothing about how terms are billed or checked.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))

INSTRUCTIONS = """You read professional-services contracts and record their commercial terms in a fixed \
structured format.

You will be given one contract: the original agreement and any change orders to it. Record its terms in \
the format described below.

- Record what the documents say. Every amount, rate, date, percentage and number of hours must be exactly \
as written, converted to the units of the format.
- Record the original agreement's terms in `clauses`, and each change order's provisions in \
`change_orders`. Do not apply a change order to the original terms yourself.
- Include a clause or an op only if the documents contain it. Do not invent values. Leave out anything \
the format has no place for.
- Reply with one JSON object in a ```json code block and nothing else."""


def system_prompt() -> str:
    with open(os.path.join(HERE, "schema.md")) as f:
        return INSTRUCTIONS + "\n\n" + f.read()


def parse(output: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """The JSON object in a reply, or (None, why not)."""
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", output, flags=re.S)
    text = max(blocks, key=len) if blocks else output.strip()
    try:
        obj = json.loads(text)
    except ValueError as e:
        return None, "not valid JSON: %s" % e
    if not isinstance(obj, dict) or not isinstance(obj.get("clauses"), list):
        return None, "missing the clauses list"
    obj.setdefault("change_orders", [])
    if not isinstance(obj["change_orders"], list):
        return None, "change_orders is not a list"
    return obj, ""
