from __future__ import annotations

import copy
from collections.abc import Callable

from plclens.diff import Change, diff
from plclens.model import Project
from plclens.parser import parse_bytes
from plclens.xmlgen import ProjectSpec


def st_project(body: str, globals_: list[tuple[str, str, dict[str, object]]] | None = None, version: str = "1") -> ProjectSpec:
    p = ProjectSpec("T", version)
    for name, type_, kw in globals_ or []:
        p.g(name, type_, **kw)  # type: ignore[arg-type]
    pou = p.pou("Main")
    pou.body = ("ST", body)
    p.tasks.append(("Task", "T#10ms", "1", ["Main"]))
    return p


def load(spec: ProjectSpec) -> Project:
    return parse_bytes(spec.to_xml())


def changes(old: ProjectSpec, edit: Callable[[ProjectSpec], None]) -> list[Change]:
    new = copy.deepcopy(old)
    new.version = "2"
    edit(new)
    return diff(load(old), load(new))


def kinds(cs: list[Change]) -> set[tuple[str, str, str]]:
    return {(c.kind, c.path, c.severity) for c in cs}
