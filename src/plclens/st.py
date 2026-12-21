"""A parser for the part of Structured Text that control logic is mostly written in.

Covered: assignments, IF/ELSIF/ELSE, CASE, function block calls with ``:=`` inputs and ``=>`` outputs, the full
expression grammar of IEC 61131-3 (precedence, NOT, AND/&, XOR, OR, comparisons, arithmetic, MOD, **, function
calls, typed and time literals), ``(* *)`` and ``//`` comments, RETURN.  Loops (FOR, WHILE, REPEAT) and anything
else are kept as text in ``unparsed`` and compared as text: the diff still sees them change, but cannot say how.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .expr import Bin, Call, Const, Node, Var, make_and, make_cmp, make_not, make_or, make_xor, normalize_literal

__all__ = ["Emit", "FbCall", "STError", "flatten", "parse_expression", "parse_statements"]


class STError(ValueError):
    pass


_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<comment>\(\*.*?\*\)|//[^\n]*)
  | (?P<time>(?:LTIME|LT|TIME|T)\#-?[0-9][0-9_.a-zA-Z]*)
  | (?P<typed>[A-Za-z_]+\#[0-9A-Za-z_.+\-]+)
  | (?P<based>[0-9]+\#[0-9A-Fa-f_]+)
  | (?P<number>[0-9][0-9_]*(?:\.[0-9_]+)?(?:[eE][+-]?[0-9]+)?)
  | (?P<string>'[^']*'|"[^"]*")
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>:=|=>|<=|>=|<>|\*\*|[-+*/()<>=,;:&\[\].])
    """,
    re.VERBOSE | re.DOTALL,
)

KEYWORDS = {
    "IF",
    "THEN",
    "ELSIF",
    "ELSE",
    "END_IF",
    "CASE",
    "OF",
    "END_CASE",
    "FOR",
    "TO",
    "BY",
    "DO",
    "END_FOR",
    "WHILE",
    "END_WHILE",
    "REPEAT",
    "UNTIL",
    "END_REPEAT",
    "AND",
    "OR",
    "XOR",
    "NOT",
    "MOD",
    "TRUE",
    "FALSE",
    "RETURN",
    "EXIT",
}


@dataclass(frozen=True, slots=True)
class Tok:
    kind: str  # kw, ident, lit, op
    text: str
    pos: int


def tokenize(src: str) -> list[Tok]:
    out: list[Tok] = []
    pos = 0
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if not m:
            raise STError(f"cannot read ST at offset {pos}: {src[pos : pos + 20]!r}")
        kind = m.lastgroup
        text = m.group(0)
        if kind in ("ws", "comment"):
            pass
        elif kind == "ident":
            up = text.upper()
            if up in ("TRUE", "FALSE"):
                out.append(Tok("lit", up, pos))
            elif up in KEYWORDS:
                out.append(Tok("kw", up, pos))
            else:
                out.append(Tok("ident", text, pos))
        elif kind in ("time", "typed", "based", "number", "string"):
            out.append(Tok("lit", text, pos))
        else:
            out.append(Tok("op", text, pos))
        pos = m.end()
    return out


# --- statements -----------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Assign:
    target: str
    expr: Node
    src: str


@dataclass(slots=True)
class FbCallStmt:
    instance: str
    inputs: dict[str, Node]
    outputs: dict[str, str]
    src: str


@dataclass(slots=True)
class IfStmt:
    branches: list[tuple[Node, list[Stmt]]]
    orelse: list[Stmt]


@dataclass(slots=True)
class Unparsed:
    text: str


Stmt = Assign | FbCallStmt | IfStmt | Unparsed


class _Parser:
    def __init__(self, src: str) -> None:
        self.src = src
        self.toks = tokenize(src)
        self.i = 0

    # helpers
    def peek(self, k: int = 0) -> Tok | None:
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else None

    def at(self, *texts: str) -> bool:
        t = self.peek()
        return t is not None and t.kind in ("kw", "op") and t.text in texts

    def take(self, text: str | None = None) -> Tok:
        t = self.peek()
        if t is None:
            raise STError(f"unexpected end of ST, expected {text or 'a token'}")
        if text is not None and not (t.kind in ("kw", "op") and t.text == text):
            raise STError(f"expected {text!r} at offset {t.pos}, found {t.text!r}")
        self.i += 1
        return t

    # expressions, lowest precedence first
    def expr(self) -> Node:
        return self.or_()

    def or_(self) -> Node:
        args = [self.xor_()]
        while self.at("OR"):
            self.take()
            args.append(self.xor_())
        return args[0] if len(args) == 1 else make_or(args)

    def xor_(self) -> Node:
        args = [self.and_()]
        while self.at("XOR"):
            self.take()
            args.append(self.and_())
        return args[0] if len(args) == 1 else make_xor(args)

    def and_(self) -> Node:
        args = [self.eq_()]
        while self.at("AND", "&"):
            self.take()
            args.append(self.eq_())
        return args[0] if len(args) == 1 else make_and(args)

    def eq_(self) -> Node:
        left = self.rel_()
        while self.at("=", "<>"):
            op = self.take().text
            left = make_cmp(op, left, self.rel_())
        return left

    def rel_(self) -> Node:
        left = self.add_()
        while self.at("<", ">", "<=", ">="):
            op = self.take().text
            left = make_cmp(op, left, self.add_())
        return left

    def add_(self) -> Node:
        left = self.mul_()
        while self.at("+", "-"):
            op = self.take().text
            left = Bin(op, left, self.mul_())
        return left

    def mul_(self) -> Node:
        left = self.pow_()
        while self.at("*", "/", "MOD"):
            op = self.take().text
            left = Bin(op, left, self.pow_())
        return left

    def pow_(self) -> Node:
        left = self.unary_()
        while self.at("**"):
            self.take()
            left = Bin("**", left, self.unary_())
        return left

    def unary_(self) -> Node:
        if self.at("NOT"):
            self.take()
            return make_not(self.unary_())
        if self.at("-"):
            self.take()
            inner = self.unary_()
            if isinstance(inner, Const):
                return Const(normalize_literal("-" + inner.text))
            return Bin("-", Const("0"), inner)
        if self.at("+"):
            self.take()
            return self.unary_()
        return self.primary_()

    def primary_(self) -> Node:
        t = self.peek()
        if t is None:
            raise STError("unexpected end of ST in an expression")
        if t.kind == "op" and t.text == "(":
            self.take()
            e = self.expr()
            self.take(")")
            return e
        if t.kind == "lit":
            self.i += 1
            return Const(normalize_literal(t.text))
        if t.kind == "ident":
            self.i += 1
            if self.at("("):
                self.take()
                args: list[Node] = []
                while not self.at(")"):
                    # named arguments of a function call: keep the value only
                    nxt = self.peek(1)
                    pk = self.peek()
                    if pk is not None and pk.kind == "ident" and nxt is not None and nxt.text == ":=":
                        self.i += 2
                    args.append(self.expr())
                    if self.at(","):
                        self.take()
                self.take(")")
                return Call(t.text.upper(), tuple(args))
            if self.at("["):
                self.take()
                idx = self.expr()
                self.take("]")
                from .expr import canon

                return Var(f"{t.text}[{canon(idx)}]")
            return Var(t.text)
        raise STError(f"unexpected {t.text!r} at offset {t.pos} in an expression")

    # statements
    def statements(self, stop: tuple[str, ...]) -> list[Stmt]:
        out: list[Stmt] = []
        while self.peek() is not None and not self.at(*stop):
            if self.at(";"):
                self.take()
                continue
            out.append(self.statement())
        return out

    def _source(self, start: int) -> str:
        a = self.toks[start].pos
        end_tok = self.toks[self.i - 1]
        b = end_tok.pos + len(end_tok.text)
        return " ".join(self.src[a:b].split())

    def statement(self) -> Stmt:
        start = self.i
        t = self.peek()
        assert t is not None
        if t.kind == "kw" and t.text == "IF":
            return self.if_()
        if t.kind == "kw" and t.text == "CASE":
            return self.case_()
        if t.kind == "kw" and t.text in ("FOR", "WHILE", "REPEAT"):
            return self.skip_block(t.text)
        if t.kind == "kw" and t.text in ("RETURN", "EXIT"):
            self.take()
            return Unparsed(t.text)
        if t.kind == "ident":
            nxt = self.peek(1)
            if nxt is not None and nxt.text == ":=":
                self.i += 2
                e = self.expr()
                self.take(";")
                return Assign(t.text, e, self._source(start))
            if nxt is not None and nxt.text == "[":
                # array element target: keep the whole target as written
                self.i += 1
                self.take("[")
                idx = self.expr()
                self.take("]")
                self.take(":=")
                e = self.expr()
                self.take(";")
                from .expr import canon

                return Assign(f"{t.text}[{canon(idx)}]", e, self._source(start))
            if nxt is not None and nxt.text == "(":
                return self.call_(t.text, start)
        raise STError(f"cannot read the statement at offset {t.pos}: {t.text!r}")

    def call_(self, instance: str, start: int) -> Stmt:
        self.i += 1
        self.take("(")
        inputs: dict[str, Node] = {}
        outputs: dict[str, str] = {}
        while not self.at(")"):
            name = self.take()
            if name.kind != "ident":
                raise STError(f"expected a parameter name at offset {name.pos}")
            if self.at(":="):
                self.take()
                inputs[name.text] = self.expr()
            elif self.at("=>"):
                self.take()
                tgt = self.take()
                outputs[name.text] = tgt.text
            else:
                raise STError(f"expected := or => after {name.text!r}")
            if self.at(","):
                self.take()
        self.take(")")
        self.take(";")
        return FbCallStmt(instance, inputs, outputs, self._source(start))

    def if_(self) -> Stmt:
        self.take("IF")
        cond = self.expr()
        self.take("THEN")
        branches = [(cond, self.statements(("ELSIF", "ELSE", "END_IF")))]
        orelse: list[Stmt] = []
        while self.at("ELSIF"):
            self.take()
            c = self.expr()
            self.take("THEN")
            branches.append((c, self.statements(("ELSIF", "ELSE", "END_IF"))))
        if self.at("ELSE"):
            self.take()
            orelse = self.statements(("END_IF",))
        self.take("END_IF")
        if self.at(";"):
            self.take()
        return IfStmt(branches, orelse)

    def case_(self) -> Stmt:
        self.take("CASE")
        selector = self.expr()
        self.take("OF")
        branches: list[tuple[Node, list[Stmt]]] = []
        orelse: list[Stmt] = []
        while not self.at("END_CASE", "ELSE"):
            labels: list[Node] = []
            while True:
                lit = self.expr()
                labels.append(make_cmp("=", selector, lit))
                if self.at(","):
                    self.take()
                    continue
                break
            self.take(":")
            body = self.statements_case()
            branches.append((make_or(labels), body))
        if self.at("ELSE"):
            self.take()
            orelse = self.statements(("END_CASE",))
        self.take("END_CASE")
        if self.at(";"):
            self.take()
        return IfStmt(branches, orelse)

    def statements_case(self) -> list[Stmt]:
        """Statements of one CASE branch: they end where the next label (``value :``) or ELSE/END_CASE starts."""
        out: list[Stmt] = []
        while self.peek() is not None and not self.at("END_CASE", "ELSE"):
            if self.at(";"):
                self.take()
                continue
            if self._label_ahead():
                break
            out.append(self.statement())
        return out

    def _label_ahead(self) -> bool:
        j = self.i
        while j < len(self.toks):
            t = self.toks[j]
            if t.kind == "op" and t.text == ":":
                return True
            if t.kind == "op" and t.text in (";", ":="):
                return False
            if t.kind == "kw" and t.text not in ("NOT",):
                return False
            j += 1
        return False

    def skip_block(self, kw: str) -> Stmt:
        start = self.i
        end = {"FOR": "END_FOR", "WHILE": "END_WHILE", "REPEAT": "END_REPEAT"}[kw]
        depth = 0
        while self.peek() is not None:
            t = self.take()
            if t.kind == "kw" and t.text == kw:
                depth += 1
            elif t.kind == "kw" and t.text == end:
                depth -= 1
                if depth == 0:
                    break
        if self.at(";"):
            self.take()
        return Unparsed(self._source(start))


def parse_expression(src: str) -> Node:
    p = _Parser(src)
    e = p.expr()
    if p.peek() is not None:
        raise STError(f"unexpected {p.peek().text!r} after the expression")  # type: ignore[union-attr]
    return e


def parse_statements(src: str) -> list[Stmt]:
    p = _Parser(src)
    return p.statements(())


# --- flattening to guarded emits --------------------------------------------------------------------------------


@dataclass(slots=True)
class Emit:
    """target driven under a guard (None = always)."""

    target: str
    guard: Node | None
    value: Node
    src: str


@dataclass(slots=True)
class FbCall:
    instance: str
    guard: Node | None
    inputs: dict[str, Node]
    outputs: dict[str, str]
    src: str


@dataclass(slots=True)
class Flat:
    emits: list[Emit] = field(default_factory=list)
    calls: list[FbCall] = field(default_factory=list)
    unparsed: list[str] = field(default_factory=list)


def _and_guard(a: Node | None, b: Node | None) -> Node | None:
    if a is None:
        return b
    if b is None:
        return a
    return make_and([a, b])


def flatten(stmts: list[Stmt], guard: Node | None = None, flat: Flat | None = None) -> Flat:
    flat = flat if flat is not None else Flat()
    for s in stmts:
        if isinstance(s, Assign):
            flat.emits.append(Emit(s.target, guard, s.expr, s.src))
        elif isinstance(s, FbCallStmt):
            flat.calls.append(FbCall(s.instance, guard, s.inputs, s.outputs, s.src))
        elif isinstance(s, IfStmt):
            previous: list[Node] = []
            for cond, body in s.branches:
                g = make_and([*[make_not(p) for p in previous], cond])
                flatten(body, _and_guard(guard, g), flat)
                previous.append(cond)
            if s.orelse:
                g2 = make_and([make_not(p) for p in previous])
                flatten(s.orelse, _and_guard(guard, g2), flat)
        else:
            flat.unparsed.append(s.text)
    return flat
