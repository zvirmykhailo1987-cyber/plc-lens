"""Generated documents, the command line, the review console and the eval scoring."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from plclens import cli, docs, evals, web
from plclens.diff import Change, diff
from plclens.faithful import check
from plclens.parser import parse_file

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "samples"


def p(project: str, v: str):  # type: ignore[no-untyped-def]
    return parse_file(S / project / f"{v}.xml")


# --- docs -----------------------------------------------------------------------------------------------------


def test_io_alarm_interlock_lists() -> None:
    pump = p("pump_station", "v1")
    io = docs.io_rows(pump)
    assert io and all(r["address"].startswith("%") for r in io)
    assert {r["direction"] for r in io} == {"input", "output"}
    assert docs.alarm_rows(pump)
    locks = docs.interlock_rows(pump)
    assert any("EStop_OK" in r["signals"] for r in locks)


def test_project_docs_written(tmp_path: Path) -> None:
    files = docs.write_project_docs(p("tank_level", "v1"), tmp_path)
    md = files[0].read_text(encoding="utf-8")
    for h in ("## I/O list", "## Alarm list", "## Interlocks and trips"):
        assert h in md
    assert "<h2>I/O list <small>" in files[1].read_text(encoding="utf-8")


def test_checklist_marks_reviews() -> None:
    o, n = p("pump_station", "v1"), p("pump_station", "v5")
    cs = diff(o, n)
    rv = {cs[0].id: {"verdict": "confirmed", "who": "A", "note": "ok"}, cs[1].id: {"verdict": "wrong"}}
    md = docs.checklist_markdown(o, n, cs, rv)
    assert "- [x] **1." in md and "- [!] **2." in md and "confirmed by A: ok" in md
    ht = docs.checklist_html(o, n, cs, rv)
    assert ht.count("<tr>") == len(cs) + 1
    assert docs.test_step(Change("unknown_kind", "x", "low", "", "", "")).startswith("Review")


# --- faithfulness ---------------------------------------------------------------------------------------------


def ch(kind: str, before: str, after: str, path: str = "var:LevelSP", sev: str = "medium") -> Change:
    return Change(kind, path, sev, before, after, "r")


@pytest.mark.parametrize(
    ("c", "text", "ok"),
    [
        (ch("setpoint_changed", "85", "90"), "LevelSP raised from 85 to 90.", True),
        (ch("setpoint_changed", "85", "90"), "LevelSP lowered from 85 to 90.", False),
        (ch("setpoint_changed", "85", "90"), "LevelSP is now 90.", False),
        (ch("setpoint_changed", "85", "90"), "The level setpoint changed from 85 to 90.", False),
        (ch("timer_changed", "T#5s", "T#10s", "pou:P/timer:T_Dry"), "T_Dry preset from T#5s to T#10s.", True),
        (
            ch("interlock_removed", "Pump_OL", "", "pou:P/out:Pump/term:Pump_OL", "critical"),
            "Pump_OL no longer stops Pump.",
            True,
        ),
        (ch("interlock_removed", "Pump_OL", "", "pou:P/out:Pump/term:Pump_OL", "critical"), "Pump_OL is checked on Pump.", False),
        (ch("io_added", "", "%IX0.3", "var:Jog"), "New input Jog at %IX0.3.", True),
        (ch("value_changed", "TRUE", "FALSE", "var:Auto_Mode"), "Auto_Mode: changed from TRUE to FALSE.", True),
        (ch("value_changed", "TRUE", "FALSE", "var:Auto_Mode"), "Auto_Mode now starts FALSE.", False),
        (
            ch("contact_inverted", "EStop_OK", "NOT EStop_OK", "pou:P/out:Pump/term:EStop_OK", "critical"),
            "EStop_OK is now inverted; harmless.",
            False,
        ),
    ],
)
def test_faithfulness(c: Change, text: str, ok: bool) -> None:
    assert check(c, text)[0] is ok


# --- cli ------------------------------------------------------------------------------------------------------


def test_cli(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    a, b = str(S / "pump_station" / "v1.xml"), str(S / "pump_station" / "v5.xml")
    assert cli.main(["parse", a, "--strict"]) == 0
    assert "var:" in capsys.readouterr().out
    assert cli.main(["diff", a, b]) == 0
    assert "critical" in capsys.readouterr().out
    assert cli.main(["diff", a, b, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["severity"] == "critical"
    assert cli.main(["docs", a, "--out", str(tmp_path)]) == 0
    assert cli.main(["checklist", a, b, "--out", str(tmp_path / "c.md")]) == 0
    assert cli.main(["checklist", a, b, "--html"]) == 0
    assert "<table>" in capsys.readouterr().out
    assert cli.main(["explain", a, b]) == 0
    assert '"kept"' in capsys.readouterr().out
    assert cli.main(["explain", a]) == 0


# --- web ------------------------------------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(web, "VAR", tmp_path)
    monkeypatch.delenv("PLCLENS_WEB_LIVE", raising=False)
    return TestClient(web.app)


Q = "project=pump_station&old=v1&new=v5"


def test_index_and_docs(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200 and "pump_station" in r.text
    assert client.get("/docs/tank_level/v1").status_code == 200
    assert client.get("/docs/tank_level/v9").status_code == 404
    assert client.get("/docs/..%2Fetc/v1").status_code in (400, 404)
    assert client.get("/healthz").json() == {"status": "ok"}


def test_compare_review_checklist(client: TestClient) -> None:
    r = client.get(f"/compare?{Q}")
    assert r.status_code == 200
    ids = re.findall(r'name="change_id" value="(\w+)"', r.text)
    assert len(ids) == len(diff(p("pump_station", "v1"), p("pump_station", "v5")))
    assert r.text.index("critical") < r.text.index("medium")
    back = f"/compare?{Q}"
    r = client.post(
        "/review",
        data={"pair": "pump_station:v1->v5", "change_id": ids[0], "verdict": "confirmed", "who": "MZ", "back": back},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == f"{back}#c-{ids[0]}"
    client.post("/review", data={"pair": "pump_station:v1->v5", "change_id": ids[1], "verdict": "wrong", "note": "not intended"})
    md = client.get(f"/checklist?{Q}&fmt=md").text
    assert "- [x] **1." in md and "- [!] **2." in md and "not intended" in md
    assert "<b>2</b> of" in client.get(f"/compare?{Q}").text
    client.post("/review", data={"pair": "pump_station:v1->v5", "change_id": ids[1], "verdict": "clear"})
    assert "- [!]" not in client.get(f"/checklist?{Q}&fmt=md").text
    assert client.post("/review", data={"pair": "x", "change_id": "y", "verdict": "maybe"}).status_code == 400
    r = client.post(
        "/review",
        data={"pair": "x", "change_id": "y", "verdict": "confirmed", "back": "https://evil.example"},
        follow_redirects=False,
    )
    assert r.headers["location"].startswith("/#")
    assert "<table>" in client.get(f"/checklist?{Q}").text


def test_compare_errors(client: TestClient) -> None:
    assert client.get("/compare").status_code == 400
    assert client.get("/compare?project=pump_station&old=v1&new=v9").status_code == 404
    assert client.get("/compare?upload=deadbeef").status_code == 404
    assert client.get(f"/compare?{Q}&model=gpt").status_code == 400


def test_upload(client: TestClient) -> None:
    a = (S / "tank_level" / "v2.xml").read_bytes()
    b = (S / "tank_level" / "v3.xml").read_bytes()
    r = client.post("/upload", files={"old": ("a.xml", a), "new": ("b.xml", b)}, follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"]
    page = client.get(loc)
    assert page.status_code == 200 and "a.xml → b.xml" in page.text and "critical" in page.text
    key = re.search(r"upload=(\w+)", loc).group(1)  # type: ignore[union-attr]
    data = client.get(f"/api/compare?upload={key}").json()
    assert data["changes"][0]["severity"] == "critical" and data["xml_lines_changed"] > 0
    assert client.post("/upload", files={"old": ("a.xml", b"<nope"), "new": ("b.xml", b)}).status_code == 422


def test_model_without_recording_falls_back(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from plclens.llm import Cassette, OllamaClient, TemplateClient

    def fake(name: str, replay_only: bool | None = None) -> Any:
        if name == "template":
            return TemplateClient()
        return Cassette(OllamaClient("none"), folder=tmp_path / "empty", replay_only=True)

    monkeypatch.setattr(web, "client_from_name", fake)
    r = client.get(f"/compare?{Q}&model=ollama/qwen2.5:3b-instruct")
    assert r.status_code == 200 and "gave no answer for this pair" in r.text


# --- eval scoring ---------------------------------------------------------------------------------------------


def test_wilson_and_ratio() -> None:
    assert evals.wilson(0, 0) is None
    lo, hi = evals.wilson(10, 10)  # type: ignore[misc]
    assert 0.69 < lo < 0.73 and hi == 1.0
    assert evals.ratio(1, 2)["value"] == 0.5


def test_dev_scores_match_the_committed_result() -> None:
    got = evals.dump(evals.score_rules("dev"))
    assert got == (ROOT / "evals" / "results" / "dev.json").read_text(encoding="utf-8")


def test_template_model_scoring() -> None:
    r = evals.score_model("dev", "template")
    assert r["change_notes"]["faithfulness"]["value"] == 1.0
    assert r["change_notes"]["coverage"]["value"] == 1.0
    assert r["change_notes"]["citation_validity"]["value"] == 1.0


def test_eval_cli_guards(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert evals.main(["--set", "dev", "--first-run"]) == 2
    assert evals.main(["--set", "holdout", "--first-run"]) == 2  # the first run exists and is never rewritten
    assert evals.main(["--set", "dev", "--verify"]) == 2
    out = tmp_path / "d.json"
    assert evals.main(["--set", "dev", "--out", str(out)]) == 0
    assert evals.main(["--set", "dev", "--out", str(out), "--verify"]) == 0
    out.write_text("{}", encoding="utf-8")
    assert evals.main(["--set", "dev", "--out", str(out), "--verify"]) == 1


HOSTILE = {
    "xxe": b'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]><project>&x;</project>',
    "billion laughs": b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]><project>&c;</project>',
    "binary": bytes(range(256)) * 8,
    "empty": b"",
    "wrong root": b"<html><body>hi</body></html>",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_upload_is_a_clear_4xx_page(client: TestClient, name: str) -> None:
    good = (ROOT / "samples" / "pump_station" / "v1.xml").read_bytes()
    r = client.post("/upload", files={"old": ("a.xml", HOSTILE[name]), "new": ("b.xml", good)}, headers={"accept": "text/html"})
    assert r.status_code == 422, r.text[:300]
    assert "These files cannot be read" in r.text and "Back to compare" in r.text and "Traceback" not in r.text


def test_oversized_upload_is_413(client: TestClient) -> None:
    big = b"<project>" + b" " * 2_000_001 + b"</project>"
    r = client.post("/upload", files={"old": ("a.xml", big), "new": ("b.xml", big)}, headers={"accept": "text/html"})
    assert r.status_code == 413 and "File too large" in r.text


def test_errors_are_json_for_the_api(client: TestClient) -> None:
    r = client.get("/api/compare?project=pump_station&old=v1&new=v9")
    assert r.status_code == 404 and r.json() == {"detail": "no such version"}


def test_index_lists_versions_per_project(client: TestClient) -> None:
    html = client.get("/").text
    assert '"pump_station": ["v1", "v2", "v3", "v4", "v5"]' in html
    assert client.get("/static/geist.woff2").status_code == 200
