"""The model layer: plain-language explanations that a controls engineer can check line by line.

Every answer is a strict JSON schema, validated with Pydantic and asked again (at most twice) when it does not
validate. Every claim must cite paths of the project; the citation gate then drops a claim when a citation is not a
real path, when it names a tag that is not in what it cites, or when it states a number that is not there. Only what
passes is shown. The model never decides what changed or how severe it is: the diff engine does.

Clients: ``template`` (no model, deterministic sentences from the facts), ``ollama/<model>`` (free, local),
``anthropic/<model>`` (🔒 paid, an adapter only, off by default). Every model call goes through a cassette so the
evals and CI replay them without a model and at no cost.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .diff import Change
from .model import Pou, Project

__all__ = [
    "ChangeExplanations",
    "Gated",
    "IoTable",
    "PouExplanation",
    "client_from_name",
    "explain_changes",
    "explain_io",
    "explain_pou",
    "gate_claim",
]

CASSETTES = Path(os.environ.get("PLCLENS_CASSETTES", Path(__file__).resolve().parents[2] / "evals" / "cassettes"))
MAX_REPAIRS = 2


# --- schemas -------------------------------------------------------------------------------------------------------


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=500)
    cites: list[str] = Field(min_length=1, max_length=6)


class PouExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[Claim] = Field(min_length=1, max_length=10)


class ChangeNote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change: str = Field(description="the id of the change, as given")
    names: list[str] = Field(
        min_length=1, max_length=4, description="the exact tag names this change is about, copied from `Exact names`"
    )
    text: str = Field(min_length=3, max_length=700, description="the note; it must contain every name in `names`, as written")
    cites: list[str] = Field(min_length=1, max_length=6)


class ChangeExplanations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: list[ChangeNote] = Field(min_length=1, max_length=40)


class IoRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    purpose: str = Field(min_length=3, max_length=300)
    cites: list[str] = Field(min_length=1, max_length=4)


class IoTable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[IoRow] = Field(min_length=1, max_length=80)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The Pydantic schema with every object closed and every property required (what strict modes accept)."""
    schema = model.model_json_schema()

    def close(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            for v in node.values():
                close(v)
        elif isinstance(node, list):
            for v in node:
                close(v)

    close(schema)
    return schema


# --- clients -------------------------------------------------------------------------------------------------------


class Client(Protocol):
    name: str

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str: ...


class ReplayMissing(RuntimeError):
    pass


class Cassette:
    """Records every call of a model client to evals/cassettes; replays it when the same request comes again."""

    def __init__(self, inner: Client, folder: Path = CASSETTES, replay_only: bool | None = None) -> None:
        self.inner = inner
        self.replay_only = replay_only
        self.name = inner.name
        self.folder = folder
        self.calls = 0
        self.replayed = 0
        self.seconds = 0.0

    def key(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:
        blob = json.dumps({"m": self.name, "s": system, "u": user, "f": schema, "h": history}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:
        k = self.key(system, user, schema, history)
        f = self.folder / f"{k}.json"
        self.calls += 1
        if f.exists():
            self.replayed += 1
            data = json.loads(f.read_text(encoding="utf-8"))
            self.seconds += float(data.get("seconds", 0.0))
            return str(data["response"])
        if self.replay_only or (self.replay_only is None and os.environ.get("PLCLENS_REPLAY_ONLY") == "1"):
            raise ReplayMissing(f"no cassette {f.name} for {self.name} and PLCLENS_REPLAY_ONLY=1")
        t0 = time.perf_counter()
        out = self.inner.complete(system, user, schema, history)
        dt = time.perf_counter() - t0
        self.seconds += dt
        self.folder.mkdir(parents=True, exist_ok=True)
        record = {
            "model": self.name,
            "seconds": round(dt, 2),
            "system": system,
            "user": user,
            "history": history,
            "response": out,
        }
        f.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return out


class OllamaClient:
    """A local model served by Ollama: free, nothing leaves the machine. JSON schema passed as ``format``."""

    def __init__(self, model: str, url: str | None = None) -> None:
        self.model = model
        self.name = f"ollama/{model}"
        self.url = (url or os.environ.get("PLCLENS_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}, *history]
        body = {
            "model": self.model,
            "messages": messages,
            "format": schema,
            "stream": False,
            "options": {"temperature": 0, "seed": 7, "num_ctx": 8192},
        }
        r = httpx.post(f"{self.url}/api/chat", json=body, timeout=httpx.Timeout(1800.0, connect=10.0))
        r.raise_for_status()
        return str(r.json()["message"]["content"])


class AnthropicClient:
    """🔒 Paid. Claude through the Messages API with a forced tool whose input schema is the answer schema.

    An adapter only: plc-lens never calls it unless ``--model anthropic/<model>`` is given and ``ANTHROPIC_API_KEY``
    is set. Its answers go through the same cassettes and the same citation gate.
    """

    def __init__(self, model: str) -> None:
        self.model = model
        self.name = f"anthropic/{model}"

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:  # pragma: no cover
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (this adapter is paid and off by default)")
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}, *history]
        body = {
            "model": self.model,
            "max_tokens": 4096,
            "system": system,
            "messages": messages,
            "tools": [{"name": "answer", "description": "Return the answer", "input_schema": schema}],
            "tool_choice": {"type": "tool", "name": "answer"},
        }
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            json=body,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=300.0,
        )
        r.raise_for_status()
        for block in r.json().get("content", []):
            if block.get("type") == "tool_use":
                return json.dumps(block["input"])
        raise RuntimeError("no tool_use block in the answer")


class TemplateClient:
    """No model: sentences assembled from the facts. The baseline, and the default when no model is configured."""

    name = "template"

    def complete(self, system: str, user: str, schema: dict[str, Any], history: list[dict[str, str]]) -> str:
        raise NotImplementedError("the template client is used directly, not through prompts")


def client_from_name(name: str, replay_only: bool | None = None) -> Client:
    if name == "template":
        return TemplateClient()
    if name.startswith("ollama/"):
        return Cassette(OllamaClient(name.split("/", 1)[1]), replay_only=replay_only)
    if name.startswith("anthropic/"):
        return Cassette(AnthropicClient(name.split("/", 1)[1]), replay_only=replay_only)
    raise ValueError(f"unknown model {name!r}: use template, ollama/<model> or anthropic/<model>")


# --- calling with repair ------------------------------------------------------------------------------------------


class CallStats(BaseModel):
    attempts: int = 0
    repairs: int = 0
    failed: bool = False
    error: str = ""


def with_enums(schema: dict[str, Any], enums: dict[tuple[str, str], list[str]]) -> dict[str, Any]:
    """Restricts string fields to a list of values: ``{("Claim", "cites"): paths}``. Ollama and other constrained
    decoders then cannot produce a citation that is not a path of the facts; the gate still checks it."""
    out: dict[str, Any] = json.loads(json.dumps(schema))
    for (defname, field_name), values in enums.items():
        prop = out.get("$defs", {}).get(defname, {}).get("properties", {}).get(field_name)
        if prop is None:
            continue
        target = prop["items"] if prop.get("type") == "array" else prop
        target["enum"] = sorted(set(values))
    return out


def ask(
    client: Client,
    system: str,
    user: str,
    model: type[BaseModel],
    stats: CallStats,
    history: list[dict[str, str]] | None = None,
    enums: dict[tuple[str, str], list[str]] | None = None,
) -> tuple[BaseModel | None, list[dict[str, str]]]:
    """One answer that validates against the schema, asking again with the error at most MAX_REPAIRS times."""
    schema = with_enums(strict_schema(model), enums or {})
    history = list(history or [])
    while True:
        stats.attempts += 1
        raw = client.complete(system, user, schema, history)
        history = [*history, {"role": "assistant", "content": raw[:6000]}]
        try:
            return model.model_validate_json(raw), history
        except ValidationError as e:
            msg = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:6])
            stats.error = msg
            if stats.repairs >= MAX_REPAIRS:
                break
            stats.repairs += 1
            history.append(
                {
                    "role": "user",
                    "content": f"That answer does not match the schema ({msg}). Reply again with JSON only, "
                    "exactly in the schema, every claim with at least one path from the facts in `cites`.",
                }
            )
    stats.failed = True
    return None, history


def cite_repair(bad: list[str], valid: list[str]) -> dict[str, str]:
    return {
        "role": "user",
        "content": "These values in `cites` are not paths of the facts: "
        + ", ".join(sorted(set(bad))[:10])
        + ". A path is the text before the colon on a fact line, for example "
        + ", ".join(valid[:3])
        + ". Reply again with the whole answer, JSON only, citing only such paths.",
    }


# --- the citation gate ---------------------------------------------------------------------------------------------

_IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?\b")
_NUM = re.compile(r"(?<![A-Za-z_#%.])-?\d+(?:\.\d+)?")


def _numbers(text: str) -> set[float]:
    text = _IDENT.sub(
        lambda m: " " if re.search(r"[_\d]", m.group(0)) and re.search(r"[A-Za-z]", m.group(0)) else m.group(0), text
    )
    text = re.sub(r"%[IQM][XWDB]?\d+(?:\.\d+)?", " ", text)
    out: set[float] = set()
    for m in _NUM.finditer(text.replace("T#", " ")):
        try:
            out.add(float(m.group(0)))
        except ValueError:
            pass
    return out


def _looks_like_tag(tok: str) -> bool:
    core = tok.split(".")[0]
    return "_" in core or bool(re.search(r"[a-z][A-Z]", core)) or bool(re.search(r"[A-Za-z]\d|\d[A-Za-z]", core))


_ADDR = re.compile(r"%[IQM][XWDB]?\d+(?:\.\d+)?", re.IGNORECASE)


def _addresses(text: str) -> set[str]:
    return {a.upper() for a in re.findall(r"%[IQM][XWDB]?\d+(?:\.\d+)?", text, flags=re.IGNORECASE)}


class Gated(BaseModel):
    """What survived the gate, and what did not with the reason (shown to the engineer, counted in the evals)."""

    kept: list[dict[str, Any]] = Field(default_factory=list)
    dropped: list[dict[str, Any]] = Field(default_factory=list)
    raw_claims: int = 0
    valid_citations: int = 0  # claims whose every citation is a real path, before the other checks
    model: str = ""
    stats: CallStats = Field(default_factory=CallStats)


_STATE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s+(?:is|are|=|==|becomes|goes|turns|stays)\s+(?:not\s+)?(true|false|on|off|healthy|lost|set|reset)\b",
    re.IGNORECASE,
)
_PATHLIKE = re.compile(r"\b(?:pou|var|alarm|task):[A-Za-z_]")


def polarity_map(project: Project) -> dict[str, dict[str, set[str]]]:
    """For each out path: the polarity ('+' or '-') with which each variable appears in its rules."""
    from .expr import And, Bin, Call, Cmp, Not, Or, Var, Xor

    def walk(n: object, neg: bool, acc: dict[str, set[str]]) -> None:
        if isinstance(n, Var):
            acc.setdefault(n.name, set()).add("-" if neg else "+")
        elif isinstance(n, Not):
            walk(n.arg, not neg, acc)
        elif isinstance(n, (And, Or)):
            for a in n.args:
                walk(a, neg, acc)
        elif isinstance(n, (Xor, Cmp, Bin, Call)):
            from .expr import variables

            for v in variables(n):
                acc.setdefault(v, set()).update({"+", "-"})

    out: dict[str, dict[str, set[str]]] = {}
    for _, o in project.all_outs():
        acc: dict[str, set[str]] = {}
        for r in o.rules:
            for node in (r.guard, r.value):
                if node is not None:
                    walk(node, False, acc)
        out[o.path] = acc
    return out


def gate_claim(
    text: str,
    cites: list[str],
    facts: dict[str, str],
    known: set[str],
    polarity: dict[str, dict[str, set[str]]] | None = None,
) -> str | None:
    """None when the claim may be shown, else why it may not."""
    bad = [c for c in cites if c not in facts]
    if bad:
        return f"cites a path that does not exist: {bad[0]}"
    if _PATHLIKE.search(text):
        return "copies paths into the text instead of explaining"
    cited = " ".join(f"{c} {facts[c]}" for c in cites)
    cited_tokens = set(_IDENT.findall(_ADDR.sub(" ", cited)))
    for tok in _IDENT.findall(_ADDR.sub(" ", text)):
        if tok in known or tok.split(".")[0] in known:
            if tok not in cited_tokens and tok.split(".")[0] not in cited_tokens:
                return f"names {tok}, which is not in what it cites"
        elif _looks_like_tag(tok) and tok not in cited_tokens:
            return f"names {tok}, which is not a tag of this project"
    missing = _numbers(text) - _numbers(cited)
    if missing:
        return f"states {sorted(missing)[0]:g}, which is not in what it cites"
    if not _addresses(text) <= _addresses(cited):
        return f"states an address that is not in what it cites: {sorted(_addresses(text) - _addresses(cited))[0]}"
    if polarity:
        for m in _STATE.finditer(text):
            tag, word = m.group(1), m.group(2).lower()
            if tag not in known:
                continue
            negated = " not " in f" {m.group(0).lower()} "
            claimed_true = (word in ("true", "on", "healthy", "set")) != negated
            seen: set[str] = set()
            for c in cites:
                seen |= polarity.get(c, {}).get(tag, set())
            if seen and ("+" if claimed_true else "-") not in seen:
                actual = "NOT " + tag if "-" in seen else tag
                return f"says {tag} is {'TRUE' if claimed_true else 'FALSE'} where the cited logic uses {actual}"
    return None


def _known(project: Project, extra: Project | None = None) -> set[str]:
    names: set[str] = set()
    for p in [project, *([extra] if extra else [])]:
        names.add(p.name)  # the project's own name is not an invented tag
        for v in p.all_variables():
            names.add(v.name)
        for pou in p.pous.values():
            names.add(pou.name)
            for s in pou.steps.values():
                names.add(s.name)
            for o in pou.outs.values():
                if "/action:" in o.path:
                    names.add(o.path.split("/action:", 1)[1].split("/", 1)[0])
        for t in p.tasks.values():
            names.add(t.name)
    return names


# --- POU explanations ----------------------------------------------------------------------------------------------

SYSTEM = (
    "You explain PLC control logic to a commissioning engineer. Use only the facts given; do not guess what is not "
    "there. Write short, plain sentences. Every claim must cite, in `cites`, one or more paths copied exactly from "
    "the facts (the text before the colon), for example `pou:Main/out:Valve_Open` or `var:Door_Closed`. Name tags "
    "exactly as written in the facts. Write paths only in `cites`, never in the text. Do not state a number, "
    "address or tag that the cited facts do not contain. "
    "Answer in JSON matching the schema."
)


def pou_facts(project: Project, pou: Pou) -> dict[str, str]:
    el = project.elements()
    facts = {k: v for k, v in el.items() if k == pou.path or k.startswith(pou.path + "/")}
    used: set[str] = set()
    from .expr import variables

    for o in pou.outs.values():
        used.add(o.target.split(".")[0])
        for r in o.rules:
            for n in (r.guard, r.value):
                if n is not None:
                    used |= {v.split(".")[0] for v in variables(n)}
    for name in sorted(used):
        v = project.globals.get(name)
        if v is not None:
            facts[v.path] = el[v.path]
            ap = v.path.replace("var:", "alarm:", 1)
            if ap in el:
                facts[ap] = el[ap]
    return facts


def _facts_text(facts: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in facts.items())


def explain_pou(client: Client, project: Project, pou_name: str) -> Gated:
    pou = project.pous[pou_name]
    facts = pou_facts(project, pou)
    known = _known(project)
    if isinstance(client, TemplateClient):
        claims = _template_pou(project, pou, facts)
        g = Gated(model="template")
        _apply_gate(g, [(c["text"], c["cites"], {}) for c in claims], facts, known, polarity_map(project))
        return g
    user = (
        f"Project {project.name}, version {project.version}. Explain the POU {pou.name}: first what it is for, then each "
        "output it drives and the conditions, interlocks and trips on it, then its timers and alarms. 3 to 8 claims.\n\n"
        f"FACTS\n{_facts_text(facts)}"
    )
    stats = CallStats()
    enums = {("Claim", "cites"): list(facts)}
    ans, hist = ask(client, SYSTEM, user, PouExplanation, stats, enums=enums)
    if isinstance(ans, PouExplanation) and stats.repairs < MAX_REPAIRS:
        bad = [c for cl in ans.claims for c in cl.cites if c not in facts]
        if bad:
            stats.repairs += 1
            ans2, _ = ask(client, SYSTEM, user, PouExplanation, stats, [*hist, cite_repair(bad, list(facts))], enums)
            ans = ans2 if isinstance(ans2, PouExplanation) else ans
    g = Gated(model=client.name, stats=stats)
    if isinstance(ans, PouExplanation):
        _apply_gate(g, [(c.text, c.cites, {}) for c in ans.claims], facts, known, polarity_map(project))
    return g


def _apply_gate(
    g: Gated,
    claims: list[tuple[str, list[str], dict[str, Any]]],
    facts: dict[str, str],
    known: set[str],
    polarity: dict[str, dict[str, set[str]]] | None = None,
) -> None:
    for text, cites, extra in claims:
        g.raw_claims += 1
        if all(c in facts for c in cites):
            g.valid_citations += 1
        why = gate_claim(text, cites, facts, known, polarity)
        row = {"text": text, "cites": cites, **extra}
        if why is None:
            g.kept.append(row)
        else:
            g.dropped.append({**row, "why": why})


def _template_pou(project: Project, pou: Pou, facts: dict[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    langs = ", ".join(pou.languages)
    out.append({"text": f"{pou.name} is a {pou.pou_type} written in {langs}.", "cites": [pou.path]})
    for o in pou.outs.values():
        out.append({"text": f"{o.target} is driven by: " + " ; ".join(r.text() for r in o.rules) + ".", "cites": [o.path]})
    for t in pou.timers.values():
        out.append(
            {
                "text": f"{t.instance} is a {t.fb_type} timer with preset {facts.get(t.path, '').split('PT = ')[-1]}.",
                "cites": [t.path],
            }
        )
    for s in pou.steps.values():
        out.append(
            {
                "text": f"Step {s.name}{' is the initial step' if s.initial else ''}"
                + (f" runs {', '.join(s.actions)}." if s.actions else "."),
                "cites": [s.path],
            }
        )
    return out


# --- change explanations -------------------------------------------------------------------------------------------


def change_facts(change: Change, new: Project, old: Project | None) -> dict[str, str]:
    facts: dict[str, str] = {}
    el_new = new.elements()
    el_old = old.elements() if old else {}
    from .faithful import subject

    effect = {
        "later": " Effect on the protection: it now acts LATER (less protection).",
        "earlier": " Effect on the protection: it now acts SOONER (more protection).",
    }.get(str(change.detail.get("effect")), "")
    names = ", ".join(n for n in subject(change) if n)
    facts[change.path] = (
        f"{change.kind}, severity {change.severity}: before {change.before or '(none)'}; after {change.after or '(none)'}. "
        f"{change.reason}.{effect} Exact names: {names}"
    )
    for p in change.evidence:
        if p == change.path:
            continue
        if p in el_new:
            facts[p] = el_new[p]
        elif p in el_old:
            facts[p] = el_old[p] + " (old version)"
    return facts


CHANGE_SYSTEM = SYSTEM + (
    " You are given changes found by a deterministic diff between two versions of a project, with their severity. "
    "Do not change or question the severity. For each change write one note in your own words (do not copy the fact "
    "lines, do not write paths in the text): what changed, what it can do on the plant, and what to test before "
    "restart. Give the change id exactly as written. In `names` copy the exact names listed for that change and use "
    "each of them, letter for letter, in the text (write T_OilLo, not 'the oil pressure timer'). When an effect on the "
    "protection is given, say it the same way: never say the protection acts sooner when it acts later."
)


def explain_changes(client: Client, new: Project, changes: list[Change], old: Project | None = None) -> Gated:
    known = _known(new, old)
    per_change = {c.id: change_facts(c, new, old) for c in changes}
    all_facts: dict[str, str] = {}
    for f in per_change.values():
        all_facts.update(f)
    g = Gated(model=client.name if not isinstance(client, TemplateClient) else "template")
    if not changes:
        return g
    if isinstance(client, TemplateClient):
        rows = [(template_note(c), [c.path], {"change": c.id}) for c in changes]
        _apply_gate_changes(g, rows, per_change, known, polarity_map(new), {c.id: c for c in changes})
        return g
    short = {f"C{i + 1}": c for i, c in enumerate(changes)}
    blocks = []
    for sid, c in short.items():
        f = per_change[c.id]
        blocks.append(f"CHANGE {sid} ({c.severity}, {c.kind})\n" + _facts_text(f))
    user = (
        f"Project {new.name}, from version {old.version if old else '?'} to {new.version}. Write exactly one note for each "
        f"of {', '.join(short)}. In `change` put the id (C1, C2...). In `cites` put paths copied from the lines under that "
        "change (the text before the colon), never the id.\n\n" + "\n\n".join(blocks)
    )
    stats = CallStats()
    all_names = sorted({n for c in changes for n in _subject(c) if n})
    enums = {("ChangeNote", "cites"): list(all_facts), ("ChangeNote", "change"): list(short)}
    if all_names:
        enums[("ChangeNote", "names")] = all_names
    ans, hist = ask(client, CHANGE_SYSTEM, user, ChangeExplanations, stats, enums=enums)
    if isinstance(ans, ChangeExplanations) and stats.repairs < MAX_REPAIRS:
        bad = [c for n in ans.notes for c in n.cites if c not in all_facts]
        bad += [n.change for n in ans.notes if n.change not in short]
        if bad:
            stats.repairs += 1
            ans2, _ = ask(
                client, CHANGE_SYSTEM, user, ChangeExplanations, stats, [*hist, cite_repair(bad, list(all_facts))], enums
            )
            ans = ans2 if isinstance(ans2, ChangeExplanations) else ans
    if isinstance(ans, ChangeExplanations) and stats.repairs < MAX_REPAIRS:
        missing = _name_problems(ans, short)
        if missing:
            stats.repairs += 1
            ans2, _ = ask(client, CHANGE_SYSTEM, user, ChangeExplanations, stats, [*hist, name_repair(missing)], enums)
            ans = ans2 if isinstance(ans2, ChangeExplanations) else ans
    g.stats = stats
    if isinstance(ans, ChangeExplanations):
        rows = [
            (
                compose(n.names, n.text, short.get(n.change)),
                n.cites,
                {"change": short[n.change].id if n.change in short else n.change},
            )
            for n in ans.notes
        ]
        _apply_gate_changes(g, rows, per_change, known, polarity_map(new), {c.id: c for c in changes})
    return g


def _name_problems(ans: ChangeExplanations, short: dict[str, Change]) -> list[str]:
    """Notes that do not use the exact name of their element (checked in code, not trusted from the `names` field)."""
    from .faithful import names_ok

    out = []
    for n in ans.notes:
        c = short.get(n.change)
        if c is None:
            continue
        own = [x for x in _subject(c) if x]
        if not set(n.names) & set(own) or not names_ok(c, compose(n.names, n.text, c)):
            out.append(f"{n.change}: `names` must be {' or '.join(own)}")
    return out


def compose(names: list[str], text: str, c: Change | None) -> str:
    """The note as shown: the element's exact name (from the constrained `names` field, checked against the change)
    leads the sentence when the model described it in words instead of naming it."""
    from .faithful import names_ok

    if c is None or names_ok(c, text):
        return text
    own = [x for x in names if c is not None and x in _subject(c)]
    return f"{', '.join(own)}: {text}" if own else text


def _subject(c: Change) -> list[str]:
    from .faithful import subject

    return subject(c)


def name_repair(problems: list[str]) -> dict[str, str]:
    return {
        "role": "user",
        "content": "In some notes `names` is not the element the change is about. Rewrite all the notes; fix these: "
        + "; ".join(problems[:12]),
    }


def _apply_gate_changes(
    g: Gated,
    rows: list[tuple[str, list[str], dict[str, Any]]],
    per_change: dict[str, dict[str, str]],
    known: set[str],
    polarity: dict[str, dict[str, set[str]]] | None = None,
    by_id: dict[str, Change] | None = None,
) -> None:
    from .faithful import effect_ok, names_ok

    for text, cites, extra in rows:
        g.raw_claims += 1
        facts = per_change.get(str(extra.get("change")))
        row = {"text": text, "cites": cites, **extra}
        if facts is None:
            g.dropped.append({**row, "why": "the change id is not one of the changes"})
            continue
        if all(c in facts for c in cites):
            g.valid_citations += 1
        why = gate_claim(text, cites, facts, known, polarity)
        c = (by_id or {}).get(str(extra.get("change")))
        if why is None and c is not None and not names_ok(c, text):
            why = "does not name the element exactly"
        if why is None and c is not None:
            why = effect_ok(c, text)
        if why is None:
            g.kept.append(row)
        else:
            g.dropped.append({**row, "why": why})


_ACTIONS = {
    "interlock_removed": "Confirm the removal was intended and signed off; with {b} in its unsafe state, check that the output can now start.",
    "trip_removed": "Confirm the removal was intended; force {b} and check that nothing else stops the equipment.",
    "contact_inverted": "Check the field contact type (NO/NC) against the drawing; toggle the signal and watch the output.",
    "setpoint_changed": "Confirm the new value with the process owner; test the action at the new value.",
    "timer_changed": "Time the function with a stopwatch at the new preset.",
    "io_remapped": "Check the wiring and the I/O list against the new address before energising.",
}


def template_note(c: Change) -> str:
    from .faithful import subject

    names = [n for n in subject(c) if n]
    head = f"{' / '.join(names)}: " if names else ""
    what = {
        "interlock_removed": f"The condition {c.before} was removed from this logic.",
        "trip_removed": f"The trip condition {c.before} was removed.",
        "contact_inverted": f"The condition changed from {c.before} to {c.after}.",
        "interlock_added": f"A new condition {c.after} was added.",
        "trip_added": f"A new trip condition {c.after} was added.",
    }.get(c.kind, "")
    if not what:
        if c.kind.endswith("_added"):
            what = f"New: {c.after}."
        elif c.kind.endswith("_removed"):
            what = f"Removed: {c.before}."
        else:
            what = f"Changed from {c.before or '(nothing)'} to {c.after or '(nothing)'}."
    act = _ACTIONS.get(c.kind, "Review the change against the specification.").format(b=c.before, a=c.after)
    return f"{head}{what} {act}"


# --- I/O and alarm table ------------------------------------------------------------------------------------------


def io_facts(project: Project) -> dict[str, str]:
    el = project.elements()
    facts: dict[str, str] = {}
    for v in project.all_variables():
        if v.is_io or v.alarm is not None:
            facts[v.path] = el[v.path]
            if v.alarm is not None:
                ap = v.path.replace("var:", "alarm:", 1)
                facts[ap] = el[ap]
    # where each point is used, so the model can say what it does
    from .expr import variables

    for _, o in project.all_outs():
        vs: set[str] = {o.target.split(".")[0]}
        for r in o.rules:
            for n in (r.guard, r.value):
                if n is not None:
                    vs |= {x.split(".")[0] for x in variables(n)}
        if any(f"var:{x}" in facts for x in vs):
            facts[o.path] = el[o.path]
    return facts


def explain_io(client: Client, project: Project) -> Gated:
    """One purpose line per I/O point and alarm, each citing its own path (and where it is used)."""
    facts = io_facts(project)
    known = _known(project)
    rows_wanted = [p for p in facts if p.startswith("var:") or "/var:" in p]
    if isinstance(client, TemplateClient):
        g = Gated(model="template")
        rows = []
        for p in rows_wanted:
            v = next(x for x in project.all_variables() if x.path == p)
            purpose = v.documentation or (f"alarm: {v.alarm.message}" if v.alarm else f"{v.scope} {v.type}")
            cites = [p, p.replace("var:", "alarm:", 1)] if v.alarm else [p]
            rows.append((f"{v.name}: {purpose}", cites, {"path": p}))
        _apply_gate(g, rows, facts, known, polarity_map(project))
        return g
    user = (
        f"Project {project.name}, version {project.version}. For each of these points write one row: `path` (copied), "
        "`purpose` (one sentence: what the point is and what the logic does with it), `cites` (its own path first, then "
        f"the logic paths you used). Points: {', '.join(rows_wanted)}.\n\nFACTS\n{_facts_text(facts)}"
    )
    stats = CallStats()
    enums = {("IoRow", "cites"): list(facts), ("IoRow", "path"): rows_wanted}
    ans, hist = ask(client, SYSTEM, user, IoTable, stats, enums=enums)
    if isinstance(ans, IoTable) and stats.repairs < MAX_REPAIRS:
        bad = [c for r in ans.rows for c in [r.path, *r.cites] if c not in facts]
        if bad:
            stats.repairs += 1
            ans2, _ = ask(client, SYSTEM, user, IoTable, stats, [*hist, cite_repair(bad, rows_wanted)], enums)
            ans = ans2 if isinstance(ans2, IoTable) else ans
    g = Gated(model=client.name, stats=stats)
    if isinstance(ans, IoTable):
        rows2: list[tuple[str, list[str], dict[str, Any]]] = []
        for r in ans.rows:
            cites = r.cites if r.path in r.cites else [r.path, *r.cites]
            rows2.append((r.purpose, cites, {"path": r.path}))
        _apply_gate(g, rows2, facts, known, polarity_map(project))
    return g
