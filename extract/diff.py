"""Compare extracted terms with the answer key, field by field.

`diff(truth, got)` returns a list of differences. Each one says where it is, whether a value
is missing, extra or wrong, and which kind of misreading it is. This is what the confirm
screen shows a person, and what the experiments count as extraction errors.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

NAME_FIELDS = {"name", "provider", "client", "project_name"}


def _norm(s: Any) -> Any:
    return re.sub(r"\s+", " ", s).strip().lower() if isinstance(s, str) else s


def _category(path: str, missing_co: bool = False) -> str:
    p = path.lower()
    if missing_co or ".ops[" in p and p.endswith("]"):
        return "missed amendment"
    if "billing_cap" in p or "set_cap" in p:
        return "misread cap"
    if "locked" in p or "overrides" in p:
        return "precedence flag"
    if "judgment" in p:
        return "judgment clause"
    if p.endswith("date") or "_date" in p:
        return "wrong date"
    if ("milestone" in p or "rebaseline" in p or "add_scope" in p) and "amount" in p:
        return "wrong milestone amount"
    if "rate" in p and "overage" not in p:
        return "wrong rate"
    if any(k in p for k in ("retainer", "rollover", "true_up", "overage", "included_hours", "limit_hours", "monthly_fee")):
        return "retainer term"
    if "fixed_fee" in p or "holdback" in p or "fee_increase" in p:
        return "fee or holdback"
    if p == "shape":
        return "contract shape"
    return "other"


def _scalar(out: List[Dict[str, Any]], path: str, exp: Any, got: Any, present: bool) -> None:
    field = path.rsplit(".", 1)[-1]
    weight = "name" if field in NAME_FIELDS else "critical"
    if not present:
        out.append({"path": path, "issue": "missing", "expected": exp, "got": None, "category": _category(path), "weight": weight})
    elif _norm(exp) != _norm(got):
        out.append({"path": path, "issue": "wrong", "expected": exp, "got": got, "category": _category(path), "weight": weight})


def _obj(out: List[Dict[str, Any]], path: str, exp: Dict[str, Any], got: Dict[str, Any], skip=()) -> None:
    for k, v in exp.items():
        if k in skip or isinstance(v, (list, dict)):
            continue
        _scalar(out, "%s.%s" % (path, k), v, got.get(k), k in got)
    for k, v in got.items():
        if k not in exp and k not in skip and not isinstance(v, (list, dict)) and v not in (None, False, 0, ""):
            out.append({"path": "%s.%s" % (path, k), "issue": "extra", "expected": None, "got": v,
                        "category": _category("%s.%s" % (path, k)), "weight": "critical"})


def _keyed(out, path, exp_list, got_list, key, skip=()):
    exp = {str(x.get(key)): x for x in exp_list or [] if isinstance(x, dict)}
    got = {str(x.get(key)): x for x in got_list or [] if isinstance(x, dict)}
    for k, e in exp.items():
        if k not in got:
            out.append({"path": "%s[%s]" % (path, k), "issue": "missing", "expected": e, "got": None,
                        "category": _category("%s[%s]" % (path, k)), "weight": "critical"})
        else:
            _obj(out, "%s[%s]" % (path, k), e, got[k], skip=skip)
    for k, g in got.items():
        if k not in exp:
            out.append({"path": "%s[%s]" % (path, k), "issue": "extra", "expected": None, "got": g,
                        "category": _category("%s[%s]" % (path, k)), "weight": "critical"})


def _co_number(co_id: Any) -> str:
    m = re.search(r"(\d+)", str(co_id))
    return m.group(1) if m else str(co_id)


def _op_key(op: Dict[str, Any]) -> str:
    k = op.get("op", "?")
    if k == "set_rate":
        return "%s:%s" % (k, _norm(op.get("role")))
    if k == "add_scope_fixed":
        return "%s:%s" % (k, (op.get("milestone") or {}).get("id"))
    if k == "remove_milestone":
        return "%s:%s" % (k, op.get("id"))
    return k


def _merge_ops(ops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Two re-baseline entries in one change order say the same as one entry listing both
    milestones, so they are merged before comparing. Other operations are left as written."""
    out: List[Dict[str, Any]] = []
    base = None
    for op in ops:
        if op.get("op") == "rebaseline" and isinstance(op.get("milestones"), list):
            if base is None:
                base = dict(op, milestones=list(op["milestones"]))
                out.append(base)
            else:
                base["milestones"] += op["milestones"]
                for k, v in op.items():
                    if k not in ("op", "milestones"):
                        base.setdefault(k, v)
        else:
            out.append(op)
    return out


def diff(truth: Dict[str, Any], got: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(got, dict):
        return [{"path": "", "issue": "missing", "expected": "a terms object", "got": None, "category": "other", "weight": "critical"}]
    for k in ("shape", "agreement_date", "start_date", "end_date", "provider", "client", "project_name"):
        _scalar(out, k, truth.get(k), got.get(k), k in got)

    def clauses(t):
        plain, judg = {}, []
        for c in t.get("clauses") or []:
            if isinstance(c, dict):
                (judg.append(c) if c.get("type") == "judgment" else plain.__setitem__(c.get("type"), c))
        return plain, judg
    exp_c, exp_j = clauses(truth)
    got_c, got_j = clauses(got)
    for ctype, e in exp_c.items():
        path = "clauses.%s" % ctype
        if ctype not in got_c:
            out.append({"path": path, "issue": "missing", "expected": e, "got": None, "category": _category(path), "weight": "critical"})
            continue
        g = got_c[ctype]
        _obj(out, path, e, g, skip=("type",))
        if ctype == "milestones":
            _keyed(out, path + ".items", e.get("items"), g.get("items"), "id")
        if ctype == "rate_card":
            norm = lambda rows: [dict(r, role=_norm(r.get("role"))) for r in rows or [] if isinstance(r, dict)]  # noqa: E731
            _keyed(out, path + ".rates", norm(e.get("rates")), norm(g.get("rates")), "role")
    for ctype, g in got_c.items():
        if ctype not in exp_c:
            out.append({"path": "clauses.%s" % ctype, "issue": "extra", "expected": None, "got": g,
                        "category": _category("clauses.%s" % ctype), "weight": "critical"})
    jkey = lambda c: "%s:%s" % (c.get("kind"), c.get("milestone") or "")  # noqa: E731
    ej, gj = {jkey(c) for c in exp_j}, {jkey(c) for c in got_j}
    for k in sorted(ej - gj):
        out.append({"path": "clauses.judgment[%s]" % k, "issue": "missing", "expected": k, "got": None, "category": "judgment clause", "weight": "critical"})
    for k in sorted(gj - ej):
        out.append({"path": "clauses.judgment[%s]" % k, "issue": "extra", "expected": None, "got": k, "category": "judgment clause", "weight": "critical"})

    exp_co = {_co_number(c.get("id")): c for c in truth.get("change_orders") or []}
    got_co = {_co_number(c.get("id")): c for c in got.get("change_orders") or [] if isinstance(c, dict)}
    for n, e in exp_co.items():
        path = "change_orders[CO-%s]" % n
        if n not in got_co:
            out.append({"path": path, "issue": "missing", "expected": e, "got": None, "category": "missed amendment", "weight": "critical"})
            continue
        g = got_co[n]
        for k in ("signed_date", "effective_date"):
            _scalar(out, "%s.%s" % (path, k), e.get(k), g.get(k), k in g)
        eo = {_op_key(o): o for o in _merge_ops(e.get("ops") or [])}
        go = {_op_key(o): o for o in _merge_ops([o for o in g.get("ops") or [] if isinstance(o, dict)])}
        for k, o in eo.items():
            op_path = "%s.ops[%s]" % (path, k)
            if k not in go:
                out.append({"path": op_path, "issue": "missing", "expected": o, "got": None, "category": "missed amendment", "weight": "critical"})
                continue
            ref = dict(o)
            ref.setdefault("locked", False)
            cand = dict(go[k])
            cand.setdefault("locked", False)
            if "overrides" in ref or "overrides" in cand:
                ref["overrides"] = "CO-" + _co_number(ref.get("overrides")) if ref.get("overrides") else ""
                cand["overrides"] = "CO-" + _co_number(cand.get("overrides")) if cand.get("overrides") else ""
            _obj(out, op_path, ref, cand, skip=("op",))
            if o.get("op") == "rebaseline":
                _keyed(out, op_path + ".milestones", o.get("milestones"), go[k].get("milestones"), "id")
            if o.get("op") == "add_scope_fixed":
                _obj(out, op_path + ".milestone", o.get("milestone") or {}, go[k].get("milestone") or {})
        for k, o in go.items():
            if k not in eo:
                out.append({"path": "%s.ops[%s]" % (path, k), "issue": "extra", "expected": None, "got": o, "category": "other", "weight": "critical"})
    for n, g in got_co.items():
        if n not in exp_co:
            out.append({"path": "change_orders[CO-%s]" % n, "issue": "extra", "expected": None, "got": g, "category": "other", "weight": "critical"})
    return out


def count_fields(terms: Dict[str, Any]) -> int:
    """How many values a person would confirm for this contract (names excluded)."""
    n = 4  # shape and three dates

    def walk(x):
        nonlocal n
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("type", "op", "id", "schema") or k in NAME_FIELDS:
                    continue
                if isinstance(v, (dict, list)):
                    walk(v)
                else:
                    n += 1
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(terms.get("clauses"))
    walk(terms.get("change_orders"))
    return n
