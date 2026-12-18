"""Does a contract text faithfully carry the answer key?

Deterministic, standard library only. Given terms (terms/1) and a contract text,
check that every figure in the key appears in the text and report figures in the
text that the key does not contain.

A text PASSES when nothing from the key is missing and the text introduces no
dollar amount that is not in the key. Extra percentages, dates and day counts
are reported as warnings only, because real contracts carry boilerplate such as
payment terms and notice periods that change no commercial term here.

A text that fails is regenerated or dropped. It is never used as data.

    .venv/bin/python -m generator.fidelity data/v1            # self-test on template text
    .venv/bin/python -m generator.fidelity data/v1 --author authored
"""
from __future__ import annotations

import calendar
import os
import re
import sys
from typing import Any, Dict, Iterator, List, Set, Tuple

from core import dates as D
from core import io
from core.units import hrs, pct, usd

MONEY_KEYS = {"total", "amount", "rate", "monthly_fee", "overage_rate", "fee_increase",
              "holdback_increase", "wip_fee"}
NUMBER_KEYS = {"grace_days"}

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MONTHS["sept"] = 9
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))

_MONEY_RE = re.compile(r"(?:US\s?\$|USD\s?|\$)\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{2})?(?!\d)", re.I)
_MONEY_SUFFIX_RE = re.compile(r"(?<![\d.,$])(\d{1,3}(?:,\d{3})+|\d+)(\.\d{2})?\s?(?:USD|U\.S\. dollars|dollars)\b", re.I)
_PCT_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", re.I)
_NUM_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\d])")
_DATE_MDY = re.compile(r"\b(%s)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b" % _MONTH_RE, re.I)
_DATE_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:day of\s+)?(%s)\.?,?\s+(\d{4})\b" % _MONTH_RE, re.I)
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_US = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])")


def _walk(obj: Any, key: str = "") -> Iterator[Tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            for item in _walk(v, k):
                yield item
    elif isinstance(obj, list):
        for v in obj:
            for item in _walk(v, key):
                yield item
    else:
        yield key, obj


def _iso(y: int, m: int, d: int) -> str:
    try:
        return D.iso(__import__("datetime").date(y, m, d))
    except ValueError:
        return ""


def text_money(text: str) -> Set[int]:
    out: Set[int] = set()
    for rx in (_MONEY_RE, _MONEY_SUFFIX_RE):
        for m in rx.finditer(text):
            out.add(int(m.group(1).replace(",", "")) * 100 + (int(m.group(2)[1:]) if m.group(2) else 0))
    return out


def text_dates(text: str) -> Set[str]:
    out: Set[str] = set()
    for m in _DATE_MDY.finditer(text):
        out.add(_iso(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))))
    for m in _DATE_DMY.finditer(text):
        out.add(_iso(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1))))
    for m in _DATE_ISO.finditer(text):
        out.add(_iso(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _DATE_US.finditer(text):
        out.add(_iso(int(m.group(3)), int(m.group(1)), int(m.group(2))))
    out.discard("")
    return out


def text_percents_bp(text: str) -> Set[int]:
    return {int(round(float(m.group(1)) * 100)) for m in _PCT_RE.finditer(text)}


def text_numbers(text: str) -> Set[str]:
    out: Set[str] = set()
    for m in _NUM_RE.finditer(text):
        whole, frac = m.group(1).replace(",", ""), (m.group(2) or "")
        frac = frac.rstrip("0").rstrip(".") if frac else ""
        out.add(str(int(whole)) + frac)
    return out


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()


def expected(terms: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Every figure the key requires the text to carry, grouped by kind."""
    exp: Dict[str, List[Dict[str, Any]]] = {k: [] for k in
                                            ("money", "date", "percent", "hours", "number", "name", "change_order")}
    scope = {"clauses": terms["clauses"], "change_orders": terms["change_orders"]}
    for key, val in _walk(scope):
        if isinstance(val, bool) or val is None:
            continue
        if key in MONEY_KEYS and isinstance(val, int) and val != 0:
            exp["money"].append({"key": key, "value": val, "shown": usd(val)})
        elif key.endswith("_date") and isinstance(val, str):
            exp["date"].append({"key": key, "value": val, "shown": D.long_date(val)})
        elif key.endswith("_bp") and isinstance(val, int):
            exp["percent"].append({"key": key, "value": val, "shown": pct(val)})
        elif key.endswith("_hours_q") and isinstance(val, int):
            exp["hours"].append({"key": key, "value": hrs(val), "shown": hrs(val) + " hours"})
        elif key in NUMBER_KEYS and isinstance(val, int):
            exp["number"].append({"key": key, "value": str(val), "shown": str(val)})
    for key in ("agreement_date", "start_date", "end_date"):
        exp["date"].append({"key": key, "value": terms[key], "shown": D.long_date(terms[key])})
    for key in ("provider", "client", "project_name"):
        exp["name"].append({"key": key, "value": terms[key], "shown": terms[key]})
    for c in terms["clauses"]:
        for m in c.get("items", []):
            exp["name"].append({"key": "milestone " + m["id"], "value": m["name"], "shown": m["name"]})
        for r in c.get("rates", []):
            exp["name"].append({"key": "role", "value": r["role"], "shown": r["role"]})
    for co in terms["change_orders"]:
        exp["change_order"].append({"key": co["id"], "value": co["id"].split("-")[-1], "shown": co["id"]})
        for op in co["ops"]:
            if op["op"] == "add_scope_fixed":
                m = op["milestone"]
                exp["name"].append({"key": "milestone " + m["id"], "value": m["name"], "shown": m["name"]})
            elif op["op"] == "set_rate":
                exp["name"].append({"key": "role", "value": op["role"], "shown": op["role"]})
    return exp


def check(terms: Dict[str, Any], text: str) -> Dict[str, Any]:
    """Structured fidelity report: {"pass", "missing", "unexpected", "warnings", "counts"}."""
    exp = expected(terms)
    money, dates = text_money(text), text_dates(text)
    percents, numbers, norm = text_percents_bp(text), text_numbers(text), _norm(text)
    missing: List[Dict[str, Any]] = []

    def miss(kind: str, item: Dict[str, Any]) -> None:
        missing.append({"kind": kind, "key": item["key"], "expected": item["shown"]})

    for it in exp["money"]:
        if it["value"] not in money:
            miss("money", it)
    for it in exp["date"]:
        if it["value"] not in dates:
            miss("date", it)
    for it in exp["percent"]:
        if it["value"] not in percents:
            miss("percent", it)
    for kind in ("hours", "number"):
        for it in exp[kind]:
            if it["value"] not in numbers:
                miss(kind, it)
    for it in exp["name"]:
        if _norm(it["value"]) not in norm:
            miss("name", it)
    for it in exp["change_order"]:
        rx = r"(change order|amendment|change request)\s*(no\.?|number|#)?\s*0*%s\b" % re.escape(it["value"])
        if not re.search(rx, norm):
            miss("change_order", it)

    key_money = {it["value"] for it in exp["money"]}
    key_dates = {it["value"] for it in exp["date"]}
    key_pct = {it["value"] for it in exp["percent"]}
    unexpected = [{"kind": "money", "found": usd(v)} for v in sorted(money - key_money)]
    warnings = ([{"kind": "date", "found": v} for v in sorted(dates - key_dates)] +
                [{"kind": "percent", "found": pct(v)} for v in sorted(percents - key_pct)])
    # de-duplicate missing rows (the same figure can occur under several keys)
    seen: Set[Tuple[str, str]] = set()
    uniq = []
    for m in missing:
        k = (m["kind"], m["expected"])
        if k not in seen:
            seen.add(k)
            uniq.append(m)
    return {
        "schema": "fidelity/1", "contract_id": terms["contract_id"],
        "pass": not uniq and not unexpected,
        "missing": uniq, "unexpected": unexpected, "warnings": warnings,
        "counts": {"expected": sum(len(v) for v in exp.values()), "missing": len(uniq),
                   "unexpected_money": len(unexpected), "warnings": len(warnings)},
    }


def main(argv: List[str] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    author = "template"
    if "--author" in args:
        i = args.index("--author")
        author = args[i + 1]
        del args[i:i + 2]
    root = args[0] if args else "data/v1"
    base = os.path.join(root, "contracts")
    n = passed = 0
    for cid in sorted(os.listdir(base)):
        path = os.path.join(base, cid, "text", author + ".md")
        if not os.path.exists(path):
            continue
        rep = check(io.read_json(os.path.join(base, cid, "terms.json")), io.read_text(path))
        n += 1
        passed += rep["pass"]
        if not rep["pass"]:
            print("FAIL %s missing=%s unexpected=%s" % (cid, rep["missing"][:4], rep["unexpected"][:4]))
    print("%s text: %d of %d pass" % (author, passed, n))
    return 0 if passed == n else 1


if __name__ == "__main__":
    sys.exit(main())
