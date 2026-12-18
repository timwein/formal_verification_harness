"""Run one model-written invariant module on one contract's tasks, in a restricted namespace.

    .venv/bin/python -I experiments/h1_sandbox.py <module.py> <tasks.json>

Prints a JSON list of verdicts to stdout. The module is screened before it runs: only a
short list of imports is allowed, and names that reach the file system, the network or the
interpreter are refused. It is a research guard against accidents, not a security boundary.
"""
from __future__ import annotations

import ast
import builtins
import copy
import json
import signal
import sys

ALLOWED = {"z3", "datetime", "calendar", "math", "itertools", "collections", "functools", "fractions",
           "decimal", "re", "typing", "operator", "bisect", "dataclasses", "enum", "__future__", "json"}
FORBIDDEN = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "vars",
             "os", "sys", "subprocess", "socket", "shutil", "pathlib", "importlib", "ctypes", "pickle"}


def screen(src):
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED:
                    return "import of %s is not allowed" % alias.name
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED:
                return "import from %s is not allowed" % node.module
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN:
            return "use of %s is not allowed" % node.id
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr not in ("__name__", "__class__", "__init__"):
            return "use of attribute %s is not allowed" % node.attr
    return None


# Allowed modules import helpers of their own (datetime's C code imports `time`, strptime imports
# `_strptime`). Those lookups go through the caller's __import__, so everything already loaded
# once the allowed list has been imported is let through here. The source screen above still
# refuses a direct import of anything off the list.
import calendar, collections, dataclasses, datetime, decimal, enum, fractions, functools  # noqa: E401,E402
import itertools, math, operator, re, time, typing, bisect, _strptime                     # noqa: E401,E402,F401
_PRELOADED = set()


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in ALLOWED and name not in _PRELOADED:
        raise ImportError("import of %s is not allowed" % name)
    return builtins.__import__(name, globals, locals, fromlist, level)


class Timeout(Exception):
    pass


def _alarm(signum, frame):
    raise Timeout()


def run(module_path, tasks_path):
    import z3
    _PRELOADED.update(sys.modules)
    src = open(module_path).read()
    tasks = json.load(open(tasks_path))["tasks"]
    if src.startswith("# NO MODULE"):
        return [{"task_id": t["task_id"], "verdict": "ERROR", "error": "the model produced no module"} for t in tasks]
    try:
        problem = screen(src)
    except SyntaxError as e:
        problem = "syntax error: %s" % e
    if problem:
        return [{"task_id": t["task_id"], "verdict": "ERROR", "error": problem} for t in tasks]
    safe = {k: getattr(builtins, k) for k in dir(builtins) if k not in FORBIDDEN and not k.startswith("_")}
    safe["__import__"] = _import
    safe["__build_class__"] = builtins.__build_class__
    ns = {"__builtins__": safe, "__name__": "arm_b_module"}
    signal.signal(signal.SIGALRM, _alarm)
    try:
        signal.alarm(30)
        exec(builtins.compile(src, "arm_b_module", "exec"), ns)
        signal.alarm(0)
    except BaseException as e:  # noqa: BLE001
        signal.alarm(0)
        return [{"task_id": t["task_id"], "verdict": "ERROR", "error": "module failed to load: %s: %s" % (type(e).__name__, e)}
                for t in tasks]
    check = ns.get("check")
    out = []
    for t in tasks:
        row = {"task_id": t["task_id"]}
        try:
            signal.alarm(30)
            res = check(copy.deepcopy(t["history"]), copy.deepcopy(t["ledger"]), copy.deepcopy(t["action"]))
            violated, undecided = [], []
            for item in res.get("invariants", []):
                name, expr = item[0], item[1]
                if isinstance(expr, bool):
                    if not expr:
                        violated.append(str(name))
                    continue
                s = z3.Solver()
                s.set("timeout", 5000)
                s.add(z3.Not(expr))
                r = s.check()
                if r == z3.sat:
                    violated.append(str(name))
                elif r == z3.unknown:
                    undecided.append(str(name))
            signal.alarm(0)
            unknown = [str(u) for u in (res.get("unknown") or [])]
            row["n_invariants"] = len(res.get("invariants", []))
            if violated:
                row.update(verdict="FAIL", violated=violated[:8])
            elif unknown or undecided:
                row.update(verdict="UNKNOWN", unknown=(unknown + undecided)[:5])
            else:
                row["verdict"] = "PASS"
        except BaseException as e:  # noqa: BLE001
            signal.alarm(0)
            row.update(verdict="ERROR", error="%s: %s" % (type(e).__name__, str(e)[:200]))
        out.append(row)
    return out


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], sys.argv[2])))
