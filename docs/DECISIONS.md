# Rule decisions (rules v2)

The author of the held-out set worked from [RULES.md](RULES.md) alone, never the code, and noted 8 places where the
rules might part from a controls engineer's judgement ([evals/holdout/AUTHOR_NOTES.md](../evals/holdout/AUTHOR_NOTES.md)).
Each is decided below. Three changed the rules and the code (R1, R2, R8). Five keep the rule as written, with the
reason stated.

Standards are cited by name and subject only. Their texts are paid 🔒 and were not quoted, so no clause numbers are
given. What follows is how this tool classifies a change for review. It is not a safety assessment: whether a
modification is acceptable is decided under the site's management-of-change procedure, by people.

The first held-out run and its labels are untouched
([evals/holdout/first_run/](../evals/holdout/first_run/), [evals/holdout/pairs.json](../evals/holdout/pairs.json)).
The two labels these decisions move are listed in [evals/holdout/relabels-v2.json](../evals/holdout/relabels-v2.json).
`python -m plclens.evals --set holdout --labels v2` scores against them.

| # | Case (held-out example) | Rules v1 | Decision | Rules v2 |
|---|---|---|---|---|
| R1 | A high-limit setpoint used in both the latch and its reset (boiler `HiLimitTempSP` 95 → 98) | high | **Changed.** In a latched trip, the reset guard is the release condition, not the protective function. IEC 61511 treats resetting a tripped safety function as a separate, deliberate act, so the setpoint's effect on protection is the effect on the *set* side. Raising a high limit makes the trip act later: loosening. | **critical** |
| R2 | A burner pre-purge timer used only in SFC transitions (boiler `T_Purge` 30 → 20 s) | medium | **Changed.** Pre-purge before ignition is a safety function of combustion systems (EN 746-2; NFPA 85 for boilers, NFPA 86 for ovens and furnaces). It lives in the sequence, so the "protection-related" walk from outputs never reached it. `purge` joins the protection vocabulary. The timer rule gives protection-related timers **high**, in either direction, because whether longer is safer depends on what the timer does: a trip delay is safer shorter, a purge is safer longer. | **high** |
| R3 | A literal inside a setpoint expression (`DischTempTripSP - 5.0` → `- 3.0`) | critical | **Kept.** What protects is the effective threshold, the whole right-hand side. Moving the literal moves that threshold exactly as moving `SP` would, so the direction is decided on the whole side. | critical |
| R4 | `trip_added` has no "same conditions" clause, unlike `interlock_added` | — | **Kept, documented.** Adding a trip term only makes a trip-sense rule easier to fire, which is the safe direction; it is low either way. The ambiguous case (a single term replaced by two) comes out as `logic_changed`, which is reported and reviewed. No held-out label depends on it. | — |
| R5 | `task_changed` reported next to `pou_added` / `pou_removed` | medium | **Kept.** The task configuration (IEC 61131-3 resources and tasks) is a separate artefact: a POU that exists but is not scheduled never runs. The engineer has to see both. | medium |
| R6 | `io_removed` when the I/O was used only in a removed POU | high | **Kept.** The field device and its wiring are still there. The I/O list, the drawings and the panel must be updated, whatever happened to the logic. | high |
| R7 | Pairing of rules inside `CASE` / `ELSIF` by source order | — | **Kept, documented as a limit.** Branch edits that reorder conditions can pair the wrong rules, and the change then comes out as `logic_changed` rather than a finer kind. Nothing is lost, but it is less precise. A structural match of branches is future work. | — |
| R8 | A transition added or removed between two steps that exist in both versions | `output_added` medium / `output_removed` high | **Changed.** A path in a sequence is not an output. New kinds: `transition_added` (medium) and `transition_removed`. A removed transition is **critical** when its condition held a protection term (an abort or a safe-state path), otherwise high. | `transition_*` |

## Effect on the measured numbers

All from result files:

| | held-out, labels v1 | held-out, labels v2 |
|---|---|---|
| Changes found | 69/69 | 69/69 |
| Severity as labelled | 67/69 (the two R1/R2 cases now differ on purpose) | 69/69 |
| Critical changes found | 10/10 | 11/11 |

Files: [evals/results/holdout-after.json](../evals/results/holdout-after.json) (labels v1, current code) and
[evals/results/holdout-rules-v2.json](../evals/results/holdout-rules-v2.json) (labels v2). The dev set
([evals/results/dev.json](../evals/results/dev.json)) is unchanged at 46/46. No held-out pair has a transition
between existing steps, so R8 is covered by tests only (`tests/test_rules_v2.py`).
