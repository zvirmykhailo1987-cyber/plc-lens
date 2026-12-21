"""Rule decisions R1, R2, R8 (docs/DECISIONS.md)."""

from __future__ import annotations

import copy

from helpers import changes, kinds, load, st_project

from plclens.diff import diff
from plclens.xmlgen import ProjectSpec, SfcSpec

G = [
    ("Temp_PV", "REAL", {"address": "%ID0"}),
    ("HiLimitSP", "REAL", {"initial": "95.0"}),
    ("ResetPB", "BOOL", {"address": "%IX0.0"}),
    ("HiLimit_Trip", "BOOL", {}),
]
LATCH = """
IF Temp_PV > HiLimitSP THEN HiLimit_Trip := TRUE; END_IF;
IF ResetPB AND Temp_PV < HiLimitSP - 10.0 THEN HiLimit_Trip := FALSE; END_IF;
"""


def sp(value: str):  # type: ignore[no-untyped-def]
    def edit(p: ProjectSpec) -> None:
        p.gvar("HiLimitSP").initial = value

    return edit


def test_r1_raising_a_latched_high_limit_is_critical() -> None:
    assert kinds(changes(st_project(LATCH, G), sp("98.0"))) == {("setpoint_changed", "var:HiLimitSP", "critical")}
    assert kinds(changes(st_project(LATCH, G), sp("92.0"))) == {("setpoint_changed", "var:HiLimitSP", "high")}


def test_r2_purge_timer_is_protection_related() -> None:
    p0 = st_project("T_Purge(IN := Fan_On, PT := T#30s);\nT_Mix(IN := Mixing, PT := T#30s);\n")
    p0.find("Main").var("localVars", "T_Purge", "TON").var("localVars", "T_Mix", "TON")

    def e(p: ProjectSpec) -> None:
        p.find("Main").body = ("ST", "T_Purge(IN := Fan_On, PT := T#20s);\nT_Mix(IN := Mixing, PT := T#20s);\n")

    got = kinds(changes(p0, e))
    assert ("timer_changed", "pou:Main/timer:T_Purge", "high") in got
    assert ("timer_changed", "pou:Main/timer:T_Mix", "medium") in got


def sfc(transitions: list[tuple[str, str, str]]) -> ProjectSpec:
    p = ProjectSpec("S", "1")
    p.g("Start", "BOOL", address="%IX0.0").g("Door_Closed", "BOOL", address="%IX0.1").g("Abort", "BOOL", address="%IX0.2")
    pou = p.pou("Seq")
    pou.body = ("SFC", SfcSpec(steps=[("Idle", True), ("Run", False)], transitions=transitions))
    p.tasks.append(("Task", "T#10ms", "1", ["Seq"]))
    return p


def test_r8_transitions_between_existing_steps() -> None:
    a = sfc([("Idle", "Run", "Start AND Door_Closed"), ("Run", "Idle", "Abort")])
    b = copy.deepcopy(a)
    b.version = "2"
    b.find("Seq").body = ("SFC", SfcSpec(steps=[("Idle", True), ("Run", False)], transitions=[("Run", "Idle", "Abort")]))
    removed = diff(load(a), load(b))
    assert [(c.kind, c.severity) for c in removed] == [("transition_removed", "critical")]
    added = diff(load(b), load(a))
    assert [(c.kind, c.severity) for c in added] == [("transition_added", "medium")]
    c = sfc([("Idle", "Run", "Start"), ("Run", "Idle", "Abort"), ("Run", "Idle", "Start")])
    d = sfc([("Idle", "Run", "Start"), ("Run", "Idle", "Abort")])
    assert [(x.kind, x.severity) for x in diff(load(c), load(d))] == [("transition_removed", "high")]
