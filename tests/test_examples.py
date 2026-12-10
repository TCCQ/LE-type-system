from __future__ import annotations

import pathlib
import subprocess
import sys
from collections.abc import Iterator
from Typecheck import TypecheckError
from Types import ReturnDeriv

import pytest

# Ensure the project root is importable regardless of where pytest is launched from.
PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from Ast import (
    Assign,
    Block,
    If,
    Literal,
    Module,
    Opt,
    ProcCall,
    Return,
    Var,
    While,
)
from Lexer import LexError
from Parser import ParseError, parse
from Pretty import print_input, print_output_ec, print_output_max, print_output_min
from Typecheck import (
    ClearanceError,
    DuplicateNameError,
    TypeMismatchError,
    UnknownTypeError,
    check_program,
)
from Types import (
    AssignsDeriv,
    BlockDeriv,
    IfDeriv,
    OrderDeriv,
    SkipDeriv,
    StatementDeriv,
    WhileDeriv,
    ClearenceLabel,
    NominalType,
    ProcedureDeriv,
)
from Proof import prove_proc

# ---------------------------------------------------------------------------
# inline example sources
# ---------------------------------------------------------------------------

GOOD_SIMPLE = """\
module Crypto = {
    var key : int :: private;
    var counter : int :: public;

    proc encrypt(m : int) : int = {
        var out : int;
        out <- m + key;
        return out;
    }
}
"""

GOOD_FULL = """\
module M = {
    var g : int :: public;
    var result : int :: private;

    proc compute(n : int) : int = {
        var acc : int;
        var i : int;
        acc <- 0;
        i <- 0;
        while (i < n) {
            acc <- acc + i;
            i <- i + 1;
        }

        if (acc <= 50) {
            acc <- 0;
        } elif (acc <= 100) {
            acc <- acc * 2;
        }
        return acc;
    }

    proc helper(x : int) : int = {
        var tmp : int;
        tmp <- x - 1;
        return tmp;
    }

    proc go() : int = {
        var out : int;
        out <@ helper(5);
        result <- out;
        return out;
    }
}
"""

BAD_THEORY = """theory Example.
require import Int.
module M = {
    var x : int :: private;
}
end Example.
"""

BAD_OPERATOR = """module M = {
    var x : int :: public;
    proc f(y : int) : int = {
        x <- y ^ 1;
        return x;
    }
}
"""

BAD_SYNTAX = """module M = {
    var x : int :: public
    proc f(y : int) : int = { return y; }
}
"""

COUNTEREXAMPLE_ASSIGN_THEN_IF = """\
module M = {
    var a : int :: public;
    var b : int :: public;
    var c : int :: public;

    proc f() : unit = {
        a <- 0;
        if (a < b) {
            c <- 1;
        }
    }
}
"""

COUNTEREXAMPLE_DUPLICATE_MODULE = """\
module M = {
    var a : int :: public;

    proc f() : unit = {
        a <- 1;
    }
}

module M = {
    var b : int :: public;

    proc g() : unit = {
        b <- 1;
    }
}
"""

COUNTEREXAMPLE_DUPLICATE_MODULE_VAR = """\
module M = {
    var a : int :: public;
    var a : int :: public;

    proc f() : unit = {
        a <- 1;
    }
}
"""

COUNTEREXAMPLE_DUPLICATE_PROC = """\
module M = {
    var a : int :: public;

    proc f() : unit = {
        a <- 1;
    }

    proc f() : unit = {
        a <- 2;
    }
}
"""

COUNTEREXAMPLE_IF_THEN_ASSIGN = """\
module M = {
    var a : int :: public;
    var b : int :: public;
    var c : int :: public;

    proc f() : unit = {
        if (a < b) {
            c <- 1;
        }
        a <- 0;
    }
}
"""

COUNTEREXAMPLE_MISSING_RETURN = """\
module M = {
    var a : int :: public;

    proc f() : int = {
    }
}
"""

COUNTEREXAMPLE_NO_PUBLIC_VARS = """\
module M = {
    proc f() : unit = {
    }
}
"""

COUNTEREXAMPLE_PROC_CALL = """\
module M = {
    var a : int :: public;

    proc g() : int = {
        return a + 1;
    }

    proc f() : unit = {
        a <@ g();
    }
}
"""

COUNTEREXAMPLE_UNKNOWN_TYPE = """\
module M = {
    var u : mystery :: public;

    proc f() : unit = {
    }
}
"""

COUNTEREXAMPLE_WHILE_ASSIGN_IF = """\
module M = {
    var a : int :: public;
    var b : int :: public;
    var c : int :: public;

    proc f() : unit = {
        while (a < b) {
            a <- a + 1;
        }
        a <- 0;
        if (a < b) {
            c <- 1;
        }
    }
}
"""

COUNTEREXAMPLE_WRONG_RETURN_TYPE = """\
module M = {
    var a : int :: public;

    proc f() : unit = {
        return a;
    }
}
"""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _parse_single(source: str) -> list[Module]:
    mods = parse(source)
    assert isinstance(mods, list) and len(mods) == 1, \
        f"expected exactly one module, got {mods!r}"
    return mods


def _assignment_derivations(stmt: StatementDeriv) -> Iterator[AssignsDeriv]:
    if isinstance(stmt, AssignsDeriv):
        yield stmt
        yield from _assignment_derivations(stmt.tail)
    elif isinstance(stmt, IfDeriv):
        yield from _assignment_derivations(stmt.ld.statements)
        yield from _assignment_derivations(stmt.rd.statements)
        yield from _assignment_derivations(stmt.then)
    elif isinstance(stmt, WhileDeriv):
        yield from _assignment_derivations(stmt.prior)
        yield from _assignment_derivations(stmt.bd.statements)
    elif isinstance(stmt, OrderDeriv):
        yield from _assignment_derivations(stmt.first)
        yield from _assignment_derivations(stmt.second)


# ---------------------------------------------------------------------------
# good_simple
# ---------------------------------------------------------------------------

def test_good_simple_module_shape():
    [mod] = _parse_single(GOOD_SIMPLE)

    assert isinstance(mod.name, Var)
    assert mod.name.name == "Crypto"
    assert [d.name for d in mod.defns] == ["key", "counter"]
    assert [p.name.name for p in mod.procs] == ["encrypt"]


def test_good_simple_encrypt_body():
    [mod] = _parse_single(GOOD_SIMPLE)
    [proc] = mod.procs

    assert [a.name for a in proc.args] == ["m"]

    block = proc.body
    assert isinstance(block, Block)
    assert [d.name for d in block.localDefs] == ["out"]
    assert len(block.statements) == 2

    # out <- m + key;
    assign, ret = block.statements
    assert isinstance(assign, Assign)
    assert isinstance(assign.left, Var) and assign.left.name == "out"
    assert isinstance(assign.right, Opt) and assign.right.name == "+"
    assert isinstance(assign.right.left, Var) and assign.right.left.name == "m"
    assert isinstance(assign.right.right, Var) and assign.right.right.name == "key"

    # return out;
    assert isinstance(ret, Return)
    assert isinstance(ret.val, Var) and ret.val.name == "out"


# ---------------------------------------------------------------------------
# good_full
# ---------------------------------------------------------------------------

def test_good_full_module_shape():
    [mod] = _parse_single(GOOD_FULL)

    assert mod.name.name == "M"
    assert [d.name for d in mod.defns] == ["g", "result"]
    assert [p.name.name for p in mod.procs] == ["compute", "helper", "go"]


def test_good_full_compute_statement_layout():
    [mod] = _parse_single(GOOD_FULL)
    compute = next(p for p in mod.procs if p.name.name == "compute")

    kinds = [type(s).__name__ for s in compute.body.statements]
    assert kinds == ["Assign", "Assign", "While", "If", "Return"]
    assert [d.name for d in compute.body.localDefs] == ["acc", "i"]


def test_good_full_elif_is_desugared_into_nested_if():
    """The source elif becomes a nested If in the outer If's false arm."""
    [mod] = _parse_single(GOOD_FULL)
    compute = next(p for p in mod.procs if p.name.name == "compute")

    outer_if = compute.body.statements[-2]
    assert isinstance(outer_if, If)
    assert isinstance(outer_if.fArm, Block)
    assert len(outer_if.fArm.statements) == 1
    assert isinstance(outer_if.fArm.statements[0], If)


def test_good_full_helper_and_go():
    [mod] = _parse_single(GOOD_FULL)
    helper = next(p for p in mod.procs if p.name.name == "helper")
    go = next(p for p in mod.procs if p.name.name == "go")

    assert [d.name for d in helper.body.localDefs] == ["tmp"]
    assert [type(s).__name__ for s in helper.body.statements] == ["Assign", "Return"]

    assert [d.name for d in go.body.localDefs] == ["out"]
    call, store, ret = go.body.statements

    assert isinstance(call, ProcCall)
    assert call.dst.name == "out"
    assert call.func.name == "helper"
    assert len(call.args) == 1
    assert isinstance(call.args[0], Literal)
    assert call.args[0].value == 5

    assert isinstance(store, Assign)
    assert store.left.name == "result"
    assert isinstance(store.right, Var)
    assert store.right.name == "out"

    assert isinstance(ret, Return)
    assert isinstance(ret.val, Var)
    assert ret.val.name == "out"


# ---------------------------------------------------------------------------
# pretty printing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "source",
    [
        pytest.param(GOOD_SIMPLE, id="good_simple"),
        pytest.param(GOOD_FULL, id="good_full"),
    ],
)
def test_input_printer_round_trips(source):
    rendered = print_input(_parse_single(source))
    assert print_input(parse(rendered)) == rendered


def test_output_printer_matches_input():
    parsed = _parse_single(GOOD_FULL)
    rendered = print_input(parsed)

    checked = check_program(parsed)
    assert print_output_min(checked) == rendered
    assert print_output_min(check_program(parse(rendered))) == rendered


def test_ec_printer_matches_easycrypt_module_syntax():
    parsed = parse("""
module M = {
    var x : int :: private;
    var y : int :: public;
    var z : int :: public;
    proc f() : unit = {
        if (y < z) {
            x <- x + y;
        } elif (y = z) {
        } else {
            while (z < y) {
                x <- x + y;
                y <- y - 1;
            }
        }
    }
}
""")
    rendered = print_output_ec(check_program(parsed))

    assert "var x : int  (* private *)" in rendered
    assert "var y : int  (* public *)" in rendered
    assert ":: " not in rendered
    assert "elif (y = z)" in rendered
    assert rendered.endswith("}.")


def test_ec_printer_respells_operators():
    parsed = parse("""
module N = {
    var a : int :: public;
    var b : int :: public;
    var c : int :: public;
    proc f() : unit = {
        var x : int;
        x <- (a / b) + (a %/ b);
        if (b > c && a >= c || !(b = c)) {
            c <- x;
        }
    }
}
""")
    rendered = print_output_ec(check_program(parsed))

    assert "x <- a %/ b + a %% b;" in rendered
    assert "if (c < b /\\ c <= a \\/ !(b = c)) {" in rendered


def test_typechecker_rejects_nested_return():
    parsed = parse("""
module M = {
    proc f() : int = {
        if (true) {
            return 1;
        }
        return 0;
    }
}
""")

    with pytest.raises(TypecheckError, match="final statement"):
        check_program(parsed)


def test_assignment_before_if_uses_before_true_with_empty_if_tail():
    parsed = parse(COUNTEREXAMPLE_ASSIGN_THEN_IF)
    [mod] = check_program(parsed)
    body = mod.procs[0].body.t.d
    assert isinstance(body, BlockDeriv)

    stmt = body.statements
    assert isinstance(stmt, AssignsDeriv)
    assert stmt.before is True
    assert isinstance(stmt.tail, IfDeriv)
    assert isinstance(stmt.tail.then, SkipDeriv)


def test_single_assignment_while_body_uses_sp():
    parsed = parse("""
module M = {
    var a : int :: public;
    var b : int :: public;
    proc f() : unit = {
        while (a < b) {
            a <- a + 1;
        }
    }
}
""")
    rendered = print_output_max(check_program(parsed))

    # before=True is the `sp` branch in Proof._prove_statement.
    assert "AssignsDeriv(" in rendered
    assert "before=True" in rendered
    assert "before=False" not in rendered


def test_deriv_printer_includes_derivation_tree():
    parsed = _parse_single(GOOD_FULL)
    rendered = print_output_max(check_program(parsed))
    assert "ModuleDeriv" in rendered
    assert "WhileDeriv" in rendered
    assert "IfDeriv" in rendered


# ---------------------------------------------------------------------------
# typechecking
# ---------------------------------------------------------------------------

def test_typecheck_rejects_private_to_public_assignment():
    with pytest.raises(ClearanceError):
        check_program(_parse_single(GOOD_SIMPLE))


def test_typecheck_rejects_mismatched_assignment_types():
    parsed = parse("""
module M = {
    proc f() : int = {
        var x : int;
        var b : bool;
        x <- b;
        return x;
    }
}
""")
    with pytest.raises(TypeMismatchError):
        check_program(parsed)


def test_typecheck_rejects_mismatched_call_destination():
    parsed = parse("""
module M = {
    proc f() : bool = {
        return true;
    }
    proc g() : int = {
        var x : int;
        x <@ f();
        return x;
    }
}
""")
    with pytest.raises(TypeMismatchError):
        check_program(parsed)


def test_typecheck_rejects_duplicate_module_variable():
    parsed = parse("""
module M = {
    var a : int :: public;
    var a : bool :: private;
    proc f() : unit = {
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


def test_typecheck_rejects_duplicate_procedure():
    parsed = parse("""
module M = {
    proc f() : unit = {
    }
    proc f() : unit = {
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


def test_typecheck_rejects_duplicate_module():
    parsed = parse("""
module M = {
    proc f() : unit = {
    }
}
module M = {
    proc g() : unit = {
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


def test_typecheck_rejects_duplicate_arguments():
    parsed = parse("""
module M = {
    proc f(x : int, x : int) : unit = {
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


def test_typecheck_rejects_duplicate_local_variables():
    parsed = parse("""
module M = {
    proc f() : unit = {
        var x : int;
        var x : int;
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


def test_typecheck_rejects_local_variable_shadowing_argument():
    parsed = parse("""
module M = {
    proc f(x : int) : unit = {
        var x : int;
    }
}
""")
    with pytest.raises(DuplicateNameError):
        check_program(parsed)


@pytest.mark.parametrize(
    "source",
    [
        """
module M = {
    var x : mystery :: public;
    proc f() : unit = {
    }
}
""",
        """
module M = {
    proc f(x : mystery) : unit = {
    }
}
""",
        """
module M = {
    proc f() : mystery = {
    }
}
""",
        """
module M = {
    proc f() : unit = {
        var x : mystery;
    }
}
""",
        """
module M = {
    var x : M.mystery :: public;
    proc f() : unit = {
    }
}
""",
    ],
)
def test_typecheck_rejects_unknown_type_names(source):
    with pytest.raises(UnknownTypeError):
        check_program(parse(source))


def test_typecheck_accepts_known_and_list_types():
    parsed = parse("""
module M = {
    var xs : int list :: public;
    var ys : bool list list :: private;
    proc f(x : int list) : unit = {
        var u : unit;
    }
}
""")
    check_program(parsed)


@pytest.mark.parametrize(
    "source, error",
    [
        pytest.param(
            COUNTEREXAMPLE_DUPLICATE_MODULE_VAR,
            DuplicateNameError,
            id="duplicate_module_var",
        ),
        pytest.param(
            COUNTEREXAMPLE_DUPLICATE_PROC,
            DuplicateNameError,
            id="duplicate_proc",
        ),
        pytest.param(
            COUNTEREXAMPLE_DUPLICATE_MODULE,
            DuplicateNameError,
            id="duplicate_module",
        ),
        pytest.param(
            COUNTEREXAMPLE_UNKNOWN_TYPE,
            UnknownTypeError,
            id="unknown_type",
        ),
        pytest.param(
            COUNTEREXAMPLE_MISSING_RETURN,
            TypecheckError,
            id="missing_return",
        ),
        pytest.param(
            COUNTEREXAMPLE_WRONG_RETURN_TYPE,
            TypeMismatchError,
            id="wrong_return_type",
        ),
    ],
)
def test_counterexample_sources_are_rejected_by_typechecker(source, error):
    with pytest.raises(error):
        check_program(parse(source))


TYPECHECK_OK_SOURCES = [
    ("good_full", GOOD_FULL),
    ("assign_then_if", COUNTEREXAMPLE_ASSIGN_THEN_IF),
    ("if_then_assign", COUNTEREXAMPLE_IF_THEN_ASSIGN),
    ("no_public_vars", COUNTEREXAMPLE_NO_PUBLIC_VARS),
    ("proc_call", COUNTEREXAMPLE_PROC_CALL),
    ("while_assign_if", COUNTEREXAMPLE_WHILE_ASSIGN_IF),
]


@pytest.mark.parametrize("label, source", TYPECHECK_OK_SOURCES)
def test_inline_examples_parse_and_typecheck(label, source):
    check_program(parse(source))


@pytest.mark.parametrize("label, source", TYPECHECK_OK_SOURCES)
def test_assignments_with_empty_tail_never_use_before_false(label, source):
    [mod] = check_program(parse(source))
    for proc in mod.procs:
        for d in _assignment_derivations(proc.body.t.d):
            assert not (isinstance(d.tail, SkipDeriv) and d.before is False), (
                f"{label}: assignment has tail=SkipDeriv and before=False: {d!r}"
            )


def test_typecheck_allows_public_to_private_assignment():
    parsed = parse("""
module M = {
    var secret : int :: private;
    var pub : int :: public;

    proc f() : int :: private = {
        secret <- pub;
        return secret;
    }
}
""")

    check_program(parsed)


def test_typecheck_rejects_low_to_low_assignment_in_high_if():
    parsed = parse("""
module M = {
    var secret : int :: private;
    proc f() : int = {
        var x : int;
        if (secret > 0) {
            x <- 1;
        }
        return x;
    }
}
""")
    with pytest.raises(ClearanceError):
        check_program(parsed)


def test_typecheck_rejects_low_to_low_assignment_in_high_while():
    parsed = parse("""
module M = {
    var secret : int :: private;
    proc f() : int = {
        var x : int;
        while (secret > 0) {
            x <- 1;
        }
        return x;
    }
}
""")
    with pytest.raises(ClearanceError):
        check_program(parsed)


def test_typecheck_rejects_low_to_low_assignment_in_high_elif():
    parsed = parse("""
module M = {
    var secret : int :: private;
    var pub : int :: public;
    proc f() : int = {
        var x : int;
        if (secret > 0) {
            secret <- 1;
        } elif (pub > 0) {
            x <- 1;
        }
        return x;
    }
}
""")
    with pytest.raises(ClearanceError):
        check_program(parsed)


def test_typecheck_rejects_call_in_high_pc():
    parsed = parse("""
module M = {
    var secret : int :: private;
    proc g() : int = {
        return 1;
    }
    proc f() : int = {
        var x : int;
        if (secret > 0) {
            x <@ g();
        }
        return x;
    }
}
""")
    with pytest.raises(ClearanceError):
        check_program(parsed)

def test_typecheck_rejects_high_pc_call_with_private_destination() -> None:
    parsed = parse("""
module M = {
    var visible : int :: public;

    proc g() : int = {
        visible <- 1;
        return 0;
    }

    proc f(secret : bool :: private) : unit = {
        var sink : int :: private;
        if (secret) {
            sink <@ g();
        }
    }
}
""")
    with pytest.raises(ClearanceError, match="requires a public program counter"):
        check_program(parsed)

def test_typecheck_uses_pc_adjust_and_resets_pc_after_control_flow():
    parsed = parse("""
module M = {
    var secret : int :: private;
    var pub : int :: public;
    proc f() : int = {
        var x : int;
        if (secret > 0) {
            secret <- pub;
        }
        x <- 1;
        while (secret > 0) {
            secret <- pub;
        }
        x <- 2;
        return x;
    }
}
""")
    checked = check_program(parsed)
    assert "PCAdjust" in print_output_max(checked)


# ---------------------------------------------------------------------------
# bad sources
# ---------------------------------------------------------------------------
# NOTE: we assert on `line` and on a substring of the message, but not on the
# column.  Line numbers are stable across the source; columns are cheap to
# get wrong in a hand-written test and would make the suite brittle for
# very little diagnostic value.  Print `err.column` once when adding a new
# case if you want to check it, then add it here.

@pytest.mark.parametrize(
    "source, exc_type, line, message_substr",
    [
        pytest.param(
            BAD_THEORY,
            ParseError,
            1,
            "theory blocks are not supported",
            id="bad_theory",
        ),
        pytest.param(
            BAD_OPERATOR,
            LexError,
            4,
            "exponentiation '^'",
            id="bad_operator",
        ),
        pytest.param(
            BAD_SYNTAX,
            ParseError,
            3,
            "expected ';' after module variable definition",
            id="bad_syntax",
        ),
    ],
)
def test_bad_source(source, exc_type, line, message_substr):
    with pytest.raises(exc_type) as exc_info:
        parse(source)

    err = exc_info.value
    assert err.line == line, (
        f"expected error on line {line}, got line {err.line} ({err})"
    )
    assert message_substr in str(err), (
        f"expected {message_substr!r} in message {str(err)!r}"
    )

# ---------------------------------------------------------------------------
# explicit labels on procedure locals, arguments, and return types
# ---------------------------------------------------------------------------

def test_parser_accepts_explicit_labels_on_proc_parts():
    parsed = parse("""
module M = {
    proc f(x : int :: private, y : bool :: public) : int :: private = {
        var tmp : int :: private;
        var u : bool :: public;
        tmp <- x;
        return tmp;
    }
}
""")
    [mod] = parsed
    [proc] = mod.procs
    assert isinstance(proc.args[0].t, NominalType)
    assert proc.args[0].t.label == ClearenceLabel(public=False)
    assert isinstance(proc.args[1].t, NominalType)
    assert proc.args[1].t.label == ClearenceLabel(public=True)
    assert isinstance(proc.rt, NominalType)
    assert proc.rt.label == ClearenceLabel(public=False)
    assert proc.body.localDefs[0].t.label == ClearenceLabel(public=False)
    assert proc.body.localDefs[1].t.label == ClearenceLabel(public=True)


def test_parser_defaults_proc_part_labels_to_public():
    parsed = parse("""
module M = {
    proc f(x : int) : int = {
        var tmp : int;
        tmp <- x;
        return tmp;
    }
}
""")
    [mod] = parsed
    [proc] = mod.procs
    assert proc.args[0].t.label == ClearenceLabel(public=True)
    assert proc.rt.label == ClearenceLabel(public=True)
    assert proc.body.localDefs[0].t.label == ClearenceLabel(public=True)


def test_typecheck_preserves_arg_and_local_labels():
    parsed = parse("""
module M = {
    proc f(x : int :: private) : int :: private = {
        var tmp : int :: private;
        tmp <- x;
        return tmp;
    }
}
""")

    [mod] = check_program(parsed)
    [proc] = mod.procs

    pd = proc.t.d
    assert isinstance(pd, ProcedureDeriv)

    arg_label = pd.args[0].l
    assert isinstance(arg_label, ClearenceLabel)
    assert arg_label.public is False

    bd = pd.body
    assert isinstance(bd, BlockDeriv)

    local_label = bd.localDefs[0].l
    assert isinstance(local_label, ClearenceLabel)
    assert local_label.public is False

# ---------------------------------------------------------------------------
# proof-goal construction (prove_proc)
# ---------------------------------------------------------------------------

def _proof_for(source: str, module_publics: list[str]) -> str:
    [mod] = check_program(parse(source))
    [proc] = mod.procs
    pd = proc.t.d
    assert isinstance(pd, ProcedureDeriv)
    return prove_proc(f"{mod.name.name}.{proc.name.name}",
                      module_publics, pd)


def _run_cli(source: str, tmp_path: pathlib.Path) -> pathlib.Path:
    src = tmp_path / "input.le"
    src.write_text(source)
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "__main__.py"), str(src)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = pathlib.Path(proc.stdout.strip().splitlines()[-1])
    assert out.exists()
    return out


def _easycrypt_compile(out: pathlib.Path) -> None:
    proc = subprocess.run(
        ["easycrypt", "compile", str(out)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)

@pytest.mark.parametrize("body, error", [
    ("return 1; x <- 2;", TypecheckError),
    ("return 1; return 2;", TypecheckError),
    ("while (true) { return 1; } return 2;", TypecheckError),
    ("if (true) { } elif (true) { return 1; } return 2;", TypecheckError),
    ("if (true) { } else { return 1; } return 2;", TypecheckError),
    ("return secret + 1;", ClearanceError),
    ("return true;", TypeMismatchError),
    ("return true + 1;", TypeMismatchError),
    ("return missing + 1;", TypecheckError),
])
def test_invalid_return(body, error):
    src = "module M = { var secret : int :: private; proc f() : int = { var x : int; "
    with pytest.raises(error):
        check_program(parse(src + body + " } }"))


def test_return_derivation_and_public_result_goal():
    src = "module M = { proc f() : int = { var x : int; x <- 3; return x + 1; } }"
    [mod] = check_program(parse(src))
    [proc] = mod.procs
    ret = proc.body.statements[-1]

    assert isinstance(ret, Return)
    assert isinstance(ret.t.d, ReturnDeriv)
    assert isinstance(proc.t.d, ProcedureDeriv)
    assert proc.t.d.body.rt is ret.t.d
    assert proc.t.d.final_result is ret.val

    proof = _proof_for(src, [])
    assert "true ==> ={res}" in proof
    assert "return x + 1;" in print_output_ec([mod])

def test_prove_proc_no_args_no_return_uses_module_publics_only():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    var x : int :: private;
    proc f() : unit = {
        x <- 0;
    }
}
""", ["M.y"])
    assert "={M.y} ==> ={M.y}" in proof
    assert "res" not in proof.split("proof.")[0]


def test_public_arg_equality_at_entry_and_body_exit():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    proc f(a : int :: public) : unit = {
        a <- a + 1;
        y <- a;
    }
}
""", ["M.y"])
    assert "={a, M.y} ==> ={M.y}" in proof

def test_private_if_emits_all_four_arm_pairs() -> None:
    proof = _proof_for("""
module M = {
    var h : int :: private;

    proc f(a : int, s : bool :: private) : unit = {
        if (s && a < 5) {
            h <- 1;
        } else {
            h <- 2;
            h <- h + 1;
        }
        a <- a + 1;
    }
}
""", [])

    assert "if{1}; if{2}" in proof
    for left, right in [(1, 1), (1, 2), (2, 1), (2, 2)]:
        assert f"sp {left} 0. sp 0 {right}. skip" in proof
    assert proof.rindex("sp 1 1") > proof.rindex("sp 0 2")

def test_prove_proc_private_arg_excluded_from_pre():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    proc f(a : int :: private) : unit = {
        y <- 0;
    }
}
""", ["M.y"])
    assert "={M.y} ==> ={M.y}" in proof


def test_prove_proc_public_return_adds_res_to_post():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    proc f() : int :: public = {
        return y;
    }
}
""", ["M.y"])
    assert "={M.y} ==> ={res, M.y}" in proof


def test_prove_proc_private_return_excluded_from_post():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    proc f() : int :: private = {
        return y;
    }
}
""", ["M.y"])
    assert "={M.y} ==> ={M.y}" in proof


def test_prove_proc_unit_return_never_adds_res():
    proof = _proof_for("""
module M = {
    var y : int :: public;
    proc f() : unit :: public = {
        y <- 0;
    }
}
""", ["M.y"])
    assert "={M.y} ==> ={M.y}" in proof
    assert "res" not in proof.split("proof.")[0]


def test_prove_proc_empty_publics_uses_true():
    proof = _proof_for("""
module M = {
    proc f() : unit = {
    }
}
""", [])
    assert "true ==> true" in proof


def test_proc_call_mixed_args_public_return():
    [mod] = check_program(parse("""
module M = {
    var y : int :: public;
    proc g(a : int :: public, b : int :: private) : int :: public = {
        return a + y;
    }
    proc f(x : int :: public) : unit = {
        var r : int :: public;
        r <@ g(x, 0);
        y <- r;
    }
}
"""))
    procs = {p.name.name: p.t.d for p in mod.procs}
    proof = prove_proc("M.f", ["M.y"], procs["f"], procs)
    assert "={x, M.y} ==> ={M.y}" in proof
    assert "call (_: ={a, M.y} ==> ={res, M.y})." in proof
    assert "by apply M_g_LE." in proof


def test_proc_call_mixed_args_private_return():
    [mod] = check_program(parse("""
module M = {
    var y : int :: public;
    var s : int :: private;
    proc g(a : int :: public, b : int :: private) : int :: private = {
        return a;
    }
    proc f(x : int :: public) : unit = {
        s <@ g(x, 0);
    }
}
"""))
    procs = {p.name.name: p.t.d for p in mod.procs}
    proof = prove_proc("M.f", ["M.y"], procs["f"], procs)
    assert "={x, M.y} ==> ={M.y}" in proof
    assert "call (_: ={a, M.y} ==> ={M.y})." in proof
    assert "by apply M_g_LE." in proof


def test_proc_call_public_return_value_in_goal():
    [mod] = check_program(parse("""
module M = {
    var y : int :: public;
    proc g(a : int :: public) : int :: public = {
        return a;
    }
    proc f() : int :: public = {
        var r : int :: public;
        r <@ g(y);
        return r;
    }
}
"""))
    procs = {p.name.name: p.t.d for p in mod.procs}
    proof = prove_proc("M.f", ["M.y"], procs["f"], procs)
    assert "={M.y} ==> ={res, M.y}" in proof
    assert "call (_: ={a, M.y} ==> ={res, M.y})." in proof
    assert "by apply M_g_LE." in proof


CLI_EASCRYPT_SOURCES = [
    ("return_public_result", "module M = { proc f() : int = { var x : int; x <- 3; return x + 1; } }"),
    ("no_args_no_return_uses_module_publics_only", """
module M = {
    var y : int :: public;
    var x : int :: private;
    proc f() : unit = {
        x <- 0;
    }
}
"""),
    ("public_arg_equality_at_entry_and_body_exit", """
module M = {
    var y : int :: public;
    proc f(a : int :: public) : unit = {
        a <- a + 1;
        y <- a;
    }
}
"""),
    ("private_if_emits_all_four_arm_pairs", """
module M = {
    var h : int :: private;

    proc f(a : int, s : bool :: private) : unit = {
        if (s && a < 5) {
            h <- 1;
        } else {
            h <- 2;
            h <- h + 1;
        }
        a <- a + 1;
    }
}
"""),
    ("private_arg_excluded_from_pre", """
module M = {
    var y : int :: public;
    proc f(a : int :: private) : unit = {
        y <- 0;
    }
}
"""),
    ("public_return_adds_res_to_post", """
module M = {
    var y : int :: public;
    proc f() : int :: public = {
        return y;
    }
}
"""),
    ("private_return_excluded_from_post", """
module M = {
    var y : int :: public;
    proc f() : int :: private = {
        return y;
    }
}
"""),
    ("unit_return_never_adds_res", """
module M = {
    var y : int :: public;
    proc f() : unit :: public = {
        y <- 0;
    }
}
"""),
    ("empty_publics_uses_true", """
module M = {
    proc f() : unit = {
    }
}
"""),
    ("proc_call_mixed_args_public_return", """
module M = {
    var y : int :: public;
    proc g(a : int :: public, b : int :: private) : int :: public = {
        return a + y;
    }
    proc f(x : int :: public) : unit = {
        var r : int :: public;
        r <@ g(x, 0);
        y <- r;
    }
}
"""),
    ("proc_call_mixed_args_private_return", """
module M = {
    var y : int :: public;
    var s : int :: private;
    proc g(a : int :: public, b : int :: private) : int :: private = {
        return a;
    }
    proc f(x : int :: public) : unit = {
        s <@ g(x, 0);
    }
}
"""),
    ("proc_call_public_return_value_in_goal", """
module M = {
    var y : int :: public;
    proc g(a : int :: public) : int :: public = {
        return a;
    }
    proc f() : int :: public = {
        var r : int :: public;
        r <@ g(y);
        return r;
    }
}
"""),
]


@pytest.mark.parametrize("name,source", CLI_EASCRYPT_SOURCES)
def test_cli_easycrypt_compiles_valid_proof(name: str, source: str, tmp_path: pathlib.Path):
    out = _run_cli(source, tmp_path)
    _easycrypt_compile(out)
