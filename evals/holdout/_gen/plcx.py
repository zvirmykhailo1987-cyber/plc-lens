"""Tiny PLCopen TC6 XML 2.01 writer for the held-out set (independent of plclens)."""

from xml.sax.saxutils import escape, quoteattr

HEAD = """<?xml version='1.0' encoding='utf-8'?>
<project xmlns="http://www.plcopen.org/xml/tc6_0201" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <fileHeader companyName="plc-lens holdout (synthetic)" productName="holdout-gen" productVersion="1" creationDateTime="2026-12-21T09:00:00"/>
  <contentHeader name={name} version={ver} modificationDateTime="2026-12-21T09:00:00">
    <coordinateInfo>
      <fbd><scaling x="1" y="1"/></fbd>
      <ld><scaling x="1" y="1"/></ld>
      <sfc><scaling x="1" y="1"/></sfc>
    </coordinateInfo>
  </contentHeader>
"""

FB_TYPES = {"TON", "TOF", "TP", "CTU", "CTD", "R_TRIG", "F_TRIG", "SR", "RS"}


def V(name, typ, addr=None, init=None, doc=None, alarm=None, role=None):
    return dict(name=name, typ=typ, addr=addr, init=init, doc=doc, alarm=alarm, role=role)


def var_xml(v, ind):
    p = " " * ind
    a = f' address="{v["addr"]}"' if v["addr"] else ""
    out = [f'{p}<variable name="{v["name"]}"{a}>']
    t = v["typ"]
    if t in FB_TYPES:
        out.append(f'{p}  <type><derived name="{t}"/></type>')
    else:
        out.append(f"{p}  <type><{t}/></type>")
    if v["init"] is not None:
        out.append(f'{p}  <initialValue><simpleValue value="{v["init"]}"/></initialValue>')
    if v["alarm"] or v["role"]:
        out.append(f"{p}  <addData>")
        if v["alarm"]:
            pr, msg = v["alarm"]
            out.append(f'{p}    <data name="urn:plc-lens:alarm" handleUnknown="discard">')
            out.append(f'{p}      <alarm priority="{pr}" message={quoteattr(msg)}/>')
            out.append(f"{p}    </data>")
        if v["role"]:
            out.append(f'{p}    <data name="urn:plc-lens:role" handleUnknown="discard">')
            out.append(f"{p}      <role>{v['role']}</role>")
            out.append(f"{p}    </data>")
        out.append(f"{p}  </addData>")
    if v["doc"]:
        out.append(f"{p}  <documentation><xhtml:p>{escape(v['doc'])}</xhtml:p></documentation>")
    out.append(f"{p}</variable>")
    return "\n".join(out)


def st_xml(code, ind):
    p = " " * ind
    return f"{p}<ST>\n{p}  <xhtml:p><![CDATA[\n{code.strip()}\n]]></xhtml:p>\n{p}</ST>"


# ---------------------------------------------------------------- graphical
class Graph:
    """Collects FBD / LD / SFC elements. A connection is (localId, formalParameter or None)."""

    def __init__(self):
        self.els = []  # (id, kind, dict)
        self.n = 0
        self.y = 20

    def _new(self, kind, **kw):
        self.n += 1
        self.y += 30
        self.els.append([self.n, kind, kw])
        return self.n

    def get(self, i):
        for e in self.els:
            if e[0] == i:
                return e[2]
        raise KeyError(i)

    # FBD / LD shared
    def inv(self, expr):
        return self._new("inVariable", expr=expr)

    def outv(self, expr, src, negated=False):
        return self._new("outVariable", expr=expr, src=src, negated=negated)

    def block(self, typ, ins, outs=("OUT",), instance=None):
        """ins: list of (formal, conn, negated)."""
        return self._new("block", typ=typ, ins=ins, outs=outs, instance=instance)

    # LD
    def rail(self):
        return self._new("leftPowerRail")

    def contact(self, var, frm, negated=False):
        return self._new("contact", var=var, frm=frm, negated=negated)

    def coil(self, var, frm, storage="none", negated=False):
        cid = self._new("coil", var=var, frm=frm, storage=storage, negated=negated)
        self._new("rightPowerRail", frm=[(cid, None)])
        return cid

    # SFC
    def step(self, name, initial=False, frm=None):
        return self._new("step", name=name, initial=initial, frm=frm or [])

    def trans(self, frm, cond):
        return self._new("transition", frm=frm, cond=cond)

    def seldiv(self, frm, n):
        return self._new("selectionDivergence", frm=frm, n=n)

    def jump(self, target, frm):
        return self._new("jumpStep", target=target, frm=frm)

    def actions(self, step_id, acts):
        return self._new("actionBlock", frm=[(step_id, None)], acts=acts)

    # render
    def _cpin(self, frm, p):
        out = [f"{p}<connectionPointIn>"]
        for c in frm:
            rid, fp = c[0], c[1]
            f = f' formalParameter="{fp}"' if fp else ""
            out.append(f'{p}  <connection refLocalId="{rid}"{f}/>')
        out.append(f"{p}</connectionPointIn>")
        return out

    def xml(self, ind):
        p = " " * ind
        q = p + "  "
        out = []
        y = 0
        for i, kind, kw in self.els:
            y += 30
            pos = f'{q}<position x="100" y="{y}"/>'
            if kind == "inVariable":
                out += [
                    f'{p}<inVariable localId="{i}">',
                    pos,
                    f"{q}<connectionPointOut/>",
                    f"{q}<expression>{escape(kw['expr'])}</expression>",
                    f"{p}</inVariable>",
                ]
            elif kind == "outVariable":
                neg = "true" if kw["negated"] else "false"
                out += [f'{p}<outVariable localId="{i}" negated="{neg}">', pos]
                out += self._cpin([kw["src"]], q)
                out += [f"{q}<expression>{escape(kw['expr'])}</expression>", f"{p}</outVariable>"]
            elif kind == "block":
                inst = f' instanceName="{kw["instance"]}"' if kw["instance"] else ""
                out += [f'{p}<block localId="{i}" typeName="{kw["typ"]}"{inst}>', pos, f"{q}<inputVariables>"]
                for formal, conn, neg in kw["ins"]:
                    n = ' negated="true"' if neg else ""
                    out.append(f'{q}  <variable formalParameter="{formal}"{n}>')
                    out += self._cpin([conn], q + "    ")
                    out.append(f"{q}  </variable>")
                out += [f"{q}</inputVariables>", f"{q}<inOutVariables/>", f"{q}<outputVariables>"]
                for o in kw["outs"]:
                    out += [f'{q}  <variable formalParameter="{o}">', f"{q}    <connectionPointOut/>", f"{q}  </variable>"]
                out += [f"{q}</outputVariables>", f"{p}</block>"]
            elif kind == "leftPowerRail":
                out += [
                    f'{p}<leftPowerRail localId="{i}">',
                    pos,
                    f'{q}<connectionPointOut formalParameter=""/>',
                    f"{p}</leftPowerRail>",
                ]
            elif kind == "rightPowerRail":
                out += [f'{p}<rightPowerRail localId="{i}">', pos]
                out += self._cpin(kw["frm"], q)
                out += [f"{p}</rightPowerRail>"]
            elif kind == "contact":
                neg = "true" if kw["negated"] else "false"
                out += [f'{p}<contact localId="{i}" negated="{neg}" edge="none">', pos]
                out += self._cpin(kw["frm"], q)
                out += [f"{q}<connectionPointOut/>", f"{q}<variable>{kw['var']}</variable>", f"{p}</contact>"]
            elif kind == "coil":
                neg = "true" if kw["negated"] else "false"
                out += [f'{p}<coil localId="{i}" negated="{neg}" storage="{kw["storage"]}">', pos]
                out += self._cpin(kw["frm"], q)
                out += [f"{q}<connectionPointOut/>", f"{q}<variable>{kw['var']}</variable>", f"{p}</coil>"]
            elif kind == "step":
                init = "true" if kw["initial"] else "false"
                out += [f'{p}<step localId="{i}" name="{kw["name"]}" initialStep="{init}">', pos]
                if kw["frm"]:
                    out += self._cpin(kw["frm"], q)
                out += [f'{q}<connectionPointOut formalParameter=""/>', f"{p}</step>"]
            elif kind == "transition":
                out += [f'{p}<transition localId="{i}">', pos]
                out += self._cpin(kw["frm"], q)
                out += [
                    f"{q}<connectionPointOut/>",
                    f"{q}<condition>",
                    f'{q}  <inline name="c{i}">',
                    st_xml(kw["cond"], ind + 6),
                    f"{q}  </inline>",
                    f"{q}</condition>",
                    f"{p}</transition>",
                ]
            elif kind == "selectionDivergence":
                out += [f'{p}<selectionDivergence localId="{i}">', pos]
                out += self._cpin(kw["frm"], q)
                out += [f'{q}<connectionPointOut formalParameter=""/>'] * kw["n"]
                out += [f"{p}</selectionDivergence>"]
            elif kind == "jumpStep":
                out += [f'{p}<jumpStep localId="{i}" targetName="{kw["target"]}">', pos]
                out += self._cpin(kw["frm"], q)
                out += [f"{p}</jumpStep>"]
            elif kind == "actionBlock":
                out += [f'{p}<actionBlock localId="{i}">', pos]
                out += self._cpin(kw["frm"], q)
                for k, (qual, name) in enumerate(kw["acts"]):
                    out += [
                        f'{q}<action localId="{1000 + i * 10 + k}" qualifier="{qual}">',
                        f'{q}  <position x="0" y="0"/>',
                        f'{q}  <reference name="{name}"/>',
                        f"{q}</action>",
                    ]
                out += [f"{p}</actionBlock>"]
        return "\n".join(out)


def pou(name, locals_, lang, body, actions=None, ptype="program"):
    """lang: 'ST' (body = code str) or 'FBD'/'LD'/'SFC' (body = Graph). actions: list of (name, st code)."""
    return dict(name=name, locals=locals_, lang=lang, body=body, actions=actions or [], ptype=ptype)


def pou_xml(pu):
    p = " " * 6
    out = [f'{p}<pou name="{pu["name"]}" pouType="{pu["ptype"]}">', f"{p}  <interface>"]
    if pu["locals"]:
        out.append(f"{p}    <localVars>")
        out += [var_xml(v, 14) for v in pu["locals"]]
        out.append(f"{p}    </localVars>")
    out.append(f"{p}  </interface>")
    if pu["actions"]:
        out.append(f"{p}  <actions>")
        for an, code in pu["actions"]:
            out += [
                f'{p}    <action name="{an}">',
                f"{p}      <body>",
                st_xml(code, 16),
                f"{p}      </body>",
                f"{p}    </action>",
            ]
        out.append(f"{p}  </actions>")
    out.append(f"{p}  <body>")
    if pu["lang"] == "ST":
        out.append(st_xml(pu["body"], 10))
    else:
        out += [f"{p}    <{pu['lang']}>", pu["body"].xml(12), f"{p}    </{pu['lang']}>"]
    out += [f"{p}  </body>", f"{p}</pou>"]
    return "\n".join(out)


def project(name, version, pous, tasks, gvars, consts):
    """tasks: list of (name, interval, priority, [pou names])."""
    out = [HEAD.format(name=quoteattr(name), ver=quoteattr(str(version))).rstrip("\n")]
    out += ["  <types>", "    <dataTypes/>", "    <pous>"]
    out += [pou_xml(pu) for pu in pous]
    out += [
        "    </pous>",
        "  </types>",
        "  <instances>",
        "    <configurations>",
        '      <configuration name="Config0">',
        '        <resource name="Res0">',
    ]
    for tn, iv, pr, names in tasks:
        out.append(f'          <task name="{tn}" interval="{iv}" priority="{pr}">')
        for n in names:
            out.append(f'            <pouInstance name="i{n}" typeName="{n}"/>')
        out.append("          </task>")
    out.append("          <globalVars>")
    out += [var_xml(v, 12) for v in gvars]
    out.append("          </globalVars>")
    out.append('          <globalVars constant="true">')
    out += [var_xml(v, 12) for v in consts]
    out.append("          </globalVars>")
    out += ["        </resource>", "      </configuration>", "    </configurations>", "  </instances>", "</project>", ""]
    return "\n".join(out)


def write(path, text):
    import os

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
