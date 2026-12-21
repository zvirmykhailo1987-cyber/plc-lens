"""Hand-written labels (from docs/RULES.md). Writes ../pairs.json."""

import json
import os


def E(kind, path, sev):
    return {"kind": kind, "path": path, "severity": sev}


P = []


def pair(project, old, new, note, expected):
    P.append({"id": f"{project}-{old}-{new}", "project": project, "old": old, "new": new, "note": note, "expected": expected})


C1 = [
    E("setpoint_changed", "var:DischPressHiHiSP", "high"),
    E("setpoint_changed", "var:LoadPressSP", "medium"),
    E("timer_changed", "pou:CompControl/timer:T_DrainOpen", "medium"),
    E("alarm_changed", "alarm:Alm_SepFilter", "low"),
    E("io_added", "var:PSH_Disch", "low"),
    E("trip_added", "pou:Protection/out:Comp_Trip/term:PSH_Disch", "low"),
    E("setpoint_changed", "pou:Protection/out:Alm_HiDischTemp/term:DischTemp_PV,DischTempTripSP", "critical"),
]
C2 = [
    E("setpoint_changed", "var:OilPressLoSP", "critical"),
    E("timer_changed", "pou:Protection/timer:T_OilLo", "high"),
    E("trip_removed", "pou:Protection/out:Comp_Trip/term:Motor_OL", "critical"),
    E("task_changed", "task:Slow", "medium"),
    E("output_added", "pou:CompControl/out:Cooler_Fan2", "medium"),
]
C3 = [
    E("tag_renamed", "var:EStop_Healthy", "low"),
    E("contact_inverted", "pou:MotorStart/out:Run_Permit/term:Motor_OL", "critical"),
    E("alarm_added", "alarm:Alm_HiDischPress", "low"),
    E("io_remapped", "var:Drain_Valve", "high"),
    E("logic_changed", "pou:FanControl/out:Fan_Run", "medium"),
    E("output_removed", "pou:Protection/out:Alm_OilPress", "high"),
]
pair(
    "compressor",
    "v1",
    "v2",
    "Commissioning tune: HiHi pressure trip lowered, load pressure lowered, drain open time "
    "longer, separator alarm raised to medium, new mechanical PSH added to the trip, discharge temperature alarm "
    "margin cut from 5 to 3 K.",
    C1,
)
pair(
    "compressor",
    "v2",
    "v3",
    "Nuisance oil-pressure trips: low-oil setpoint lowered and its delay doubled; overload "
    "taken out of the trip chain (still in the run permit); slow task 100->200 ms; spare output now drives a second "
    "cooler fan.",
    C2,
)
pair(
    "compressor",
    "v3",
    "v4",
    "E-stop tag renamed, overload contact in the run permit inverted (thought NC wiring), "
    "pre-trip pressure alarm added, drain valve moved to a spare output, fan comparison GT->GE, oil alarm assignment "
    "deleted.",
    C3,
)

B1 = [
    E("setpoint_changed", "var:HiLimitTempSP", "high"),
    E("timer_changed", "pou:BMS_Seq/timer:T_Purge", "medium"),
    E("alarm_changed", "alarm:Alm_LowWaterPress", "medium"),
    E("io_remapped", "var:WaterTemp_PV", "high"),
]
B2 = [
    E("step_added", "pou:BMS_Seq/step:AirFail", "medium"),
    E("interlock_removed", "pou:BMS_Safety/out:Burner_Permit/term:GasPressLo_OK", "critical"),
    E("setpoint_changed", "pou:BMS_Limits/out:Alm_LowWaterPress/term:WaterPress_PV,WaterPressLoLoSP", "high"),
    E("setpoint_changed", "var:WaterTempSP", "medium"),
    E("timer_changed", "pou:BMS_Safety/timer:T_FlameLoss", "high"),
]
B3 = [
    E("tag_renamed", "var:HeatDemand", "low"),
    E("io_added", "var:Fan_Fb", "low"),
    E("interlock_added", "pou:BMS_Seq/transition:PrePurge->Ignition/term:Fan_Fb", "low"),
    E("interlock_added", "pou:BMS_Seq/transition:Idle->PrePurge/term:WaterPress_PV,WaterPressLoLoSP", "low"),
    E("setpoint_changed", "var:WaterPressLoLoSP", "critical"),
    E("step_changed", "pou:BMS_Seq/step:Lockout", "medium"),
    E("logic_changed", "pou:BMS_Limits/out:T_LowWater.IN", "high"),
    E("contact_inverted", "pou:BMS_Seq/transition:Lockout->Idle/term:LockoutReset", "high"),
]
pair(
    "boiler",
    "v1",
    "v2",
    "High-limit trip raised 95->98 degC, pre-purge shortened 30->20 s, low water pressure alarm "
    "demoted to low, temperature input moved to another analog channel.",
    B1,
)
pair(
    "boiler",
    "v2",
    "v3",
    "New AirFail branch after pre-purge, gas low-pressure switch bypassed in the burner permit, "
    "low-pressure alarm margin widened, flow setpoint 75->70, flame-loss delay 1->2 s.",
    B2,
)
pair(
    "boiler",
    "v3",
    "v4",
    "Heat request tag renamed, fan feedback input added to the purge transition, minimum water "
    "pressure added to the start transition, low-low pressure trip lowered 0.8->0.6, post-purge on lockout, "
    "low-water timer comparison < -> <=, lockout reset contact inverted in the sequence.",
    B3,
)

M1 = [
    E("setpoint_changed", "var:OverTempSP", "high"),
    E("setpoint_changed", "var:TargetA_kg", "medium"),
    E("interlock_removed", "pou:MixSeq/transition:Idle->DoseA/term:Door_Closed", "critical"),
    E("tag_renamed", "var:Agitator_OL", "low"),
]
M2 = [
    E("pou_added", "pou:ScaleCheck", "medium"),
    E("task_changed", "task:Main", "medium"),
    E("trip_removed", "pou:MixerSafety/out:Mixer_Trip/term:LSH_Tank", "critical"),
    E("timer_changed", "pou:MixSeq/timer:T_Mix", "medium"),
    E("parameter_changed", "pou:HeatCtl/param:C_Clean.PV", "medium"),
    E("alarm_changed", "alarm:Alm_CIP_Due", "low"),
]
M3 = [
    E("step_removed", "pou:MixSeq/step:Hold", "high"),
    E("pou_removed", "pou:Signals", "high"),
    E("task_changed", "task:Main", "medium"),
    E("io_removed", "var:LampTest_PB", "high"),
    E("io_removed", "var:Beacon", "high"),
    E("setpoint_changed", "pou:MixSeq/transition:Discharge->Idle/term:Weight_PV", "medium"),
    E("alarm_removed", "alarm:Alm_CIP_Due", "high"),
]
M4 = [
    E("logic_changed", "pou:MixerSafety/out:Mixer_Trip", "high"),
    E("trip_removed", "pou:HeatCtl/out:Heater_On/term:Agit_Permit", "critical"),
    E("io_added", "var:EStop_Mixer", "low"),
    E("interlock_added", "pou:MixerSafety/out:Agit_Permit/term:EStop_Mixer", "low"),
    E("value_changed", "var:Auto_Mode", "low"),
    E("type_changed", "var:Heat_Mode", "medium"),
]
M24 = [e for e in M2 if e["path"] != "alarm:Alm_CIP_Due"]
M24 += [e for e in M3 if e["path"] != "task:Main"]
pair(
    "mixer",
    "v1",
    "v2",
    "Over-temperature trip lowered 75->70, recipe A 400->420 kg, door switch dropped from the "
    "start transition, overload tag renamed.",
    M1,
)
pair(
    "mixer",
    "v2",
    "v3",
    "Scale settling check program added to the task, high level switch removed from the mixer "
    "trip, mix time 8->6 min, cleaning counter 20->25 batches, cleaning alarm raised to high.",
    M2,
)
pair(
    "mixer",
    "v3",
    "v4",
    "Hold step removed, beacon program with its two I/O points removed, discharge-empty weight "
    "5->2 kg, cleaning-due alarm deleted.",
    M3,
)
pair(
    "mixer",
    "v4",
    "v5",
    "Over-temperature comparison GT->GE, heater no longer cut on lost agitator permit, local "
    "e-stop added to the agitator permit, auto mode off after power-up, Heat_Mode INT->SINT.",
    M4,
)
pair("mixer", "v2", "v4", "Jump over two site visits (v3 and v4 edits together).", M24)

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pairs.json")
with open(out, "w", encoding="utf-8", newline="\n") as f:
    json.dump({"pairs": P}, f, indent=2, ensure_ascii=False)
    f.write("\n")
from collections import Counter

allx = [e for p in P for e in p["expected"]]
print(len(P), "pairs", len(allx), "expected")
print(Counter(e["kind"] for e in allx))
print(Counter(e["severity"] for e in allx))
