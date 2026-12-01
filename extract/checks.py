"""Deterministic checks on a reading of a contract. No model and no answer key.

Each check takes the extracted terms (terms/1, see extract/schema.md) and, where it needs it,
the contract text, and returns a list of findings. An empty list means nothing to report.

  grounding(terms, text)   every amount, rate, hours figure, percentage and date in the terms is
                           stated somewhere in the text
  coverage(terms, text)    every amount, percentage and date stated in the text is used by a term
  consistency(terms)       the terms agree with themselves: dates in order, milestones and
                           holdback add up to the fee, references resolve, the clauses fit the shape

A fourth check, replaying past correct postings under the terms, needs the gate and lives in
experiments/f1_checks.py.

The text parsers are general (dollar amounts, percentages, dates in the usual written forms,
"N hours"). They were adjusted only against correct readings, never against the planted
misreadings they are scored on.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

DATE_KEYS = {"agreement_date", "start_date", "end_date", "target_date", "signed_date", "effective_date"}
MONEY_KEYS = {"total", "amount", "rate", "monthly_fee", "overage_rate", "fee_increase", "holdback_increase", "wip_fee"}
_TOP = ("agreement_date", "start_date", "end_date", "clauses", "change_orders")

_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_MONTH_NUM = {m: i for i, m in enumerate(_MONTHS, 1)}
_MONTH_NUM.update({m[:3]: i for i, m in enumerate(_MONTHS, 1)})
_MONTH_NUM["sept"] = 9
_MONTH = "(" + "|".join(sorted(_MONTH_NUM, key=len, reverse=True)) + r")\.?"
_NUM = r"\d[\d,]*(?:\.\d+)?"


def _num(s: str) -> float:
    return float(s.replace(",", "").rstrip("."))


def _iso(y: Any, m: Any, d: Any) -> str:
    return "%04d-%02d-%02d" % (int(y), int(m), int(d))


def term_values(terms: Dict[str, Any]) -> List[Tuple[str, str, Any]]:
    """Every figure in the terms as (path, kind, value). kind is money (cents), hours, percent, count or date."""
    out: List[Tuple[str, str, Any]] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                p = "%s.%s" % (path, k) if path else k
                if isinstance(v, (dict, list)):
                    walk(v, p)
                elif v is None or isinstance(v, bool):
                    continue
                elif k in DATE_KEYS and isinstance(v, str):
                    out.append((p, "date", v))
                elif isinstance(v, (int, float)):
                    if k.endswith("_q"):
                        out.append((p, "hours", v / 4.0))
                    elif k.endswith("_bp"):
                        out.append((p, "percent", v / 100.0))
                    elif k == "grace_days":
                        out.append((p, "count", float(v)))
                    elif k in MONEY_KEYS:
                        out.append((p, "money", int(round(v))))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                label = str(i)
                if isinstance(v, dict):
                    label = str(v.get("id") or v.get("role") or v.get("type") or v.get("op") or i)
                walk(v, "%s[%s]" % (path, label))

    walk({k: terms[k] for k in _TOP if k in terms}, "")
    return out


def text_figures(text: str) -> Dict[str, Set[Any]]:
    """The figures stated in a contract text: dollar amounts (cents), percentages, dates (ISO), hours, and all numbers."""
    t = text.replace(" ", " ")
    low = t.lower()
    money = {int(round(_num(m.group(1)) * 100)) for m in re.finditer(r"(?:US\$|USD\s?|\$)\s?(" + _NUM + ")", t)}
    percent = {_num(m.group(1)) for m in re.finditer(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", low)}
    dates: Set[str] = set()
    for m in re.finditer(r"\b" + _MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", low):
        dates.add(_iso(m.group(3), _MONTH_NUM[m.group(1)], m.group(2)))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?" + _MONTH + r",?\s+(\d{4})\b", low):
        dates.add(_iso(m.group(3), _MONTH_NUM[m.group(2)], m.group(1)))
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", low):
        dates.add(_iso(m.group(1), m.group(2), m.group(3)))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", low):
        dates.add(_iso(m.group(3), m.group(1), m.group(2)))
    # an hours figure is any number in a sentence or table row that mentions hours ("covers up to 80 hours",
    # "the included hours are 120 per month"); dollar amounts in that sentence do not count
    hours: Set[float] = set()
    for seg in re.split(r"(?<=[.;:])\s+|\n", low):
        if "hour" in seg:
            hours |= {_num(m.group(0)) for m in re.finditer(r"(?<![\w.$])" + _NUM, seg)}
    numbers = {_num(m.group(0)) for m in re.finditer(r"(?<![\w.])" + _NUM, low)}
    return {"money": money, "percent": percent, "date": dates, "hours": hours, "count": numbers}


def figure_spans(text: str) -> List[Tuple[str, Any, int, int]]:
    """Where each figure is stated: (kind, value, start, end), with offsets into `text`.

    The same patterns as text_figures, kept in step with it by a test: for a kind, the set of values
    here is the set there. Used to show a reader where a term's figure appears; the checks themselves
    use text_figures."""
    t = text.replace("\u00a0", " ")
    low = t.lower()
    if len(low) != len(t):      # a few characters change length when lower-cased; leave those as they are
        low = "".join(c.lower() if len(c.lower()) == 1 else c for c in t)
    out: List[Tuple[str, Any, int, int]] = []

    def add(kind: str, value: Any, m: Any) -> None:
        end = m.end()
        while end > m.start() + 1 and t[end - 1] in ",.":      # a number at the end of a clause or sentence
            end -= 1
        out.append((kind, value, m.start(), end))

    for m in re.finditer(r"(?:US\$|USD\s?|\$)\s?(" + _NUM + ")", t):
        add("money", int(round(_num(m.group(1)) * 100)), m)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", low):
        add("percent", _num(m.group(1)), m)
    for m in re.finditer(r"\b" + _MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", low):
        add("date", _iso(m.group(3), _MONTH_NUM[m.group(1)], m.group(2)), m)
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?" + _MONTH + r",?\s+(\d{4})\b", low):
        add("date", _iso(m.group(3), _MONTH_NUM[m.group(2)], m.group(1)), m)
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", low):
        add("date", _iso(m.group(1), m.group(2), m.group(3)), m)
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", low):
        add("date", _iso(m.group(3), m.group(1), m.group(2)), m)
    start = 0
    bounds = [(b.start(), b.end()) for b in re.finditer(r"(?<=[.;:])\s+|\n", low)] + [(len(low), len(low))]
    for b0, b1 in bounds:       # the sentences and table rows text_figures splits the text into
        if "hour" in low[start:b0]:
            for m in re.finditer(r"(?<![\w.$])" + _NUM, low[start:b0]):
                end = m.end()
                while end > m.start() + 1 and low[start + end - 1] in ",.":
                    end -= 1
                out.append(("hours", _num(m.group(0)), start + m.start(), start + end))
        start = b1
    for m in re.finditer(r"(?<![\w.])" + _NUM, low):
        add("count", _num(m.group(0)), m)
    return out


def _show(kind: str, value: Any) -> str:
    if kind == "money":
        return "$%s" % format(value / 100.0, ",.2f").replace(".00", "")
    if kind == "percent":
        return "%g%%" % value
    if kind == "hours":
        return "%g hours" % value
    return str(value)


def grounding(terms: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
    """Term figures that are not stated anywhere in the text. Zero values are skipped."""
    fig = text_figures(text)
    out = []
    for path, kind, value in term_values(terms):
        if kind != "date" and not value:
            continue
        if value not in fig[kind]:
            out.append({"check": "grounding", "field": path, "kind": kind, "value": _show(kind, value)})
    return out


def coverage(terms: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
    """Dollar amounts, percentages and dates stated in the text that no term uses."""
    fig = text_figures(text)
    used: Dict[str, Set[Any]] = {"money": set(), "percent": set(), "date": set()}
    for _, kind, value in term_values(terms):
        if kind in used:
            used[kind].add(value)
    out = []
    for kind in ("money", "percent", "date"):
        for value in sorted(fig[kind] - used[kind], key=str):
            out.append({"check": "coverage", "kind": kind, "value": _show(kind, value)})
    return out


# ---- consistency ---------------------------------------------------------------------------------

def _clauses(terms: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {c.get("type"): c for c in terms.get("clauses") or [] if isinstance(c, dict) and c.get("type") != "judgment"}


def _ordered_cos(terms: Dict[str, Any]) -> List[Dict[str, Any]]:
    cos = [c for c in terms.get("change_orders") or [] if isinstance(c, dict)]
    return sorted(cos, key=lambda c: (str(c.get("effective_date")), str(c.get("signed_date")), str(c.get("id"))))


RULES = ["dates_in_order", "fee_identity", "holdback_matches_percent", "change_order_dates", "add_scope_identity",
         "references_resolve", "fee_identity_after_change_orders", "clauses_fit_shape", "positive_values",
         "unique_ids", "term_extension_later", "milestone_dates_in_term"]


def consistency(terms: Dict[str, Any], rules: Any = None) -> List[Dict[str, Any]]:
    """Ways the terms contradict themselves. `rules` limits the rule set (default: all of RULES)."""
    on = set(rules if rules is not None else RULES)
    out: List[Dict[str, Any]] = []

    def say(rule: str, detail: str) -> None:
        if rule in on:
            out.append({"check": "consistency", "rule": rule, "detail": detail})

    cl = _clauses(terms)
    judg = [c for c in terms.get("clauses") or [] if isinstance(c, dict) and c.get("type") == "judgment"]
    shape = terms.get("shape")
    a, s, e = terms.get("agreement_date"), terms.get("start_date"), terms.get("end_date")
    if not (isinstance(a, str) and isinstance(s, str) and isinstance(e, str) and a <= s <= e):
        say("dates_in_order", "agreement %s, start %s, end %s" % (a, s, e))

    items = [m for m in (cl.get("milestones") or {}).get("items") or [] if isinstance(m, dict)]
    ms = {m.get("id"): m.get("amount") or 0 for m in items}
    fee = (cl.get("fixed_fee") or {}).get("total")
    hold = (cl.get("holdback") or {}).get("amount") or 0
    if fee is not None and items and sum(ms.values()) + hold != fee:
        say("fee_identity", "milestones %s + holdback %s != fee %s" % (sum(ms.values()), hold, fee))
    hb = cl.get("holdback")
    if hb and fee is not None and hb.get("percent_bp") is not None and hb.get("amount") is not None:
        if abs(hb["amount"] - fee * hb["percent_bp"] / 10000.0) > 1:
            say("holdback_matches_percent", "holdback %s is not %g%% of fee %s" % (hb["amount"], hb["percent_bp"] / 100.0, fee))

    cos = [c for c in terms.get("change_orders") or [] if isinstance(c, dict)]
    ids = [c.get("id") for c in cos]
    if len(set(ids)) != len(ids) or len(ms) != len(items) or len({j.get("id") for j in judg}) != len(judg):
        say("unique_ids", "repeated change order, milestone or judgment id")
    # a change order may set a rate for a role the base rate card does not list (eight answer keys do), so that is not checked
    for j in judg:
        if j.get("kind") == "substantial_completion" and j.get("milestone") not in ms:
            added = {op.get("milestone", {}).get("id") for c in cos for op in c.get("ops") or [] if op.get("op") == "add_scope_fixed"}
            if j.get("milestone") not in added:
                say("references_resolve", "judgment %s names milestone %s, which does not exist" % (j.get("id"), j.get("milestone")))

    end, cur_fee, cur_hold, cur_ms, seen = e, fee, hold, dict(ms), []
    last_date = max([e] + [op.get("end_date") for c in cos for op in c.get("ops") or [] if op.get("op") == "extend_term" and isinstance(op.get("end_date"), str)]) if isinstance(e, str) else e
    for m in items:
        td = m.get("target_date")
        if isinstance(td, str) and isinstance(s, str) and isinstance(last_date, str) and not (s <= td <= last_date):
            say("milestone_dates_in_term", "milestone %s target %s outside %s to %s" % (m.get("id"), td, s, last_date))
    for co in _ordered_cos(terms):
        sd, ed = co.get("signed_date"), co.get("effective_date")
        if not (isinstance(sd, str) and isinstance(ed, str) and sd <= ed and (not isinstance(a, str) or a <= sd)):
            say("change_order_dates", "%s signed %s, effective %s, agreement %s" % (co.get("id"), sd, ed, a))
        touched = False
        for op in co.get("ops") or []:
            kind = op.get("op")
            if op.get("overrides") is not None and op.get("overrides") not in seen:
                say("references_resolve", "%s overrides %s, which is not an earlier change order" % (co.get("id"), op.get("overrides")))
            if kind == "add_scope_fixed":
                m = op.get("milestone") or {}
                if (op.get("fee_increase") or 0) != (m.get("amount") or 0) + (op.get("holdback_increase") or 0):
                    say("add_scope_identity", "%s: fee increase %s != milestone %s + holdback increase %s" % (
                        co.get("id"), op.get("fee_increase"), m.get("amount"), op.get("holdback_increase")))
                if m.get("id") in cur_ms:
                    say("unique_ids", "%s adds milestone %s, which already exists" % (co.get("id"), m.get("id")))
                cur_ms[m.get("id")] = m.get("amount") or 0
                if cur_fee is not None:
                    cur_fee += op.get("fee_increase") or 0
                cur_hold += op.get("holdback_increase") or 0
                touched = True
            elif kind == "rebaseline":
                for m in op.get("milestones") or []:
                    if m.get("id") not in cur_ms:
                        say("references_resolve", "%s re-baselines milestone %s, which does not exist" % (co.get("id"), m.get("id")))
                    elif m.get("amount") is not None:
                        cur_ms[m["id"]] = m["amount"]
                        touched = True
            elif kind == "remove_milestone":
                if op.get("id") not in cur_ms:
                    say("references_resolve", "%s removes milestone %s, which does not exist" % (co.get("id"), op.get("id")))
                else:
                    gone = cur_ms.pop(op["id"])
                    if cur_fee is not None:
                        cur_fee -= gone
                    touched = True
            elif kind == "extend_term":
                if not (isinstance(op.get("end_date"), str) and isinstance(end, str) and op["end_date"] > end):
                    say("term_extension_later", "%s extends the term to %s, not after %s" % (co.get("id"), op.get("end_date"), end))
                else:
                    end = op["end_date"]
        if touched and cur_fee is not None and sum(cur_ms.values()) + cur_hold != cur_fee:
            say("fee_identity_after_change_orders", "after %s: milestones %s + holdback %s != fee %s" % (
                co.get("id"), sum(cur_ms.values()), cur_hold, cur_fee))
        seen.append(co.get("id"))

    need = {"fixed_price": {"fixed_fee", "milestones"}, "time_and_materials": {"rate_card"},
            "retainer": {"retainer", "rollover", "true_up"}, "hybrid": {"fixed_fee", "milestones", "rate_card", "tm_phase"}}
    if shape not in need:
        say("clauses_fit_shape", "unknown shape %s" % shape)
    else:
        missing = need[shape] - set(cl)
        if missing:
            say("clauses_fit_shape", "%s contract without %s" % (shape, ", ".join(sorted(missing))))
        ro = cl.get("rollover")
        if ro and ((ro.get("mode") == "limited") != (ro.get("limit_hours_q") is not None)):
            say("clauses_fit_shape", "rollover mode %s with limit %s" % (ro.get("mode"), ro.get("limit_hours_q")))
        tp = cl.get("tm_phase")
        if tp and isinstance(tp.get("start_date"), str) and isinstance(s, str) and isinstance(e, str) and not (s <= tp["start_date"] <= e):
            say("clauses_fit_shape", "time-and-materials phase starts %s, outside the term" % tp["start_date"])

    for path, kind, value in term_values(terms):
        leaf = path.split(".")[-1]
        if kind == "date":
            continue
        if value < 0 or (value == 0 and leaf not in ("holdback_increase", "wip_fee", "grace_days", "limit_hours_q")):
            say("positive_values", "%s is %s" % (path, value))
        if kind == "percent" and value > 100:
            say("positive_values", "%s is %s%%" % (path, value))
    return out
