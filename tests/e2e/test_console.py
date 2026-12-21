"""End-to-end: the review console in a real browser (Playwright, Chromium).

Main flow: pick two versions -> changes sorted by severity -> mark confirmed / wrong -> export the checklist.
Plus keyboard use, the severity filter, a hostile upload and layout at phone and wide widths.
Run: ``pytest tests/e2e`` (needs ``python -m playwright install chromium``; skipped when the browser is missing).
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")

from plclens import web  # noqa: E402
from plclens.severity import RANK  # noqa: E402

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    import uvicorn

    mp = pytest.MonkeyPatch()
    mp.setattr(web, "VAR", tmp_path_factory.mktemp("var"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(web.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)
    mp.undo()


@pytest.fixture(scope="module")
def browser() -> Iterator[object]:
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # pragma: no cover - depends on the machine
            pytest.skip(f"Chromium is not installed for Playwright: {e}")
        yield b
        b.close()


@pytest.fixture
def page(browser, base_url):  # type: ignore[no-untyped-def]
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.base = base_url
    yield pg
    ctx.close()
    assert errors == [], errors


def test_main_flow_pick_sort_review_export(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(page.base + "/")
    page.select_option("#project", "tank_level")
    # the version lists follow the project: first and last version picked
    assert page.input_value("#old") == "v1" and page.input_value("#new") == "v5"
    page.select_option("#project", "pump_station")
    page.select_option("#old", "v1")
    page.select_option("#new", "v5")
    page.get_by_role("button", name="Compare versions").click()
    page.wait_for_url("**/compare?**")

    sev = page.locator("article.change").evaluate_all("els => els.map(e => e.dataset.sev)")
    assert len(sev) == 8
    assert [RANK[s] for s in sev] == sorted(RANK[s] for s in sev), "changes must come most severe first"
    assert sev[0] == "critical"

    first, second = page.locator("article.change").nth(0), page.locator("article.change").nth(1)
    first.get_by_placeholder("Your name").fill("M. Engineer")
    first.get_by_role("button", name="Confirmed").click()
    page.wait_for_load_state()
    assert "#c-" in page.url  # back at the card that was reviewed
    assert "Confirmed" in page.locator("article.change").nth(0).locator(".verdict").inner_text()
    page.locator("article.change").nth(1).get_by_placeholder("Note (optional)").fill("contact is NC on the drawing")
    page.locator("article.change").nth(1).get_by_role("button", name="Wrong").click()
    page.wait_for_load_state()
    assert "Wrong" in second.locator(".verdict").inner_text()
    assert "2 of 8 reviewed" in page.locator(".summary").inner_text()

    page.get_by_role("link", name="Checklist", exact=True).click()
    page.wait_for_url("**/checklist?**")
    rows = page.locator("tbody tr")
    assert rows.count() == 8
    assert "confirmed" in rows.nth(0).inner_text() and "M. Engineer" in rows.nth(0).inner_text()
    assert "wrong" in rows.nth(1).inner_text()

    md = page.request.get(page.url + "&fmt=md").text()
    assert "- [x] **1. CRITICAL**" in md and "- [!] **2." in md and "contact is NC on the drawing" in md


def test_keyboard_and_filter(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(page.base + "/compare?project=pump_station&old=v1&new=v5")
    page.keyboard.press("j")
    assert page.evaluate("document.activeElement.id") == page.locator("article.change").nth(0).get_attribute("id")
    page.keyboard.press("j")
    assert page.evaluate("document.activeElement.id") == page.locator("article.change").nth(1).get_attribute("id")
    page.keyboard.press("k")
    assert page.evaluate("document.activeElement.id") == page.locator("article.change").nth(0).get_attribute("id")
    # the skip link is the first thing Tab reaches
    page.goto(page.base + "/")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.textContent") == "Skip to content"
    page.goto(page.base + "/compare?project=pump_station&old=v1&new=v5")
    page.get_by_role("button", name="High 2").click()
    visible = page.locator("article.change:visible").evaluate_all("els => els.map(e => e.dataset.sev)")
    assert visible == ["high", "high"]
    assert page.get_by_role("button", name="High 2").get_attribute("aria-pressed") == "true"


def test_hostile_upload_shows_an_error_page(page, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    bad = tmp_path / "evil.xml"
    bad.write_text('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]><project>&x;</project>')
    good = ROOT / "samples" / "pump_station" / "v1.xml"
    page.goto(page.base + "/")
    page.set_input_files("#f-old", str(bad))
    page.set_input_files("#f-new", str(good))
    page.get_by_role("button", name="Upload and compare").click()
    page.wait_for_load_state()
    assert page.get_by_role("alert").is_visible()
    assert "These files cannot be read" in page.content() and "DTD" in page.content()


def test_empty_state(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(page.base + "/compare?project=tank_level&old=v2&new=v2")
    assert page.locator("main").get_attribute("data-state") == "empty"
    assert page.get_by_text("No change that matters").is_visible()


@pytest.mark.parametrize("width", [375, 768, 1440])
@pytest.mark.parametrize(
    "path", ["/", "/compare?project=pump_station&old=v1&new=v5", "/checklist?project=pump_station&old=v1&new=v5"]
)
def test_no_horizontal_overflow(browser, base_url, width: int, path: str) -> None:  # type: ignore[no-untyped-def]
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    pg = ctx.new_page()
    pg.goto(base_url + path)
    over = pg.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    ctx.close()
    assert over <= 0, f"{path} at {width}px is {over}px wider than the screen"
