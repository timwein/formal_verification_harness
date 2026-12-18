"""Formula layer for the invariant library.

Invariants are written once, as small expression trees (`E`). Each formula can be

- handed to Z3 (`to_z3`), which is the prover the gate relies on, and
- evaluated directly in Python (`evaluate`) when it has no integer unknowns.

The Python evaluator is not a prover. It exists for two reasons: as an independent
cross-check on Z3 for formulas whose every value is known (the two must agree), and
so ledger checks can run where Z3 is not installed. Anything that quantifies over
future events needs Z3.
"""
from __future__ import annotations

import itertools
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

try:  # Z3 is the real prover; everything below degrades gracefully without it
    import z3  # type: ignore
    HAVE_Z3 = True
    Z3_VERSION = z3.get_version_string()
except Exception:  # pragma: no cover - depends on the environment
    z3 = None  # type: ignore
    HAVE_Z3 = False
    Z3_VERSION = None

Num = Union[int, "E"]


class E:
    """An expression node. sort is "int" or "bool"."""
    __slots__ = ("op", "args", "sort")

    def __init__(self, op: str, args: Tuple[Any, ...], sort: str) -> None:
        self.op, self.args, self.sort = op, args, sort

    # arithmetic
    def __add__(self, o: Num) -> "E":
        return E("+", (self, lift(o)), "int")

    def __radd__(self, o: Num) -> "E":
        return E("+", (lift(o), self), "int")

    def __sub__(self, o: Num) -> "E":
        return E("-", (self, lift(o)), "int")

    def __rsub__(self, o: Num) -> "E":
        return E("-", (lift(o), self), "int")

    def __mul__(self, o: Num) -> "E":
        return E("*", (self, lift(o)), "int")

    def __rmul__(self, o: Num) -> "E":
        return E("*", (lift(o), self), "int")

    # comparisons (equality is spelled Eq/Ne so nodes stay hashable by identity)
    def __le__(self, o: Num) -> "E":
        return E("<=", (self, lift(o)), "bool")

    def __lt__(self, o: Num) -> "E":
        return E("<", (self, lift(o)), "bool")

    def __ge__(self, o: Num) -> "E":
        return E("<=", (lift(o), self), "bool")

    def __gt__(self, o: Num) -> "E":
        return E("<", (lift(o), self), "bool")

    def __repr__(self) -> str:
        return to_text(self)


def lift(x: Any) -> E:
    if isinstance(x, E):
        return x
    if isinstance(x, bool):
        return E("bool", (x,), "bool")
    if isinstance(x, int):
        return E("int", (x,), "int")
    raise TypeError("cannot use %r in a formula" % (x,))


def IntVal(n: int) -> E:
    return E("int", (int(n),), "int")


def BoolVal(b: bool) -> E:
    return E("bool", (bool(b),), "bool")


def Int(name: str) -> E:
    return E("var", (name,), "int")


def Bool(name: str) -> E:
    return E("var", (name,), "bool")


def And(*xs: Any) -> E:
    xs = _flat(xs)
    return E("and", tuple(lift(x) for x in xs), "bool")


def Or(*xs: Any) -> E:
    xs = _flat(xs)
    return E("or", tuple(lift(x) for x in xs), "bool")


def Not(x: Any) -> E:
    return E("not", (lift(x),), "bool")


def Implies(a: Any, b: Any) -> E:
    return E("=>", (lift(a), lift(b)), "bool")


def If(c: Any, a: Any, b: Any) -> E:
    a, b = lift(a), lift(b)
    return E("ite", (lift(c), a, b), a.sort)


def Eq(a: Any, b: Any) -> E:
    return E("=", (lift(a), lift(b)), "bool")


def Ne(a: Any, b: Any) -> E:
    return Not(Eq(a, b))


def Sum(xs: Iterable[Any]) -> E:
    xs = [lift(x) for x in xs]
    if not xs:
        return IntVal(0)
    return E("sum", tuple(xs), "int")


def Min(a: Any, b: Any) -> E:
    a, b = lift(a), lift(b)
    return If(a <= b, a, b)


def Max(a: Any, b: Any) -> E:
    a, b = lift(a), lift(b)
    return If(a <= b, b, a)


def _flat(xs: Sequence[Any]) -> List[Any]:
    out: List[Any] = []
    for x in xs:
        if isinstance(x, (list, tuple)):
            out.extend(x)
        else:
            out.append(x)
    return out


# ----------------------------------------------------------------------------
# traversal, evaluation, printing
# ----------------------------------------------------------------------------

def free_vars(exprs: Iterable[E]) -> Dict[str, str]:
    """name -> sort for every variable in the given expressions."""
    seen: set = set()
    out: Dict[str, str] = {}
    stack = list(exprs)
    while stack:
        e = stack.pop()
        if id(e) in seen:
            continue
        seen.add(id(e))
        if e.op == "var":
            out[e.args[0]] = e.sort
        elif e.op not in ("int", "bool"):
            stack.extend(e.args)
    return out


def evaluate(e: E, env: Optional[Dict[str, Any]] = None, memo: Optional[Dict[int, Any]] = None) -> Any:
    """Value of a formula under an assignment. Shared sub-terms are computed once."""
    env = env or {}
    memo = {} if memo is None else memo
    stack: List[Tuple[E, bool]] = [(e, False)]
    while stack:
        node, ready = stack.pop()
        k = id(node)
        if k in memo:
            continue
        op, a = node.op, node.args
        if op in ("int", "bool"):
            memo[k] = a[0]
        elif op == "var":
            if a[0] not in env:
                raise KeyError("no value for %s" % a[0])
            memo[k] = env[a[0]]
        elif not ready:
            stack.append((node, True))
            stack.extend((x, False) for x in a)
        else:
            v = [memo[id(x)] for x in a]
            if op == "+":
                memo[k] = v[0] + v[1]
            elif op == "-":
                memo[k] = v[0] - v[1]
            elif op == "*":
                memo[k] = v[0] * v[1]
            elif op == "sum":
                memo[k] = sum(v)
            elif op == "<=":
                memo[k] = v[0] <= v[1]
            elif op == "<":
                memo[k] = v[0] < v[1]
            elif op == "=":
                memo[k] = v[0] == v[1]
            elif op == "and":
                memo[k] = all(v)
            elif op == "or":
                memo[k] = any(v)
            elif op == "not":
                memo[k] = not v[0]
            elif op == "=>":
                memo[k] = (not v[0]) or v[1]
            elif op == "ite":
                memo[k] = v[1] if v[0] else v[2]
            else:
                raise ValueError("unknown op %r" % op)
    return memo[id(e)]


def to_text(e: E, limit: int = 4000) -> str:
    """SMT-LIB style text of a formula (used for hashing and in certificates)."""
    memo: Dict[int, str] = {}
    stack: List[Tuple[E, bool]] = [(e, False)]
    while stack:
        node, ready = stack.pop()
        k = id(node)
        if k in memo:
            continue
        op, a = node.op, node.args
        if op == "int":
            memo[k] = str(a[0]) if a[0] >= 0 else "(- %d)" % -a[0]
        elif op == "bool":
            memo[k] = "true" if a[0] else "false"
        elif op == "var":
            memo[k] = a[0]
        elif not ready:
            stack.append((node, True))
            stack.extend((x, False) for x in a)
        else:
            name = {"sum": "+"}.get(op, op)
            parts = [memo[id(x)] for x in a]
            if op in ("and", "or", "sum") and len(parts) == 1:
                memo[k] = parts[0]
            elif op in ("and", "or") and not parts:
                memo[k] = "true" if op == "and" else "false"
            else:
                memo[k] = "(%s %s)" % (name, " ".join(parts))
            if len(memo[k]) > limit:  # shared sub-terms repeat in flat text; keep it bounded
                memo[k] = memo[k][:limit] + "..."
    return memo[id(e)]


def _node_text(node: E, child: List[str]) -> str:
    op, a = node.op, node.args
    if op == "int":
        return str(a[0]) if a[0] >= 0 else "(- %d)" % -a[0]
    if op == "bool":
        return "true" if a[0] else "false"
    if op == "var":
        return a[0]
    if op in ("and", "or", "sum") and len(child) == 1:
        return child[0]
    if op in ("and", "or") and not child:
        return "true" if op == "and" else "false"
    return "(%s %s)" % ({"sum": "+"}.get(op, op), " ".join(child))


def to_z3(e: E, memo: Optional[Dict[int, Any]] = None) -> Any:
    if not HAVE_Z3:
        raise RuntimeError("Z3 is not installed")
    memo = {} if memo is None else memo
    stack: List[Tuple[E, bool]] = [(e, False)]
    while stack:
        node, ready = stack.pop()
        k = id(node)
        if k in memo:
            continue
        op, a = node.op, node.args
        if op == "int":
            memo[k] = z3.IntVal(a[0])
        elif op == "bool":
            memo[k] = z3.BoolVal(a[0])
        elif op == "var":
            memo[k] = z3.Int(a[0]) if node.sort == "int" else z3.Bool(a[0])
        elif not ready:
            stack.append((node, True))
            stack.extend((x, False) for x in a)
        else:
            v = [memo[id(x)] for x in a]
            if op == "+":
                memo[k] = v[0] + v[1]
            elif op == "-":
                memo[k] = v[0] - v[1]
            elif op == "*":
                memo[k] = v[0] * v[1]
            elif op == "sum":
                memo[k] = z3.Sum(v) if len(v) > 1 else v[0]
            elif op == "<=":
                memo[k] = v[0] <= v[1]
            elif op == "<":
                memo[k] = v[0] < v[1]
            elif op == "=":
                memo[k] = v[0] == v[1]
            elif op == "and":
                memo[k] = z3.And(*v) if v else z3.BoolVal(True)
            elif op == "or":
                memo[k] = z3.Or(*v) if v else z3.BoolVal(False)
            elif op == "not":
                memo[k] = z3.Not(v[0])
            elif op == "=>":
                memo[k] = z3.Implies(v[0], v[1])
            elif op == "ite":
                memo[k] = z3.If(v[0], v[1], v[2])
            else:
                raise ValueError("unknown op %r" % op)
    return memo[id(e)]


# ----------------------------------------------------------------------------
# deciding one proof obligation
# ----------------------------------------------------------------------------

class Model:
    """A counterexample: an assignment to the unknowns, with a helper to read values."""

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env

    def val(self, e: Any) -> Any:
        # no memo kept between calls: nodes are keyed by identity, and a temporary
        # expression's identity can be reused once it is freed
        return evaluate(lift(e), self.env)


PROVED, VIOLATED, UNDECIDED = "proved", "violated", "undecided"


def _enumerate(formula: E, assumptions: Sequence[E], fixed: Dict[str, Any]) -> Tuple[Optional[str], Optional[Model]]:
    """Exact decision by enumeration when every unknown is boolean. None if not applicable."""
    names = free_vars([formula] + list(assumptions))
    open_names = sorted(n for n in names if n not in fixed)
    if any(names[n] != "bool" for n in open_names) or len(open_names) > 12:
        return None, None
    for values in itertools.product([False, True], repeat=len(open_names)):
        env = dict(fixed)
        env.update(zip(open_names, values))
        if all(evaluate(a, env) for a in assumptions) and not evaluate(formula, env):
            return VIOLATED, Model(env)
    return PROVED, None


def _z3_model_env(model: Any, names: Dict[str, str]) -> Dict[str, Any]:
    env: Dict[str, Any] = {}
    for n, sort in names.items():
        if sort == "int":
            env[n] = model.eval(z3.Int(n), model_completion=True).as_long()
        else:
            env[n] = z3.is_true(model.eval(z3.Bool(n), model_completion=True))
    return env


def _falsify(formula: E, assumptions: Sequence[E], fixed: Dict[str, Any], samplers: Sequence[Any],
              prefer: Sequence[Tuple[E, int]] = (), tries: int = 3000, keep: int = 25) -> Optional[Model]:
    """Search for a counterexample by sampling futures. Finding one is conclusive; finding
    none proves nothing. Used only where Z3 is not installed. Of the counterexamples found,
    the one closest to the preferred values is returned, so its dates read naturally."""
    import random
    names = free_vars([formula] + list(assumptions))
    rng = random.Random(sha_text(to_text(formula, 2000)))
    best: Optional[Tuple[int, Dict[str, Any]]] = None
    found = 0
    for _ in range(tries):
        env: Dict[str, Any] = {}
        for sample in samplers:
            env.update(sample(rng))
        for n, sort in names.items():
            if n not in env:
                env[n] = rng.random() < 0.5 if sort == "bool" else 0
        env.update(fixed)
        try:
            if all(evaluate(a, env) for a in assumptions) and not evaluate(formula, env):
                score = sum(abs(evaluate(e, env) - target) for e, target in prefer)
                if best is None or score < best[0]:
                    best = (score, env)
                found += 1
                if found >= keep or not prefer:
                    break
        except KeyError:
            return None
    return Model(best[1]) if best else None


def sha_text(text: str) -> int:
    import hashlib
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def decide(formula: E, assumptions: Sequence[E] = (), fixed: Optional[Dict[str, Any]] = None,
           prefer: Sequence[Tuple[E, int]] = (), timeout_ms: int = 20000,
           engine: str = "auto", samplers: Sequence[Any] = ()) -> Dict[str, Any]:
    """Does `formula` hold for every assignment that satisfies `assumptions`?

    Returns {"status": proved | violated | undecided, "model": Model | None,
             "engine": "z3" | "ground", "cross_checked": bool}.
    `fixed` pins named unknowns. `prefer` lists (integer expression, target value)
    pairs; a counterexample close to those targets is chosen when one exists, so
    the explanation shown to a person uses natural dates.
    """
    fixed = dict(fixed or {})
    use_z3 = HAVE_Z3 and engine in ("auto", "z3")
    ground_status, ground_model = _enumerate(formula, assumptions, fixed)
    if not use_z3:
        if ground_status is None:
            found = _falsify(formula, assumptions, fixed, samplers, prefer) if samplers else None
            if found is not None:
                return {"status": VIOLATED, "model": found, "engine": "falsifier", "cross_checked": False}
            return {"status": UNDECIDED, "model": None, "engine": "ground", "cross_checked": False,
                    "why": "Z3 is needed to prove this over every future; sampling futures found no counterexample"}
        return {"status": ground_status, "model": ground_model, "engine": "ground", "cross_checked": False}

    names = free_vars([formula] + list(assumptions))
    memo: Dict[int, Any] = {}
    solver = z3.Solver()
    solver.set("timeout", timeout_ms)
    for a in assumptions:
        solver.add(to_z3(a, memo))
    for n, v in fixed.items():
        if n in names:
            solver.add((z3.Int(n) if names[n] == "int" else z3.Bool(n)) == v)
    solver.add(z3.Not(to_z3(formula, memo)))
    res = solver.check()
    if res == z3.unknown:
        return {"status": UNDECIDED, "model": None, "engine": "z3", "cross_checked": False,
                "why": "solver returned unknown: %s" % solver.reason_unknown()}
    status = PROVED if res == z3.unsat else VIOLATED
    if ground_status is not None and ground_status != status:
        raise AssertionError("Z3 and the ground evaluator disagree on %s" % to_text(formula)[:300])
    model = None
    if status == VIOLATED:
        zmodel = solver.model()
        if prefer:  # look for a counterexample near the preferred values
            opt = z3.Optimize()
            opt.set("timeout", min(timeout_ms, 5000))
            for c in solver.assertions():
                opt.add(c)
            for i, (expr, target) in enumerate(prefer):
                gap = z3.Int("__gap_%d" % i)
                ze = to_z3(expr, memo)
                opt.add(gap >= ze - target, gap >= target - ze)
                opt.minimize(gap)
            if opt.check() == z3.sat:
                zmodel = opt.model()
        model = Model(_z3_model_env(zmodel, names))
    return {"status": status, "model": model, "engine": "z3", "cross_checked": ground_status is not None}


def smt2(formula: E, assumptions: Sequence[E] = ()) -> str:
    """A self-contained SMT-LIB 2 script that is unsatisfiable exactly when the
    obligation holds. Anyone can re-run it with any SMT solver. Sub-terms used
    more than once are defined once, so the script stays linear in size."""
    roots = list(assumptions) + [formula]
    names = free_vars(roots)
    refs: Dict[int, int] = {}
    order: List[E] = []
    seen: set = set()
    stack: List[Tuple[E, bool]] = [(r, False) for r in reversed(roots)]
    while stack:
        node, ready = stack.pop()
        k = id(node)
        if ready:
            order.append(node)
            continue
        refs[k] = refs.get(k, 0) + 1
        if k in seen:
            continue
        seen.add(k)
        stack.append((node, True))
        if node.op not in ("int", "bool", "var"):
            stack.extend((x, False) for x in node.args)
    text: Dict[int, str] = {}
    defs: List[str] = []
    for node in order:  # children come before parents
        k = id(node)
        leaf = node.op in ("int", "bool", "var")
        body = _node_text(node, [] if leaf else [text[id(x)] for x in node.args])
        if refs[k] > 1 and not leaf:
            name = "_t%d" % len(defs)
            defs.append("(define-fun %s () %s %s)" % (name, "Int" if node.sort == "int" else "Bool", body))
            text[k] = name
        else:
            text[k] = body
    lines = ["(set-logic ALL)"]
    for n in sorted(names):
        lines.append("(declare-const %s %s)" % (n, "Int" if names[n] == "int" else "Bool"))
    lines += defs
    for a in assumptions:
        lines.append("(assert %s)" % text[id(a)])
    lines.append("(assert (not %s))" % text[id(formula)])
    lines.append("(check-sat)")
    return "\n".join(lines) + "\n"
