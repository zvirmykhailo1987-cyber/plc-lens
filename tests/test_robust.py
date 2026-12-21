"""Hostile input is refused with a clear ParseError; random projects and random edits give the expected changes."""

from __future__ import annotations

import copy
import itertools
import keyword
from pathlib import Path

import pytest
from helpers import changes, kinds, load
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_parser_diff import BODY, base, body

from plclens.diff import diff
from plclens.parser import MAX_BYTES, MAX_DEPTH, ParseError, parse_bytes
from plclens.xmlgen import ProjectSpec

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "samples" / "pump_station" / "v1.xml").read_bytes()
NS = b'xmlns="http://www.plcopen.org/xml/tc6_0201"'

# --- hostile input ---------------------------------------------------------------------------------------------

HOSTILE = {
    "xxe file": b'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]><project '
    + NS
    + b'><contentHeader name="&x;" version="1"/></project>',
    "xxe network": b'<!DOCTYPE p [<!ENTITY x SYSTEM "http://127.0.0.1:9/">]><project ' + NS + b">&x;</project>",
    "billion laughs": b'<!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]><project ' + NS + b"><x>&c;</x></project>",
    "external dtd": b'<!DOCTYPE project SYSTEM "http://127.0.0.1:9/plc.dtd"><project ' + NS + b"/>",
    "parameter entity": b'<!DOCTYPE p [<!ENTITY % e SYSTEM "file:///etc/passwd"> %e;]><project ' + NS + b"/>",
    "empty": b"",
    "whitespace": b"   \n ",
    "not xml": b"\x00\x01\x02 binary",
    "truncated": SAMPLE[: len(SAMPLE) // 2],
    "wrong root": b"<root/>",
    "bad encoding": b'<?xml version="1.0" encoding="no-such-codec"?><project ' + NS + b"/>",
    "too deep": b"<project " + NS + b">" + b"<a>" * (MAX_DEPTH + 5) + b"</a>" * (MAX_DEPTH + 5) + b"</project>",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_input_is_a_parse_error(name: str) -> None:
    with pytest.raises(ParseError) as e:
        parse_bytes(HOSTILE[name], source=name)
    assert name in str(e.value)  # the message names the file


def test_oversized_input_is_refused() -> None:
    big = b"<project " + NS + b">" + b" " * (MAX_BYTES + 1) + b"</project>"
    with pytest.raises(ParseError, match="limit"):
        parse_bytes(big)


def test_strange_but_well_formed_structure_never_crashes() -> None:
    odd = [
        b"<project " + NS + b"><types><pous><pou/></pous></types></project>",
        b"<project " + NS + b'><types><pous><pou name="P" pouType="program"><body><LD><coil localId="x"/></LD>'
        b"</body></pou></pous></types></project>",
        b"<project " + NS + b'><types><pous><pou name="P"><body><SFC><transition><condition/></transition>'
        b"</SFC></body></pou></pous></types></project>",
        b"<project " + NS + b'><instances><configurations><configuration name="C"><resource name="R">'
        b"<task/></resource></configuration></configurations></instances></project>",
    ]
    for data in odd:
        try:
            p = parse_bytes(data)
        except ParseError:
            continue
        diff(p, p)


# --- fuzzing: any bytes, mutated samples ------------------------------------------------------------------------

FUZZ = settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])


@FUZZ
@given(st.binary(max_size=400))
def test_random_bytes_never_crash(data: bytes) -> None:
    try:
        parse_bytes(data)
    except ParseError:
        pass


@FUZZ
@given(st.integers(0, len(SAMPLE) - 1), st.integers(0, 200), st.binary(max_size=30))
def test_mutated_sample_parses_or_is_refused_and_diffs(at: int, cut: int, insert: bytes) -> None:
    mutated = SAMPLE[:at] + insert + SAMPLE[at + cut :]
    try:
        new = parse_bytes(mutated)
    except ParseError:
        return
    for c in diff(parse_bytes(SAMPLE), new):
        assert c.severity in ("critical", "high", "medium", "low") and c.path


ST_TOKENS = [
    "x",
    "y",
    "Motor",
    ":=",
    ";",
    "AND",
    "OR",
    "NOT",
    "(",
    ")",
    "IF",
    "THEN",
    "ELSE",
    "END_IF",
    "1",
    "2.5",
    "T#5s",
    ">",
    "<",
    "=",
    "TRUE",
    "CASE",
    "OF",
    ":",
    "END_CASE",
    "FOR",
    "TO",
    "DO",
    "END_FOR",
    "+",
]


@FUZZ
@given(st.lists(st.sampled_from(ST_TOKENS), max_size=40))
def test_random_st_never_crashes(tokens: list[str]) -> None:
    from helpers import st_project

    p = load(st_project(" ".join(tokens), [("Motor", "BOOL", {"address": "%QX0.0"})]))
    diff(p, p)
    assert diff(p, p) == []


# --- properties: random edits of a known project give exactly the expected changes ------------------------------

TERMS = ["Start", "EStop_OK", "NOT HiTrip"]


@given(st.permutations(TERMS))
def test_reordering_terms_is_no_change(order: list[str]) -> None:
    edited = BODY.replace("Start AND EStop_OK AND NOT HiTrip", " AND ".join(order))
    assert changes(base(), body(edited)) == []


@given(st.sampled_from([s for n in (1, 2) for s in itertools.combinations(["EStop_OK", "NOT HiTrip"], n)]))
def test_removing_protection_terms(removed: tuple[str, ...]) -> None:
    kept = [t for t in TERMS if t not in removed]
    got = kinds(changes(base(), body(BODY.replace("Start AND EStop_OK AND NOT HiTrip", " AND ".join(kept)))))
    want = {("interlock_removed", f"pou:Main/out:Motor/term:{t.removeprefix('NOT ')}", "critical") for t in removed}
    assert got == want


@given(st.floats(50, 150, allow_nan=False).map(lambda v: round(v, 1)).filter(lambda v: v != 90.0))
def test_trip_setpoint_direction(value: float) -> None:
    def edit(p: ProjectSpec) -> None:
        p.gvar("HiSP").initial = f"{value}"

    got = kinds(changes(base(), edit))
    assert got == {("setpoint_changed", "var:HiSP", "critical" if value > 90 else "high")}


@given(st.floats(0, 100, allow_nan=False).map(lambda v: round(v, 1)).filter(lambda v: v != 40.0))
def test_process_setpoint_is_medium(value: float) -> None:
    def edit(p: ProjectSpec) -> None:
        p.gvar("FillSP").initial = f"{value}"

    assert kinds(changes(base(), edit)) == {("setpoint_changed", "var:FillSP", "medium")}


NAME = st.from_regex(r"\A[A-Z][a-z]{2,7}_[A-Z][a-z]{1,5}\Z").filter(
    lambda n: n.lower() not in {"estop_ok", "hi_trip"} and not keyword.iskeyword(n)
)


@given(NAME)
def test_rename_with_same_address(name: str) -> None:
    def edit(p: ProjectSpec) -> None:
        p.gvar("Level").name = name
        p.find("Main").body = ("ST", BODY.replace("Level", name))

    assert kinds(changes(base(), edit)) == {("tag_renamed", f"var:{name}", "low")}


@given(st.integers(2, 7))
def test_remapped_output(bit: int) -> None:
    def edit(p: ProjectSpec) -> None:
        p.gvar("Valve").address = f"%QX0.{bit}"

    assert kinds(changes(base(), edit)) == {("io_remapped", "var:Valve", "high")}


def test_diff_is_symmetric_in_count() -> None:
    a = base()
    b = copy.deepcopy(a)
    b.version = "2"
    b.find("Main").body = ("ST", BODY.replace("Start AND EStop_OK AND NOT HiTrip", "Start AND NOT HiTrip"))
    assert len(diff(load(a), load(b))) == len(diff(load(b), load(a)))
