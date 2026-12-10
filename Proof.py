from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Any
from Ast import *
from Types import *
from typing import Literal as TypingLiteral, assert_never

from Pretty import EcPrinter
from Typecheck import deriv_label

type goal = str
type proof = str

def _match(names: list[str]) -> str:
    if not names:
        return "true"
    return f"={{{', '.join(names)}}}"


def _public_names(vars: list[VarDeriv]) -> list[str]:
    return [v.n for v in vars
            if isinstance(v.l, ClearenceLabel) and v.l.public]


def _equiv(procName: str, pre_parts: list[str], post_parts: list[str]) -> str:
    return (f"equiv [{procName} ~ {procName} : "
            f"{_match(pre_parts)} ==> {_match(post_parts)} ]")

class ProofGenerationError(Exception):
    pass


class _ResultPrinter(EcPrinter):
    """Print a return expression in one of the two EasyCrypt memories."""

    def __init__(self, module: str, local_names: set[str], side: int):
        super().__init__(lambda t: t.t.pt if t.t else "?")
        self.module = module
        self.local_names = local_names
        self.side = side

    def expression(self, e: Expr[OutputType]) -> str:
        if isinstance(e, Var):
            name = e.name if e.name in self.local_names else f"{self.module}.{e.name}"
            return f"{name}{{{self.side}}}"
        return super().expression(e)

def prove_proc(procName: str, module_publics: list[str],
               tree: ProcedureDeriv,
               procs: dict[str, ProcedureDeriv] | None = None) -> proof:
    pre_parts = _public_names(tree.args) + list(module_publics)

    post_parts = list(module_publics)
    rt_prim = tree.rt.t if isinstance(tree.rt, LiteralDeriv) else None
    if (rt_prim is not None
            and rt_prim.pt != "unit"
            and tree.rt_label.public):
        post_parts = ["res"] + post_parts

    steps = ["proc."]

    public_locals = _public_names(tree.body.localDefs)
    module = procName.rpartition(".")[0]
    tail = _prove_statement(pre_parts, public_locals, tree.body.statements, module, procs or {}, list(module_publics))
    steps.append(tail)
    body = "\n".join(steps)

    safeName = procName.replace(".", "_")
    return f"""lemma {safeName}_LE :
{_equiv(procName, pre_parts, post_parts)}.
proof.
{body}
qed.
"""

def _dispatch(tactic: str, *branches: str) -> str:
    """Emit goals in stack order, one after another."""
    return "\n".join((tactic + ".",) + branches)


def _one_side(
    stmt: StatementDeriv,
    side: TypingLiteral[1, 2],
    rest: str,
) -> str:
    """Consume this run's arm, then continue with the remaining proof."""
    if isinstance(stmt, SkipDeriv):
        return rest

    if isinstance(stmt, AssignsDeriv):
        n = len(stmt.asns)
        step = f"sp {n} 0" if side == 1 else f"sp 0 {n}"
        if stmt.before:
            return step + ". " + _one_side(stmt.tail, side, rest)
        return _one_side(stmt.tail, side, step + ". " + rest)

    if isinstance(stmt, IfDeriv):
        tail = _one_side(stmt.then, side, rest)
        return _dispatch(
            f"if{{{side}}}",
            _one_side(stmt.ld.statements, side, tail),
            _one_side(stmt.rd.statements, side, tail),
        )

    if isinstance(stmt, OrderDeriv):
        tail = _one_side(stmt.second, side, rest)
        return _one_side(stmt.first, side, tail)

    if isinstance(stmt, WhileDeriv):
        raise ProofGenerationError(
            "a loop inside a private conditional needs a one-sided termination proof"
        )

    if isinstance(stmt, ProcCallDeriv):
        raise ProofGenerationError(
            "a call inside a private conditional needs a one-sided call proof"
        )

    if isinstance(stmt, ReturnDeriv):
        raise ProofGenerationError("early return inside a private conditional")

    assert_never(stmt)

def _length(stmt: StatementDeriv) -> int:
    """Count top-level EasyCrypt instructions at this point in the proof."""
    if isinstance(stmt, AssignsDeriv):
        return len(stmt.asns) + _length(stmt.tail)
    if isinstance(stmt, IfDeriv):
        return 1 + _length(stmt.then)
    if isinstance(stmt, WhileDeriv):
        return _length(stmt.prior) + 1
    if isinstance(stmt, ProcCallDeriv):
        return _length(stmt.prior) + 1
    if isinstance(stmt, OrderDeriv):
        return _length(stmt.first) + _length(stmt.second)
    return 0


def _written(stmt: StatementDeriv) -> set[str]:
    """Names assigned on every path through this statement."""
    if isinstance(stmt, AssignsDeriv):
        return {v.n for v, _ in stmt.asns} | _written(stmt.tail)
    if isinstance(stmt, IfDeriv):
        both_arms = _written(stmt.ld.statements) & _written(stmt.rd.statements)
        return both_arms | _written(stmt.then)
    if isinstance(stmt, WhileDeriv):
        return _written(stmt.prior)
    if isinstance(stmt, OrderDeriv):
        return _written(stmt.first) | _written(stmt.second)
    if isinstance(stmt, ProcCallDeriv):
        return _written(stmt.prior) | {stmt.dst.n}
    return set()


def _after(known: list[str], public_locals: list[str], written: set[str]) -> list[str]:
    return known + [n for n in public_locals if n in written and n not in known]

def _call_goal(
    module_publics: list[str],
    stmt: ProcCallDeriv,
    procs: dict[str, ProcedureDeriv],
) -> str:
    callee = procs.get(stmt.func.n)
    if callee is None:
        goal = _match(module_publics)
        return f"{goal} ==> {goal}"
    pre = _public_names(callee.args) + list(module_publics)
    post = list(module_publics)
    rt_prim = callee.rt.t if isinstance(callee.rt, LiteralDeriv) else None
    if rt_prim is not None and rt_prim.pt != "unit" and callee.rt_label.public:
        post = ["res"] + post
    return f"{_match(pre)} ==> {_match(post)}"


def _prove_statement(
    known: list[str],
    public_locals: list[str],
    stmt: StatementDeriv,
    module: str = "",
    procs: dict[str, ProcedureDeriv] | None = None,
    module_publics: list[str] | None = None,
) -> str:
    procs = {} if procs is None else procs
    publics = known if module_publics is None else module_publics
    if isinstance(stmt, SkipDeriv):
        return "skip; progress."

    if isinstance(stmt, AssignsDeriv):
        n = len(stmt.asns)
        step = "sp" if stmt.before else "wp"
        if stmt.before:
            known = _after(known, public_locals, {v.n for v, _ in stmt.asns})
        tail = _prove_statement(known, public_locals, stmt.tail, module, procs, module_publics)
        return f"{step} {n} {n}.\n{tail}"

    if isinstance(stmt, IfDeriv):
        yes = stmt.ld.statements
        no = stmt.rd.statements

        if deriv_label(stmt.cd).public:
            branches = _dispatch(
                "if",
                "progress",
                _prove_statement(known, public_locals, yes, module, procs, module_publics),
                _prove_statement(known, public_locals, no, module, procs, module_publics),
            )
        else:
            paths = []
            for left in (yes, no):
                for right in (yes, no):
                    right_proof = _one_side(right, 2, "skip; progress.")
                    paths.append(_one_side(left, 1, right_proof))
            branches = "if{1}; if{2}.\n" + "\n".join(paths)

        if isinstance(stmt.then, SkipDeriv):
            return branches

        joined = _after(known, public_locals, _written(yes) & _written(no))
        return _dispatch(
            f"seq 1 1 : ({_match(joined)})",
            branches,
            _prove_statement(joined, public_locals, stmt.then, module, procs, module_publics),
        )

    if isinstance(stmt, WhileDeriv):
        at_loop = _after(known, public_locals, _written(stmt.prior))
        n = _length(stmt.prior)
        if n == 0 and isinstance(stmt.prior, SkipDeriv) and _match(at_loop) == _match(known):
            return _dispatch(
                f"while ({_match(at_loop)})",
                _prove_statement(at_loop, public_locals, stmt.bd.statements, module, procs, module_publics),
                "skip; progress",
            )
        return _dispatch(
            f"while ({_match(at_loop)})",
            _prove_statement(at_loop, public_locals, stmt.bd.statements, module, procs, module_publics),
            _prove_statement(known, public_locals, stmt.prior, module, procs, module_publics),
        )

    if isinstance(stmt, OrderDeriv):
        n = _length(stmt.first)
        joined = _after(known, public_locals, _written(stmt.first))
        if n == 0 and isinstance(stmt.first, SkipDeriv) and _match(joined) == _match(known):
            return _prove_statement(known, public_locals, stmt.second, module, procs, module_publics)
        return _dispatch(
            f"seq {n} {n} : ({_match(joined)})",
            _prove_statement(known, public_locals, stmt.first, module, procs, module_publics),
            _prove_statement(joined, public_locals, stmt.second, module, procs, module_publics),
        )

    if isinstance(stmt, ProcCallDeriv):
        callee = f"{module}.{stmt.func.n}" if module else stmt.func.n
        lemma = callee.replace(".", "_") + "_LE"
        goal = _call_goal(publics, stmt, procs)
        n = _length(stmt.prior)
        joined = _after(known, public_locals, _written(stmt.prior))
        call_step = f"call (_: {goal}).\nby apply {lemma}."
        if n == 0 and isinstance(stmt.prior, SkipDeriv) and _match(joined) == _match(known):
            return f"{call_step}\nskip; progress."
        return _dispatch(
            f"seq {n} {n} : ({_match(joined)})",
            call_step,
            _prove_statement(known, public_locals, stmt.prior, module, procs, module_publics),
        )

    if isinstance(stmt, ReturnDeriv):
        raise ProofGenerationError("unsupported return derivation")

    assert_never(stmt)

