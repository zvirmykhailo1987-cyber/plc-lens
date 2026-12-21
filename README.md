# plc-lens

[![ci](https://github.com/zvirmykhailo1987-cyber/plc-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/zvirmykhailo1987-cyber/plc-lens/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**What changed in a PLC program, how much it matters, and who checked it.** plc-lens reads two versions of a
control program exported as PLCopen XML (IEC 61131-3: Structured Text, Ladder, Function Block Diagram, Sequential
Function Chart). It lists every semantic change, most severe first. Severity is decided by written rules, never by a
model. Each change is explained in plain words, citing the element it talks about. A claim whose citation does not
hold is dropped before anyone sees it. A commissioning engineer then marks each change *confirmed* or *wrong*, and
the verdicts go into a checklist for the site.

The code was written with AI agents, under the direction, tests and reviews of the author.

Five-minute walkthrough with screenshots: [docs/DEMO.md](docs/DEMO.md).

![The review console: changes most severe first, with the rule behind each severity, a cited explanation and a test step](docs/img/2-review.jpg)

## The design decision: a template by default, the model as an option

On this task a sentence built in code from the facts beats a local 3B model, so the console explains with the
template by default. On the held-out set the template gives a faithful note for 69/69 changes; the model,
after a round of fixes, for 55/69 [0.688–0.875] (first run: 46/69, re-scored 47/69 [0.564–0.779]). The template only restates the facts. The model adds
a sentence about consequences, and that sentence is where it can be wrong.

The model stays as an option, behind the same gates, because it is the part that can grow: a larger model, or a
paid one 🔒, plugs into the same schema, gate and eval harness, and the numbers below are the bar it must clear. The
decisions that matter are never the model's: what changed, how severe it is, and whether it was right.

## Why it is built this way

A PLC program change that looks small in the editor can remove a protection. Examples from the sample projects:
an `EStop_OK` contact inverted, an overload contact deleted from a run permit, a high-high level setpoint raised
past the trip, an outlet pump no longer stopped on low-low level. In the pump station, v1 → v5 is 49 changed lines
of XML and 8 changes, 2 of them critical. A text diff shows the 49 lines. It does not say which 2 of the 8 can hurt
someone.

So the parts that decide are deterministic and tested: the parser, the diff and the severity rules. The words pass
a gate that checks them against the program. The decision stays with a person.

## What it does

| | |
|---|---|
| **Parse** | PLCopen TC6 XML 2.01 into a typed model: POUs (ST, LD, FBD, SFC), variables with I/O addresses, tasks, timers, alarms. ST is parsed by a recursive-descent parser. LD and FBD are traced back from each coil or output into an expression (series = AND, parallel = OR). SFC gives steps, transitions and actions. Every element has a path, e.g. `pou:PumpCtrl/out:Pump1_Run/term:EStop_OK`. Grammar: [docs/FORMAT.md](docs/FORMAT.md). |
| **Safe intake** | Every file is screened by `defusedxml` before `lxml` sees it: no DTDs, no entities, no external references, no network (XXE, billion laughs and parameter entities are refused). Files over 5 MB (2 MB per upload in the console) and trees deeper than 200 levels are refused. A hostile or broken file gets a clear error: 422 in the console, never a 500. |
| **Diff** | Expressions are put in canonical form (AND/OR flattened and sorted, comparisons mirrored, `85.0` = `85`, `T#1m30s` = `T#90000ms`), so reordering and reformatting are not changes. 28 change kinds: interlock or trip removed/added, contact inverted, setpoint changed, timer changed, I/O remapped, tag renamed (same type and address), alarm priority, task, step, SFC transition, POU… |
| **Severity (rules, not a model)** | Protection signals are recognised by name, prefix or a role tag, plus everything upstream of a protection output. A setpoint change is *critical* when every use of it loosens a protection, *high* when it tightens one, *medium* on a process value. Full table: [docs/RULES.md](docs/RULES.md). Eight disputed cases were decided against named standards (IEC 61511, EN 746-2, NFPA 85/86, IEC 61131-3): [docs/DECISIONS.md](docs/DECISIONS.md). |
| **Explanations with a citation gate** | Strict JSON schema (Pydantic, `extra=forbid`, all fields required). The allowed citation paths and the exact tag names are passed as `enum`s, so Ollama's constrained decoding can only emit real ones. A repair loop asks again on a schema error (up to 2 times), a bad citation or a missing exact name (once each). The gate then drops a claim that cites a path that does not exist, names a tag or a number not found in the cited element, states a wrong I/O address, says a signal is TRUE where the logic uses `NOT` of it, does not name the element exactly, or states the opposite effect of the one the rules computed (*sooner* vs *later*). Dropped claims are shown with the reason. |
| **Documents** | I/O list, alarm list, interlock and trip list of one version; a commissioning checklist of the changes between two versions, with a test step per change and the reviewer's verdict. Markdown and HTML (prints on A4, stacks on a phone). |
| **Review console** | FastAPI + Jinja2. Pick a sample pair or upload two files. Changes come most severe first, with a severity bar, filters, the rule behind each severity, the explanation, the dropped claims and the test step. *Confirmed* / *wrong* with a name and a note, stored in SQLite. Keyboard: `j`/`k` between changes, skip link, visible focus. Empty, error and loading states. Severity is shown by shape and fill as well as colour (WCAG AA contrast, checked). |
| **Evals** | A dev set and a held-out set written blind by a separate agent. The first held-out run is frozen and hashed; the second run, after the fixes, is hashed next to it. Model calls are recorded as cassettes, so CI replays them at $0. |

## Measured

All numbers below are copied from the files named under each table. 95% Wilson intervals in brackets.

### The diff and the severity rules

Matching is on (kind, path); severity must also match.

| | dev (15 pairs) | held-out, first run (11 pairs) | held-out, current code, labels v1 | held-out, current code, labels v2 |
|---|---|---|---|---|
| Changes found (recall) | 46/46 | 69/69 [0.947–1.0] | 69/69 | 69/69 [0.947–1.0] |
| No extra changes (precision) | 46/46 | 69/69 [0.947–1.0] | 69/69 | 69/69 [0.947–1.0] |
| Severity as labelled | 46/46 | 69/69 [0.947–1.0] | 67/69 | 69/69 [0.947–1.0] |
| Critical changes found | 16/16 | 10/10 [0.723–1.0] | 10/10 | 11/11 [0.741–1.0] |
| XML lines that differ, for contrast | 1,158 | 1,212 | 1,212 | 1,212 |

Files: [evals/results/dev.json](evals/results/dev.json),
[evals/holdout/first_run/holdout.json](evals/holdout/first_run/holdout.json) (sha256 in
[FIRST_RUN.sha256](evals/holdout/first_run/FIRST_RUN.sha256)),
[evals/results/holdout-after.json](evals/results/holdout-after.json),
[evals/results/holdout-rules-v2.json](evals/results/holdout-rules-v2.json).

**Read these numbers with their limits.** The dev labels were written by the same author as the code, so 46/46
there is circular. The held-out set was written by a separate agent that read only the rules and one sample file,
never the code. So 69/69 measures whether the code does what the rules say, not whether the rules match what a
controls engineer would call critical. That author listed 8 places where the two may part
([AUTHOR_NOTES.md](evals/holdout/AUTHOR_NOTES.md)). Each is now decided in [docs/DECISIONS.md](docs/DECISIONS.md):
three rules changed (a latched high limit, a burner pre-purge timer, SFC transitions), five kept with the reason.
The two held-out labels these decisions move are listed in [relabels-v2.json](evals/holdout/relabels-v2.json); the
original labels and the first run are untouched. The 67/69 under labels v1 is those two cases, on purpose. No
controls engineer has reviewed the rules yet.

### The explanations

Local model `qwen2.5:3b-instruct` through Ollama 0.12.6, CPU only, temperature 0, seed 7. One call per version pair
for the change notes, one per POU, one for the I/O table. Next to it the *template*: sentences built in code from
the same facts, with no model.

**Held-out set (69 changes).** The first run is frozen. The second run was made after prompt v2, which was tuned on
the dev set only.

| change notes, held-out | template | model, first run (prompt v1) | model, second run (prompt v2) |
|---|---|---|---|
| Notes whose every citation is a real path | 69/69 | 67/69 [0.900–0.992] | 67/69 [0.900–0.992] |
| Changes with a note that passed the gate | 69/69 | 63/69 [0.823–0.960] | 57/69 [0.720–0.898] |
| …of those, faithful | 69/69 | 46/63, re-scored 47/63 | 55/57 |
| **Changes with a faithful note** | **69/69** [0.947–1.0] | **46/69, re-scored 47/69 [0.564–0.779]** | **55/69 [0.688–0.875]** |
| Model calls / repairs / failed answers | — | 11 / 0 / 0 | 11 / 0 / 0 |
| Model time, CPU | — | 2,048 s | 5,347 s (POU and I/O times are the first run's, replayed) |
| Cost | $0 | $0 | $0 |

Files: [evals/results/holdout-template.json](evals/results/holdout-template.json),
[evals/holdout/first_run/holdout-model.json](evals/holdout/first_run/holdout-model.json) (and its re-score after a
checker fix, [evals/results/v1/holdout-model-after.json](evals/results/v1/holdout-model-after.json)),
[evals/holdout/second_run/holdout-model.json](evals/holdout/second_run/holdout-model.json) (sha256 in
[SECOND_RUN.sha256](evals/holdout/second_run/SECOND_RUN.sha256)).

**Dev set (46 changes), where prompt v2 was tuned.** Not blind.

| change notes, dev | model, prompt v1 | model, prompt v2 |
|---|---|---|
| Notes whose every citation is a real path | 44/46 | 41/46 |
| Changes with a note that passed the gate | 38/46 | 37/46 |
| …of those, faithful | 25/38 | 35/37 |
| **Changes with a faithful note** | **25/46** | **35/46** [0.621–0.861] |

Files: [evals/results/v1/dev-model.json](evals/results/v1/dev-model.json),
[evals/results/dev-model-v2.json](evals/results/dev-model-v2.json).

What changed between v1 and v2, and what it did:

* **The model described elements instead of naming them.** In the first run, 16 of the 17 unfaithful notes wrote
  "the low oil pressure timer" instead of `T_OilLo`. Prompt v2 adds a `names` field to the schema, constrained to
  the exact tag names of the changes, and the facts end with an `Exact names:` line. The note's text must contain
  one of them; a missing name gets one repair turn, and the gate checks it in code. On dev, unfaithful kept notes
  went from 13 to 2.
* **The model got a consequence backwards.** Lowering the slip threshold `MinSpeed_Hz` makes slip detection act
  *later*; the v1 note said the belt would stop "prematurely", and it passed every check. The rules already compute
  the direction for setpoints, so v2 gives it to the model as a fact, and a new check drops a note that states the
  opposite effect. The v1 sentence is now a test case. The v2 answer on that change gets the direction right but is
  dropped for another reason ([docs/DEMO.md](docs/DEMO.md) shows it).
* **The price is coverage.** Stricter checks drop more notes, so the model explains fewer changes. A dropped note is
  shown with its reason, and the facts, rule and test step are still there.
* **The blind result.** On the held-out set, changes with a faithful note went from 47/69 to 55/69, and unfaithful notes that passed the gate from 16 to 2. The two left are in the result file: a setpoint said to go up when it went down, and a timer note that leaves out the old value. On 69 changes the intervals still overlap ([0.564–0.779] and [0.688–0.875]), so the gain is likely, not proven. The template is still ahead, so it stays the default.
* Tried on dev and reverted: a repair turn for a note that cites another change's path. The model answered it by
  dropping whole notes, and the dev score fell. That trial's result file was not kept, so no number is given.
* The model's time doubled on dev (2,003 s → 5,513 s) for the same 15 calls. The machine was also running other
  work; the number is wall time, not a benchmark.

POU explanations and the I/O table use unchanged prompts. Their answers in the second run replay the first run's
recordings (same request, same key), so those columns are the same in both runs:

| POU explanations and I/O table, held-out | POU claims | I/O rows |
|---|---|---|
| Citations to a real path | 89/89 | 51/51 |
| Passed the gate | 65/89 [0.630–0.812] | 50/51 |

### Robustness, security, the console

| | | from |
|---|---|---|
| Tests | 146 passed, 91% line coverage (CI floor 85%) | `pytest --cov` |
| Hostile files refused with a clear error | 12 cases: XXE (file, network), external DTD, parameter entity, billion laughs, too deep, empty, whitespace, binary, truncated, wrong root, bad encoding; plus oversized | [tests/test_robust.py](tests/test_robust.py), [tests/test_docs_cli_web.py](tests/test_docs_cli_web.py) |
| Property and fuzz tests (Hypothesis) | 9 properties: random bytes, mutated samples and random ST never crash; reordered terms are no change; removed protection terms, setpoint direction, renames and remaps give the expected change and severity. 100 examples each in CI; 3,000 each in the deep profile, all passing | `HYPOTHESIS_PROFILE=deep pytest tests/test_robust.py` |
| End-to-end (Playwright, Chromium) | 13 tests: pick a pair → changes sorted by severity → confirmed / wrong → checklist and Markdown carry the verdicts; keyboard, skip link, filters, hostile upload, empty state; no sideways scroll at 375, 768 and 1440 px | [tests/e2e/test_console.py](tests/e2e/test_console.py) |
| Dependencies | `pip-audit`: no known vulnerabilities, for the project and for the 22 packages in the image | CI step |

### Ops

The image (`python:3.12-slim`, 242 MB) runs as `nobody`, with `PLCLENS_REPLAY_ONLY=1`: the console answers from
the recorded model answers and never calls a model, so a public demo costs $0 and needs no Ollama.
[scripts/smoke_container.sh](scripts/smoke_container.sh) starts it the way it would run on a server (read-only root,
`/tmp` as tmpfs, all capabilities dropped, `no-new-privileges`, 512 MB memory, 128 processes) and checks health, the
non-root user, a full compare, a saved review appearing in the checklist and a refused XXE upload. It uses about
50 MB. CI runs it on every push.

[scripts/deploy_plc_lens.sh](scripts/deploy_plc_lens.sh) builds from `git archive HEAD` (only committed files) and
runs the same hardening on the server, behind Traefik, with a `noindex` header and log rotation. `DRY_RUN=1` builds
and smoke-tests locally and prints the remote script without connecting anywhere. The server address comes from the
environment, never the repository.

## Run it

```bash
pip install -e ".[dev]"
python scripts/make_samples.py --check          # the sample projects are what the generator writes
plc-lens diff samples/pump_station/v1.xml samples/pump_station/v5.xml
plc-lens checklist samples/pump_station/v1.xml samples/pump_station/v5.xml --out checklist.md
plc-lens docs samples/tank_level/v4.xml --out out/
plc-lens explain samples/pump_station/v2.xml samples/pump_station/v3.xml --model template
plc-lens web                                     # http://127.0.0.1:8077
```

In a container: `docker build -t plclens . && docker run --rm -p 8077:8077 --read-only --tmpfs /tmp plclens`.

With a local model (free, nothing leaves the machine): `ollama pull qwen2.5:3b-instruct`, then
`--model ollama/qwen2.5:3b-instruct`. New answers are recorded in `evals/cassettes/`. The console uses the recorded
answers only, unless `PLCLENS_WEB_LIVE=1`. A paid adapter for Claude (🔒, `--model anthropic/<model>`, needs
`ANTHROPIC_API_KEY`) is in the code but was never called. Nothing above needs it.

Evals: `python -m plclens.evals --set dev` (rules; `--labels v2` for the decided labels), `--model template` or
`--model ollama/qwen2.5:3b-instruct` (explanations). CI runs ruff, mypy (strict), pip-audit, pytest with the
end-to-end tests and an 85% coverage floor, the sample check, the checksums of both held-out runs and of the frozen
v1 results, `--verify` of every current result file with `PLCLENS_REPLAY_ONLY=1`, and the container smoke test.
Screenshots: `python scripts/screenshots.py`.

## Limits

* **Synthetic projects only.** Six projects (pump station, conveyor, tank level control; compressor, boiler, mixer
  in the held-out set), all written for this repository. No vendor or customer program was used. They are small:
  2–4 POUs each.
* **Plain PLCopen XML only.** Siemens TIA Portal, Rockwell L5X/L5K, CODESYS project archives and other vendor
  formats are not read. Each would need its own adapter into the same model. The files are not validated against
  the XSD.
* **IEC languages.** ST, LD, FBD and SFC are analysed. Instruction List bodies and ST loops (`FOR`, `WHILE`,
  `REPEAT`) are kept as text: a difference there is reported as `logic_changed` (medium), not analysed.
  User-defined types, arrays of structures and graphical SFC transition conditions written in LD/FBD are not read.
* **Alarms and roles** come from a small `addData` extension (`urn:plc-lens:alarm`, `urn:plc-lens:role`). Without
  it, protection signals are recognised by name only (vocabulary in [docs/RULES.md](docs/RULES.md)).
* **The rules are not a safety assessment.** The decisions cite standards by name only; their texts are paid 🔒 and
  were not quoted. No controls engineer has reviewed the rules or rated the explanations yet.
* **The gate is conservative.** The polarity check works per output, so it can drop a true sentence ("stops when
  Fault is TRUE" where the run logic uses `NOT Fault`). The effect check only knows setpoints and terms whose
  direction the rules computed. A dropped claim is shown with its reason; nothing is lost silently.
* **The model was tuned on 15 dev pairs.** The second held-out run is the only blind measure of that tuning, on 11
  pairs, with wide intervals.
* The review console has no sign-in. It is a demo for one reviewer on one machine.

## Layout

```
src/plclens/   parser.py st.py expr.py model.py   reading PLCopen XML (safe intake)
               diff.py severity.py                changes and their severity (rules)
               llm.py faithful.py                 explanations, citation gate, cassettes
               docs.py web.py templates/ static/  documents, review console
               cli.py evals.py                    command line, scoring
samples/       three projects × five versions (written by scripts/make_samples.py)
evals/         dev/ holdout/ (projects, labels, relabels-v2, first and second run) cassettes/ results/
docs/          RULES.md DECISIONS.md FORMAT.md DEMO.md img/
tests/         unit, property and fuzz, e2e/ (Playwright)
scripts/       make_samples.py screenshots.py smoke_container.sh deploy_plc_lens.sh
```

Fonts: Geist and Geist Mono (SIL OFL). Icons: Lucide (ISC). Licences in
[src/plclens/static/FONTS-LICENSE.txt](src/plclens/static/FONTS-LICENSE.txt).

MIT licence. Author: Mykhailo Zvir.
