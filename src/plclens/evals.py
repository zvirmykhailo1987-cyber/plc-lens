"""Scores the diff (and optionally a model's explanations) on a labelled set of version pairs.

    python -m plclens.evals --set dev --out evals/results/dev.json [--verify]
    python -m plclens.evals --set holdout --out evals/results/holdout-after.json [--verify]
    python -m plclens.evals --set dev --model ollama/qwen2.5:3b-instruct --out evals/results/dev-model.json
    python -m plclens.evals --set holdout --first-run [--model ...]   # once, on frozen code; refuses to overwrite

With PLCLENS_REPLAY_ONLY=1 model calls come from evals/cassettes only (what CI does: no model, no cost).
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

from .diff import diff
from .faithful import check
from .parser import parse_file

ROOT = Path(__file__).resolve().parents[2]
SETS = {"dev": ROOT / "evals" / "dev" / "pairs.json", "holdout": ROOT / "evals" / "holdout" / "pairs.json"}
PROJECT_DIRS = {"dev": ROOT / "samples", "holdout": ROOT / "evals" / "holdout" / "projects"}


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def ratio(k: int, n: int) -> dict[str, Any]:
    return {"k": k, "n": n, "value": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}


def _xml_lines_changed(a: Path, b: Path) -> int:
    la = a.read_text(encoding="utf-8").splitlines()
    lb = b.read_text(encoding="utf-8").splitlines()
    return sum(1 for d in difflib.unified_diff(la, lb, lineterm="", n=0) if d[:1] in "+-" and d[:3] not in ("+++", "---"))


def labels(set_name: str, version: str = "v1") -> dict[str, Any]:
    """The labelled pairs. v2 applies the severity edits of the rule decisions (docs/DECISIONS.md), each listed."""
    spec: dict[str, Any] = json.loads(SETS[set_name].read_text(encoding="utf-8"))
    rel = SETS[set_name].parent / "relabels-v2.json"
    if version == "v2" and rel.exists():
        for ed in json.loads(rel.read_text(encoding="utf-8"))["edits"]:
            pair = next(p for p in spec["pairs"] if p["id"] == ed["pair"])
            exp = next(e for e in pair["expected"] if e["kind"] == ed["kind"] and e["path"] == ed["path"])
            if exp["severity"] != ed["from"]:
                raise ValueError(f"relabel {ed} does not match the label {exp['severity']}")
            exp["severity"] = ed["to"]
    return spec


def score_rules(set_name: str, version: str = "v1") -> dict[str, Any]:
    spec = labels(set_name, version)
    pdir = PROJECT_DIRS[set_name]
    rows = []
    tot = {"expected": 0, "detected": 0, "matched": 0, "sev_ok": 0, "crit": 0, "crit_found": 0}
    by_kind: dict[str, dict[str, int]] = {}
    for pair in spec["pairs"]:
        fa, fb = pdir / pair["project"] / f"{pair['old']}.xml", pdir / pair["project"] / f"{pair['new']}.xml"
        changes = diff(parse_file(fa), parse_file(fb))
        det = {(c.kind, c.path): c for c in changes}
        exp = {(e["kind"], e["path"]): e for e in pair["expected"]}
        matched = [k for k in exp if k in det]
        sev_ok = [k for k in matched if det[k].severity == exp[k]["severity"]]
        crit = [k for k in exp if exp[k]["severity"] == "critical"]
        crit_found = [k for k in crit if k in det and det[k].severity == "critical"]
        for k, e in exp.items():
            bk = by_kind.setdefault(e["kind"], {"expected": 0, "matched": 0, "sev_ok": 0})
            bk["expected"] += 1
            bk["matched"] += k in det
            bk["sev_ok"] += k in det and det[k].severity == e["severity"]
        tot["expected"] += len(exp)
        tot["detected"] += len(det)
        tot["matched"] += len(matched)
        tot["sev_ok"] += len(sev_ok)
        tot["crit"] += len(crit)
        tot["crit_found"] += len(crit_found)
        rows.append(
            {
                "id": pair["id"],
                "expected": len(exp),
                "detected": len(det),
                "matched": len(matched),
                "missed": [{"kind": k[0], "path": k[1], "severity": exp[k]["severity"]} for k in exp if k not in det],
                "extra": [{"kind": k[0], "path": k[1], "severity": det[k].severity} for k in det if k not in exp],
                "severity_mismatch": [
                    {"kind": k[0], "path": k[1], "expected": exp[k]["severity"], "got": det[k].severity}
                    for k in matched
                    if k not in sev_ok
                ],
                "xml_lines_changed": _xml_lines_changed(fa, fb),
            }
        )
    return {
        "set": set_name,
        "pairs": len(rows),
        "diff_recall": ratio(tot["matched"], tot["expected"]),
        "diff_precision": ratio(tot["matched"], tot["detected"]),
        "severity_accuracy": ratio(tot["sev_ok"], tot["matched"]),
        "critical_recall": ratio(tot["crit_found"], tot["crit"]),
        "xml_lines_changed": sum(r["xml_lines_changed"] for r in rows),
        "by_kind": dict(sorted(by_kind.items())),
        "rows": rows,
    }


def score_model(set_name: str, model: str) -> dict[str, Any]:
    from .llm import Cassette, client_from_name, explain_changes, explain_io, explain_pou

    spec = json.loads(SETS[set_name].read_text(encoding="utf-8"))
    pdir = PROJECT_DIRS[set_name]
    client = client_from_name(model)
    out: dict[str, Any] = {"set": set_name, "model": model}

    def agg() -> dict[str, int]:
        return {"raw": 0, "valid": 0, "kept": 0, "calls_failed": 0, "repairs": 0, "attempts": 0}

    ch_tot = agg()
    notes = {"changes": 0, "with_kept_note": 0, "kept_notes": 0, "faithful": 0}
    drops: dict[str, int] = {}
    unfaithful: list[dict[str, str]] = []
    for pair in spec["pairs"]:
        old = parse_file(pdir / pair["project"] / f"{pair['old']}.xml")
        new = parse_file(pdir / pair["project"] / f"{pair['new']}.xml")
        changes = diff(old, new)
        g = explain_changes(client, new, changes, old=old)
        _add(ch_tot, g)
        _drops(drops, g)
        by_id = {c.id: c for c in changes}
        notes["changes"] += len(changes)
        covered: set[str] = set()
        for k in g.kept:
            c = by_id.get(str(k.get("change")))
            if c is None:
                continue
            notes["kept_notes"] += 1
            covered.add(c.id)
            ok, why = check(c, k["text"])
            notes["faithful"] += ok
            if not ok:
                unfaithful.append({"pair": pair["id"], "kind": c.kind, "path": c.path, "why": why, "text": k["text"]})
        notes["with_kept_note"] += len(covered)
    pou_tot = agg()
    io_tot = agg()
    seen: set[tuple[str, str]] = set()
    for pair in spec["pairs"]:
        key = (pair["project"], pair["old"])
        if key in seen or pair["old"] != "v1":
            continue
        seen.add(key)
        p = parse_file(pdir / pair["project"] / f"{pair['old']}.xml")
        for pou in p.pous:
            g = explain_pou(client, p, pou)
            _add(pou_tot, g)
            _drops(drops, g)
        g = explain_io(client, p)
        _add(io_tot, g)
        _drops(drops, g)
    for name, t in (("change_notes", ch_tot), ("pou_explanations", pou_tot), ("io_table", io_tot)):
        out[name] = {
            "claims": t["raw"],
            "citation_validity": ratio(t["valid"], t["raw"]),
            "kept_by_gate": ratio(t["kept"], t["raw"]),
            "model_calls": t["attempts"],
            "repairs": t["repairs"],
            "failed_answers": t["calls_failed"],
        }
    out["change_notes"]["faithfulness"] = ratio(notes["faithful"], notes["kept_notes"])
    out["change_notes"]["coverage"] = ratio(notes["with_kept_note"], notes["changes"])
    # the number an engineer feels: changes that end up with a faithful note in front of them
    out["change_notes"]["faithful_of_all_changes"] = ratio(notes["faithful"], notes["changes"])
    out["dropped_by_reason"] = dict(sorted(drops.items(), key=lambda kv: -kv[1]))
    out["unfaithful"] = unfaithful
    if isinstance(client, Cassette):
        out["model_seconds"] = round(client.seconds, 1)
        out["cost_usd"] = 0
    return out


def _add(t: dict[str, int], g: Any) -> None:
    t["raw"] += g.raw_claims
    t["valid"] += g.valid_citations
    t["kept"] += len(g.kept)
    t["attempts"] += g.stats.attempts
    t["repairs"] += g.stats.repairs
    t["calls_failed"] += int(g.stats.failed)


def _drops(d: dict[str, int], g: Any) -> None:
    for x in g.dropped:
        why = str(x.get("why", ""))
        key = why.split(":")[0].split(",")[0]
        for prefix in ("names ", "states ", "says "):
            if key.startswith(prefix):
                key = prefix + "..." + (" (polarity)" if prefix == "says " else "")
        d[key] = d.get(key, 0) + 1


def dump(obj: Any) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m plclens.evals")
    ap.add_argument("--set", choices=sorted(SETS), default="dev")
    ap.add_argument("--model", help="score the explanations of this model too (template, ollama/<m>)")
    ap.add_argument("--out")
    ap.add_argument("--verify", action="store_true", help="fail if the result differs from the file at --out")
    ap.add_argument("--first-run", action="store_true", help="the one blind run of the held-out set")
    ap.add_argument(
        "--second-run", action="store_true", help="the held-out run after the dev-set changes; written once, like the first"
    )
    ap.add_argument("--labels", choices=["v1", "v2"], default="v1", help="v2: severity labels after the rule decisions")
    a = ap.parse_args(argv)
    result = score_model(a.set, a.model) if a.model else score_rules(a.set, a.labels)
    if a.labels == "v2":
        result["labels"] = "v2"
    text = dump(result)
    if a.first_run or a.second_run:
        if a.set != "holdout":
            print("--first-run and --second-run are for the held-out set", file=sys.stderr)
            return 2
        folder = ROOT / "evals" / "holdout" / ("first_run" if a.first_run else "second_run")
        name = "holdout-model.json" if a.model else "holdout.json"
        f = folder / name
        if f.exists():
            print(f"{f} exists: the first run happened already and is never rewritten", file=sys.stderr)
            return 2
        folder.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8", newline="\n")
        sums = folder / ("FIRST_RUN.sha256" if a.first_run else "SECOND_RUN.sha256")
        lines = sums.read_text(encoding="utf-8").splitlines() if sums.exists() else []
        lines.append(f"{hashlib.sha256(text.encode('utf-8')).hexdigest()}  {name}")
        sums.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {f} and its checksum")
        print(text if len(text) < 4000 else text[:4000])
        return 0
    if a.verify:
        if not a.out or not Path(a.out).exists():
            print("--verify needs an existing --out file", file=sys.stderr)
            return 2
        if Path(a.out).read_text(encoding="utf-8") != text:
            print(f"{a.out} differs from this run", file=sys.stderr)
            return 1
        print(f"{a.out}: same")
        return 0
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {a.out}")
    summary = {k: v for k, v in result.items() if k not in ("rows", "unfaithful")}
    print(json.dumps(summary, indent=1, ensure_ascii=False)[:5000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
