"""Documents a commissioning engineer uses: I/O list, alarm list, interlock list of a version, and a checklist of the
changes between two versions. Every row comes from the parsed file; the optional model column is gated text.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .diff import Change, split
from .expr import pretty, variables
from .model import Project
from .severity import RANK, classify

__all__ = ["alarm_rows", "checklist_html", "checklist_markdown", "interlock_rows", "io_rows", "write_project_docs"]

TESTS = {
    "interlock_removed": "Confirm the removal is intended and signed off. Put {b} in its unsafe state: the output must now be able to run; decide whether that is acceptable.",
    "trip_removed": "Confirm the removal is intended and signed off. Force {b}: the equipment no longer stops on it; check what else protects it.",
    "contact_inverted": "Check the field contact (NO/NC) against the drawing. Toggle the signal and watch the output follow the new sense.",
    "setpoint_changed": "Confirm {a} with the process owner. Ramp the value through {a} and check the action.",
    "timer_changed": "Time the function at the new preset {a} with a stopwatch or a trend.",
    "parameter_changed": "Check the block behaves as specified with {a}.",
    "io_remapped": "Ring out the wire to {a}; update the I/O list and the panel drawing.",
    "io_added": "Ring out the new point; force it and check it reaches the logic.",
    "io_removed": "Check the field device is disconnected or reassigned; nothing should depend on it.",
    "alarm_removed": "Confirm the operator no longer needs this alarm; update the alarm list and the HMI.",
    "alarm_added": "Trigger the alarm and check text and priority on the HMI.",
    "alarm_changed": "Check priority and text on the HMI.",
    "tag_renamed": "Update HMI, SCADA and historian tags that use the old name.",
    "task_changed": "Check the scan time and any timing-dependent logic.",
    "pou_removed": "Confirm nothing called by this POU is still needed.",
    "step_removed": "Run the sequence through every path and check it never waits for the removed step.",
}


def io_rows(p: Project) -> list[dict[str, str]]:
    rows = []
    for v in sorted(p.all_variables(), key=lambda v: (v.address or "~", v.name)):
        if not v.is_io:
            continue
        direction = "input" if v.address and v.address.upper().startswith("%I") else "output"
        rows.append(
            {
                "address": v.address or "",
                "tag": v.name,
                "type": v.type,
                "direction": direction,
                "description": v.documentation,
                "path": v.path,
            }
        )
    return rows


def alarm_rows(p: Project) -> list[dict[str, str]]:
    cls = classify(p)
    rows = []
    drivers = {o.target: o for _, o in p.all_outs()}
    for v in p.all_variables():
        if v.name not in cls.alarms:
            continue
        o = drivers.get(v.name)
        rows.append(
            {
                "tag": v.name,
                "priority": v.alarm.priority if v.alarm else "unspecified",
                "message": v.alarm.message if v.alarm else "",
                "condition": " ; ".join(r.text() for r in o.rules) if o else "(not driven)",
                "path": v.path.replace("var:", "alarm:", 1),
            }
        )
    return sorted(rows, key=lambda r: ({"high": 0, "medium": 1, "low": 2}.get(r["priority"], 3), r["tag"]))


def interlock_rows(p: Project) -> list[dict[str, str]]:
    """Every protection-name term that holds an output off (permissive) or stops it (trip-sense)."""
    cls = classify(p)
    rows = []
    for _, o in p.all_outs():
        for r in o.rules:
            trip = r.kind == "reset" or cls.trip_sense(o.target)
            node = r.value if r.kind == "assign" else r.guard
            if node is None:
                continue
            for t in split(node, trip):
                if not cls.protection_term(t):
                    continue
                rows.append(
                    {
                        "target": o.target,
                        "condition": pretty(t),
                        "kind": "trips / stops" if trip else "must be TRUE to run",
                        "signals": ", ".join(sorted(variables(t))),
                        "path": o.path,
                    }
                )
    return rows


def _md_table(rows: list[dict[str, str]], cols: list[str]) -> str:
    if not rows:
        return "_none_\n"
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")).replace("|", "\\|") for c in cols) + " |")
    return "\n".join(out) + "\n"


CSS = """
@font-face{font-family:Geist;src:url(/static/geist.woff2) format("woff2");font-weight:100 900;font-display:swap}
@font-face{font-family:"Geist Mono";src:url(/static/geist-mono.woff2) format("woff2");font-weight:100 900;font-display:swap}
:root{--ink:#1b1f24;--ink-2:#454c55;--sub:#5b636d;--line:rgba(27,31,36,.12);--line-strong:rgba(27,31,36,.22);--soft:#f6f7f9;
--alarm:#b3261e;--alarm-ink:#8c1d18;--alarm-soft:#fdf0ef;--accent:#0b5cad;--mono:"Geist Mono",ui-monospace,SFMono-Regular,Consolas,monospace}
*{box-sizing:border-box}
body{font:15px/1.55 Geist,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:#fff;margin:0;
-webkit-font-smoothing:antialiased}
main{max-width:1180px;margin:0 auto;padding:2.2rem 1.5rem 3rem}
.eyebrow{font:600 12.5px/1.2 var(--mono);letter-spacing:.06em;text-transform:uppercase;color:#6b7480;margin:0 0 .5rem}
h1{font-size:clamp(22px,2.2vw + 12px,29px);line-height:1.18;letter-spacing:-.022em;font-weight:680;margin:0 0 .4rem}
h2{font-size:18.75px;letter-spacing:-.012em;font-weight:650;margin:2.2rem 0 .7rem;display:flex;align-items:baseline;gap:.6rem}
h2 small{font:500 13px var(--mono);color:var(--sub)}
.sub{color:var(--sub)}
.wrap{border:1px solid var(--line);border-radius:10px;overflow:hidden;box-shadow:0 4px 10px -2px rgba(16,18,27,.08),0 2px 4px -2px rgba(16,18,27,.05);
background:linear-gradient(180deg,#fff,#fcfcfd)}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:.6rem .75rem;text-align:left;vertical-align:top}
tbody tr:last-child td{border-bottom:0}
th{font:600 12px/1.2 var(--mono);letter-spacing:.05em;text-transform:uppercase;color:#4f5761;background:var(--soft);border-bottom-color:var(--line-strong)}
td{overflow-wrap:break-word}
tbody tr{transition:background-color 160ms cubic-bezier(.2,0,0,1)}tbody tr:hover{background:#fafbfc}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
code{font:12.5px/1.45 var(--mono);color:var(--ink-2);background:var(--soft);border:1px solid var(--line);padding:.05em .35em;border-radius:4px}
.sev{display:inline-flex;align-items:center;gap:.35rem;font:650 11px/1 var(--mono);letter-spacing:.05em;text-transform:uppercase;
padding:.34rem .5rem;border-radius:999px;border:1px solid transparent;white-space:nowrap}
.sev::before{content:"";width:7px;height:7px;border-radius:2px;background:currentColor}
.sev.critical{background:var(--alarm);color:#fff}.sev.critical::before{transform:rotate(45deg)}
.sev.high{background:var(--alarm-soft);color:var(--alarm-ink);border-color:rgba(179,38,30,.35)}
.sev.medium{background:#eef0f3;color:var(--ink-2)}.sev.medium::before{border-radius:50%}
.sev.low{background:#fff;color:var(--sub);border-color:var(--line-strong)}.sev.low::before{background:transparent;border:1.5px solid currentColor;border-radius:50%}
.box{width:16px;height:16px;border:1.5px solid var(--ink-2);display:inline-block;border-radius:3px;vertical-align:-3px}
.v-confirmed{font-weight:650;white-space:nowrap}.v-wrong{font-weight:650;color:var(--alarm-ink);white-space:nowrap}
td code{overflow-wrap:normal;word-break:normal;display:inline-block;max-width:100%}
.none{color:var(--sub);font-style:italic}
@media (max-width:720px){
main{padding:1.4rem 1rem 2rem}
table,tbody,tr,td{display:block;width:100%}thead{display:none}
tr{border-bottom:1px solid var(--line-strong);padding:.5rem 0}tbody tr:last-child{border-bottom:0}
td{border:0;padding:.3rem .9rem;display:grid;grid-template-columns:7.5rem minmax(0,1fr);gap:.6rem}
td::before{content:attr(data-label);font:600 11px/1.6 var(--mono);letter-spacing:.05em;text-transform:uppercase;color:#4f5761}
td[data-label=""]::before{content:none}td[data-label=""]{display:block}}
@media print{.wrap{box-shadow:none;border-color:#bbb}body{font-size:12px}main{padding:0}}
"""


def _path(p: str) -> str:
    """A path that may break after each separator, never inside a name."""
    return html.escape(p).replace("/", "/<wbr>").replace(",", ",<wbr>")


def _html_table(rows: list[dict[str, str]], cols: list[str], code: tuple[str, ...] = ("path",)) -> str:
    if not rows:
        return "<p class=none data-state=empty>None in this version.</p>"
    head = "".join(f"<th scope=col>{html.escape(c)}</th>" for c in cols)
    body = ""
    for r in rows:
        cells = ""
        for c in cols:
            v = html.escape(str(r.get(c, "")))
            lab = html.escape(c)
            cells += (
                f"<td data-label='{lab}'><code>{_path(str(r.get(c, '')))}</code></td>"
                if c in code
                else f"<td data-label='{lab}'>{v}</td>"
            )
        body += f"<tr>{cells}</tr>"
    return f"<div class=wrap><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def project_markdown(p: Project) -> str:
    return (
        f"# {p.name}, version {p.version}\n\nGenerated by plc-lens from the PLCopen XML file. Every row cites its path.\n\n"
        f"## I/O list\n\n{_md_table(io_rows(p), ['address', 'tag', 'type', 'direction', 'description', 'path'])}\n"
        f"## Alarm list\n\n{_md_table(alarm_rows(p), ['tag', 'priority', 'message', 'condition', 'path'])}\n"
        f"## Interlocks and trips\n\n{_md_table(interlock_rows(p), ['target', 'kind', 'condition', 'path'])}"
    )


def project_html(p: Project) -> str:
    io, al, il = io_rows(p), alarm_rows(p), interlock_rows(p)
    return (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(p.name)} v{html.escape(p.version)} · plc-lens</title><style>{CSS}</style></head><body><main>"
        f"<p class=eyebrow>Generated documentation · version {html.escape(p.version)}</p><h1>{html.escape(p.name)}</h1>"
        "<p class=sub>Built by plc-lens from the PLCopen XML file. Every row cites its path in the program.</p>"
        f"<h2>I/O list <small>{len(io)}</small></h2>{_html_table(io, ['address', 'tag', 'type', 'direction', 'description', 'path'])}"
        f"<h2>Alarm list <small>{len(al)}</small></h2>{_html_table(al, ['tag', 'priority', 'message', 'condition', 'path'])}"
        f"<h2>Interlocks and trips <small>{len(il)}</small></h2>{_html_table(il, ['target', 'kind', 'condition', 'path'])}"
        "</main></body></html>"
    )


def write_project_docs(p: Project, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{p.name}-v{p.version}"
    md, ht = out / f"{stem}.md", out / f"{stem}.html"
    md.write_text(project_markdown(p), encoding="utf-8", newline="\n")
    ht.write_text(project_html(p), encoding="utf-8", newline="\n")
    return [md, ht]


def test_step(c: Change) -> str:
    return TESTS.get(c.kind, "Review against the functional specification and test the affected function.").format(
        a=c.after, b=c.before
    )


def checklist_markdown(old: Project, new: Project, changes: list[Change], reviews: dict[str, dict[str, Any]]) -> str:
    lines = [
        f"# Change checklist: {new.name} v{old.version} -> v{new.version}",
        "",
        f"{len(changes)} changes, most severe first. Severity is decided by rules (docs/RULES.md), not by a model.",
        "Tick each line after the test on site; a line marked *wrong* goes back to the author of the change.",
        "",
    ]
    for i, c in enumerate(sorted(changes, key=lambda c: RANK[c.severity]), 1):
        rv = reviews.get(c.id, {})
        mark = {"confirmed": "x", "wrong": "!"}.get(str(rv.get("verdict")), " ")
        lines.append(f"- [{mark}] **{i}. {c.severity.upper()}** `{c.kind}` at `{c.path}`")
        lines.append(f"  - before: {c.before or '-'}; after: {c.after or '-'} ({c.reason})")
        lines.append(f"  - test: {test_step(c)}")
        if rv:
            lines.append(
                f"  - review: {rv.get('verdict')} by {rv.get('who') or 'reviewer'}{': ' + rv['note'] if rv.get('note') else ''}"
            )
    return "\n".join(lines) + "\n"


def checklist_html(old: Project, new: Project, changes: list[Change], reviews: dict[str, dict[str, Any]]) -> str:
    rows = ""
    done = 0
    for i, c in enumerate(sorted(changes, key=lambda c: RANK[c.severity]), 1):
        rv = reviews.get(c.id, {})
        verdict = str(rv.get("verdict", ""))
        done += bool(verdict)
        who = f"<br><span class=sub>{html.escape(str(rv.get('who') or 'reviewer'))}</span>" if verdict else ""
        rows += (
            f"<tr><td data-label=''><span class=box aria-hidden=true></span></td><td data-label='#'>{i}</td>"
            f"<td data-label='severity'><span class='sev {c.severity}'>{c.severity}</span></td>"
            f"<td data-label='change'><b>{html.escape(c.kind.replace('_', ' '))}</b><br><code>{_path(c.path)}</code></td>"
            f"<td data-label='before / after'>{html.escape(c.before or '-')} &rarr; {html.escape(c.after or '-')}"
            f"<br><span class=sub>{html.escape(c.reason)}</span></td>"
            f"<td data-label='test on site'>{html.escape(test_step(c))}</td>"
            f"<td data-label='review'><span class=v-{html.escape(verdict) or 'none'}>{html.escape(verdict) or '—'}</span>{who}</td></tr>"
        )
    table = (
        "<div class=wrap><table><thead><tr><th scope=col><span class=box aria-label=done></span></th><th scope=col>#</th>"
        "<th scope=col>severity</th><th scope=col>change</th><th scope=col>before / after</th><th scope=col>test on site</th>"
        f"<th scope=col>review</th></tr></thead><tbody>{rows}</tbody></table></div>"
        if changes
        else "<p class=none data-state=empty>No change that matters between these versions: nothing to test.</p>"
    )
    return (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'>"
        f"<title>Checklist {html.escape(new.name)} · plc-lens</title><style>{CSS}</style></head><body><main>"
        f"<p class=eyebrow>Commissioning checklist · v{html.escape(old.version)} &rarr; v{html.escape(new.version)}</p>"
        f"<h1>{html.escape(new.name)}</h1>"
        f"<p class=sub>{len(changes)} changes, most severe first; {done} reviewed by a person. "
        "Severity is decided by rules, not by a model. Tick each line after the test on site.</p>"
        f"{table}</main></body></html>"
    )
