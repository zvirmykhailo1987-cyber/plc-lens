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
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1f2328;background:#fff;margin:2rem auto;max-width:1100px;padding:0 1rem}
h1{font-size:1.5rem;margin:0 0 .25rem}h2{font-size:1.1rem;margin:2rem 0 .5rem;border-bottom:1px solid #d0d7de;padding-bottom:.25rem}
.sub{color:#59636e}table{border-collapse:collapse;width:100%;font-size:14px}th,td{border-bottom:1px solid #e5e8eb;padding:.4rem .5rem;text-align:left;vertical-align:top}
th{background:#f6f8fa;font-weight:600}code{font:13px ui-monospace,SFMono-Regular,Consolas,monospace;color:#0b5cad}
.sev{display:inline-block;padding:0 .45rem;border-radius:3px;font-size:12px;font-weight:600;text-transform:uppercase;color:#fff}
.critical{background:#b3261e}.high{background:#c2410c}.medium{background:#6b7280}.low{background:#9ca3af}
.box{width:1rem;height:1rem;border:1.5px solid #59636e;display:inline-block;border-radius:2px}
"""


def _html_table(rows: list[dict[str, str]], cols: list[str], code: tuple[str, ...] = ("path",)) -> str:
    if not rows:
        return "<p class=sub>none</p>"
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = ""
    for r in rows:
        cells = ""
        for c in cols:
            v = html.escape(str(r.get(c, "")))
            cells += f"<td><code>{v}</code></td>" if c in code else f"<td>{v}</td>"
        body += f"<tr>{cells}</tr>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def project_markdown(p: Project) -> str:
    return (
        f"# {p.name}, version {p.version}\n\nGenerated by plc-lens from the PLCopen XML file. Every row cites its path.\n\n"
        f"## I/O list\n\n{_md_table(io_rows(p), ['address', 'tag', 'type', 'direction', 'description', 'path'])}\n"
        f"## Alarm list\n\n{_md_table(alarm_rows(p), ['tag', 'priority', 'message', 'condition', 'path'])}\n"
        f"## Interlocks and trips\n\n{_md_table(interlock_rows(p), ['target', 'kind', 'condition', 'path'])}"
    )


def project_html(p: Project) -> str:
    return (
        f"<!doctype html><html lang=en><meta charset=utf-8><title>{html.escape(p.name)} v{html.escape(p.version)}</title>"
        f"<style>{CSS}</style><h1>{html.escape(p.name)}, version {html.escape(p.version)}</h1>"
        "<p class=sub>Generated by plc-lens from the PLCopen XML file. Every row cites its path.</p>"
        f"<h2>I/O list</h2>{_html_table(io_rows(p), ['address', 'tag', 'type', 'direction', 'description', 'path'])}"
        f"<h2>Alarm list</h2>{_html_table(alarm_rows(p), ['tag', 'priority', 'message', 'condition', 'path'])}"
        f"<h2>Interlocks and trips</h2>{_html_table(interlock_rows(p), ['target', 'kind', 'condition', 'path'])}</html>"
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
    for i, c in enumerate(sorted(changes, key=lambda c: RANK[c.severity]), 1):
        rv = reviews.get(c.id, {})
        rows += (
            f"<tr><td><span class=box></span></td><td>{i}</td><td><span class='sev {c.severity}'>{c.severity}</span></td>"
            f"<td><b>{html.escape(c.kind)}</b><br><code>{html.escape(c.path)}</code></td>"
            f"<td>{html.escape(c.before or '-')} &rarr; {html.escape(c.after or '-')}<br><span class=sub>{html.escape(c.reason)}</span></td>"
            f"<td>{html.escape(test_step(c))}</td><td>{html.escape(str(rv.get('verdict', '')))}</td></tr>"
        )
    return (
        f"<!doctype html><html lang=en><meta charset=utf-8><title>Checklist {html.escape(new.name)}</title><style>{CSS}</style>"
        f"<h1>Change checklist: {html.escape(new.name)} v{html.escape(old.version)} &rarr; v{html.escape(new.version)}</h1>"
        f"<p class=sub>{len(changes)} changes, most severe first. Severity is decided by rules, not by a model.</p>"
        "<table><thead><tr><th></th><th>#</th><th>severity</th><th>change</th><th>before &rarr; after</th><th>test on site</th>"
        f"<th>review</th></tr></thead><tbody>{rows}</tbody></table></html>"
    )
