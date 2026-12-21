import pytest

from plclens.expr import Const, Var, canon, make_and, make_not, normalize_literal, pretty, rename
from plclens.st import STError, flatten, parse_expression, parse_statements


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("85.0", "85"),
        ("T#1m30s", "TIME#90s"),
        ("T#90000ms", "t#1m30s"),
        ("true", "TRUE"),
        ("16#FF", "255"),
        ("REAL#85.0", "85"),
        ("1_000", "1000"),
        ("2#1010", "10"),
        ("T#1.5s", "T#1500ms"),
    ],
)
def test_literals_normalise(a: str, b: str) -> None:
    assert normalize_literal(a) == normalize_literal(b)


def test_time_pretty_round_trip() -> None:
    assert pretty(Const(normalize_literal("T#1h2m3s"))) == "T#1h2m3s"
    assert pretty(Const(normalize_literal("T#250ms"))) == "T#250ms"
    assert pretty(Const(normalize_literal("T#0s"))) == "T#0ms"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("a AND b", "b AND a"),
        ("a AND (b AND c)", "(c AND a) AND b"),
        ("NOT NOT x", "x"),
        ("85 < Level", "Level > 85"),
        ("Level > 85.0", "Level > 85"),
        ("a & b", "a AND b"),
        ("a OR a", "a"),
        ("x = y", "y = x"),
    ],
)
def test_same_meaning_same_text(a: str, b: str) -> None:
    assert canon(parse_expression(a)) == canon(parse_expression(b))


def test_precedence() -> None:
    assert canon(parse_expression("a OR b AND c")) == canon(parse_expression("a OR (b AND c)"))
    assert canon(parse_expression("NOT a AND b")) == "NOT a AND b"
    assert canon(parse_expression("x + 2 * y > 10")) == "(x + (2 * y)) > 10"
    assert canon(parse_expression("-5 + x")) == "-5 + x"
    assert canon(parse_expression("a XOR b OR c")) == canon(parse_expression("c OR (b XOR a)"))
    assert canon(parse_expression("x ** 2 MOD 3")) == "(x ** 2) MOD 3"


def test_functions_and_arrays() -> None:
    assert canon(parse_expression("LIMIT(MN := 0, IN := x, MX := 10)")) == "LIMIT(0, x, 10)"
    assert canon(parse_expression("a[1] AND b.Q")) == "a[1] AND b.Q"


def test_rename_follows_members() -> None:
    e = parse_expression("T1.Q AND Start")
    assert canon(rename(e, {"T1": "T_Run", "Start": "StartPB"})) == "StartPB AND T_Run.Q"


def test_make_and_constants() -> None:
    assert make_and([Const("TRUE"), Var("a")]) == Var("a")
    assert make_not(Const("TRUE")) == Const("FALSE")


def test_if_elsif_else_guards() -> None:
    flat = flatten(
        parse_statements(
            """
            IF a THEN x := TRUE; ELSIF b THEN x := FALSE; ELSE y := c; END_IF;
            """
        )
    )
    guards = {(e.target, canon(e.guard)) for e in flat.emits if e.guard is not None}
    assert ("x", "a") in guards
    assert ("x", "NOT a AND b") in guards
    assert ("y", "NOT a AND NOT b") in guards


def test_case_reads_as_if() -> None:
    flat = flatten(parse_statements("CASE mode OF 1: x := TRUE; 2, 3: x := FALSE; y := 1; ELSE x := FALSE; END_CASE;"))
    guards = [canon(e.guard) for e in flat.emits if e.guard is not None]
    assert guards[0] == "mode = 1"
    assert guards[1] == "NOT (mode = 1) AND (mode = 2 OR mode = 3)"
    assert len(flat.emits) == 4


def test_fb_call_and_comments() -> None:
    flat = flatten(parse_statements("(* c *) T1(IN := a AND b, PT := T#5s, Q => done); // end"))
    assert flat.calls[0].instance == "T1"
    assert canon(flat.calls[0].inputs["PT"]) == "T#5000ms"
    assert flat.calls[0].outputs == {"Q": "done"}


def test_loops_kept_as_text() -> None:
    flat = flatten(parse_statements("FOR i := 1 TO 10 DO s := s + i; END_FOR; x := y;"))
    assert flat.unparsed and flat.unparsed[0].startswith("FOR i := 1 TO 10")
    assert [e.target for e in flat.emits] == ["x"]


def test_bad_st_raises() -> None:
    with pytest.raises(STError):
        parse_statements("x := ;")
    with pytest.raises(STError):
        parse_statements("x := 1 $ 2;")
    with pytest.raises(STError):
        parse_expression("a b")
