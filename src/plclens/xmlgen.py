"""Writes PLCopen XML from short Python descriptions. Used to build the synthetic sample projects and test fixtures.

It writes what a real editor writes (TC6 2.01 namespace, positions, localIds, power rails, xhtml in ST bodies),
so the parser is tested on the same shape of file it will meet, not on a shortcut.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from lxml import etree

TC6 = "http://www.plcopen.org/xml/tc6_0201"
XHTML = "http://www.w3.org/1999/xhtml"
_E = "{" + TC6 + "}"
_X = "{" + XHTML + "}"

__all__ = ["C", "Coil", "Fbd", "LdTimer", "P", "ProjectSpec", "S", "SfcSpec"]

El = Any


def _sub(parent: El, tag: str, **attrs: str | None) -> El:
    return etree.SubElement(parent, _E + tag, {k: v for k, v in attrs.items() if v is not None})


def _pos(parent: El, x: int, y: int) -> None:
    _sub(parent, "position", x=str(x), y=str(y))


def _st(parent: El, text: str) -> None:
    st = _sub(parent, "ST")
    p = etree.SubElement(st, _X + "p")
    p.text = etree.CDATA("\n" + text.strip("\n") + "\n")


# --- LD networks ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class C:
    """A contact."""

    var: str
    negated: bool = False
    edge: str = "none"


@dataclass(frozen=True)
class S:
    """Elements in series."""

    items: tuple[Any, ...]

    def __init__(self, *items: Any) -> None:
        object.__setattr__(self, "items", items)


@dataclass(frozen=True)
class P:
    """Branches in parallel."""

    items: tuple[Any, ...]

    def __init__(self, *items: Any) -> None:
        object.__setattr__(self, "items", items)


@dataclass(frozen=True)
class Coil:
    net: Any
    var: str
    storage: str = "none"  # none, set, reset
    negated: bool = False


@dataclass(frozen=True)
class LdTimer:
    """A rung whose network drives a TON/TOF/TP block; the block's Q drives a coil."""

    net: Any
    instance: str
    fb_type: str
    pt: str
    q_coil: str


@dataclass(frozen=True)
class Fbd:
    """target := tree, where a tree is a variable name, a literal, ("AND", a, b...), ("GT", a, b), ("NOT", a),
    or ("TON", instance, in_tree, "T#5s") whose value is the timer's Q."""

    target: str
    tree: Any
    negated: bool = False


@dataclass
class SfcSpec:
    steps: list[tuple[str, bool]]  # (name, initial)
    transitions: list[tuple[str, str, str]]  # (from, to, ST condition)
    action_blocks: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # step -> [(qualifier, action)]


class _Ids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> str:
        self.n += 1
        return str(self.n)


def _connect(el: El, preds: list[str], formal: dict[str, str] | None = None) -> None:
    cp = _sub(el, "connectionPointIn")
    for p in preds:
        attrs = {"refLocalId": p}
        if formal and p in formal:
            attrs["formalParameter"] = formal[p]
        _sub(cp, "connection", **attrs)


class _LdWriter:
    def __init__(self, body: El, ids: _Ids) -> None:
        self.body = body
        self.ids = ids
        self.row = 0
        self.col = 0

    def net(self, n: Any, preds: list[str]) -> list[str]:
        if isinstance(n, C):
            lid = self.ids()
            el = _sub(self.body, "contact", localId=lid, negated="true" if n.negated else "false", edge=n.edge)
            _pos(el, 60 + 80 * self.col, 40 + 60 * self.row)
            self.col += 1
            _connect(el, preds)
            _sub(el, "connectionPointOut")
            var = _sub(el, "variable")
            var.text = n.var
            return [lid]
        if isinstance(n, S):
            cur = preds
            for item in n.items:
                cur = self.net(item, cur)
            return cur
        if isinstance(n, P):
            ends: list[str] = []
            col0 = self.col
            for i, item in enumerate(n.items):
                self.col = col0
                if i:
                    self.row += 1
                ends.extend(self.net(item, preds))
            return ends
        raise TypeError(n)

    def rung(self, r: Any) -> None:
        self.col = 0
        rail = self.ids()
        el = _sub(self.body, "leftPowerRail", localId=rail)
        _pos(el, 0, 40 + 60 * self.row)
        _sub(el, "connectionPointOut", formalParameter="")
        if isinstance(r, Coil):
            ends = self.net(r.net, [rail])
            last = self._coil(r.var, r.storage, r.negated, ends)
        else:
            assert isinstance(r, LdTimer)
            ends = self.net(r.net, [rail])
            const = self.ids()
            ce = _sub(self.body, "inVariable", localId=const)
            _pos(ce, 60 + 80 * self.col, 80 + 60 * self.row)
            _sub(ce, "connectionPointOut")
            ex = _sub(ce, "expression")
            ex.text = r.pt
            blk = self.ids()
            be = _sub(self.body, "block", localId=blk, typeName=r.fb_type, instanceName=r.instance)
            _pos(be, 80 + 80 * self.col, 40 + 60 * self.row)
            self.col += 2
            iv = _sub(be, "inputVariables")
            v1 = _sub(iv, "variable", formalParameter="IN")
            _connect(v1, ends)
            v2 = _sub(iv, "variable", formalParameter="PT")
            _connect(v2, [const])
            _sub(be, "inOutVariables")
            ov = _sub(be, "outputVariables")
            q = _sub(ov, "variable", formalParameter="Q")
            _sub(q, "connectionPointOut")
            et = _sub(ov, "variable", formalParameter="ET")
            _sub(et, "connectionPointOut")
            last = self._coil(r.q_coil, "none", False, [blk], formal={blk: "Q"})
        right = self.ids()
        re_ = _sub(self.body, "rightPowerRail", localId=right)
        _pos(re_, 100 + 80 * self.col, 40 + 60 * self.row)
        _connect(re_, [last])
        self.row += 1

    def _coil(self, var: str, storage: str, negated: bool, preds: list[str], formal: dict[str, str] | None = None) -> str:
        lid = self.ids()
        el = _sub(self.body, "coil", localId=lid, negated="true" if negated else "false", storage=storage)
        _pos(el, 60 + 80 * self.col, 40 + 60 * self.row)
        self.col += 1
        _connect(el, preds, formal)
        _sub(el, "connectionPointOut")
        v = _sub(el, "variable")
        v.text = var
        return lid


class _FbdWriter:
    def __init__(self, body: El, ids: _Ids) -> None:
        self.body = body
        self.ids = ids
        self.row = 0

    def tree(self, t: Any, depth: int) -> tuple[str, str | None]:
        """Writes a tree; returns (localId, formalParameter of the output used)."""
        if isinstance(t, str):
            lid = self.ids()
            el = _sub(self.body, "inVariable", localId=lid)
            _pos(el, 20 + 40 * depth, 20 + 30 * self.row)
            self.row += 1
            _sub(el, "connectionPointOut")
            ex = _sub(el, "expression")
            ex.text = t
            return lid, None
        op = t[0]
        if op in ("TON", "TOF", "TP"):
            _, inst, in_tree, pt = t
            a, af = self.tree(in_tree, depth + 1)
            b, _bf = self.tree(pt, depth + 1)
            lid = self.ids()
            el = _sub(self.body, "block", localId=lid, typeName=op, instanceName=inst)
            _pos(el, 200 - 30 * depth, 20 + 30 * self.row)
            iv = _sub(el, "inputVariables")
            v1 = _sub(iv, "variable", formalParameter="IN")
            _connect(v1, [a], {a: af} if af else None)
            v2 = _sub(iv, "variable", formalParameter="PT")
            _connect(v2, [b])
            _sub(el, "inOutVariables")
            ov = _sub(el, "outputVariables")
            for f in ("Q", "ET"):
                q = _sub(ov, "variable", formalParameter=f)
                _sub(q, "connectionPointOut")
            return lid, "Q"
        args = [self.tree(x, depth + 1) for x in t[1:]]
        lid = self.ids()
        el = _sub(self.body, "block", localId=lid, typeName=op)
        _pos(el, 200 - 30 * depth, 20 + 30 * self.row)
        iv = _sub(el, "inputVariables")
        for i, (a, af) in enumerate(args):
            formal = "IN" if op in ("NOT", "MOVE") else f"IN{i + 1}"
            v = _sub(iv, "variable", formalParameter=formal)
            _connect(v, [a], {a: af} if af else None)
        _sub(el, "inOutVariables")
        ov = _sub(el, "outputVariables")
        o = _sub(ov, "variable", formalParameter="OUT")
        _sub(o, "connectionPointOut")
        return lid, "OUT"

    def out(self, f: Fbd) -> None:
        src, formal = self.tree(f.tree, 1)
        lid = self.ids()
        el = _sub(self.body, "outVariable", localId=lid, negated="true" if f.negated else "false")
        _pos(el, 260, 20 + 30 * self.row)
        self.row += 1
        _connect(el, [src], {src: formal} if formal else None)
        ex = _sub(el, "expression")
        ex.text = f.target


# --- project ------------------------------------------------------------------------------------------------------


@dataclass
class VarSpec:
    name: str
    type: str
    address: str | None = None
    initial: str | None = None
    doc: str = ""
    alarm: tuple[str, str] | None = None  # (priority, message)
    role: str | None = None


@dataclass
class PouSpec:
    name: str
    pou_type: str = "program"
    vars: dict[str, list[VarSpec]] = field(default_factory=dict)  # scope block name -> vars
    body: tuple[str, Any] | None = None  # ("ST", text) | ("LD", [rungs]) | ("FBD", [Fbd]) | ("SFC", SfcSpec)
    actions: dict[str, str] = field(default_factory=dict)  # name -> ST

    def var(self, block: str, name: str, type_: str, **kw: Any) -> PouSpec:
        self.vars.setdefault(block, []).append(VarSpec(name, type_, **kw))
        return self


@dataclass
class ProjectSpec:
    name: str
    version: str
    globals: list[VarSpec] = field(default_factory=list)
    constants: list[VarSpec] = field(default_factory=list)
    pous: list[PouSpec] = field(default_factory=list)
    tasks: list[tuple[str, str, str, list[str]]] = field(default_factory=list)  # name, interval, priority, pous

    def g(self, name: str, type_: str, **kw: Any) -> ProjectSpec:
        self.globals.append(VarSpec(name, type_, **kw))
        return self

    def k(self, name: str, type_: str, **kw: Any) -> ProjectSpec:
        self.constants.append(VarSpec(name, type_, **kw))
        return self

    def pou(self, name: str, pou_type: str = "program") -> PouSpec:
        p = PouSpec(name, pou_type)
        self.pous.append(p)
        return p

    def find(self, name: str) -> PouSpec:
        for p in self.pous:
            if p.name == name:
                return p
        raise KeyError(name)

    def gvar(self, name: str) -> VarSpec:
        for v in [*self.globals, *self.constants]:
            if v.name == name:
                return v
        raise KeyError(name)

    def to_xml(self) -> bytes:
        nsmap: dict[Any, str] = {None: TC6, "xhtml": XHTML}  # None = default namespace; lxml-stubs types keys as str
        root = etree.Element(_E + "project", nsmap=nsmap)
        _sub(
            root,
            "fileHeader",
            companyName="plc-lens synthetic samples",
            productName="plc-lens",
            productVersion="0.1",
            creationDateTime="2026-12-01T08:00:00",
        )
        ch = _sub(root, "contentHeader", name=self.name, version=self.version, modificationDateTime="2026-12-01T08:00:00")
        cs = _sub(ch, "coordinateInfo")
        for part in ("fbd", "ld", "sfc"):
            sc = _sub(cs, part)
            _sub(sc, "scaling", x="1", y="1")
        types = _sub(root, "types")
        _sub(types, "dataTypes")
        pous = _sub(types, "pous")
        for p in self.pous:
            self._pou(pous, p)
        inst = _sub(root, "instances")
        confs = _sub(inst, "configurations")
        conf = _sub(confs, "configuration", name="Config0")
        res = _sub(conf, "resource", name="Res0")
        for tname, interval, prio, tpous in self.tasks:
            t = _sub(res, "task", name=tname, interval=interval, priority=prio)
            for i, tp in enumerate(tpous):
                _sub(t, "pouInstance", name=f"{tp}_inst{i}" if False else f"i{tp}", typeName=tp)
        if self.globals:
            self._vars(res, "globalVars", self.globals, constant=False)
        if self.constants:
            self._vars(res, "globalVars", self.constants, constant=True)
        return bytes(etree.tostring(root, xml_declaration=True, encoding="utf-8", pretty_print=True))

    @staticmethod
    def _vars(parent: El, block: str, vs: list[VarSpec], constant: bool) -> None:
        b = _sub(parent, block, constant="true" if constant else None)
        for v in vs:
            ve = _sub(b, "variable", name=v.name, address=v.address)
            te = _sub(ve, "type")
            if v.type.upper() in ("TON", "TOF", "TP", "SR", "RS", "R_TRIG", "F_TRIG", "CTU") or v.type[:1].islower():
                _sub(te, "derived", name=v.type)
            else:
                _sub(te, v.type.upper())
            if v.initial is not None:
                iv = _sub(ve, "initialValue")
                _sub(iv, "simpleValue", value=v.initial)
            if v.alarm or v.role:
                ad = _sub(ve, "addData")
                if v.alarm:
                    d = _sub(ad, "data", name="urn:plc-lens:alarm", handleUnknown="discard")
                    _sub(d, "alarm", priority=v.alarm[0], message=v.alarm[1])
                if v.role:
                    d = _sub(ad, "data", name="urn:plc-lens:role", handleUnknown="discard")
                    r = _sub(d, "role")
                    r.text = v.role
            if v.doc:
                doc = _sub(ve, "documentation")
                p = etree.SubElement(doc, _X + "p")
                p.text = v.doc

    def _pou(self, parent: El, p: PouSpec) -> None:
        pe = _sub(parent, "pou", name=p.name, pouType=p.pou_type)
        iface = _sub(pe, "interface")
        for block, vs in p.vars.items():
            self._vars(iface, block, vs, constant=False)
        if p.actions:
            acts = _sub(pe, "actions")
            for aname, text in p.actions.items():
                a = _sub(acts, "action", name=aname)
                ab = _sub(a, "body")
                _st(ab, text)
        body = _sub(pe, "body")
        if p.body is None:
            return
        lang, content = p.body
        ids = _Ids()
        if lang == "ST":
            _st(body, content)
        elif lang == "LD":
            ld = _sub(body, "LD")
            w = _LdWriter(ld, ids)
            for r in content:
                w.rung(r)
        elif lang == "FBD":
            fbd = _sub(body, "FBD")
            fw = _FbdWriter(fbd, ids)
            for f in content:
                fw.out(f)
        elif lang == "SFC":
            self._sfc(_sub(body, "SFC"), content, ids)
        else:
            raise ValueError(lang)

    @staticmethod
    def _sfc(sfc: El, spec: SfcSpec, ids: _Ids) -> None:
        step_ids: dict[str, str] = {}
        step_els: dict[str, El] = {}
        for i, (name, initial) in enumerate(spec.steps):
            lid = ids()
            el = _sub(sfc, "step", localId=lid, name=name, initialStep="true" if initial else "false")
            _pos(el, 100, 40 + 120 * i)
            step_ids[name] = lid
            step_els[name] = el
        outgoing: dict[str, list[int]] = {}
        for n, (frm, _to, _c) in enumerate(spec.transitions):
            outgoing.setdefault(frm, []).append(n)
        source_of: dict[int, str] = {}
        for frm, ns in outgoing.items():
            if len(ns) == 1:
                source_of[ns[0]] = step_ids[frm]
            else:
                div = ids()
                de = _sub(sfc, "selectionDivergence", localId=div)
                _pos(de, 100, 60)
                _connect(de, [step_ids[frm]])
                for _ in ns:
                    _sub(de, "connectionPointOut", formalParameter="")
                for n in ns:
                    source_of[n] = div
        wired: set[str] = set()
        for n, (_frm, to, cond) in enumerate(spec.transitions):
            lid = ids()
            te = _sub(sfc, "transition", localId=lid)
            _pos(te, 100, 100 + 120 * n)
            _connect(te, [source_of[n]])
            _sub(te, "connectionPointOut")
            ce = _sub(te, "condition")
            inl = _sub(ce, "inline", name=f"cond{n + 1}")
            _st(inl, cond)
            if to not in wired and step_els[to].get("initialStep") != "true":
                _connect(step_els[to], [lid])
                wired.add(to)
            else:
                je = _sub(sfc, "jumpStep", localId=ids(), targetName=to)
                _pos(je, 140, 120 + 120 * n)
                _connect(je, [lid])
        for name, el in step_els.items():
            _sub(el, "connectionPointOut", formalParameter="")
            if name not in wired:
                pass
        for step, acts in spec.action_blocks.items():
            ab = _sub(sfc, "actionBlock", localId=ids())
            _pos(ab, 200, 40)
            _connect(ab, [step_ids[step]])
            for q, aname in acts:
                a = _sub(ab, "action", localId=ids(), qualifier=q)
                _pos(a, 0, 0)
                _sub(a, "reference", name=aname)
