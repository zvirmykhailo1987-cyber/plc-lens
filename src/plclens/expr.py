"""Boolean and arithmetic expressions of IEC 61131-3 logic, in one canonical form.

Every language the parser reads (ST, LD, FBD, SFC conditions) ends up as these nodes, so two versions of a project
can be compared by meaning, not by text: ``a AND b`` equals ``b AND a``, ``85.0`` equals ``85``, ``T#1m30s`` equals
``T#90s``, ``85 < Level`` equals ``Level > 85``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "And",
    "Bin",
    "Call",
    "Cmp",
    "Const",
    "Node",
    "Not",
    "Or",
    "Var",
    "Xor",
    "canon",
    "const_number",
    "make_and",
    "make_not",
    "make_or",
    "normalize_literal",
    "pretty",
    "variables",
]


@dataclass(frozen=True, slots=True)
class Var:
    name: str


@dataclass(frozen=True, slots=True)
class Const:
    text: str  # already normalised: TRUE, FALSE, 85, 85.5, T#5000ms, 'text'


@dataclass(frozen=True, slots=True)
class Not:
    arg: Node


@dataclass(frozen=True, slots=True)
class And:
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Or:
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Xor:
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Cmp:
    op: str  # > >= < <= = <>
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Bin:
    op: str  # + - * / MOD **
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple[Node, ...]


Node = Var | Const | Not | And | Or | Xor | Cmp | Bin | Call

_MIRROR = {">": "<", ">=": "<=", "<": ">", "<=": ">=", "=": "=", "<>": "<>"}
_TIME_RE = re.compile(r"^(?:T|TIME|LT|LTIME)#(-?)(.+)$", re.IGNORECASE)
_TIME_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|us|ns|d|h|m|s)", re.IGNORECASE)
_TIME_MS = {"d": 86_400_000.0, "h": 3_600_000.0, "m": 60_000.0, "s": 1000.0, "ms": 1.0, "us": 0.001, "ns": 0.000001}
_TYPED = re.compile(r"^[A-Za-z_]+#(.+)$")


def _number(text: str) -> str:
    f = float(text)
    if f.is_integer():
        return str(int(f))
    return repr(f)


def normalize_literal(text: str) -> str:
    """One spelling per value: ``85.0`` -> ``85``, ``T#1m30s`` -> ``T#90000ms``, ``true`` -> ``TRUE``."""
    raw = text.strip()
    up = raw.upper()
    if up in ("TRUE", "FALSE"):
        return up
    m = _TIME_RE.match(raw)
    if m:
        sign, body = m.groups()
        body = body.replace("_", "")
        parts = _TIME_PART.findall(body)
        if parts and "".join(n + u for n, u in parts).lower() == body.lower():
            total = sum(float(n) * _TIME_MS[u.lower()] for n, u in parts)
            return f"T#{sign}{_number(str(total))}ms"
        return "T#" + sign + body
    if raw.startswith("'") or raw.startswith('"'):
        return raw
    typed = _TYPED.match(raw)
    if typed and "#" in raw and not raw[0].isdigit():
        inner = typed.group(1)
        if inner.upper() in ("TRUE", "FALSE"):
            return inner.upper()
        raw = inner
    if re.fullmatch(r"\d+#[0-9A-Fa-f_]+", raw):
        base, digits = raw.split("#")
        return str(int(digits.replace("_", ""), int(base)))
    cleaned = raw.replace("_", "")
    try:
        return _number(cleaned)
    except ValueError:
        return raw


def const_number(node: Node) -> float | None:
    """The value of a numeric or time constant (times in milliseconds), else None."""
    if not isinstance(node, Const):
        return None
    text = node.text
    if text.startswith("T#") and text.endswith("ms"):
        try:
            return float(text[2:-2])
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _flat(kind: type[And] | type[Or] | type[Xor], args: tuple[Node, ...] | list[Node]) -> tuple[Node, ...]:
    out: list[Node] = []
    for a in args:
        if isinstance(a, kind):
            out.extend(a.args)
        else:
            out.append(a)
    if kind is Xor:
        return tuple(sorted(out, key=canon))
    unique = {canon(a): a for a in out}
    return tuple(unique[k] for k in sorted(unique))


def make_and(args: tuple[Node, ...] | list[Node]) -> Node:
    items = tuple(a for a in _flat(And, args) if not (isinstance(a, Const) and a.text == "TRUE"))
    if not items:
        return Const("TRUE")
    if len(items) == 1:
        return items[0]
    return And(items)


def make_or(args: tuple[Node, ...] | list[Node]) -> Node:
    items = tuple(a for a in _flat(Or, args) if not (isinstance(a, Const) and a.text == "FALSE"))
    if any(isinstance(a, Const) and a.text == "TRUE" for a in items):
        return Const("TRUE")
    if not items:
        return Const("FALSE")
    if len(items) == 1:
        return items[0]
    return Or(items)


def make_xor(args: tuple[Node, ...] | list[Node]) -> Node:
    items = _flat(Xor, args)
    return items[0] if len(items) == 1 else Xor(items)


def make_not(arg: Node) -> Node:
    if isinstance(arg, Not):
        return arg.arg
    if isinstance(arg, Const) and arg.text in ("TRUE", "FALSE"):
        return Const("FALSE" if arg.text == "TRUE" else "TRUE")
    return Not(arg)


def make_cmp(op: str, left: Node, right: Node) -> Node:
    if isinstance(left, Const) and not isinstance(right, Const):
        return Cmp(_MIRROR[op], right, left)
    if op in ("=", "<>") and canon(left) > canon(right) and not isinstance(right, Const):
        return Cmp(op, right, left)
    return Cmp(op, left, right)


def _wrap(node: Node, parent: str) -> str:
    text = canon(node)
    if isinstance(node, (And, Or, Xor)) or (isinstance(node, (Cmp, Bin)) and parent in ("NOT", "CMP", "BIN")):
        return "(" + text + ")"
    return text


def canon(node: Node) -> str:
    """The canonical text of an expression; equal meaning (as far as the normaliser goes) gives equal text."""
    match node:
        case Var(name):
            return name
        case Const(text):
            return text
        case Not(arg):
            return "NOT " + _wrap(arg, "NOT")
        case And(args):
            return " AND ".join(_wrap(a, "AND") for a in args)
        case Or(args):
            return " OR ".join(_wrap(a, "OR") for a in args)
        case Xor(args):
            return " XOR ".join(_wrap(a, "XOR") for a in args)
        case Cmp(op, left, right):
            return f"{_wrap(left, 'CMP')} {op} {_wrap(right, 'CMP')}"
        case Bin(op, left, right):
            return f"{_wrap(left, 'BIN')} {op} {_wrap(right, 'BIN')}"
        case Call(name, args):
            return f"{name}({', '.join(canon(a) for a in args)})"
    raise TypeError(node)  # pragma: no cover


def pretty_literal(text: str) -> str:
    """A literal as an engineer writes it: ``T#90000ms`` -> ``T#1m30s``."""
    if text.startswith("T#") and text.endswith("ms"):
        try:
            ms = float(text[2:-2])
        except ValueError:
            return text
        if ms < 0:
            return text
        parts: list[str] = []
        rest = ms
        for unit, size in (("h", 3_600_000.0), ("m", 60_000.0), ("s", 1000.0)):
            if rest >= size:
                n = int(rest // size)
                parts.append(f"{n}{unit}")
                rest -= n * size
        if rest or not parts:
            parts.append(f"{_number(str(rest))}ms")
        return "T#" + "".join(parts)
    return text


def pretty(node: Node) -> str:
    """Canonical text with times written the usual way."""
    text = canon(node)
    return re.sub(r"T#-?[0-9.]+ms", lambda m: pretty_literal(m.group(0)), text)


def variables(node: Node) -> set[str]:
    match node:
        case Var(name):
            return {name}
        case Const():
            return set()
        case Not(arg):
            return variables(arg)
        case And(args) | Or(args) | Xor(args) | Call(_, args):
            out: set[str] = set()
            for a in args:
                out |= variables(a)
            return out
        case Cmp(_, left, right) | Bin(_, left, right):
            return variables(left) | variables(right)
    raise TypeError(node)  # pragma: no cover


def rename(node: Node, mapping: dict[str, str]) -> Node:
    """The same expression with variables renamed (``T1.Q`` follows ``T1``)."""

    def name_of(n: str) -> str:
        if n in mapping:
            return mapping[n]
        head, dot, tail = n.partition(".")
        if dot and head in mapping:
            return mapping[head] + "." + tail
        return n

    match node:
        case Var(name):
            return Var(name_of(name))
        case Const():
            return node
        case Not(arg):
            return make_not(rename(arg, mapping))
        case And(args):
            return make_and([rename(a, mapping) for a in args])
        case Or(args):
            return make_or([rename(a, mapping) for a in args])
        case Xor(args):
            return make_xor([rename(a, mapping) for a in args])
        case Cmp(op, left, right):
            return make_cmp(op, rename(left, mapping), rename(right, mapping))
        case Bin(op, left, right):
            return Bin(op, rename(left, mapping), rename(right, mapping))
        case Call(name, args):
            return Call(name, tuple(rename(a, mapping) for a in args))
    raise TypeError(node)  # pragma: no cover
