"""Regenerate the screenshots in docs/img from a fresh console (temporary review store, recorded model answers).

    python scripts/screenshots.py            # all
    python scripts/screenshots.py 2b-model   # one

Needs Playwright's Chromium (``python -m playwright install chromium``). Makes no network call outside 127.0.0.1.
"""

from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "img"
os.environ.setdefault("PLCLENS_REPLAY_ONLY", "1")
sys.path.insert(0, str(ROOT / "src"))

import uvicorn  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from plclens import web  # noqa: E402

Q = "project=pump_station&old=v1&new=v5"


def serve() -> tuple[str, uvicorn.Server]:
    web.VAR = Path(tempfile.mkdtemp(prefix="plclens-shots-"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(web.app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}", server


def shot(page: Page, name: str, full: bool = False, clip_h: int | None = None) -> None:
    path = OUT / f"{name}.jpg"
    if clip_h:
        page.screenshot(
            path=str(path), type="jpeg", quality=82, clip={"x": 0, "y": 0, "width": page.viewport_size["width"], "height": clip_h}
        )
    else:
        page.screenshot(path=str(path), type="jpeg", quality=82, full_page=full)
    print(f"wrote {path.relative_to(ROOT)}")


def main(only: set[str]) -> None:
    base, server = serve()
    want = lambda n: not only or n in only  # noqa: E731
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_context(viewport={"width": 1280, "height": 860}, device_scale_factor=1.5).new_page()
        if want("1-pick"):
            page.goto(base + "/")
            shot(page, "1-pick")
        if want("2-review") or want("3-checklist"):
            page.goto(f"{base}/compare?{Q}")
            cards = page.locator("article.change")
            cards.nth(0).get_by_placeholder("Your name").fill("A. Rossi")
            cards.nth(0).get_by_role("button", name="Confirmed").click()
            page.wait_for_load_state()
            page.locator("article.change").nth(1).get_by_placeholder("Your name").fill("A. Rossi")
            page.locator("article.change").nth(1).get_by_placeholder("Note (optional)").fill(
                "field contact is NC, logic was right"
            )
            page.locator("article.change").nth(1).get_by_role("button", name="Wrong").click()
            page.wait_for_load_state()
            page.goto(f"{base}/compare?{Q}")
            if want("2-review"):
                shot(page, "2-review", clip_h=1500)
            if want("3-checklist"):
                page.goto(f"{base}/checklist?{Q}")
                shot(page, "3-checklist")
        if want("2b-model"):
            page.goto(f"{base}/compare?project=conveyor&old=v3&new=v4&model=ollama/qwen2.5:3b-instruct")
            shot(page, "2b-model", clip_h=1400)
        if want("4-docs"):
            page.goto(f"{base}/docs/pump_station/v5")
            shot(page, "4-docs")
        if want("5-phone"):
            ph = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True).new_page()
            ph.goto(f"{base}/compare?{Q}")
            shot(ph, "5-phone")
        b.close()
    server.should_exit = True


if __name__ == "__main__":
    main(set(sys.argv[1:]))
