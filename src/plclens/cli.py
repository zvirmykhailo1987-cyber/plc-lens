"""Command line: parse, diff, docs, checklist, explain, web."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _project(path: str):  # type: ignore[no-untyped-def]
    from .parser import parse_file

    return parse_file(path)


def cmd_parse(a: argparse.Namespace) -> int:
    p = _project(a.file)
    print(f"{p.name} version {p.version}")
    for k, v in p.elements().items():
        print(f"{k}\t{v}")
    for w in p.warnings:
        print(f"WARNING\t{w}", file=sys.stderr)
    return 1 if p.warnings and a.strict else 0


def cmd_diff(a: argparse.Namespace) -> int:
    from .diff import diff

    changes = diff(_project(a.old), _project(a.new))
    if a.json:
        print(json.dumps([c.to_dict() for c in changes], indent=2, ensure_ascii=False))
        return 0
    for c in changes:
        print(f"{c.severity:8} {c.kind:18} {c.path}\n         {c.before or '-'}  ->  {c.after or '-'}\n         {c.reason}")
    return 0


def cmd_docs(a: argparse.Namespace) -> int:
    from .docs import write_project_docs

    for f in write_project_docs(_project(a.file), Path(a.out)):
        print(f"wrote {f}")
    return 0


def cmd_checklist(a: argparse.Namespace) -> int:
    from .diff import diff
    from .docs import checklist_html, checklist_markdown

    old, new = _project(a.old), _project(a.new)
    changes = diff(old, new)
    text = checklist_html(old, new, changes, {}) if a.html else checklist_markdown(old, new, changes, {})
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {a.out}")
    else:
        print(text)
    return 0


def cmd_explain(a: argparse.Namespace) -> int:
    from .diff import diff
    from .llm import client_from_name, explain_changes, explain_pou

    client = client_from_name(a.model)
    if a.new:
        old, new = _project(a.file), _project(a.new)
        result = explain_changes(client, new, diff(old, new), old=old)
        print(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
    else:
        p = _project(a.file)
        for pou in p.pous:
            print(json.dumps(explain_pou(client, p, pou).model_dump(), indent=2, ensure_ascii=False))
    return 0


def cmd_web(a: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("plclens.web:app", host=a.host, port=a.port, reload=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plc-lens", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse", help="list every element of a PLCopen XML file with its path")
    p.add_argument("file")
    p.add_argument("--strict", action="store_true", help="exit 1 when the parser left warnings")
    p.set_defaults(fn=cmd_parse)
    d = sub.add_parser("diff", help="changes between two versions, most severe first")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_diff)
    dc = sub.add_parser("docs", help="I/O, alarm and interlock lists of one version (Markdown and HTML)")
    dc.add_argument("file")
    dc.add_argument("--out", required=True)
    dc.set_defaults(fn=cmd_docs)
    c = sub.add_parser("checklist", help="commissioning checklist for the changes between two versions")
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--out")
    c.add_argument("--html", action="store_true")
    c.set_defaults(fn=cmd_checklist)
    e = sub.add_parser("explain", help="plain-language explanation with citations (a POU per call, or the changes)")
    e.add_argument("file")
    e.add_argument("new", nargs="?")
    e.add_argument("--model", default="template", help="template (no model), ollama/<model>, anthropic/<model> (paid)")
    e.set_defaults(fn=cmd_explain)
    w = sub.add_parser("web", help="the review console")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8077)
    w.set_defaults(fn=cmd_web)
    a = ap.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    raise SystemExit(main())
