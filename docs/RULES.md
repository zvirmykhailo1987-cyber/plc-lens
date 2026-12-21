# What plc-lens reports, where, and how severe

This page is the contract of the diff engine. The code in `src/plclens/diff.py` and `src/plclens/severity.py`
implements it; the labelled eval sets are scored against it. A model never decides any of this.

## Paths

Every change is reported on one path. Paths are built from names, never from XML ids or positions.

| Element | Path |
|---|---|
| global variable | `var:<Name>` |
| variable declared in a POU | `pou:<Pou>/var:<Name>` |
| alarm defined on a variable | `alarm:<Name>` (or `pou:<Pou>/alarm:<Name>`) |
| POU | `pou:<Pou>` |
| what drives a target in a POU body (ST assignment, LD coil, FBD output) | `pou:<Pou>/out:<Target>` |
| the same inside an SFC action | `pou:<Pou>/action:<Action>/out:<Target>` |
| an input of a function block instance | `pou:<Pou>/out:<Instance>.<Input>` (for example `out:T_DryRun.IN`) |
| an SFC transition | `pou:<Pou>/transition:<FromStep>-><ToStep>` |
| an SFC step | `pou:<Pou>/step:<Step>` |
| a TON / TOF / TP preset | `pou:<Pou>/timer:<Instance>` |
| any other constant FB input | `pou:<Pou>/param:<Instance>.<Input>` |
| one term of a condition | `<out or transition path>/term:<Key>` |
| task | `task:<Name>` |

**Term key.** A condition is split into terms at its top level (see *junctions* below). A term that is one variable
or `NOT` one variable has that variable's name as key (`term:EStop_OK`, also for `NOT EStop_OK`). Any other term has
the names of all its variables, sorted case-insensitively and joined by commas, without spaces:
`Level_PV > HiHiSP` -> `term:HiHiSP,Level_PV`; `Temp_PV < TempSP - 2.0` -> `term:Temp_PV,TempSP`.
A term with no variable has its canonical text as key. Timer outputs are variables: `T_DryRun.Q`.

**Rules of an out.** Each statement or rung that drives a target is a rule:

* `assign`: `X := expr;` (also a normal or negated coil, an FBD output);
* `set`: `IF g THEN X := TRUE;` or a set coil, the guard `g` is the condition;
* `reset`: `IF g THEN X := FALSE;` or a reset coil;
* `when`: `IF g THEN X := expr;` with `expr` not a constant.

An `ELSIF c` branch has the guard `NOT <earlier conditions> AND c`; `ELSE` has `NOT <all earlier conditions>`.
`CASE` is read as `IF selector = label`. Rules of the same kind are paired in source order.

## Names that matter (decided from the name, never from a comment)

* **Protection names**: the variable name, lower-cased with underscores removed, contains `estop`, `emergency`,
  `trip`, `interlock`, `hihi`, `lolo`, `overload`, `overtemp`, `overpress`, `fault`, `permit`, `safety`, `guard`,
  `dryrun`, `protect`, `pullcord`, `lightcurtain`, `door`, `warn`, `prestart` or `purge` (rules v2, decision R2); or starts with `lsl`, `lsh`, `psl`,
  `psh`, `tsl` or `tsh`; or the raw lower-cased name ends with `_ol`; or the variable has the role `protection`
  (see `FORMAT.md`).
* **Trip names** (a subset: TRUE means *unsafe*): contains `trip`, `fault`, `hihi`, `lolo`, `overload`, `overtemp`,
  `overpress` or `dryrun`.
* **Alarm variables**: a variable with an alarm block, or a name starting with `Alm_` or `Alarm_` (any case).
* **Protection-related**: protection names, plus everything that feeds them. Starting from the outs whose target has a
  protection name, every variable in their rules is protection-related; if `T.Q` or `T.ET` of a timer instance `T` is
  among them, `T`, its preset and the out `T.IN` are too; repeat until nothing is added. The walk does not continue
  through a target with a `%Q` address (an actuator) and does not start from alarm variables.
* **Trip-sense target**: a target with a trip name, an alarm variable, or `T.IN` of a protection-related timer.

## Junctions: how a condition is split into terms

* A rule of kind `reset`, or any rule on a trip-sense target, is **trip-sense**: its condition (the guard; for `assign`
  the value) is split at a top-level `OR`. TRUE of a term means *stop / trip / alarm*.
* Every other rule is **permissive**: split at a top-level `AND`. Each term must be TRUE to allow the action.
  SFC transitions are permissive.
* If the top-level operator is not the splitting one, the whole condition is a single term.

## Change kinds

Two versions are compared after renames are applied (a renamed tag is not also reported as changed logic).

| Kind | Path | When | Severity |
|---|---|---|---|
| `interlock_removed` | term | a term of a permissive junction is gone and the rule kept at least one term, or no term was added | **critical** if the term has a variable with a protection name or a protection-related timer output; else **high** |
| `interlock_added` | term | a new term in a permissive junction (same conditions) | low |
| `trip_removed` | term | a term of a trip-sense junction is gone (same conditions) | **critical** if the target or the term is protection-related; else **high** |
| `trip_added` | term | a new term in a trip-sense junction | low |
| `contact_inverted` | term | `X` became `NOT X` or the reverse | **critical** if `X` has a protection name or is a protection-related timer output; else **high** |
| `setpoint_changed` | `var:` path | the initial value of a numeric, non-I/O variable changed | see *setpoints* |
| `setpoint_changed` | term | a term kept its shape and variables and only a literal changed (`Level_PV > 85.0` -> `> 90.0`); one per out and per (old, new) pair, on the first rule in source order | see *setpoints* |
| `timer_changed` | `timer:` | a TON/TOF/TP preset changed | **high** if the timer is protection-related, else medium |
| `parameter_changed` | `param:` | another constant FB input changed | high if the instance is protection-related, else medium |
| `logic_changed` | out | anything else in the rules of an out: a term changed in another way, rules added or removed with terms on both sides and none in common, a rewritten expression | **high** if a changed term contains a protection name, else medium. At most one per out |
| `output_added` / `output_removed` | out | a target is driven where it was not / no longer driven | medium / high |
| `transition_added` / `transition_removed` | `transition:A->B` | an SFC transition between two steps that exist in both versions (rules v2, decision R8) | medium / **critical** if the removed condition had a protection term, else high |
| `io_remapped` | var | the `%I`/`%Q` address changed | high |
| `io_added` / `io_removed` | var | an I/O variable appeared / disappeared | low / high |
| `tag_renamed` | new var path | a variable disappeared and another appeared in the same scope with the same type and the same address (or, without an address, the same type, initial value and non-empty documentation) | low |
| `type_changed` | var | the declared type changed | medium |
| `value_changed` | var | the initial value of any other variable changed | low |
| `alarm_added` / `alarm_removed` | alarm | alarm block or alarm variable added / removed | low / high |
| `alarm_changed` | alarm | priority or message changed | medium if the priority went down (high > medium > low), else low |
| `step_added` / `step_removed` | step | SFC step | medium / high |
| `step_changed` | step | the actions attached to a step changed | medium |
| `pou_added` / `pou_removed` | pou | | medium / high |
| `task_changed` | task | interval, priority or the POUs it runs | medium |

Not reported separately (they are part of a bigger change already reported): anything inside an added or removed POU;
the out of an alarm or I/O variable that was itself added or removed; transitions into or out of an added or removed
step, and the outs of actions used only by such steps; non-I/O, non-alarm variables that were only declared or
undeclared.

### Setpoints

For each place the setpoint is used in a comparison:

* *protective when TRUE* if the comparison sits (with an even number of `NOT`s) in a trip-sense rule; *protective
  when FALSE* in a permissive one (an odd number of `NOT`s swaps the two);
* the new value *loosens* the protection if it makes a comparison that is protective when TRUE harder to become
  TRUE, or one that is protective when FALSE easier to become TRUE (`PV > SP`: raising `SP` makes it harder).

*Latched trips* (rules v2, decision R1): when an out has a `set` rule whose guard uses the setpoint, its `reset`
rules are the release condition and are not counted.

A setpoint is protection-related if the variable is (for a `var:` change) or if the term has a protection-name
variable or the target is protection-related (for a literal in a term).

| | Severity |
|---|---|
| protection-related and every use loosens | **critical** |
| protection-related otherwise | **high** |
| not protection-related | medium |

## Literals

`85.0` and `85` are the same value; `T#1m30s`, `T#90s` and `TIME#90000ms` are the same value; `TRUE`, `true`;
`16#FF` and `255`; `REAL#85.0` and `85`.
