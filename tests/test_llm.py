"""The model layer without a model: schemas, the repair loop, cassettes, the citation gate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from plclens import llm
from plclens.diff import diff
from plclens.faithful import check
from plclens.llm import (
    MAX_REPAIRS,
    CallStats,
    Cassette,
    ChangeExplanations,
    PouExplanation,
    ReplayMissing,
    TemplateClient,
    ask,
    client_from_name,
    explain_changes,
    explain_io,
    explain_pou,
    gate_claim,
    strict_schema,
    with_enums,
)
from plclens.parser import parse_file

ROOT = Path(__file__).resolve().parents[1]


def sample(project: str, v: str):  # type: ignore[no-untyped-def]
    return parse_file(ROOT / "samples" / project / f"{v}.xml")


class Fake:
    """Answers from a queue; records what it was asked."""

    name = "fake/model"

    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.asked: list[dict[str, Any]] = []

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:
        self.asked.append({"user": user, "schema": schema, "history": history})
        a = self.answers.pop(0)
        return a if isinstance(a, str) else json.dumps(a)


def test_strict_schema_closes_every_object() -> None:
    s = strict_schema(ChangeExplanations)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False
                assert set(node.get("required", [])) == set(node.get("properties", {}))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(s)
    assert "$defs" in s or "definitions" in s or "properties" in s


def test_with_enums_constrains_cites() -> None:
    s = with_enums(strict_schema(PouExplanation), {("Claim", "cites"): ["var:A", "var:B"]})
    assert "var:A" in json.dumps(s)


def test_ask_repairs_a_bad_answer() -> None:
    f = Fake(["not json", {"claims": [{"text": "A runs", "cites": ["var:A"]}]}])
    stats = CallStats()
    ans, _hist = ask(f, "sys", "user", PouExplanation, stats)
    assert isinstance(ans, PouExplanation)
    assert (stats.attempts, stats.repairs, stats.failed) == (2, 1, False)
    assert "does not match the schema" in f.asked[1]["history"][-1]["content"]


def test_ask_gives_up_after_the_repairs() -> None:
    f = Fake(["{}"] * (MAX_REPAIRS + 1))
    stats = CallStats()
    ans, _ = ask(f, "sys", "user", PouExplanation, stats)
    assert ans is None
    assert stats.failed and stats.attempts == MAX_REPAIRS + 1


def test_cassette_records_then_replays(tmp_path: Path) -> None:
    f = Fake(["first"])
    c = Cassette(f, folder=tmp_path, replay_only=False)
    assert c.complete("s", "u", {}, []) == "first"
    assert len(list(tmp_path.glob("*.json"))) == 1
    c2 = Cassette(Fake([]), folder=tmp_path, replay_only=True)
    c2.name = f.name
    assert c2.complete("s", "u", {}, []) == "first"
    assert c2.replayed == 1
    with pytest.raises(ReplayMissing):
        c2.complete("s", "other", {}, [])


def test_replay_only_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLCLENS_REPLAY_ONLY", "1")
    with pytest.raises(ReplayMissing):
        Cassette(Fake(["x"]), folder=tmp_path).complete("s", "u", {}, [])


def test_client_from_name() -> None:
    assert isinstance(client_from_name("template"), TemplateClient)
    assert client_from_name("ollama/m").name == "ollama/m"
    assert client_from_name("anthropic/m").name == "anthropic/m"
    with pytest.raises(ValueError):
        client_from_name("gpt")
    with pytest.raises(NotImplementedError):
        TemplateClient().complete("s", "u", {}, [])


FACTS = {
    "pou:P/out:Motor": "Motor := Start AND EStop_OK AND NOT Fault",
    "var:LevelSP": "LevelSP REAL := 85 (start level)",
    "var:Start": "Start BOOL at %IX0.1",
}
KNOWN = {"Motor", "Start", "EStop_OK", "Fault", "LevelSP", "Other_Tag"}


@pytest.mark.parametrize(
    ("text", "cites", "why"),
    [
        ("Motor runs when Start is pressed", ["pou:P/out:Motor"], None),
        ("Motor runs", ["pou:P/out:Nope"], "does not exist"),
        ("See pou:P/out:Motor", ["pou:P/out:Motor"], "copies paths"),
        ("Motor needs Other_Tag", ["pou:P/out:Motor"], "not in what it cites"),
        ("Motor needs Pump_Ready", ["pou:P/out:Motor"], "not a tag of this project"),
        ("The start level is 90", ["var:LevelSP"], "states 90"),
        ("The start level is 85", ["var:LevelSP"], None),
        ("Start is wired at %IX0.2", ["var:Start"], "address"),
        ("Start is wired at %IX0.1", ["var:Start"], None),
    ],
)
def test_gate(text: str, cites: list[str], why: str | None) -> None:
    got = gate_claim(text, cites, FACTS, KNOWN)
    if why is None:
        assert got is None
    else:
        assert got is not None and why in got


def test_gate_polarity() -> None:
    pol = {"pou:P/out:Motor": {"Fault": {"-"}, "EStop_OK": {"+"}}}
    # conservative by design: a claim is checked against the sense each tag has in the cited logic
    assert gate_claim("Motor runs when Fault is FALSE", ["pou:P/out:Motor"], FACTS, KNOWN, pol) is None
    why = gate_claim("Motor runs when Fault is TRUE", ["pou:P/out:Motor"], FACTS, KNOWN, pol)
    assert why is not None and "NOT Fault" in why
    why2 = gate_claim("Motor runs when EStop_OK is FALSE", ["pou:P/out:Motor"], FACTS, KNOWN, pol)
    assert why2 is not None and "EStop_OK" in why2


@pytest.mark.parametrize(
    ("project", "old", "new"), [("pump_station", "v1", "v5"), ("conveyor", "v1", "v5"), ("tank_level", "v1", "v5")]
)
def test_template_notes_pass_the_gate_and_are_faithful(project: str, old: str, new: str) -> None:
    o, n = sample(project, old), sample(project, new)
    changes = diff(o, n)
    g = explain_changes(TemplateClient(), n, changes, old=o)
    assert not g.dropped, g.dropped
    by_id = {c.id: c for c in changes}
    assert {k["change"] for k in g.kept} == set(by_id)
    for k in g.kept:
        ok, why = check(by_id[k["change"]], k["text"])
        assert ok, (k, why)


def test_model_notes_map_ids_and_repair_citations() -> None:
    from plclens.faithful import subject

    o, n = sample("pump_station", "v2"), sample("pump_station", "v3")
    changes = diff(o, n)
    first = changes[0]
    name = subject(first)[0]
    facts = llm.change_facts(first, n, o)
    assert f"Exact names: {name}" in facts[first.path]
    bad = {"notes": [{"change": "C1", "names": [name], "text": f"{name} was changed", "cites": ["C1"]}]}
    good = {
        "notes": [
            {"change": "C1", "names": [name], "text": f"{name} changed.", "cites": [first.path]},
            {"change": "C9", "names": [name], "text": "zzz", "cites": [first.path]},
        ]
    }
    f = Fake([bad, good])
    g = explain_changes(f, n, changes, old=o)
    assert len(f.asked) == 2
    assert "not paths of the facts" in f.asked[1]["history"][-1]["content"]
    assert name in json.dumps(f.asked[0]["schema"])  # the names enum
    assert any(k.get("change") == first.id for k in g.kept)
    assert any("not one of the changes" in d["why"] for d in g.dropped)


def test_exact_name_comes_from_the_checked_field() -> None:
    from plclens.faithful import subject

    o, n = sample("pump_station", "v2"), sample("pump_station", "v3")
    changes = diff(o, n)
    first = changes[0]
    name = subject(first)[0]
    other = subject(changes[1])[0]
    vague = {"notes": [{"change": "C1", "names": [name], "text": "The overload check was taken out.", "cites": [first.path]}]}
    g = explain_changes(Fake([vague]), n, changes, old=o)
    assert g.kept[0]["text"] == f"{name}: The overload check was taken out."
    wrong = {"notes": [{"change": "C1", "names": [other], "text": "The overload check was taken out.", "cites": [first.path]}]}
    f = Fake([wrong, wrong])
    g2 = explain_changes(f, n, changes, old=o)
    assert "`names` must be" in f.asked[1]["history"][-1]["content"]
    assert [d["why"] for d in g2.dropped] == ["does not name the element exactly"]


def test_effect_gate_catches_the_wrong_consequence() -> None:
    o, n = sample("conveyor", "v3"), sample("conveyor", "v4")
    c = next(x for x in diff(o, n) if x.path == "var:MinSpeed_Hz")
    assert c.detail["effect"] == "later"
    assert "acts LATER" in llm.change_facts(c, n, o)[c.path]
    from plclens.faithful import check, effect_ok

    wrong = "MinSpeed_Hz went from 8 to 5: belts may stop prematurely."
    right = "MinSpeed_Hz lowered from 8 to 5: a slipping belt is now detected later."
    assert effect_ok(c, wrong) and not check(c, wrong)[0]
    assert effect_ok(c, right) is None and check(c, right)[0]


def test_no_changes_no_call() -> None:
    p = sample("pump_station", "v1")
    f = Fake([])
    assert explain_changes(f, p, [], old=p).raw_claims == 0


def test_pou_and_io_with_template_and_fake() -> None:
    p = sample("tank_level", "v1")
    for name in p.pous:
        g = explain_pou(TemplateClient(), p, name)
        assert g.kept and not g.dropped, g.dropped
    io = explain_io(TemplateClient(), p)
    assert io.kept and not io.dropped, io.dropped
    name = next(iter(p.pous))
    facts = llm.pou_facts(p, p.pous[name])
    path = next(iter(facts))
    f = Fake(
        [
            {"claims": [{"text": "It is used here.", "cites": [path]}, {"text": "Bad cite.", "cites": ["var:Nope"]}]},
            {"claims": [{"text": "It is used here.", "cites": [path]}]},
        ]
    )
    g = explain_pou(f, p, name)
    assert g.stats.repairs == 1 and len(g.kept) == 1
    facts_io = llm.io_facts(p)
    point = next(k for k in facts_io if k.startswith("var:"))
    f2 = Fake([{"rows": [{"path": point, "purpose": "A field signal.", "cites": [point]}]}])
    g2 = explain_io(f2, p)
    assert g2.raw_claims == 1


def test_project_name_is_not_an_invented_tag() -> None:
    p = sample("tank_level", "v1")
    assert p.name in llm._known(p)
