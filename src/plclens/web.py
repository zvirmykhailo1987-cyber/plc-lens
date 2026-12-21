"""The review console: pick or upload two versions, read the changes most severe first, mark each one.

Severity comes from the rules (docs/RULES.md). The explanation under each change comes from the chosen explainer
(``template``, or a local model through its recorded cassettes) and only after the citation gate. The engineer's
verdict (confirmed / wrong, with a note) is stored in SQLite and goes into the checklist.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.exceptions import HTTPException as StarletteHTTPException

from .diff import Change, diff
from .docs import checklist_html, checklist_markdown, project_html, test_step
from .llm import Gated, client_from_name, explain_changes
from .model import Project
from .parser import ParseError, parse_bytes
from .severity import RANK

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = Path(os.environ.get("PLCLENS_SAMPLES", ROOT / "samples"))
VAR = Path(os.environ.get("PLCLENS_VAR", ROOT / "var"))
MODELS = ["template", "ollama/qwen2.5:3b-instruct"]
MAX_UPLOAD = 2_000_000

app = FastAPI(title="plc-lens", docs_url=None, redoc_url=None)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
# a long path may wrap after a separator, never inside a tag name (and copies without invisible characters)
templates.env.filters["breakable"] = lambda p: Markup("/<wbr>".join(escape(x) for x in str(p).split("/")))
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

TITLES = {
    400: "That request is incomplete",
    404: "Not found",
    405: "Not allowed",
    413: "File too large",
    422: "These files cannot be read",
    500: "Something went wrong on our side",
}


def _wants_html(request: Request) -> bool:
    return not request.url.path.startswith("/api") and "text/html" in request.headers.get("accept", "text/html")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if not _wants_html(request):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    ctx = {"status": exc.status_code, "title": TITLES.get(exc.status_code, "Request refused"), "detail": str(exc.detail)}
    return templates.TemplateResponse(request, "error.html", ctx, status_code=exc.status_code)


@app.exception_handler(Exception)
async def crash(request: Request, exc: Exception) -> Response:  # pragma: no cover - last resort, never shows internals
    if not _wants_html(request):
        return JSONResponse({"detail": "internal error"}, status_code=500)
    ctx = {"status": 500, "title": TITLES[500], "detail": "The error was logged. Nothing you uploaded was changed."}
    return templates.TemplateResponse(request, "error.html", ctx, status_code=500)


# --- storage --------------------------------------------------------------------------------------------------


def _db() -> sqlite3.Connection:
    VAR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(VAR / "reviews.db")
    con.execute(
        "CREATE TABLE IF NOT EXISTS review (pair TEXT, change_id TEXT, verdict TEXT, note TEXT, who TEXT, at REAL, "
        "PRIMARY KEY (pair, change_id))"
    )
    return con


def reviews_for(pair: str) -> dict[str, dict[str, Any]]:
    with _db() as con:
        rows = con.execute("SELECT change_id, verdict, note, who, at FROM review WHERE pair = ?", (pair,)).fetchall()
    return {r[0]: {"verdict": r[1], "note": r[2], "who": r[3], "at": r[4]} for r in rows}


def save_review(pair: str, change_id: str, verdict: str, note: str, who: str) -> None:
    if verdict not in ("confirmed", "wrong", "clear"):
        raise HTTPException(400, "verdict must be confirmed, wrong or clear")
    with _db() as con:
        if verdict == "clear":
            con.execute("DELETE FROM review WHERE pair = ? AND change_id = ?", (pair, change_id))
        else:
            con.execute(
                "INSERT OR REPLACE INTO review VALUES (?, ?, ?, ?, ?, ?)",
                (pair, change_id, verdict, note.strip()[:500], who.strip()[:80], time.time()),
            )


# --- loading a pair -------------------------------------------------------------------------------------------


@dataclass
class Pair:
    key: str
    label: str
    old_xml: bytes
    new_xml: bytes
    query: str  # to rebuild the link of this pair


def projects() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if SAMPLES.is_dir():
        for d in sorted(SAMPLES.iterdir()):
            versions = sorted(f.stem for f in d.glob("v*.xml"))
            if versions:
                out[d.name] = versions
    return out


def _safe(name: str) -> str:
    if not name.replace("_", "").replace("-", "").isalnum():
        raise HTTPException(400, f"bad name {name!r}")
    return name


def load_pair(project: str | None, old: str | None, new: str | None, upload: str | None) -> Pair:
    if upload:
        folder = VAR / "uploads" / _safe(upload)
        if not (folder / "old.xml").exists():
            raise HTTPException(404, "this upload is gone; upload the two files again")
        return Pair(
            f"upload:{upload}",
            (folder / "label.txt").read_text(encoding="utf-8") if (folder / "label.txt").exists() else "uploaded pair",
            (folder / "old.xml").read_bytes(),
            (folder / "new.xml").read_bytes(),
            f"upload={upload}",
        )
    if not (project and old and new):
        raise HTTPException(400, "pick a project and two versions")
    base = SAMPLES / _safe(project)
    a, b = base / f"{_safe(old)}.xml", base / f"{_safe(new)}.xml"
    if not (a.exists() and b.exists()):
        raise HTTPException(404, "no such version")
    return Pair(
        f"{project}:{old}->{new}",
        f"{project} {old} → {new}",
        a.read_bytes(),
        b.read_bytes(),
        f"project={project}&old={old}&new={new}",
    )


def _parse(data: bytes, which: str) -> Project:
    try:
        return parse_bytes(data)
    except ParseError as e:
        raise HTTPException(422, f"the {which} file is not a PLCopen XML project the parser can read: {e}") from e


def _xml_lines_changed(a: bytes, b: bytes) -> int:
    la, lb = a.decode("utf-8", "replace").splitlines(), b.decode("utf-8", "replace").splitlines()
    return sum(1 for ln in difflib.unified_diff(la, lb, lineterm="", n=0) if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))


def explain(model: str, new: Project, old: Project, changes: list[Change]) -> tuple[Gated, str]:
    """Explanations for the changes. Live model calls only when PLCLENS_WEB_LIVE=1; otherwise recorded ones."""
    if model not in MODELS:
        raise HTTPException(400, f"model must be one of {MODELS}")
    live = os.environ.get("PLCLENS_WEB_LIVE") == "1"
    client = client_from_name(model, replay_only=not live)
    try:
        return explain_changes(client, new, changes, old=old), ""
    except Exception as e:  # no recording for this pair, or the model server is down: say so, fall back to template
        g = explain_changes(client_from_name("template"), new, changes, old=old)
        return g, f"{model} gave no answer for this pair ({type(e).__name__}); showing the template explanations instead."


def analyse(pair: Pair, model: str) -> dict[str, Any]:
    old, new = _parse(pair.old_xml, "old"), _parse(pair.new_xml, "new")
    try:
        changes = sorted(diff(old, new), key=lambda c: (RANK[c.severity], c.path))
    except Exception as e:  # a hostile but parseable pair must give a clear 422, never a 500
        raise HTTPException(422, f"the two versions could not be compared ({type(e).__name__})") from e
    g, notice = explain(model, new, old, changes)
    reviews = reviews_for(pair.key)
    rows = []
    for c in changes:
        rows.append(
            {
                "c": c,
                "id": c.id,
                "notes": [k for k in g.kept if k.get("change") == c.id],
                "dropped": [k for k in g.dropped if k.get("change") == c.id],
                "test": test_step(c),
                "review": reviews.get(c.id, {}),
            }
        )
    counts = {s: sum(1 for c in changes if c.severity == s) for s in ("critical", "high", "medium", "low")}
    done = sum(1 for r in rows if r["review"])
    return {
        "old": old,
        "new": new,
        "changes": changes,
        "rows": rows,
        "counts": counts,
        "reviewed": done,
        "gated": g,
        "notice": notice,
        "warnings": [*(f"old: {w}" for w in old.warnings), *(f"new: {w}" for w in new.warnings)],
        "xml_lines": _xml_lines_changed(pair.old_xml, pair.new_xml),
        "reviews": reviews,
    }


# --- pages ----------------------------------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> Response:
    return templates.TemplateResponse(
        request, "index.html", {"projects": projects(), "models": MODELS, "max_mb": MAX_UPLOAD // 1_000_000}
    )


@app.get("/compare", response_class=HTMLResponse)
def compare(
    request: Request,
    project: str | None = None,
    old: str | None = None,
    new: str | None = None,
    upload: str | None = None,
    model: str = "template",
) -> Response:
    pair = load_pair(project, old, new, upload)
    data = analyse(pair, model)
    return templates.TemplateResponse(request, "compare.html", {"pair": pair, "model": model, "models": MODELS, **data})


@app.post("/upload")
async def upload(
    old: Annotated[UploadFile, File()], new: Annotated[UploadFile, File()], model: Annotated[str, Form()] = "template"
) -> Response:
    a, b = await old.read(MAX_UPLOAD + 1), await new.read(MAX_UPLOAD + 1)
    if len(a) > MAX_UPLOAD or len(b) > MAX_UPLOAD:
        raise HTTPException(413, "each file must be under 2 MB")
    _parse(a, "old")
    _parse(b, "new")
    key = hashlib.sha256(a + b"\0" + b).hexdigest()[:16]
    folder = VAR / "uploads" / key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "old.xml").write_bytes(a)
    (folder / "new.xml").write_bytes(b)
    (folder / "label.txt").write_text(f"{old.filename or 'old'} → {new.filename or 'new'}", encoding="utf-8")
    return RedirectResponse(f"/compare?upload={key}&model={model}", status_code=303)


@app.post("/review")
def review(
    pair: str = Form(...),
    change_id: str = Form(...),
    verdict: str = Form(...),
    back: str = Form("/"),
    note: str = Form(""),
    who: str = Form(""),
) -> Response:
    save_review(pair, change_id, verdict, note, who)
    target = back if back.startswith("/compare?") else "/"
    return RedirectResponse(f"{target}#c-{change_id}", status_code=303)


@app.get("/checklist")
def checklist(
    project: str | None = None, old: str | None = None, new: str | None = None, upload: str | None = None, fmt: str = "html"
) -> Response:
    pair = load_pair(project, old, new, upload)
    o, n = _parse(pair.old_xml, "old"), _parse(pair.new_xml, "new")
    changes = diff(o, n)
    reviews = reviews_for(pair.key)
    if fmt == "md":
        return PlainTextResponse(checklist_markdown(o, n, changes, reviews), media_type="text/markdown; charset=utf-8")
    return HTMLResponse(checklist_html(o, n, changes, reviews))


@app.get("/docs/{project}/{version}", response_class=HTMLResponse)
def project_docs(project: str, version: str) -> Response:
    f = SAMPLES / _safe(project) / f"{_safe(version)}.xml"
    if not f.exists():
        raise HTTPException(404, "no such version")
    return HTMLResponse(project_html(_parse(f.read_bytes(), "project")))


@app.get("/api/compare")
def api_compare(
    project: str | None = None,
    old: str | None = None,
    new: str | None = None,
    upload: str | None = None,
    model: str = "template",
) -> Response:
    pair = load_pair(project, old, new, upload)
    data = analyse(pair, model)
    return JSONResponse(
        {
            "pair": pair.key,
            "xml_lines_changed": data["xml_lines"],
            "notice": data["notice"],
            "changes": [
                {**r["c"].to_dict(), "id": r["id"], "notes": r["notes"], "dropped": r["dropped"], "review": r["review"]}
                for r in data["rows"]
            ],
        }
    )


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
