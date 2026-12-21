"""Which names matter and how much a change weighs. Rules in code, written down in docs/RULES.md; never a model."""

from __future__ import annotations

from dataclasses import dataclass, field

from .expr import Node, Var, variables
from .model import NUMERIC_TYPES, Project, Variable

SEVERITIES = ("critical", "high", "medium", "low")
RANK = {s: i for i, s in enumerate(SEVERITIES)}

PROTECTION_WORDS = (
    "estop",
    "emergency",
    "trip",
    "interlock",
    "hihi",
    "lolo",
    "overload",
    "overtemp",
    "overpress",
    "fault",
    "permit",
    "safety",
    "guard",
    "dryrun",
    "protect",
    "pullcord",
    "lightcurtain",
    "door",
    "warn",
    "prestart",
    "purge",  # Decision R2: burner pre-purge is a safety function (EN 746-2, NFPA 85)
)
PROTECTION_PREFIXES = ("lsl", "lsh", "psl", "psh", "tsl", "tsh")
TRIP_WORDS = ("trip", "fault", "hihi", "lolo", "overload", "overtemp", "overpress", "dryrun")
PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _squash(name: str) -> str:
    return name.lower().replace("_", "")


def base_name(name: str) -> str:
    """``T_DryRun.Q`` -> ``T_DryRun``; array index dropped."""
    return name.split(".")[0].split("[")[0]


def is_protection_name(name: str, role: str | None = None) -> bool:
    if role == "protection":
        return True
    n = _squash(base_name(name))
    if any(w in n for w in PROTECTION_WORDS):
        return True
    if n.startswith(PROTECTION_PREFIXES):
        return True
    return base_name(name).lower().endswith("_ol")


def is_trip_name(name: str) -> bool:
    n = _squash(base_name(name))
    return any(w in n for w in TRIP_WORDS)


def is_alarm_var(name: str, v: Variable | None) -> bool:
    if v is not None and v.alarm is not None:
        return True
    low = base_name(name).lower()
    return low.startswith(("alm_", "alarm_"))


@dataclass
class Classes:
    """Name classes of one project (the diff merges the two versions)."""

    protection_names: set[str] = field(default_factory=set)  # variables with a protection name or role
    related: set[str] = field(default_factory=set)  # protection-related variables and timer instances
    trip_targets: set[str] = field(default_factory=set)
    alarms: set[str] = field(default_factory=set)
    io_outputs: set[str] = field(default_factory=set)
    setpoint_like: set[str] = field(default_factory=set)

    def merge(self, other: Classes) -> Classes:
        return Classes(
            self.protection_names | other.protection_names,
            self.related | other.related,
            self.trip_targets | other.trip_targets,
            self.alarms | other.alarms,
            self.io_outputs | other.io_outputs,
            self.setpoint_like | other.setpoint_like,
        )

    def has_protection_name(self, name: str) -> bool:
        return base_name(name) in self.protection_names or is_protection_name(name)

    def protection_term(self, node: Node) -> bool:
        """A term with a protection-name variable, or the output of a protection-related timer."""
        for v in variables(node):
            if self.has_protection_name(v):
                return True
            if "." in v and base_name(v) in self.related:
                return True
        return False

    def term_related(self, node: Node) -> bool:
        return self.protection_term(node) or any(base_name(v) in self.related for v in variables(node))

    def target_related(self, target: str) -> bool:
        return base_name(target) in self.related or self.has_protection_name(target)

    def trip_sense(self, target: str) -> bool:
        return target in self.trip_targets


def classify(project: Project) -> Classes:
    c = Classes()
    timers: set[str] = set()
    for p in project.pous.values():
        for t in p.timers.values():
            timers.add(t.instance)
    for v in project.all_variables():
        if is_protection_name(v.name, v.role):
            c.protection_names.add(v.name)
        if is_alarm_var(v.name, v):
            c.alarms.add(v.name)
        if v.address and v.address.upper().startswith("%Q"):
            c.io_outputs.add(v.name)
        if v.type.upper() in NUMERIC_TYPES and not v.is_io and v.initial is not None:
            c.setpoint_like.add(v.name)
    for tname in timers:
        if is_protection_name(tname):
            c.protection_names.add(tname)

    outs_by_target: dict[str, list[set[str]]] = {}
    for _, o in project.all_outs():
        if o.target.startswith("transition:"):
            continue
        vs: set[str] = set()
        for r in o.rules:
            for n in (r.guard, r.value):
                if n is not None:
                    vs |= variables(n)
        outs_by_target.setdefault(o.target, []).append(vs)

    related: set[str] = set()
    work = [x for x in outs_by_target if is_protection_name(x) or base_name(x) in c.protection_names]
    work += [x for x in timers if x in c.protection_names]
    seen: set[str] = set()
    while work:
        tgt = work.pop()
        if tgt in seen:
            continue
        seen.add(tgt)
        b = base_name(tgt)
        related.add(b)
        if b in timers:
            work.append(f"{b}.IN")
        if b in c.io_outputs and b not in c.protection_names:
            continue
        for vs in outs_by_target.get(tgt, []):
            for name in vs:
                vb = base_name(name)
                related.add(vb)
                if vb in timers:
                    work.append(f"{vb}.IN")
                if name in outs_by_target and name not in seen and not (vb in c.io_outputs and vb not in c.protection_names):
                    work.append(name)
    c.related = related

    for tgt2 in outs_by_target:
        b2 = base_name(tgt2)
        if is_trip_name(tgt2) or tgt2 in c.alarms or (tgt2.endswith(".IN") and b2 in timers and b2 in related):
            c.trip_targets.add(tgt2)
    return c


def setpoint_uses(node: Node, name: str) -> list[tuple[str, int, int]]:
    """Every comparison of ``node`` that uses variable ``name``: (operator, side, NOT-parity).

    side is +1 when a larger value of the variable makes the comparison's left minus right larger, -1 the other way,
    0 when it cannot be told (multiplied or divided by something).
    """
    from .expr import And, Bin, Call, Cmp, Const, Not, Or, Xor

    out: list[tuple[str, int, int]] = []

    def sign_in(n: Node) -> int | None:
        if isinstance(n, Var):
            return 1 if n.name == name else None
        if isinstance(n, Bin):
            sl, sr = sign_in(n.left), sign_in(n.right)
            if n.op == "+":
                return sl if sl is not None else sr
            if n.op == "-":
                return sl if sl is not None else (-sr if sr is not None else None)
            if sl is not None or sr is not None:
                return 0
            return None
        if isinstance(n, Call):
            return 0 if any(sign_in(a) is not None for a in n.args) else None
        return None

    def walk(n: Node, parity: int) -> None:
        if isinstance(n, Not):
            walk(n.arg, parity ^ 1)
        elif isinstance(n, (And, Or, Xor)):
            for a in n.args:
                walk(a, parity)
        elif isinstance(n, Cmp):
            sl, sr = sign_in(n.left), sign_in(n.right)
            if sl is not None:
                out.append((n.op, sl, parity))
            elif sr is not None:
                out.append((n.op, -sr if sr else 0, parity))
        elif isinstance(n, (Var, Const, Bin, Call)):
            return

    walk(node, 0)
    return out


def loosens(op: str, side: int, parity: int, trip_sense: bool, delta: float) -> bool | None:
    """Does moving the variable by ``delta`` loosen the protection at this one use? None when it cannot be told."""
    if side == 0 or op in ("=", "<>") or delta == 0:
        return None
    # left - right grows with side*delta; '>' gets easier when it grows
    grows = side * delta > 0
    easier_true = grows if op in (">", ">=") else not grows
    protective_when_true = trip_sense != bool(parity)
    return (not easier_true) if protective_when_true else easier_true


def setpoint_severity(related: bool, all_loosen: bool) -> str:
    if related and all_loosen:
        return "critical"
    if related:
        return "high"
    return "medium"


def priority_lowered(old: str, new: str) -> bool:
    return PRIORITY_RANK.get(new, 3) > PRIORITY_RANK.get(old, 3)


def var_term(name: str) -> Node:
    return Var(name)
