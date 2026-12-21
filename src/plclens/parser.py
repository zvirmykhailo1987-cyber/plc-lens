"""PLCopen XML (IEC 61131-3 TC6 XML, version 2.01) into the typed model.

Read: POUs (program, function block, function) with bodies in ST, LD, FBD and SFC; their interface variables;
global variables of the configuration and of each resource; tasks and the POU instances they run; actions and
transitions of SFC. Namespaces are matched by local name, so files written with or without the TC6 namespace
prefix read the same. Alarms and roles come from ``addData`` blocks named ``urn:plc-lens:alarm`` and
``urn:plc-lens:role`` (our own extension, described in ``docs/FORMAT.md``). IL bodies are kept as text.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from defusedxml import DTDForbidden, EntitiesForbidden, ExternalReferenceForbidden
from defusedxml import ElementTree as DefusedET
from lxml import etree

from .expr import Call, Const, Node, Var, make_and, make_cmp, make_not, make_or, make_xor, normalize_literal
from .model import TIMER_TYPES, Alarm, Out, Param, Pou, Project, Rule, Step, Task, Timer, Variable
from .st import FbCall, Flat, STError, flatten, parse_expression, parse_statements

__all__ = ["ParseError", "parse_bytes", "parse_file"]

El = Any  # lxml element; lxml-stubs are optional

_SCOPES = {
    "inputVars": "input",
    "outputVars": "output",
    "inOutVars": "inout",
    "localVars": "local",
    "tempVars": "temp",
    "externalVars": "external",
    "globalVars": "global",
}
_FUNC_BLOCKS = {
    "AND": "and",
    "OR": "or",
    "XOR": "xor",
    "NOT": "not",
    "GT": ">",
    "GE": ">=",
    "LT": "<",
    "LE": "<=",
    "EQ": "=",
    "NE": "<>",
}


class ParseError(ValueError):
    pass


def _ln(el: El) -> str:
    tag = el.tag
    if not isinstance(tag, str):
        return ""
    return str(etree.QName(tag).localname)


def _kids(el: El, name: str | None = None) -> list[El]:
    return [c for c in el if isinstance(c.tag, str) and (name is None or _ln(c) == name)]


def _kid(el: El, name: str) -> El | None:
    for c in el:
        if isinstance(c.tag, str) and _ln(c) == name:
            return c
    return None


def _pins(el: El, block: str) -> list[El]:
    b = _kid(el, block)
    return _kids(b, "variable") if b is not None else []


def _find(el: El, *names: str) -> El | None:
    cur: El | None = el
    for n in names:
        if cur is None:
            return None
        cur = _kid(cur, n)
    return cur


def _text(el: El | None) -> str:
    if el is None:
        return ""
    return "".join(el.itertext())


def parse_file(path: str | Path) -> Project:
    return parse_bytes(Path(path).read_bytes(), source=str(path))


MAX_BYTES = 5_000_000
MAX_DEPTH = 200


def _screen(data: bytes, source: str) -> None:
    """Refuse hostile or oversized input before lxml sees it.

    A PLCopen file never needs a DTD, so any DOCTYPE is refused (no XXE, no entity expansion, no external DTD),
    checked by defusedxml's own parser. Size and nesting depth are capped.
    """
    if not data or not data.strip():
        raise ParseError(f"{source}: the file is empty")
    if len(data) > MAX_BYTES:
        raise ParseError(f"{source}: the file is {len(data):,} bytes; the limit is {MAX_BYTES:,}")
    try:
        DefusedET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DTDForbidden, EntitiesForbidden, ExternalReferenceForbidden) as e:
        raise ParseError(f"{source}: refused, the file declares a DTD or entities ({type(e).__name__})") from e
    except (DefusedET.ParseError, LookupError, ValueError) as e:  # LookupError: an encoding Python does not know
        raise ParseError(f"{source}: not well-formed XML: {e}") from e


def _depth(el: El, limit: int) -> int:
    best, stack = 0, [(el, 1)]
    while stack:
        node, d = stack.pop()
        if d > limit:
            return d
        best = max(best, d)
        stack.extend((k, d + 1) for k in node)
    return best


def parse_bytes(data: bytes, source: str = "<upload>") -> Project:
    """Parse one PLCopen XML file. Every problem with the input is a ParseError, never another exception."""
    _screen(data, source)
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, huge_tree=False, remove_comments=True, load_dtd=False, dtd_validation=False
    )
    try:
        root = etree.fromstring(data, parser=parser)
    except (etree.XMLSyntaxError, ValueError, LookupError) as e:
        raise ParseError(f"{source}: not well-formed XML: {e}") from e
    if _depth(root, MAX_DEPTH) > MAX_DEPTH:
        raise ParseError(f"{source}: elements are nested more than {MAX_DEPTH} deep")
    try:
        return _parse_root(root, source)
    except ParseError:
        raise
    except Exception as e:  # a structure the reader does not expect: say so, never crash the caller
        raise ParseError(f"{source}: the file has a structure plc-lens cannot read ({type(e).__name__}: {e})") from e


def _parse_root(root: El, source: str) -> Project:
    if _ln(root) != "project":
        raise ParseError(f"{source}: the root element is <{_ln(root)}>, a PLCopen file starts with <project>")
    header = _kid(root, "contentHeader")
    file_header = _kid(root, "fileHeader")
    name = (header.get("name") if header is not None else None) or Path(source).stem
    version = (header.get("version") if header is not None else None) or (
        file_header.get("productVersion") if file_header is not None else None
    )
    project = Project(name=name, version=version or "?")

    confs = _find(root, "instances", "configurations")
    for conf in _kids(confs) if confs is not None else []:
        if _ln(conf) != "configuration":
            continue
        _read_vars(conf, project.globals, prefix="", scope_default="global", project=project)
        for res in _kids(conf, "resource"):
            _read_vars(res, project.globals, prefix="", scope_default="global", project=project)
            for t in _kids(res, "task"):
                tname = t.get("name", "?")
                interval = t.get("interval")
                project.tasks[tname] = Task(
                    path=f"task:{tname}",
                    name=tname,
                    interval=normalize_literal(interval) if interval else None,
                    priority=t.get("priority"),
                    pous=sorted(pi.get("typeName", "?") for pi in _kids(t, "pouInstance")),
                )

    pous_el = _find(root, "types", "pous")
    for pou_el in _kids(pous_el) if pous_el is not None else []:
        if _ln(pou_el) != "pou":
            continue
        pou = _read_pou(pou_el, project)
        project.pous[pou.name] = pou
    return project


# --- variables ---------------------------------------------------------------------------------------------------


def _type_of(var_el: El) -> str:
    t = _kid(var_el, "type")
    if t is None or not len(t):
        return "?"
    first = _kids(t)[0]
    ln = _ln(first)
    if ln == "derived":
        return str(first.get("name", "?"))
    if ln in ("string", "wstring"):
        return ln.upper()
    if ln == "array":
        base = _find(first, "baseType")
        inner = _ln(_kids(base)[0]) if base is not None and len(base) else "?"
        return f"ARRAY OF {inner}"
    return ln.upper()


def _initial_of(var_el: El) -> str | None:
    iv = _kid(var_el, "initialValue")
    if iv is None:
        return None
    sv = _kid(iv, "simpleValue")
    if sv is not None and sv.get("value") is not None:
        return normalize_literal(str(sv.get("value")))
    return " ".join(_text(iv).split()) or None


def _add_data(var_el: El) -> tuple[Alarm | None, str | None]:
    alarm: Alarm | None = None
    role: str | None = None
    ad = _kid(var_el, "addData")
    if ad is None:
        return None, None
    for data in _kids(ad, "data"):
        dname = data.get("name", "")
        if dname == "urn:plc-lens:alarm":
            a = _kid(data, "alarm")
            if a is not None:
                alarm = Alarm(priority=a.get("priority", "unspecified").lower(), message=a.get("message", "").strip())
        elif dname == "urn:plc-lens:role":
            r = _kid(data, "role")
            if r is not None:
                role = _text(r).strip().lower() or None
    return alarm, role


def _read_vars(owner: El, into: dict[str, Variable], prefix: str, scope_default: str, project: Project) -> None:
    for block in _kids(owner):
        scope = _SCOPES.get(_ln(block))
        if scope is None:
            continue
        constant = block.get("constant") == "true"
        for v in _kids(block, "variable"):
            vname = v.get("name")
            if not vname:
                project.warnings.append(f"a variable without a name in {prefix or 'globals'}")
                continue
            alarm, role = _add_data(v)
            doc = " ".join(_text(_kid(v, "documentation")).split())
            path = f"{prefix}var:{vname}"
            if vname in into:
                project.warnings.append(f"{path} is declared twice; the second declaration is used")
            into[vname] = Variable(
                name=vname,
                type=_type_of(v),
                scope=scope if scope_default != "global" else "global",
                path=path,
                address=v.get("address"),
                initial=_initial_of(v),
                documentation=doc,
                alarm=alarm,
                role=role,
                constant=constant,
            )


# --- POUs --------------------------------------------------------------------------------------------------------


class _Builder:
    """Collects rules, timers and params for one POU, whatever language they come from."""

    def __init__(self, pou: Pou, project: Project) -> None:
        self.pou = pou
        self.project = project

    def fb_type(self, instance: str) -> str | None:
        v = self.pou.variables.get(instance) or self.project.globals.get(instance)
        return v.type.upper() if v else None

    def out(self, target: str, prefix: str, language: str) -> Out:
        path = f"{self.pou.path}/{prefix}out:{target}"
        o = self.pou.outs.get(path)
        if o is None:
            o = Out(path=path, target=target, language=language)
            self.pou.outs[path] = o
        return o

    def emit(self, target: str, guard: Node | None, value: Node, src: str, prefix: str, language: str) -> None:
        o = self.out(target, prefix, language)
        if guard is None:
            o.rules.append(Rule("assign", None, value, src))
        elif isinstance(value, Const) and value.text == "TRUE":
            o.rules.append(Rule("set", guard, None, src))
        elif isinstance(value, Const) and value.text == "FALSE":
            o.rules.append(Rule("reset", guard, None, src))
        else:
            o.rules.append(Rule("when", guard, value, src))

    def call(self, c: FbCall, prefix: str, language: str) -> None:
        ftype = self.fb_type(c.instance) or "?"
        for name, value in c.inputs.items():
            if ftype in TIMER_TYPES and name.upper() == "PT":
                if isinstance(value, Const):
                    self.timer(c.instance, ftype, value.text)
                    continue
                self.timer(c.instance, ftype, None)
            elif isinstance(value, Const) and c.guard is None and name.upper() not in ("IN", "S", "S1", "R", "R1", "CLK"):
                path = f"{self.pou.path}/param:{c.instance}.{name}"
                self.pou.params[path] = Param(path=path, instance=c.instance, name=name, value=value.text)
                continue
            self.emit(f"{c.instance}.{name}", c.guard, value, c.src, prefix, language)
        if ftype in TIMER_TYPES and f"{self.pou.path}/timer:{c.instance}" not in self.pou.timers:
            self.timer(c.instance, ftype, None)
        for formal, target in c.outputs.items():
            self.emit(target, c.guard, Var(f"{c.instance}.{formal}"), c.src, prefix, language)

    def timer(self, instance: str, ftype: str, preset: str | None) -> None:
        path = f"{self.pou.path}/timer:{instance}"
        old = self.pou.timers.get(path)
        if old is not None and old.preset is not None and preset is None:
            return
        self.pou.timers[path] = Timer(path=path, instance=instance, fb_type=ftype, preset=preset)

    def st(self, text: str, prefix: str, where: str) -> None:
        try:
            flat = flatten(parse_statements(text))
        except STError as e:
            self.project.warnings.append(f"{self.pou.path}{'/' + prefix.rstrip('/') if prefix else ''}: {e} ({where})")
            self.pou.unparsed.append(" ".join(text.split()))
            return
        self.apply(flat, prefix, "ST")

    def apply(self, flat: Flat, prefix: str, language: str) -> None:
        for e in flat.emits:
            self.emit(e.target, e.guard, e.value, e.src, prefix, language)
        for c in flat.calls:
            self.call(c, prefix, language)
        self.pou.unparsed.extend(flat.unparsed)


def _read_pou(pou_el: El, project: Project) -> Pou:
    name = pou_el.get("name", "?")
    pou = Pou(name=name, pou_type=pou_el.get("pouType", "program"), languages=[], path=f"pou:{name}")
    iface = _kid(pou_el, "interface")
    if iface is not None:
        _read_vars(iface, pou.variables, prefix=f"pou:{name}/", scope_default="local", project=project)
    b = _Builder(pou, project)
    actions = _find(pou_el, "actions")
    body = _kid(pou_el, "body")
    if body is not None:
        _read_body(body, b, prefix="", step_actions=True)
    for a in _kids(actions) if actions is not None else []:
        aname = a.get("name", "?")
        abody = _kid(a, "body")
        if abody is not None:
            _read_body(abody, b, prefix=f"action:{aname}/", step_actions=False)
    transitions = _find(pou_el, "transitions")
    for t in _kids(transitions) if transitions is not None else []:
        tname = t.get("name", "?")
        tbody = _kid(t, "body")
        if tbody is not None:
            _read_body(tbody, b, prefix=f"transitiondef:{tname}/", step_actions=False)
    pou.languages = sorted(set(pou.languages))
    return pou


def _read_body(body: El, b: _Builder, prefix: str, step_actions: bool) -> None:
    for lang_el in _kids(body):
        lang = _ln(lang_el)
        if lang in ("documentation", "addData"):
            continue
        b.pou.languages.append(lang)
        where = f"{lang} body"
        if lang == "ST":
            b.st(_text(lang_el), prefix, where)
        elif lang == "IL":
            b.pou.unparsed.append(" ".join(_text(lang_el).split()))
        elif lang in ("LD", "FBD"):
            _Graph(lang_el, b, prefix, lang).run()
        elif lang == "SFC":
            _Sfc(lang_el, b).run()
        else:
            b.project.warnings.append(f"{b.pou.path}: body language {lang} is not read")


# --- LD and FBD --------------------------------------------------------------------------------------------------


class _Graph:
    """Back-traces every coil and output variable of an LD or FBD body to a boolean expression."""

    def __init__(self, body: El, b: _Builder, prefix: str, language: str) -> None:
        self.b = b
        self.prefix = prefix
        self.language = language
        self.el: dict[str, El] = {}
        self.connectors: dict[str, El] = {}
        for e in body.iter():
            if not isinstance(e.tag, str):
                continue
            lid = e.get("localId")
            if lid is not None and _ln(e) not in ("action",):
                self.el[lid] = e
            if _ln(e) == "connector" and e.get("name"):
                self.connectors[e.get("name")] = e
        self.memo: dict[tuple[str, str], Node] = {}
        self.busy: set[tuple[str, str]] = set()

    def where(self, e: El) -> str:
        return f"{self.language} {_ln(e)} localId {e.get('localId')}"

    def run(self) -> None:
        fb_inputs: dict[str, dict[str, Node]] = {}
        for _lid, e in sorted(self.el.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0):
            kind = _ln(e)
            if kind == "coil":
                target = _text(_kid(e, "variable")).strip()
                expr = self.input_of(e)
                if e.get("negated") == "true":
                    expr = make_not(expr)
                storage = e.get("storage", "none")
                value: Node = Const("TRUE") if storage == "set" else Const("FALSE") if storage == "reset" else expr
                guard = None if storage not in ("set", "reset") else expr
                self.b.emit(target, guard, value, f"{self.where(e)}: coil {target}", self.prefix, self.language)
            elif kind in ("outVariable", "inOutVariable") and _kid(e, "connectionPointIn") is not None:
                target = _text(_kid(e, "expression")).strip()
                expr = self.input_of(e)
                if e.get("negated") == "true":
                    expr = make_not(expr)
                self.b.emit(target, None, expr, f"{self.where(e)}: output {target}", self.prefix, self.language)
            elif kind == "block" and e.get("instanceName"):
                inst = e.get("instanceName")
                ins = fb_inputs.setdefault(inst, {})
                for v in _pins(e, "inputVariables"):
                    formal = v.get("formalParameter", "?")
                    cp = _kid(v, "connectionPointIn")
                    if cp is None or not _kids(cp, "connection"):
                        continue
                    x = self.conn(cp)
                    if v.get("negated") == "true":
                        x = make_not(x)
                    ins[formal] = x
        for inst, ins in fb_inputs.items():
            self.b.call(FbCall(inst, None, ins, {}, f"{self.language} block {inst}"), self.prefix, self.language)

    def input_of(self, e: El) -> Node:
        cp = _kid(e, "connectionPointIn")
        if cp is None:
            return Const("FALSE")
        return self.conn(cp)

    def conn(self, cp: El) -> Node:
        parts = [self.ref(c.get("refLocalId", ""), c.get("formalParameter") or "") for c in _kids(cp, "connection")]
        if not parts:
            return Const("FALSE")
        return parts[0] if len(parts) == 1 else make_or(parts)

    def ref(self, lid: str, formal: str) -> Node:
        key = (lid, formal)
        if key in self.memo:
            return self.memo[key]
        if key in self.busy:
            raise ParseError(f"{self.b.pou.path}: a wire loop through localId {lid}")
        self.busy.add(key)
        e = self.el.get(lid)
        if e is None:
            self.b.project.warnings.append(f"{self.b.pou.path}: a connection to localId {lid}, which does not exist")
            node: Node = Var(f"?{lid}")
        else:
            node = self.value(e, formal)
        self.busy.discard(key)
        self.memo[key] = node
        return node

    def value(self, e: El, formal: str) -> Node:
        kind = _ln(e)
        if kind == "leftPowerRail":
            return Const("TRUE")
        if kind == "contact":
            v: Node = Var(_text(_kid(e, "variable")).strip())
            edge = e.get("edge", "none")
            if edge == "rising":
                v = Call("R_EDGE", (v,))
            elif edge == "falling":
                v = Call("F_EDGE", (v,))
            if e.get("negated") == "true":
                v = make_not(v)
            return make_and([self.input_of(e), v])
        if kind == "coil":
            return self.input_of(e)
        if kind in ("inVariable", "inOutVariable"):
            text = _text(_kid(e, "expression")).strip()
            try:
                x = parse_expression(text)
            except STError:
                x = Var(text)
            return make_not(x) if e.get("negated") == "true" else x
        if kind == "continuation":
            conn = self.connectors.get(e.get("name", ""))
            return self.input_of(conn) if conn is not None else Var(f"?{e.get('name')}")
        if kind == "block":
            return self.block(e, formal)
        return Var(f"?{kind}")

    def block(self, e: El, formal: str) -> Node:
        tname = e.get("typeName", "?").upper()
        inst = e.get("instanceName")
        if inst:
            return Var(f"{inst}.{formal or 'Q'}")
        ins: list[Node] = []
        for v in _pins(e, "inputVariables"):
            cp = _kid(v, "connectionPointIn")
            x = self.conn(cp) if cp is not None else Const("FALSE")
            if v.get("negated") == "true":
                x = make_not(x)
            ins.append(x)
        out_negated = any(
            v.get("negated") == "true" and (v.get("formalParameter") or "") in (formal, "") for v in _pins(e, "outputVariables")
        )
        op = _FUNC_BLOCKS.get(tname)
        node: Node
        if op == "and":
            node = make_and(ins)
        elif op == "or":
            node = make_or(ins)
        elif op == "xor":
            node = make_xor(ins)
        elif op == "not":
            node = make_not(ins[0]) if ins else Const("FALSE")
        elif op is not None and len(ins) == 2:
            node = make_cmp(op, ins[0], ins[1])
        elif tname == "MOVE" and ins:
            node = ins[0]
        else:
            node = Call(tname, tuple(ins))
        return make_not(node) if out_negated else node


# --- SFC ---------------------------------------------------------------------------------------------------------


class _Sfc:
    def __init__(self, body: El, b: _Builder) -> None:
        self.b = b
        self.el: dict[str, El] = {}
        for e in _kids(body):
            lid = e.get("localId")
            if lid is not None:
                self.el[lid] = e
        self.users: dict[str, list[El]] = {}
        for e in self.el.values():
            for ref in self.refs_in(e):
                self.users.setdefault(ref, []).append(e)

    @staticmethod
    def refs_in(e: El) -> list[str]:
        return [c.get("refLocalId", "") for cp in _kids(e, "connectionPointIn") for c in _kids(cp, "connection")]

    def steps_before(self, e: El, seen: set[str] | None = None) -> list[str]:
        seen = seen if seen is not None else set()
        out: list[str] = []
        for ref in self.refs_in(e):
            if ref in seen:
                continue
            seen.add(ref)
            src = self.el.get(ref)
            if src is None:
                continue
            if _ln(src) == "step":
                out.append(src.get("name", "?"))
            elif _ln(src) in ("selectionDivergence", "selectionConvergence", "simultaneousConvergence", "simultaneousDivergence"):
                out.extend(self.steps_before(src, seen))
        return out

    def steps_after(self, e: El, seen: set[str] | None = None) -> list[str]:
        seen = seen if seen is not None else set()
        out: list[str] = []
        for user in self.users.get(e.get("localId", ""), []):
            uid = user.get("localId", "")
            if uid in seen:
                continue
            seen.add(uid)
            kind = _ln(user)
            if kind == "step":
                out.append(user.get("name", "?"))
            elif kind == "jumpStep":
                out.append(user.get("targetName", "?"))
            elif kind in ("selectionConvergence", "simultaneousDivergence", "simultaneousConvergence", "selectionDivergence"):
                out.extend(self.steps_after(user, seen))
        return out

    def run(self) -> None:
        pou = self.b.pou
        for e in self.el.values():
            if _ln(e) == "step":
                sname = e.get("name", "?")
                pou.steps[f"{pou.path}/step:{sname}"] = Step(
                    path=f"{pou.path}/step:{sname}", name=sname, initial=e.get("initialStep") == "true"
                )
        for e in self.el.values():
            kind = _ln(e)
            if kind == "actionBlock":
                for stepname in self.steps_before(e):
                    st = pou.steps.get(f"{pou.path}/step:{stepname}")
                    if st is None:
                        continue
                    for n, a in enumerate(_kids(e, "action")):
                        ref = _kid(a, "reference")
                        aname = ref.get("name", "?") if ref is not None else f"{stepname}_inline{n + 1}"
                        st.actions.append(f"{a.get('qualifier', 'N')} {aname}")
                        inline = _kid(a, "inline")
                        if inline is not None:
                            _read_body(inline, self.b, prefix=f"action:{aname}/", step_actions=False)
                    st.actions.sort()
            elif kind == "transition":
                before = sorted(self.steps_before(e))
                after = sorted(self.steps_after(e))
                label = f"{'+'.join(before) or '?'}->{'+'.join(after) or '?'}"
                target = f"transition:{label}"
                path = f"{pou.path}/{target}"
                n = 2
                while path in pou.outs:
                    target = f"transition:{label}#{n}"
                    path = f"{pou.path}/{target}"
                    n += 1
                cond = self.condition(e)
                pou.outs[path] = Out(path=path, target=target, language="SFC", rules=[Rule("assign", None, cond, label)])

    def condition(self, t: El) -> Node:
        cond = _kid(t, "condition")
        if cond is None:
            return Const("TRUE")
        inline = _kid(cond, "inline")
        if inline is not None:
            text = _text(inline).strip()
            try:
                return parse_expression(text)
            except STError as e:
                self.b.project.warnings.append(f"{self.b.pou.path}: transition condition {text!r}: {e}")
                return Var(text)
        ref = _kid(cond, "reference")
        if ref is not None:
            return Var(f"transitiondef:{ref.get('name', '?')}")
        return Const("TRUE")


def iter_conditions(project: Project) -> Iterable[tuple[str, Node]]:  # pragma: no cover - debugging helper
    for _, o in project.all_outs():
        for r in o.rules:
            if r.guard is not None:
                yield o.path, r.guard
