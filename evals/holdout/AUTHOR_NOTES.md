# Held-out set: author notes

Written blind: only `docs/RULES.md`, `docs/FORMAT.md`, `evals/HOLDOUT_FORMAT.md` and `samples/conveyor/v1.xml` were
read. `plclens parse --strict` was run only to check that each file is read as intended (all 13 files: no warnings).
Labels come from reading RULES.md, not from `diff`.

Projects (synthetic, own design): `compressor` (screw air compressor package: ST protection, LD star-delta start,
ST load/unload with ELSIF, FBD fan and separator), `boiler` (hot-water gas burner: SFC burner sequence with selection
divergences and jumps, LD safety rungs with a parallel branch, a timer block, set and reset coils and negated contacts,
ST limits, ST CASE temperature control), `mixer` (batch mixer: SFC dosing sequence, FBD trips with a timer block, ST
CASE + ELSIF heater with a CTU, a program added and another removed). Generator: `_gen/gen_all.py`; labels:
`_gen/pairs_src.py`, which writes `pairs.json`.

11 pairs, 69 expected changes (10 critical, 22 high, 23 medium, 14 low).

## Pairs

* **compressor v1->v2**: HiHi pressure 10.5->10.0 (tightens: high), load pressure 7.0->6.5 (process: medium), drain
  open time 3->5 s, separator alarm priority low->medium, new mechanical high-pressure switch `PSH_Disch` in the trip
  (I/O added + trip added), alarm margin `DischTempTripSP - 5.0` -> `- 3.0` (term literal; makes the alarm harder to
  become TRUE in a trip-sense rule, `DischTempTripSP` has a protection name: critical).
* **compressor v2->v3**: `OilPressLoSP` 1.2->0.8 (its only use is `T_OilLo.IN`, trip-sense as the IN of a
  protection-related timer; loosens: critical), `T_OilLo` 5->10 s (high), `Motor_OL` removed from `Comp_Trip`
  (critical), task Slow 100->200 ms, spare output `Cooler_Fan2` now driven (output added).
* **compressor v3->v4**: `EStop_OK` -> `EStop_Healthy` (same address), `NOT Motor_OL` -> `Motor_OL` in the LD run
  permit rung (critical), new alarm `Alm_HiDischPress` with its assignment (its out is not reported), `Drain_Valve`
  %QX0.3 -> %QX0.7, Fan FBD GT -> GE (term kept its key, changed shape, no protection name: medium),
  `Alm_OilPress := T_OilLo.Q;` deleted while the alarm variable stays declared (output removed: high).
* **boiler v1->v2**: high-limit `HiLimitTempSP` 95->98 (see ambiguity 1: high), pre-purge 30->20 s (see ambiguity 2:
  medium), low water pressure alarm medium->low (priority down: medium), `WaterTemp_PV` %ID20 -> %ID24.
* **boiler v2->v3**: new step `AirFail` as a second branch after `PrePurge` (step added only; its two transitions are
  into/out of the added step, its action `A_Lockout` already existed), `GasPressLo_OK` (role protection) removed from
  the LD burner permit (critical), alarm literal `+ 0.2` -> `+ 0.5` (tightens, term has `WaterPressLoLoSP`: high), flow
  setpoint 75->70 (medium), `T_FlameLoss` 1->2 s (its Q sets `Flame_Fault`: high).
* **boiler v3->v4**: `Heat_Request` -> `HeatDemand` (no address; same type, no initial value, same documentation),
  new input `Fan_Fb` plus a new term in `PrePurge->Ignition`, new term `WaterPress_PV > WaterPressLoLoSP` in
  `Idle->PrePurge`, `WaterPressLoLoSP` 0.8->0.6 (three uses in v4: `T_LowWater.IN`, the alarm, the new transition term;
  all three loosen: critical), `Lockout` step also runs `A_PostPurge` (step changed; the action already existed, so no
  new outs), `T_LowWater.IN` `<` -> `<=` (logic changed, term has `WaterPressLoLoSP`: high), `LockoutReset` ->
  `NOT LockoutReset` in `Lockout->Idle` (no protection name, not a timer output: high).
* **mixer v1->v2**: `OverTempSP` 75->70 (tightens: high), `TargetA_kg` 400->420 (medium), `Door_Closed` removed
  from the `Idle->DoseA` transition (critical), `Agit_OL` -> `Agitator_OL` (same address).
* **mixer v2->v3**: program `ScaleCheck` added (only local variables, everything inside not reported) and added to task
  Main (task changed), `LSH_Tank` removed from the FBD `Mixer_Trip` OR (critical), `T_Mix` 8->6 min (only used in a
  transition: medium), CTU `C_Clean.PV` 20->25 (medium), `Alm_CIP_Due` low->high (priority up: low).
* **mixer v3->v4**: step `Hold` with its action `A_Hold` removed (step removed only), program `Signals` removed and
  dropped from task Main, its two I/O points `LampTest_PB` and `Beacon` removed (I/O removed: high each), literal
  `Weight_PV < 5.0` -> `< 2.0` in `Discharge->Idle` (medium), alarm variable `Alm_CIP_Due` and its assignment deleted.
* **mixer v4->v5**: `Mixer_Trip` comparison GT -> GE (term contains `OverTempSP`: high), `OR NOT Agit_Permit`
  removed from the heater reset (`IF Mixer_Trip THEN Heater_On := FALSE`; the rule kept `Mixer_Trip`; `Agit_Permit`
  is a protection name: critical), new input `EStop_Mixer` added to the FBD AND of `Agit_Permit`, `Auto_Mode` initial
  TRUE -> FALSE (BOOL: value changed), `Heat_Mode` INT -> SINT (initial value unchanged).
* **mixer v2->v4** (jump): v3 and v4 together. `task:Main` once. `Alm_CIP_Due` changed priority in v3 and is gone in
  v4: only `alarm_removed`.

## Labels I found ambiguous and how I decided

1. **Setpoint used in a reset rule (boiler `HiLimitTempSP`).** It is used in the set guard
   `WaterTemp_PV > HiLimitTempSP` and in the reset guard `LockoutReset AND WaterTemp_PV < HiLimitTempSP - 10.0`.
   RULES makes every reset rule trip-sense, so the reset comparison counts as "protective when TRUE"; raising the
   setpoint makes it easier to become TRUE, which by the rule is *not* loosening. So not every use loosens -> **high**,
   although an engineer would call raising a high-limit trip a loosening (critical). Labelled high, by the letter.
2. **Purge timer only used in an SFC transition (boiler `T_Purge`, mixer `T_Mix`).** The protection-related walk starts
   from outs; transitions are not outs, so `T_Purge` is not protection-related and its change is **medium**, although
   a shorter pre-purge is a real burner-safety change. Labelled medium.
3. **Term setpoint direction.** For `DischTemp_PV > DischTempTripSP - 5.0` -> `- 3.0` I treat the literal as moving
   the effective threshold up (harder to be TRUE) -> loosens -> critical. The rule text talks about raising `SP` in
   `PV > SP`; I applied it to the whole right-hand side.
4. **`trip_added` has no "same conditions" clause**, unlike `interlock_added`. A single-term trip-sense rule whose
   only term is replaced (e.g. `A := X` -> `A := X AND NOT Y`) could be read as `logic_changed` (the removal fails the
   conditions) or as `trip_added` + `logic_changed`. I removed such an edit from the set to keep the labels clean.
5. **Task membership vs added/removed POU.** "Anything inside an added or removed POU" is not reported; the task that
   runs it is not inside the POU, so I labelled `task_changed` (medium) next to `pou_added` / `pou_removed`.
6. **Removed I/O used only inside a removed POU** (`LampTest_PB`, `Beacon`): labelled `io_removed` (high), since only
   non-I/O variables are exempted when only undeclared.
7. **Rule pairing with CASE/ELSIF.** In `Heater_On` (mixer) the edited reset rule is the last of three reset rules, so
   source-order pairing is unambiguous; edits inside CASE branches were avoided on purpose.
8. **Alarm assignment deleted, alarm still declared** (`Alm_OilPress`): labelled `output_removed` (high), not
   `alarm_removed`, because the alarm block and variable still exist.
