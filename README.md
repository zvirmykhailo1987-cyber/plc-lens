# plc-lens

[![ci](https://github.com/zvirmykhailo1987-cyber/plc-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/zvirmykhailo1987-cyber/plc-lens/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**What changed in a PLC program, how much it matters, and who checked it.** plc-lens reads two versions of a
control program exported as PLCopen XML (IEC 61131-3: Structured Text, Ladder, Function Block Diagram, Sequential
Function Chart). It lists every semantic change, most severe first. Severity is decided by written rules, never by a
model. A language model explains each change in plain words, citing the element it talks about. A claim whose
citation does not hold is dropped before anyone sees it. A commissioning engineer then marks each change
*confirmed* or *wrong*, and the verdicts go into a checklist for the site.

The code was written with AI agents, under the direction, tests and reviews of the author.

Five-minute walkthrough with screenshots: [docs/DEMO.md](docs/DEMO.md).

![The review console: changes most severe first, with the rule behind each severity, a cited explanation and a test step](docs/img/2-review.jpg)

## Why it is built this way

A PLC program change that looks small in the editor can remove a protection. Examples from the sample projects:
an `EStop_OK` contact inverted, an overload contact deleted from a run permit, a high-high level setpoint raised
past the trip, an outlet pump no longer stopped on low-low level. In the pump station, v1 → v5 is 49 changed lines
of XML and 8 changes, 2 of them critical. A text diff shows the 49 lines. It does not say which 2 of the 8 can hurt
someone.

So the parts that decide are deterministic and tested: the parser, the diff and the severity rules. The model only
writes explanations, and those pass a gate that checks them against the program. The decision stays with a person.

## What it does

| | |
|---|---|
| **Parse** | PLCopen TC6 XML 2.01 into a typed model: POUs (ST, LD, FBD, SFC), variables with I/O addresses, tasks, timers, alarms. ST is parsed by a recursive-descent parser. LD and FBD are traced back from each coil or output into an expression (series = AND, parallel = OR). SFC gives steps, transitions and actions. Every element has a path, e.g. `pou:PumpCtrl/out:Pump1_Run/term:EStop_OK`. The parser does not resolve entities or reach the network (XXE-safe). Grammar: [docs/FORMAT.md](docs/FORMAT.md). |
| **Diff** | Expressions are put in canonical form (AND/OR flattened and sorted, comparisons mirrored, `85.0` = `85`, `T#1m30s` = `T#90000ms`), so reordering and reformatting are not changes. 26 change kinds: interlock or trip removed/added, contact inverted, setpoint changed, timer changed, I/O remapped, tag renamed (same type and address), alarm priority, task, step, POU… |
| **Severity (rules, not a model)** | Protection signals are recognised by name, prefix or a role tag, plus everything upstream of a protection output. A setpoint change is *critical* when every use of it loosens a protection, *high* when it tightens one, *medium* on a process value. Full table: [docs/RULES.md](docs/RULES.md). |
| **Explanations with a citation gate** | Strict JSON schema (Pydantic, `extra=forbid`, all fields required), with the allowed citation paths passed as an `enum`, so Ollama's constrained decoding can only emit real paths. A repair loop asks again on a schema error (up to 2 times) or on a bad citation (once). The gate then drops a claim that cites a path that does not exist, names a tag or a number not found in the cited element, states a wrong I/O address, or says a signal is TRUE where the cited logic uses `NOT` of it. Dropped claims are shown with the reason. |
| **Documents** | I/O list, alarm list, interlock and trip list of one version; a commissioning checklist of the changes between two versions, with a test step per change and the reviewer's verdict. Markdown and HTML. |
| **Review console** | FastAPI + Jinja2. Pick a sample pair or upload two files. Changes come most severe first, each with its path, the rule behind its severity, the explanation, the dropped claims and the test step. *Confirmed* / *wrong* with a name and a note, stored in SQLite. |
| **Evals** | A dev set and a held-out set written blind by a separate agent; the first held-out run is hashed and checked in CI. Model calls are recorded as cassettes, so CI replays them at $0. |

## Measured

All numbers below are copied from the files named under each table. 95% Wilson intervals in brackets.

### The diff and the severity rules

Matching is on (kind, path); severity must also match.

| | dev (15 pairs) | held-out, first run (11 pairs) |
|---|---|---|
| Changes found (recall) | 46/46 | 69/69 [0.947–1.0] |
| No extra changes (precision) | 46/46 | 69/69 [0.947–1.0] |
| Severity as labelled | 46/46 | 69/69 [0.947–1.0] |
| Critical changes found | 16/16 | 10/10 [0.723–1.0] |
| XML lines that differ, for contrast | 1,158 | 1,212 |

Files: [evals/results/dev.json](evals/results/dev.json), [evals/holdout/first_run/holdout.json](evals/holdout/first_run/holdout.json)
(sha256 in [FIRST_RUN.sha256](evals/holdout/first_run/FIRST_RUN.sha256)).

**Read these numbers with their limits.** The dev labels were written by the same author as the code, so 46/46
there is circular. The held-out set was written by a separate agent that read only the rules
([docs/RULES.md](docs/RULES.md)) and one sample file, never the code, and labelled the expected changes from the
rules. So 69/69 measures whether the code does what the rules say. It does not measure whether the rules match what
a controls engineer would call critical. The held-out author lists 8 places where the rules and an engineer's
judgement may part ([evals/holdout/AUTHOR_NOTES.md](evals/holdout/AUTHOR_NOTES.md)). Example: a shorter burner
pre-purge timer comes out *medium*, because timers used only in SFC transitions are not protection-related under
the rules. An engineer would call that change safety-relevant. The author also left out edits where the rules were
unclear. These gaps are for review by controls engineers, not tuning against the held-out set.

### The explanations

Local model `qwen2.5:3b-instruct` through Ollama 0.12.6, CPU only, temperature 0, seed 7. One call per
version pair for the change notes, one per POU, one for the I/O table. Next to it the *template*: sentences built
in code from the same facts, with no model. The template is the floor any model has to beat to be worth its cost.

| change notes | model, dev | model, held-out first run | template, held-out |
|---|---|---|---|
| Notes whose every citation is a real path | 44/46 | 67/69 [0.900–0.992] | 69/69 |
| Changes with a note that passed the gate (coverage) | 38/46 | 63/69 [0.823–0.960] | 69/69 |
| Notes that passed the gate and are faithful | 25/38 | 46/63 [0.610–0.824] | 69/69 |
| Model calls / repairs / answers that failed the schema | 15 / 0 / 0 | 11 / 0 / 0 | — |
| Model time, CPU | 2,003 s | 2,048 s (whole held-out run) | — |
| Cost | $0 | $0 | $0 |

| POU explanations and I/O table, held-out first run | POU claims | I/O rows |
|---|---|---|
| Citations to a real path | 89/89 | 51/51 |
| Passed the gate | 65/89 [0.630–0.812] | 50/51 |

Files: [evals/results/dev-model.json](evals/results/dev-model.json),
[evals/holdout/first_run/holdout-model.json](evals/holdout/first_run/holdout-model.json),
[evals/results/holdout-template.json](evals/results/holdout-template.json),
[evals/results/dev-template.json](evals/results/dev-template.json). The recorded answers are in
[evals/cassettes/](evals/cassettes/) (51 calls). CI replays them and requires the same result to the byte.

What these numbers say:

* **The constraints work, the model's wording does not.** With the allowed paths passed as an `enum`, no answer
  failed the schema and no repair was needed. On the held-out set, 2 notes out of 69 cited a wrong path. Most
  drops, and most unfaithful notes, have one cause: the model writes "the low oil pressure timer" instead of
  `T_OilLo` (16 of the 17 unfaithful notes on the held-out set). For an engineer who has to find the element, that
  is a real defect.
* **On this task the template beats the 3B model.** It is faithful by construction, because it only restates the
  facts. What the model adds is a sentence about consequences, and that sentence is where it can be wrong. The
  screenshot in [docs/DEMO.md](docs/DEMO.md) shows a note that passed every check and still gets the consequence
  backwards. Neither the gate nor the faithfulness rubric can catch that; the reviewer can. So the console defaults
  to the template, and the model is an option.
* **The faithfulness checker had a bug, found by the held-out set.** It did not read `TRUE`/`FALSE` as values, so
  it failed a correct note on a BOOL initial value. It was fixed after the first run. The first-run file keeps the
  old number (46/63). Re-scored from the same recorded answers, it is 47/63
  ([evals/results/holdout-model-after.json](evals/results/holdout-model-after.json)). The template went from 68/69
  to 69/69 on the same fix.
* The prompt was tuned on two dev pairs (pump station v2 → v3 and v3 → v4); the dev numbers are not blind.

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

With a local model (free, nothing leaves the machine): `ollama pull qwen2.5:3b-instruct`, then
`--model ollama/qwen2.5:3b-instruct`. New answers are recorded in `evals/cassettes/`. The console uses the recorded
answers only, unless `PLCLENS_WEB_LIVE=1`. A paid adapter for Claude (🔒, `--model anthropic/<model>`, needs
`ANTHROPIC_API_KEY`) is in the code but was never called. Nothing above needs it.

Evals: `python -m plclens.evals --set dev` (rules), `--model template` or `--model ollama/qwen2.5:3b-instruct`
(explanations). CI runs ruff, mypy (strict), pytest with an 85% coverage floor, the sample check, the held-out
checksum and `--verify` of every result file, with `PLCLENS_REPLAY_ONLY=1`.

## Limits

* **Synthetic projects only.** Six projects (pump station, conveyor, tank level control; compressor, boiler, mixer
  in the held-out set), all written for this repository. No vendor or customer program was used. They are small:
  2–4 POUs each.
* **Plain PLCopen XML only.** Siemens TIA Portal, Rockwell L5X/L5K, CODESYS project archives and other vendor
  formats are not read. Each would need its own adapter into the same model. Only PLCopen exports from tools that
  write TC6 XML 2.01 are in scope. The files are not validated against the XSD.
* **IEC languages.** ST, LD, FBD and SFC are analysed. Instruction List bodies and ST loops (`FOR`, `WHILE`,
  `REPEAT`) are kept as text: a difference there is reported as `logic_changed` (medium), not analysed. User-defined types,
  arrays of structures and graphical SFC transition conditions written in LD/FBD are not read.
* **Alarms and roles** come from a small `addData` extension (`urn:plc-lens:alarm`, `urn:plc-lens:role`). Without
  it, protection signals are recognised by name only (vocabulary in [docs/RULES.md](docs/RULES.md)).
* **The gate is conservative.** The polarity check works per output, so it can drop a true sentence ("stops when
  Fault is TRUE" where the run logic uses `NOT Fault`). A dropped claim is shown with its reason; nothing is lost
  silently.
* **Faithfulness is checked by rules** (`src/plclens/faithful.py`): the note must name the element, give the old
  and new value, state the right direction and not call a critical change harmless. That is a floor. No controls
  engineer has rated these explanations yet.
* The review console has no sign-in. It is a demo for one reviewer on one machine.

## Layout

```
src/plclens/   parser.py st.py expr.py model.py   reading PLCopen XML
               diff.py severity.py                changes and their severity (rules)
               llm.py faithful.py                 explanations, citation gate, cassettes
               docs.py web.py templates/ cli.py   documents, review console, command line
               evals.py                           scoring
samples/       three projects × five versions (written by scripts/make_samples.py)
evals/         dev/ holdout/ (projects, labels, first run) cassettes/ results/
docs/          RULES.md FORMAT.md DEMO.md
```

MIT licence. Author: Mykhailo Zvir.
