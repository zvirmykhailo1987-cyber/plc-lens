from pathlib import Path

import pytest
from helpers import changes, kinds, load, st_project

from plclens.diff import diff
from plclens.parser import ParseError, parse_bytes, parse_file
from plclens.xmlgen import C, Coil, Fbd, P, ProjectSpec, S, SfcSpec

ROOT = Path(__file__).resolve().parents[1]


def test_samples_parse_without_warnings() -> None:
    files = sorted((ROOT / "samples").glob("*/*.xml"))
    assert len(files) == 15
    for f in files:
        assert parse_file(f).warnings == [], f


def test_ld_series_parallel_and_set_reset() -> None:
    p = ProjectSpec("L", "1")
    pou = p.pou("M")
    pou.body = (
        "LD",
        [
            Coil(S(P(C("Start"), C("Run")), C("Stop", negated=True)), "Run"),
            Coil(S(C("Trip")), "Latch", storage="set"),
            Coil(S(C("Reset")), "Latch", storage="reset"),
            Coil(S(C("A", edge="rising")), "Pulse", negated=True),
        ],
    )
    pr = load(p)
    outs = {o.target: o for o in pr.pous["M"].outs.values()}
    assert outs["Run"].rules[0].text() == ":= NOT Stop AND (Run OR Start)"
    assert [r.kind for r in outs["Latch"].rules] == ["set", "reset"]
    assert outs["Pulse"].rules[0].text() == ":= NOT R_EDGE(A)"


def test_fbd_blocks_and_timer() -> None:
    p = ProjectSpec("F", "1")
    pou = p.pou("M")
    pou.var("localVars", "T1", "TON")
    pou.body = (
        "FBD",
        [Fbd("Out", ("TON", "T1", ("AND", "a", ("GE", "x", "10.0")), "T#3s")), Fbd("N", ("NOT", "a"), negated=True)],
    )
    pr = load(p)
    m = pr.pous["M"]
    assert m.outs["pou:M/out:Out"].rules[0].text() == ":= T1.Q"
    assert m.outs["pou:M/out:T1.IN"].rules[0].text() == ":= a AND x >= 10"
    assert m.timers["pou:M/timer:T1"].preset == "T#3000ms"
    assert m.outs["pou:M/out:N"].rules[0].text() == ":= a"


def test_sfc_paths() -> None:
    p = ProjectSpec("S", "1")
    pou = p.pou("Seq")
    pou.body = (
        "SFC",
        SfcSpec(
            steps=[("Idle", True), ("Fill", False), ("Drain", False)],
            transitions=[
                ("Idle", "Fill", "Start"),
                ("Idle", "Drain", "DrainCmd"),
                ("Fill", "Idle", "Full"),
                ("Drain", "Idle", "Empty"),
            ],
            action_blocks={"Fill": [("N", "A_Fill")]},
        ),
    )
    pou.actions = {"A_Fill": "Valve := TRUE;"}
    pr = load(p)
    s = pr.pous["Seq"]
    assert set(s.steps) == {"pou:Seq/step:Idle", "pou:Seq/step:Fill", "pou:Seq/step:Drain"}
    assert "pou:Seq/transition:Idle->Drain" in s.outs
    assert "pou:Seq/transition:Fill->Idle" in s.outs
    assert s.steps["pou:Seq/step:Fill"].actions == ["N A_Fill"]
    assert "pou:Seq/action:A_Fill/out:Valve" in s.outs


def test_not_plcopen_and_bad_xml() -> None:
    with pytest.raises(ParseError):
        parse_bytes(b"<root/>")
    with pytest.raises(ParseError):
        parse_bytes(b"<project><unclosed></project>")


def test_xxe_is_not_resolved() -> None:
    evil = b"""<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]>
    <project xmlns="http://www.plcopen.org/xml/tc6_0201"><contentHeader name="&x;" version="1"/></project>"""
    try:
        pr = parse_bytes(evil)
    except ParseError:
        return  # refused outright: fine
    assert "root" not in pr.name


def test_st_error_becomes_warning_and_text() -> None:
    pr = load(st_project("x := ;"))
    assert pr.warnings and pr.pous["Main"].unparsed


G = [
    ("EStop_OK", "BOOL", {"address": "%IX0.0"}),
    ("Start", "BOOL", {"address": "%IX0.1"}),
    ("Motor", "BOOL", {"address": "%QX0.0"}),
    ("Level", "REAL", {"address": "%ID0"}),
    ("HiTrip", "BOOL", {}),
    ("HiSP", "REAL", {"initial": "90.0"}),
    ("FillSP", "REAL", {"initial": "40.0"}),
    ("Valve", "BOOL", {"address": "%QX0.1"}),
]
BODY = """
HiTrip := Level > HiSP;
Motor := Start AND EStop_OK AND NOT HiTrip;
IF Level < FillSP THEN Valve := TRUE; END_IF;
IF HiTrip OR NOT EStop_OK THEN Valve := FALSE; END_IF;
"""


def base() -> ProjectSpec:
    return st_project(BODY, G)


def body(new: str):  # type: ignore[no-untyped-def]
    def edit(p: ProjectSpec) -> None:
        p.find("Main").body = ("ST", new)

    return edit


def test_no_change_no_report() -> None:
    assert changes(base(), lambda p: None) == []


def test_reordering_is_not_a_change() -> None:
    assert changes(base(), body(BODY.replace("Start AND EStop_OK", "EStop_OK AND Start"))) == []


def test_interlock_removed_critical() -> None:
    cs = changes(base(), body(BODY.replace("Start AND EStop_OK AND", "Start AND")))
    assert kinds(cs) == {("interlock_removed", "pou:Main/out:Motor/term:EStop_OK", "critical")}


def test_interlock_removed_high_when_not_protection() -> None:
    cs = changes(base(), body(BODY.replace("Start AND EStop_OK", "EStop_OK")))
    assert kinds(cs) == {("interlock_removed", "pou:Main/out:Motor/term:Start", "high")}


def test_contact_inverted() -> None:
    cs = changes(base(), body(BODY.replace("NOT HiTrip;", "HiTrip;")))
    assert kinds(cs) == {("contact_inverted", "pou:Main/out:Motor/term:HiTrip", "critical")}


def test_trip_removed_from_reset() -> None:
    cs = changes(base(), body(BODY.replace("HiTrip OR NOT EStop_OK", "NOT EStop_OK")))
    assert kinds(cs) == {("trip_removed", "pou:Main/out:Valve/term:HiTrip", "critical")}


def test_setpoint_var_loosened_critical_tightened_high_process_medium() -> None:
    def setv(name: str, v: str):  # type: ignore[no-untyped-def]
        def e(p: ProjectSpec) -> None:
            p.gvar(name).initial = v

        return e

    assert kinds(changes(base(), setv("HiSP", "95.0"))) == {("setpoint_changed", "var:HiSP", "critical")}
    assert kinds(changes(base(), setv("HiSP", "85.0"))) == {("setpoint_changed", "var:HiSP", "high")}
    assert kinds(changes(base(), setv("FillSP", "45.0"))) == {("setpoint_changed", "var:FillSP", "medium")}
    assert changes(base(), setv("HiSP", "90")) == []


def test_literal_setpoint_in_term() -> None:
    cs = changes(
        base(),
        body(
            BODY.replace("Level > HiSP", "Level > HiSP + 5.0").replace("HiTrip := Level > HiSP;", "HiTrip := Level > HiSP + 2.0;")
        ),
    )
    assert {c.kind for c in cs} == {"logic_changed"}
    b2 = BODY.replace("HiTrip := Level > HiSP;", "HiTrip := Level > 90.0;")
    cs = changes(st_project(b2, G), body(b2.replace("> 90.0", "> 92.0")))
    assert kinds(cs) == {("setpoint_changed", "pou:Main/out:HiTrip/term:Level", "critical")}


def test_logic_rewrite_is_one_change() -> None:
    cs = changes(base(), body(BODY.replace("HiTrip := Level > HiSP;", "HiTrip := Start XOR Valve;")))
    assert [c.kind for c in cs] == ["logic_changed"]


def test_rename_with_address_is_only_a_rename() -> None:
    def e(p: ProjectSpec) -> None:
        p.gvar("Start").name = "Start_PB"
        p.find("Main").body = ("ST", BODY.replace("Start AND", "Start_PB AND"))

    assert kinds(changes(base(), e)) == {("tag_renamed", "var:Start_PB", "low")}


def test_io_and_alarm_changes() -> None:
    def e(p: ProjectSpec) -> None:
        p.gvar("Motor").address = "%QX0.5"
        p.g("Alm_Hi", "BOOL", alarm=("high", "Level high"))
        p.globals = [g for g in p.globals if g.name != "Valve"]
        p.g("Spare", "BOOL", address="%IX0.7")

    got = kinds(changes(base(), e))
    assert ("io_remapped", "var:Motor", "high") in got
    assert ("alarm_added", "alarm:Alm_Hi", "low") in got
    assert ("io_removed", "var:Valve", "high") in got
    assert ("io_added", "var:Spare", "low") in got
    # the out of the removed I/O variable is not reported again
    assert not any(k == "output_removed" for k, _, _ in got)


def test_alarm_priority() -> None:
    p0 = st_project("x := a;", [("Alm_A", "BOOL", {"alarm": ("high", "A")})])

    def lower(p: ProjectSpec) -> None:
        p.gvar("Alm_A").alarm = ("low", "A")

    def raise_(p: ProjectSpec) -> None:
        p.gvar("Alm_A").alarm = ("high", "A text")

    assert kinds(changes(p0, lower)) == {("alarm_changed", "alarm:Alm_A", "medium")}
    assert kinds(changes(p0, raise_)) == {("alarm_changed", "alarm:Alm_A", "low")}


def test_timer_and_task_and_pou() -> None:
    p0 = st_project("T_DryRun(IN := a, PT := T#5s);\nT_Mix(IN := b, PT := T#2s);\n")
    p0.find("Main").var("localVars", "T_DryRun", "TON").var("localVars", "T_Mix", "TON")

    def e(p: ProjectSpec) -> None:
        p.find("Main").body = ("ST", "T_DryRun(IN := a, PT := T#6s);\nT_Mix(IN := b, PT := T#3s);\n")
        p.tasks[0] = ("Task", "T#20ms", "1", ["Main"])
        q = p.pou("Extra")
        q.body = ("ST", "z := TRUE;")

    got = kinds(changes(p0, e))
    assert ("timer_changed", "pou:Main/timer:T_DryRun", "high") in got
    assert ("timer_changed", "pou:Main/timer:T_Mix", "medium") in got
    assert ("task_changed", "task:Task", "medium") in got
    assert ("pou_added", "pou:Extra", "medium") in got


def test_samples_pairs_reach_their_labels() -> None:
    a = parse_file(ROOT / "samples/pump_station/v1.xml")
    b = parse_file(ROOT / "samples/pump_station/v5.xml")
    cs = diff(a, b)
    assert sum(c.severity == "critical" for c in cs) == 2
    assert cs[0].severity == "critical"
