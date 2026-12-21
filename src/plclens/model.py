"""The typed model of a control project, independent of the language each part was written in.

Every element has a *path* (``var:LevelHiHiSP``, ``pou:PumpCtrl/out:Pump1_Run``, ``pou:PumpCtrl/timer:T_DryRun``...).
Paths are what the diff reports, what the documentation lists and what every sentence of a model must cite.
The grammar is in ``docs/RULES.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .expr import Node, canon, pretty

RULE_KINDS = ("assign", "set", "reset", "when")
TIMER_TYPES = ("TON", "TOF", "TP")
NUMERIC_TYPES = (
    "REAL",
    "LREAL",
    "INT",
    "DINT",
    "LINT",
    "SINT",
    "UINT",
    "UDINT",
    "ULINT",
    "USINT",
    "TIME",
    "LTIME",
)


@dataclass(frozen=True, slots=True)
class Rule:
    """How one statement or rung drives a target.

    assign: target := value.  set: IF guard THEN target := TRUE (or a set coil).  reset: IF guard THEN target := FALSE
    (or a reset coil).  when: IF guard THEN target := value, value not a constant.
    """

    kind: str
    guard: Node | None
    value: Node | None
    source: str  # the original text or a description of the rung, for people

    def text(self) -> str:
        if self.kind == "assign":
            assert self.value is not None
            return ":= " + pretty(self.value)
        if self.kind == "set":
            assert self.guard is not None
            return "SET when " + pretty(self.guard)
        if self.kind == "reset":
            assert self.guard is not None
            return "RESET when " + pretty(self.guard)
        assert self.guard is not None and self.value is not None
        return f"when {pretty(self.guard)} := {pretty(self.value)}"

    def key(self) -> str:
        g = canon(self.guard) if self.guard is not None else ""
        v = canon(self.value) if self.value is not None else ""
        return f"{self.kind}|{g}|{v}"


@dataclass(slots=True)
class Out:
    """Everything that drives one target inside one POU (or one SFC action, or one transition)."""

    path: str
    target: str
    language: str
    rules: list[Rule] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Alarm:
    priority: str
    message: str


@dataclass(slots=True)
class Variable:
    name: str
    type: str
    scope: str  # global, input, output, inout, local, temp, external
    path: str
    address: str | None = None
    initial: str | None = None  # normalised literal
    documentation: str = ""
    alarm: Alarm | None = None
    role: str | None = None
    constant: bool = False

    @property
    def is_io(self) -> bool:
        return bool(self.address) and self.address is not None and self.address[:2].upper() in ("%I", "%Q")


@dataclass(slots=True)
class Timer:
    """A TON/TOF/TP instance with a constant preset, or any other FB with constant inputs (kept as params)."""

    path: str
    instance: str
    fb_type: str
    preset: str | None  # normalised literal, or None when PT is wired to a variable


@dataclass(slots=True)
class Param:
    path: str
    instance: str
    name: str
    value: str


@dataclass(slots=True)
class Step:
    path: str
    name: str
    initial: bool
    actions: list[str] = field(default_factory=list)  # "N A_Run"


@dataclass(slots=True)
class Pou:
    name: str
    pou_type: str
    languages: list[str]
    path: str
    variables: dict[str, Variable] = field(default_factory=dict)
    outs: dict[str, Out] = field(default_factory=dict)  # by path
    timers: dict[str, Timer] = field(default_factory=dict)
    params: dict[str, Param] = field(default_factory=dict)
    steps: dict[str, Step] = field(default_factory=dict)
    unparsed: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Task:
    path: str
    name: str
    interval: str | None
    priority: str | None
    pous: list[str] = field(default_factory=list)  # typeName of each pouInstance, sorted


@dataclass(slots=True)
class Project:
    name: str
    version: str
    globals: dict[str, Variable] = field(default_factory=dict)
    pous: dict[str, Pou] = field(default_factory=dict)
    tasks: dict[str, Task] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def all_variables(self) -> list[Variable]:
        out = list(self.globals.values())
        for p in self.pous.values():
            out.extend(p.variables.values())
        return out

    def find_variable(self, name: str, pou: str | None = None) -> Variable | None:
        if pou and pou in self.pous and name in self.pous[pou].variables:
            return self.pous[pou].variables[name]
        return self.globals.get(name)

    def all_outs(self) -> list[tuple[Pou, Out]]:
        return [(p, o) for p in self.pous.values() for o in p.outs.values()]

    def elements(self) -> dict[str, str]:
        """Every citable path with a one-line description of what is there."""
        el: dict[str, str] = {}
        for v in self.all_variables():
            el[v.path] = describe_variable(v)
            if v.alarm:
                el[alarm_path(v)] = f"alarm on {v.name}, priority {v.alarm.priority}: {v.alarm.message}"
        for p in self.pous.values():
            el[p.path] = f"{p.pou_type} {p.name} ({', '.join(p.languages)})"
            for o in p.outs.values():
                el[o.path] = f"{o.target} " + " ; ".join(r.text() for r in o.rules)
            for t in p.timers.values():
                el[t.path] = f"{t.fb_type} {t.instance} PT = {t.preset if t.preset is not None else '(wired)'}"
            for pa in p.params.values():
                el[pa.path] = f"{pa.instance}.{pa.name} = {pa.value}"
            for s in p.steps.values():
                acts = ", ".join(s.actions) or "no action"
                el[s.path] = f"step {s.name}{' (initial)' if s.initial else ''}: {acts}"
        for task in self.tasks.values():
            el[task.path] = f"task {task.name} interval {task.interval} priority {task.priority}: {', '.join(task.pous)}"
        return {k: _pretty_times(v) for k, v in el.items()}


def alarm_path(v: Variable) -> str:
    return v.path.replace("var:", "alarm:", 1) if v.path.startswith("var:") else v.path.replace("/var:", "/alarm:")


def describe_variable(v: Variable) -> str:
    bits = [f"{v.scope} {v.name} : {v.type}"]
    if v.address:
        bits.append(f"at {v.address}")
    if v.initial is not None:
        bits.append(f":= {v.initial}")
    if v.constant:
        bits.append("CONSTANT")
    if v.documentation:
        bits.append(f"-- {v.documentation}")
    return " ".join(bits)


def _pretty_times(text: str) -> str:
    import re

    from .expr import pretty_literal

    return re.sub(r"T#-?[0-9.]+ms", lambda m: pretty_literal(m.group(0)), text)
