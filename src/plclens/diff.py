"""The semantic diff of two versions of a project: what changed, where, and how much it matters (docs/RULES.md)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .expr import And, Bin, Call, Cmp, Const, Node, Not, Or, Var, Xor, canon, const_number, pretty, rename, variables
from .model import Out, Pou, Project, Rule, Variable, alarm_path, describe_variable
from .severity import (
    RANK,
    Classes,
    base_name,
    classify,
    loosens,
    priority_lowered,
    setpoint_severity,
    setpoint_uses,
)

__all__ = ["Change", "diff"]


@dataclass
class Change:
    kind: str
    path: str
    severity: str
    before: str
    after: str
    reason: str
    evidence: list[str] = field(default_factory=list)  # other paths a person (or a model) may cite for this change
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def id(self) -> str:
        import hashlib

        return hashlib.sha256(f"{self.kind}|{self.path}|{self.before}|{self.after}".encode()).hexdigest()[:12]


# --- helpers ---------------------------------------------------------------------------------------------------------


def term_key(node: Node) -> str:
    if isinstance(node, Var):
        return node.name
    if isinstance(node, Not) and isinstance(node.arg, Var):
        return node.arg.name
    vs = variables(node)
    if not vs:
        return canon(node)
    return ",".join(sorted(vs, key=lambda s: (s.lower(), s)))


def split(node: Node, trip: bool) -> list[Node]:
    if trip and isinstance(node, Or):
        return list(node.args)
    if not trip and isinstance(node, And):
        return list(node.args)
    return [node]


def _mask(node: Node) -> str:
    """Shape of a term with every literal replaced, to see if only literals changed."""
    match node:
        case Const():
            return "#"
        case Var(name):
            return name
        case Not(arg):
            return f"NOT({_mask(arg)})"
        case And(args) | Or(args) | Xor(args):
            return f"{type(node).__name__}(" + ",".join(sorted(_mask(a) for a in args)) + ")"
        case Cmp(op, left, right):
            return f"({_mask(left)}{op}{_mask(right)})"
        case Bin(op, left, right):
            return f"({_mask(left)}{op}{_mask(right)})"
        case Call(name, args):
            return f"{name}(" + ",".join(_mask(a) for a in args) + ")"
    raise TypeError(node)  # pragma: no cover


def _literal_pairs(
    a: Node, b: Node, parity: int = 0, op: str | None = None, side: int = 0
) -> list[tuple[str, str, str | None, int, int]]:
    """Literals that differ between two terms of the same shape: (old, new, comparison op, side, NOT parity)."""
    out: list[tuple[str, str, str | None, int, int]] = []
    if isinstance(a, Const) and isinstance(b, Const):
        if a.text != b.text:
            out.append((a.text, b.text, op, side, parity))
        return out
    if isinstance(a, Not) and isinstance(b, Not):
        return _literal_pairs(a.arg, b.arg, parity ^ 1, op, side)
    if isinstance(a, (And, Or, Xor)) and isinstance(b, (And, Or, Xor)):
        bm = {_mask(x): x for x in b.args}
        for x in a.args:
            y = bm.get(_mask(x))
            if y is not None:
                out.extend(_literal_pairs(x, y, parity, op, side))
        return out
    if isinstance(a, Cmp) and isinstance(b, Cmp):
        out.extend(_literal_pairs(a.left, b.left, parity, a.op, 1))
        out.extend(_literal_pairs(a.right, b.right, parity, a.op, -1))
        return out
    if isinstance(a, Bin) and isinstance(b, Bin):
        out.extend(_literal_pairs(a.left, b.left, parity, op, side if a.op in "+-" else 0))
        rs = -side if a.op == "-" else (side if a.op == "+" else 0)
        out.extend(_literal_pairs(a.right, b.right, parity, op, rs))
        return out
    if isinstance(a, Call) and isinstance(b, Call):
        for x, y in zip(a.args, b.args, strict=False):
            out.extend(_literal_pairs(x, y, parity, op, 0))
    return out


def _rules_text(o: Out | None) -> str:
    if o is None:
        return ""
    return " ; ".join(r.text() for r in o.rules)


def _rename_rule(r: Rule, m: dict[str, str]) -> Rule:
    return Rule(
        r.kind,
        rename(r.guard, m) if r.guard is not None else None,
        rename(r.value, m) if r.value is not None else None,
        r.source,
    )


def _rename_target(target: str, m: dict[str, str]) -> str:
    if target in m:
        return m[target]
    head, dot, tail = target.partition(".")
    if dot and head in m:
        return m[head] + "." + tail
    return target


def _same_var(a: Variable, b: Variable) -> bool:
    if a.type.upper() != b.type.upper():
        return False
    if a.address or b.address:
        return bool(a.address) and (a.address or "").upper() == (b.address or "").upper()
    return a.initial == b.initial and bool(a.documentation) and a.documentation == b.documentation


def _renames(old: dict[str, Variable], new: dict[str, Variable]) -> dict[str, str]:
    gone = [v for k, v in old.items() if k not in new]
    came = [v for k, v in new.items() if k not in old]
    m: dict[str, str] = {}
    for g in gone:
        cands = [c for c in came if _same_var(g, c)]
        if len(cands) == 1 and sum(1 for x in gone if _same_var(x, cands[0])) == 1:
            m[g.name] = cands[0].name
    return m


# --- the engine ------------------------------------------------------------------------------------------------------


class _Diff:
    def __init__(self, old: Project, new: Project) -> None:
        self.old = old
        self.new = new
        self.cls: Classes = classify(old).merge(classify(new))
        self.changes: list[Change] = []
        self.reported_vars: set[str] = set()  # added/removed variables already reported (their outs are not)
        self.seen: set[tuple[str, str, str]] = set()
        self.rename_global = _renames(old.globals, new.globals)

    def add(self, kind: str, path: str, severity: str, before: str, after: str, reason: str, **kw: Any) -> None:
        dedupe = kw.get("detail", {}).get("dedupe")
        key = (kind, "", dedupe) if dedupe else (kind, path, before + "|" + after)
        if key in self.seen:
            return
        self.seen.add(key)
        self.changes.append(Change(kind, path, severity, before, after, reason, **kw))

    # variables
    def variables(self, old: dict[str, Variable], new: dict[str, Variable], renames: dict[str, str]) -> None:
        for o_name, n_name in sorted(renames.items()):
            nv = new[n_name]
            self.add(
                "tag_renamed",
                nv.path,
                "low",
                o_name,
                n_name,
                f"same type{' and address ' + (nv.address or '') if nv.address else ', initial value and documentation'}",
                evidence=[nv.path],
                detail={"old_name": o_name, "new_name": n_name},
            )
        back = {v: k for k, v in renames.items()}
        for name, nv in new.items():
            ov = old.get(back.get(name, name))
            if ov is None:
                if nv.is_io:
                    self.add("io_added", nv.path, "low", "", describe_variable(nv), f"new I/O point at {nv.address}")
                    self.reported_vars.add(name)
                if nv.alarm is not None or name in self.cls.alarms:
                    prio = nv.alarm.priority if nv.alarm else "unspecified"
                    self.add("alarm_added", alarm_path(nv), "low", "", f"{name} ({prio})", "a new alarm", evidence=[nv.path])
                    self.reported_vars.add(name)
                continue
            self.variable(ov, nv)
        for name, ov in old.items():
            if name in renames or name in new:
                continue
            if ov.is_io:
                self.add("io_removed", ov.path, "high", describe_variable(ov), "", f"I/O point {ov.address} no longer declared")
                self.reported_vars.add(name)
            if ov.alarm is not None or name in self.cls.alarms:
                prio = ov.alarm.priority if ov.alarm else "unspecified"
                self.add(
                    "alarm_removed", alarm_path(ov), "high", f"{name} ({prio})", "", "an alarm the operator will no longer see"
                )
                self.reported_vars.add(name)

    def variable(self, ov: Variable, nv: Variable) -> None:
        path = nv.path
        if (ov.address or "").upper() != (nv.address or "").upper() and ov.address and nv.address:
            self.add(
                "io_remapped",
                path,
                "high",
                ov.address,
                nv.address,
                "the field wiring must match the new address",
                evidence=[path],
            )
        if ov.type.upper() != nv.type.upper():
            self.add("type_changed", path, "medium", ov.type, nv.type, "declared type changed", evidence=[path])
        if ov.initial != nv.initial:
            if nv.name in self.cls.setpoint_like or ov.name in self.cls.setpoint_like:
                self.setpoint_var(ov, nv)
            else:
                self.add("value_changed", path, "low", str(ov.initial), str(nv.initial), "initial value changed", evidence=[path])
        oa, na = ov.alarm, nv.alarm
        if oa is not None and na is None and nv.name not in self.cls.alarms:
            self.add("alarm_removed", alarm_path(nv), "high", f"{nv.name} ({oa.priority})", "", "alarm definition removed")
        elif oa is None and na is not None:
            self.add("alarm_added", alarm_path(nv), "low", "", f"{nv.name} ({na.priority})", "a new alarm", evidence=[path])
        elif oa is not None and na is not None and (oa.priority != na.priority or oa.message != na.message):
            lowered = priority_lowered(oa.priority, na.priority)
            self.add(
                "alarm_changed",
                alarm_path(nv),
                "medium" if lowered else "low",
                f"{oa.priority}: {oa.message}",
                f"{na.priority}: {na.message}",
                "priority lowered" if lowered else "priority raised or text changed",
                evidence=[path],
            )

    def setpoint_var(self, ov: Variable, nv: Variable) -> None:
        a, b = const_number(Const(ov.initial or "")), const_number(Const(nv.initial or ""))
        results: list[bool | None] = []
        uses_at: list[str] = []
        if a is not None and b is not None:
            for _, o in self.new.all_outs():
                # Decision R1 (docs/DECISIONS.md): in a latched trip, the reset guard is the release condition, not the
                # protective function; when the set guard uses the setpoint too, only the set side decides direction.
                latched_on_sp = any(r.kind == "set" and r.guard is not None and setpoint_uses(r.guard, nv.name) for r in o.rules)
                for r in o.rules:
                    if r.kind == "reset" and latched_on_sp:
                        continue
                    trip = r.kind == "reset" or self.cls.trip_sense(o.target)
                    for node in (r.guard, r.value):
                        if node is None:
                            continue
                        for op, side, parity in setpoint_uses(node, nv.name):
                            results.append(loosens(op, side, parity, trip, b - a))
                            if o.path not in uses_at:
                                uses_at.append(o.path)
        related = nv.name in self.cls.related or self.cls.has_protection_name(nv.name)
        all_loosen = bool(results) and all(x is True for x in results)
        sev = setpoint_severity(related, all_loosen)
        if related and all_loosen:
            why = "protection setpoint, the change makes the protection act later"
        elif related:
            why = "protection-related setpoint"
        else:
            why = "process setpoint"
        self.add(
            "setpoint_changed",
            nv.path,
            sev,
            str(ov.initial),
            str(nv.initial),
            why,
            evidence=[nv.path, *uses_at],
            detail={
                "loosens": all_loosen,
                "related": related,
                # what the protection does after the change, when every use agrees (used to check explanations)
                **({"effect": "later"} if related and all_loosen else {}),
                **({"effect": "earlier"} if related and results and all(x is False for x in results) else {}),
            },
        )

    # POUs
    def pous(self) -> None:
        for name in sorted(set(self.old.pous) | set(self.new.pous)):
            op, np_ = self.old.pous.get(name), self.new.pous.get(name)
            if op is None and np_ is not None:
                self.add("pou_added", np_.path, "medium", "", f"{np_.pou_type} {name}", "a new POU")
            elif np_ is None and op is not None:
                self.add("pou_removed", op.path, "high", f"{op.pou_type} {name}", "", "a POU and all its logic removed")
            elif op is not None and np_ is not None:
                self.pou(op, np_)

    def pou(self, op: Pou, np_: Pou) -> None:
        local = _renames(op.variables, np_.variables)
        m = {**self.rename_global, **local}
        self.variables(op.variables, np_.variables, local)

        # SFC steps first: what they cover is not reported again
        new_steps = {s.name for s in np_.steps.values()} - {s.name for s in op.steps.values()}
        gone_steps = {s.name for s in op.steps.values()} - {s.name for s in np_.steps.values()}
        for s in sorted(new_steps):
            st = np_.steps[f"{np_.path}/step:{s}"]
            self.add("step_added", st.path, "medium", "", ", ".join(st.actions) or "no action", "a new step in the sequence")
        for s in sorted(gone_steps):
            st = op.steps[f"{op.path}/step:{s}"]
            self.add(
                "step_removed", st.path, "high", ", ".join(st.actions) or "no action", "", "a step removed from the sequence"
            )
        for path, st in np_.steps.items():
            old_st = op.steps.get(path)
            if old_st is not None and old_st.actions != st.actions:
                self.add("step_changed", path, "medium", ", ".join(old_st.actions), ", ".join(st.actions), "step actions changed")

        def covered_actions(pou: Pou, steps: set[str]) -> set[str]:
            users: dict[str, set[str]] = {}
            for st in pou.steps.values():
                for a in st.actions:
                    users.setdefault(a.split(" ", 1)[1], set()).add(st.name)
            return {a for a, who in users.items() if who and who <= steps}

        skip_new = covered_actions(np_, new_steps)
        skip_old = covered_actions(op, gone_steps)

        def skipped(out: Out, steps: set[str], actions: set[str]) -> bool:
            if out.target.startswith("transition:"):
                label = out.target.split(":", 1)[1].split("#")[0]
                ends = set(label.replace("->", "+").split("+"))
                return bool(ends & steps)
            if "/action:" in out.path:
                aname = out.path.split("/action:", 1)[1].split("/", 1)[0]
                return aname in actions
            return False

        old_outs: dict[str, Out] = {}
        for o in op.outs.values():
            tgt = _rename_target(o.target, m) if not o.target.startswith("transition:") else o.target
            path = o.path.rsplit("out:", 1)[0] + "out:" + tgt if "out:" in o.path else o.path
            old_outs[path] = Out(path=path, target=tgt, language=o.language, rules=[_rename_rule(r, m) for r in o.rules])
        for path in sorted(set(old_outs) | set(np_.outs)):
            oo, no = old_outs.get(path), np_.outs.get(path)
            if oo is None and no is not None:
                if base_name(no.target) in self.reported_vars or skipped(no, new_steps, skip_new):
                    continue
                if no.target.startswith("transition:"):  # Decision R8: a new path between existing steps
                    self.add(
                        "transition_added", path, "medium", "", _rules_text(no), "a new path in the sequence", evidence=[path]
                    )
                else:
                    self.add("output_added", path, "medium", "", _rules_text(no), "logic that did not exist", evidence=[path])
            elif no is None and oo is not None:
                if base_name(oo.target) in self.reported_vars or skipped(oo, gone_steps, skip_old):
                    continue
                if oo.target.startswith("transition:"):
                    prot = any(
                        self.cls.protection_term(t)
                        for r in oo.rules
                        for n in (r.guard, r.value)
                        if n is not None
                        for t in split(n, False)
                    )
                    self.add(
                        "transition_removed",
                        path,
                        "critical" if prot else "high",
                        _rules_text(oo),
                        "",
                        "a path out of a step removed; its condition held a protection signal"
                        if prot
                        else "a path in the sequence removed",
                    )
                else:
                    self.add("output_removed", path, "high", _rules_text(oo), "", "this target is no longer driven")
            elif oo is not None and no is not None:
                self.out(oo, no)

        for path, t in np_.timers.items():
            ot = op.timers.get(path.replace(f"timer:{t.instance}", f"timer:{_back(m, t.instance)}"))
            if ot is not None and ot.preset != t.preset:
                related = t.instance in self.cls.related or self.cls.has_protection_name(t.instance)
                self.add(
                    "timer_changed",
                    path,
                    "high" if related else "medium",
                    str(ot.preset),
                    str(t.preset),
                    "protection-related timer" if related else "timer preset",
                    evidence=[path, *[o.path for o in np_.outs.values() if o.target.startswith(t.instance + ".")]],
                    detail={"related": related},
                )
        for path, pa in np_.params.items():
            opa = op.params.get(path)
            if opa is not None and opa.value != pa.value:
                related = pa.instance in self.cls.related
                self.add("parameter_changed", path, "high" if related else "medium", opa.value, pa.value, "constant FB input")
        if sorted(op.unparsed) != sorted(np_.unparsed):
            self.add(
                "logic_changed",
                np_.path,
                "medium",
                " | ".join(op.unparsed),
                " | ".join(np_.unparsed),
                "statements plc-lens keeps as text (loops, IL) changed",
            )

    def out(self, oo: Out, no: Out) -> None:
        by_kind_o: dict[str, list[Rule]] = {}
        by_kind_n: dict[str, list[Rule]] = {}
        for r in oo.rules:
            by_kind_o.setdefault(r.kind, []).append(r)
        for r in no.rules:
            by_kind_n.setdefault(r.kind, []).append(r)
        logic: list[Node] = []
        for kind in ("assign", "set", "reset", "when"):
            lo, ln = by_kind_o.get(kind, []), by_kind_n.get(kind, [])
            for i in range(max(len(lo), len(ln))):
                ro = lo[i] if i < len(lo) else None
                rn = ln[i] if i < len(ln) else None
                if ro is not None and rn is not None and ro.key() == rn.key():
                    continue
                logic.extend(self.rule(no, kind, ro, rn))
        if logic:
            prot = any(self.cls.protection_term(t) for t in logic)
            self.add(
                "logic_changed",
                no.path,
                "high" if prot else "medium",
                _rules_text(oo),
                _rules_text(no),
                "a changed term has a protection signal" if prot else "logic rewritten",
                evidence=[no.path],
            )

    def rule(self, out: Out, kind: str, ro: Rule | None, rn: Rule | None) -> list[Node]:
        """Compares two rules of one kind; reports term changes; returns terms that only a logic_changed can describe."""
        trip = kind == "reset" or self.cls.trip_sense(out.target)

        def cond(r: Rule | None) -> Node | None:
            if r is None:
                return None
            return r.value if kind == "assign" else r.guard

        logic: list[Node] = []
        if kind == "when" and ro is not None and rn is not None and ro.value != rn.value:
            assert ro.value is not None and rn.value is not None
            logic += [ro.value, rn.value]
        co, cn = cond(ro), cond(rn)
        to = {canon(t): t for t in split(co, trip)} if co is not None else {}
        tn = {canon(t): t for t in split(cn, trip)} if cn is not None else {}
        removed = [to[k] for k in sorted(to) if k not in tn]
        added = [tn[k] for k in sorted(tn) if k not in to]
        common = [k for k in to if k in tn]

        for r in list(removed):
            for a in added:
                if variables(r) != variables(a):
                    continue
                key = term_key(a)
                tpath = f"{out.path}/term:{key}"
                if _is_atom(r) and _is_atom(a) and isinstance(r, Not) != isinstance(a, Not):
                    crit = self.cls.protection_term(a)
                    self.add(
                        "contact_inverted",
                        tpath,
                        "critical" if crit else "high",
                        pretty(r),
                        pretty(a),
                        f"{key} is a protection signal; its sense is now the opposite" if crit else "contact sense inverted",
                        evidence=[out.path, *self._var_paths(a)],
                    )
                elif _mask(r) == _mask(a):
                    for old_lit, new_lit, op, side, parity in _literal_pairs(r, a):
                        x, y = const_number(Const(old_lit)), const_number(Const(new_lit))
                        lo = loosens(op, side, parity, trip, y - x) if op and x is not None and y is not None else None
                        related = self.cls.protection_term(a) or self.cls.target_related(out.target)
                        sev = setpoint_severity(related, lo is True)
                        self.add(
                            "setpoint_changed",
                            tpath,
                            sev,
                            old_lit,
                            new_lit,
                            "protection limit moved so the protection acts later"
                            if sev == "critical"
                            else ("protection-related limit" if related else "process limit"),
                            evidence=[out.path, *self._var_paths(a)],
                            detail={
                                "dedupe": f"{out.path}|{old_lit}|{new_lit}",
                                "term_before": pretty(r),
                                "term_after": pretty(a),
                                **({"effect": "later" if lo else "earlier"} if related and lo is not None else {}),
                            },
                        )
                else:
                    logic += [r, a]
                removed.remove(r)
                added.remove(a)
                break

        if removed and added and not common:
            return logic + removed + added
        for r in removed:
            key = term_key(r)
            tpath = f"{out.path}/term:{key}"
            if trip:
                crit = self.cls.target_related(out.target) or self.cls.term_related(r)
                self.add(
                    "trip_removed",
                    tpath,
                    "critical" if crit else "high",
                    pretty(r),
                    "",
                    f"{pretty(r)} no longer {'resets' if kind == 'reset' else 'trips'} {out.target}",
                    evidence=[out.path, *self._var_paths(r)],
                )
            else:
                crit = self.cls.protection_term(r)
                self.add(
                    "interlock_removed",
                    tpath,
                    "critical" if crit else "high",
                    pretty(r),
                    "",
                    f"{out.target} no longer needs {pretty(r)}" + (" (a protection signal)" if crit else ""),
                    evidence=[out.path, *self._var_paths(r)],
                )
        for a in added:
            key = term_key(a)
            self.add(
                "trip_added" if trip else "interlock_added",
                f"{out.path}/term:{key}",
                "low",
                "",
                pretty(a),
                f"a new condition {'that stops' if trip else 'required by'} {out.target}",
                evidence=[out.path, *self._var_paths(a)],
            )
        return logic

    def _var_paths(self, node: Node) -> list[str]:
        out: list[str] = []
        for v in sorted(variables(node)):
            var = self.new.globals.get(base_name(v))
            if var is not None:
                out.append(var.path)
            for p in self.new.pous.values():
                if base_name(v) in p.variables:
                    out.append(p.variables[base_name(v)].path)
                    t = p.timers.get(f"{p.path}/timer:{base_name(v)}")
                    if t is not None:
                        out.append(t.path)
        return out

    def tasks(self) -> None:
        for name in sorted(set(self.old.tasks) | set(self.new.tasks)):
            ot, nt = self.old.tasks.get(name), self.new.tasks.get(name)

            def desc(t: object) -> str:
                from .model import Task

                assert isinstance(t, Task)
                return f"interval {t.interval}, priority {t.priority}, runs {', '.join(t.pous)}"

            if ot is None or nt is None:
                path = (nt or ot).path  # type: ignore[union-attr]
                self.add("task_changed", path, "medium", desc(ot) if ot else "", desc(nt) if nt else "", "task added or removed")
            elif (ot.interval, ot.priority, ot.pous) != (nt.interval, nt.priority, nt.pous):
                self.add(
                    "task_changed",
                    nt.path,
                    "medium",
                    desc(ot),
                    desc(nt),
                    "scan timing or task assignment changed",
                    evidence=[nt.path],
                )

    def run(self) -> list[Change]:
        self.variables(self.old.globals, self.new.globals, self.rename_global)
        self.pous()
        self.tasks()
        for c in self.changes:
            c.before = _pretty_times(c.before)
            c.after = _pretty_times(c.after)
            c.evidence = list(dict.fromkeys(c.evidence))
        self.changes.sort(key=lambda c: (RANK[c.severity], c.path, c.kind))
        return self.changes


def _back(m: dict[str, str], name: str) -> str:
    for k, v in m.items():
        if v == name:
            return k
    return name


def _is_atom(n: Node) -> bool:
    return isinstance(n, Var) or (isinstance(n, Not) and isinstance(n.arg, Var))


def _pretty_times(text: str) -> str:
    import re

    from .expr import pretty_literal

    return re.sub(r"T#-?[0-9.]+ms", lambda m: pretty_literal(m.group(0)), text)


def diff(old: Project, new: Project) -> list[Change]:
    """Changes from ``old`` to ``new``, most severe first."""
    return _Diff(old, new).run()
