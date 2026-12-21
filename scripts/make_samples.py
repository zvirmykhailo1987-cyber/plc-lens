"""Builds the synthetic sample projects in samples/ (original, written for this repository; no vendor or customer file).

Each project has a base version and later versions with the kind of edits that happen on site: a setpoint moved, an
interlock taken out to get a line running, a contact inverted, a new alarm, a tag renamed, a timer changed.

    python scripts/make_samples.py          # write
    python scripts/make_samples.py --check  # fail if a file differs from what this script writes
"""

from __future__ import annotations

import copy
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plclens.xmlgen import C, Coil, Fbd, P, ProjectSpec, S, SfcSpec  # noqa: E402

OUT = ROOT / "samples"

# --------------------------------------------------------------------------------------------------------------------
# 1. Pump station: a sump with two level switches, an analogue level, one pump, LD motor logic and ST level logic.
# --------------------------------------------------------------------------------------------------------------------

LEVEL_ST = """
(* Level scaling 4-20 mA raw 0..27648 -> 0..100 % *)
Level_PV := INT_TO_REAL(Level_Raw) * 100.0 / 27648.0;

(* Automatic demand with hysteresis *)
IF Level_PV >= LevelStartSP THEN
    AutoDemand := TRUE;
ELSIF Level_PV <= LevelStopSP THEN
    AutoDemand := FALSE;
END_IF;

(* Dry-run protection: low level switch lost while the pump runs *)
T_DryRun(IN := NOT LSL_Sump AND Pump1_Run, PT := T#5s);
DryRunTrip := T_DryRun.Q OR (DryRunTrip AND NOT ResetPB);

Alm_HighLevel := Level_PV > LevelHiHiSP;
Alm_DryRun := DryRunTrip;
Horn := Alm_HighLevel OR Alm_DryRun OR Pump1_Overload;
"""


def pump_v1() -> ProjectSpec:
    p = ProjectSpec("PumpStation", "1")
    p.g("StartPB", "BOOL", address="%IX0.0", doc="Start push button, NO")
    p.g("StopPB", "BOOL", address="%IX0.1", doc="Stop push button, NC wired, TRUE when released")
    p.g("EStop_OK", "BOOL", address="%IX0.2", doc="Emergency stop chain healthy", role="protection")
    p.g("Pump1_Overload", "BOOL", address="%IX0.3", doc="Motor protection relay tripped")
    p.g("LSL_Sump", "BOOL", address="%IX0.4", doc="Low level switch, TRUE when wet")
    p.g("AutoSel", "BOOL", address="%IX0.5", doc="Selector in AUTO")
    p.g("ResetPB", "BOOL", address="%IX0.6", doc="Alarm reset push button")
    p.g("Level_Raw", "INT", address="%IW0", doc="Sump level transmitter, 4-20 mA")
    p.g("Pump1_Run", "BOOL", address="%QX0.0", doc="Pump 1 contactor")
    p.g("Horn", "BOOL", address="%QX0.1", doc="Alarm horn")
    p.g("Level_PV", "REAL", doc="Sump level in %")
    p.g("AutoDemand", "BOOL", doc="Level asks for pumping")
    p.g("DryRunTrip", "BOOL", doc="Latched dry-run trip")
    p.g("Alm_HighLevel", "BOOL", alarm=("high", "Sump level high-high"))
    p.g("Alm_DryRun", "BOOL", alarm=("high", "Pump 1 dry-run trip"))
    p.k("LevelStartSP", "REAL", initial="70.0", doc="Start pumping above this level, %")
    p.k("LevelStopSP", "REAL", initial="20.0", doc="Stop pumping below this level, %")
    p.k("LevelHiHiSP", "REAL", initial="90.0", doc="High-high level alarm, %")

    motor = p.pou("PumpCtrl")
    motor.body = (
        "LD",
        [
            Coil(
                S(
                    P(S(C("AutoSel"), C("AutoDemand")), S(C("AutoSel", negated=True), P(C("StartPB"), C("Pump1_Run")))),
                    C("StopPB"),
                    C("EStop_OK"),
                    C("Pump1_Overload", negated=True),
                    C("DryRunTrip", negated=True),
                ),
                "Pump1_Run",
            ),
        ],
    )
    lvl = p.pou("LevelLogic")
    lvl.var("localVars", "T_DryRun", "TON")
    lvl.body = ("ST", LEVEL_ST)
    p.tasks.append(("MainTask", "T#100ms", "1", ["LevelLogic", "PumpCtrl"]))
    return p


def pump_versions() -> list[tuple[str, ProjectSpec]]:
    v1 = pump_v1()

    v2 = copy.deepcopy(v1)  # commissioning tune: start later, give the switch more time
    v2.version = "2"
    v2.gvar("LevelStartSP").initial = "75.0"
    lvl = v2.find("LevelLogic")
    assert lvl.body is not None
    lvl.body = ("ST", LEVEL_ST.replace("PT := T#5s", "PT := T#8s"))

    v3 = copy.deepcopy(v2)  # nuisance trips: overload contact jumpered in software; a new alarm for the selector
    v3.version = "3"
    motor = v3.find("PumpCtrl")
    motor.body = (
        "LD",
        [
            Coil(
                S(
                    P(S(C("AutoSel"), C("AutoDemand")), S(C("AutoSel", negated=True), P(C("StartPB"), C("Pump1_Run")))),
                    C("StopPB"),
                    C("EStop_OK"),
                    C("DryRunTrip", negated=True),
                ),
                "Pump1_Run",
            ),
        ],
    )
    v3.g("Alm_ManualMode", "BOOL", alarm=("low", "Pump 1 in manual"))
    lvl3 = v3.find("LevelLogic")
    assert lvl3.body is not None
    lvl3.body = ("ST", lvl3.body[1] + "Alm_ManualMode := NOT AutoSel;\n")

    v4 = copy.deepcopy(v3)  # wrong edit: e-stop contact inverted; start button tag renamed to the new standard
    v4.version = "4"
    motor4 = v4.find("PumpCtrl")
    assert motor4.body is not None
    motor4.body = (
        "LD",
        [
            Coil(
                S(
                    P(S(C("AutoSel"), C("AutoDemand")), S(C("AutoSel", negated=True), P(C("Start_PB"), C("Pump1_Run")))),
                    C("StopPB"),
                    C("EStop_OK", negated=True),
                    C("DryRunTrip", negated=True),
                ),
                "Pump1_Run",
            ),
        ],
    )
    v4.gvar("StartPB").name = "Start_PB"

    v5 = copy.deepcopy(v4)  # panel rewired: contactor moved to another output; the task made slower
    v5.version = "5"
    v5.gvar("Pump1_Run").address = "%QX0.2"
    v5.tasks[0] = ("MainTask", "T#200ms", "1", ["LevelLogic", "PumpCtrl"])
    return [("v1", v1), ("v2", v2), ("v3", v3), ("v4", v4), ("v5", v5)]


# --------------------------------------------------------------------------------------------------------------------
# 2. Conveyor: SFC start sequence with a warning horn, FBD belt monitoring, ST alarms.
# --------------------------------------------------------------------------------------------------------------------


def conveyor_v1() -> ProjectSpec:
    p = ProjectSpec("ConveyorLine", "1")
    p.g("StartCmd", "BOOL", address="%IX1.0", doc="Start command from the line panel")
    p.g("StopCmd", "BOOL", address="%IX1.1", doc="Stop command")
    p.g("PullCord_OK", "BOOL", address="%IX1.2", doc="Pull-cord switches healthy along the belt", role="protection")
    p.g("BeltAlign_OK", "BOOL", address="%IX1.3", doc="Belt misalignment switches healthy")
    p.g("Motor_OL", "BOOL", address="%IX1.4", doc="Drive motor overload")
    p.g("SpeedPulse_Hz", "REAL", address="%ID4", doc="Speed sensor frequency from the tail pulley")
    p.g("Motor_Run", "BOOL", address="%QX1.0", doc="Belt drive contactor")
    p.g("WarnHorn", "BOOL", address="%QX1.1", doc="Pre-start warning horn")
    p.g("BeltSlip", "BOOL", doc="Belt slipping or stalled")
    p.g("Fault", "BOOL", doc="Any fault that stops the belt")
    p.g("Alm_BeltSlip", "BOOL", alarm=("high", "Belt slip / zero speed"))
    p.g("Alm_Misalign", "BOOL", alarm=("medium", "Belt misalignment"))
    p.k("MinSpeed_Hz", "REAL", initial="8.0", doc="Below this speed while running the belt is slipping")

    seq = p.pou("BeltSequence")
    seq.var("localVars", "T_Warn", "TON").var("localVars", "T_Run", "TON")
    seq.body = (
        "SFC",
        SfcSpec(
            steps=[("Idle", True), ("Warning", False), ("Running", False), ("Stopping", False)],
            transitions=[
                ("Idle", "Warning", "StartCmd AND PullCord_OK AND NOT Fault"),
                ("Warning", "Running", "T_Warn.Q"),
                ("Warning", "Idle", "StopCmd OR NOT PullCord_OK"),
                ("Running", "Stopping", "StopCmd OR Fault OR NOT PullCord_OK"),
                ("Stopping", "Idle", "NOT Motor_Run"),
            ],
            action_blocks={"Warning": [("N", "A_Warn")], "Running": [("N", "A_Run")]},
        ),
    )
    seq.actions = {
        "A_Warn": "WarnHorn := TRUE;\nT_Warn(IN := TRUE, PT := T#5s);",
        "A_Run": "Motor_Run := PullCord_OK AND NOT Fault;\nT_Run(IN := Motor_Run, PT := T#3s);",
    }
    mon = p.pou("BeltMonitor")
    mon.var("localVars", "T_Slip", "TON")
    mon.body = (
        "FBD",
        [
            Fbd("BeltSlip", ("TON", "T_Slip", ("AND", "Motor_Run", ("LT", "SpeedPulse_Hz", "MinSpeed_Hz")), "T#2s")),
            Fbd("Fault", ("OR", "BeltSlip", "Motor_OL", ("NOT", "BeltAlign_OK"))),
            Fbd("Alm_BeltSlip", "BeltSlip"),
            Fbd("Alm_Misalign", ("NOT", "BeltAlign_OK")),
        ],
    )
    p.tasks.append(("Cyclic", "T#50ms", "1", ["BeltMonitor", "BeltSequence"]))
    return p


def conveyor_versions() -> list[tuple[str, ProjectSpec]]:
    v1 = conveyor_v1()

    v2 = copy.deepcopy(v1)  # operators complain about the wait: warning horn shortened
    v2.version = "2"
    v2.find("BeltSequence").actions["A_Warn"] = "WarnHorn := TRUE;\nT_Warn(IN := TRUE, PT := T#2s);"

    v3 = copy.deepcopy(v2)  # a pull-cord switch was faulty: its check taken out of the start condition
    v3.version = "3"
    seq3 = v3.find("BeltSequence")
    assert seq3.body is not None
    spec3 = copy.deepcopy(seq3.body[1])
    spec3.transitions[0] = ("Idle", "Warning", "StartCmd AND NOT Fault")
    seq3.body = ("SFC", spec3)

    v4 = copy.deepcopy(v3)  # slip detection made less sensitive and slower; misalignment alarm downgraded
    v4.version = "4"
    v4.gvar("MinSpeed_Hz").initial = "5.0"
    mon4 = v4.find("BeltMonitor")
    assert mon4.body is not None
    fb = list(mon4.body[1])
    fb[0] = Fbd("BeltSlip", ("TON", "T_Slip", ("AND", "Motor_Run", ("LT", "SpeedPulse_Hz", "MinSpeed_Hz")), "T#4s"))
    mon4.body = ("FBD", fb)
    v4.gvar("Alm_Misalign").alarm = ("low", "Belt misalignment")

    v5 = copy.deepcopy(v4)  # a jog step for maintenance; the overload no longer stops the belt
    v5.version = "5"
    seq5 = v5.find("BeltSequence")
    assert seq5.body is not None
    spec5 = copy.deepcopy(seq5.body[1])
    spec5.steps.append(("Jog", False))
    spec5.transitions.append(("Idle", "Jog", "JogPB AND PullCord_OK"))
    spec5.transitions.append(("Jog", "Idle", "NOT JogPB"))
    spec5.action_blocks["Jog"] = [("N", "A_Jog")]
    seq5.body = ("SFC", spec5)
    seq5.actions["A_Jog"] = "Motor_Run := PullCord_OK;"
    v5.g("JogPB", "BOOL", address="%IX1.5", doc="Jog push button on the maintenance box")
    mon5 = v5.find("BeltMonitor")
    assert mon5.body is not None
    fb5 = list(mon5.body[1])
    fb5[1] = Fbd("Fault", ("OR", "BeltSlip", ("NOT", "BeltAlign_OK")))
    mon5.body = ("FBD", fb5)
    return [("v1", v1), ("v2", v2), ("v3", v3), ("v4", v4), ("v5", v5)]


# --------------------------------------------------------------------------------------------------------------------
# 3. Tank: inlet valve on level with hysteresis, high-high trip, low-low pump protection, heater with overtemperature.
# --------------------------------------------------------------------------------------------------------------------

TANK_ST = """
(* Inlet valve: fill between the two setpoints, never above high-high *)
IF Level_PV < FillStartSP AND NOT HiHiTrip THEN
    InletValve := TRUE;
END_IF;
IF Level_PV > FillStopSP OR HiHiTrip OR NOT EStop_OK THEN
    InletValve := FALSE;
END_IF;

(* Heater: hold the temperature, cut on overtemperature or low level *)
IF Temp_PV < TempSP - 2.0 AND HeaterPermit THEN
    Heater := TRUE;
ELSIF Temp_PV > TempSP THEN
    Heater := FALSE;
END_IF;
IF OverTempTrip OR LoLoTrip OR NOT EStop_OK THEN
    Heater := FALSE;
END_IF;
"""


def tank_v1() -> ProjectSpec:
    p = ProjectSpec("TankLevel", "1")
    p.g("Level_PV", "REAL", address="%ID0", doc="Tank level, %")
    p.g("Temp_PV", "REAL", address="%ID4", doc="Tank temperature, degC")
    p.g("EStop_OK", "BOOL", address="%IX2.0", doc="Emergency stop chain healthy")
    p.g("LSHH_Tank", "BOOL", address="%IX2.1", doc="Independent high-high level switch, TRUE = high-high")
    p.g("OutletPumpReq", "BOOL", address="%IX2.2", doc="Downstream asks for product")
    p.g("InletValve", "BOOL", address="%QX2.0", doc="Inlet solenoid valve")
    p.g("OutletPump", "BOOL", address="%QX2.1", doc="Outlet pump contactor")
    p.g("Heater", "BOOL", address="%QX2.2", doc="Heater contactor")
    p.g("HiHiTrip", "BOOL", doc="High-high level trip")
    p.g("LoLoTrip", "BOOL", doc="Low-low level trip, protects the outlet pump and the heater")
    p.g("OverTempTrip", "BOOL", doc="Overtemperature trip")
    p.g("HeaterPermit", "BOOL", doc="Heater may run")
    p.g("Alm_HiHi", "BOOL", alarm=("high", "Tank level high-high"))
    p.g("Alm_LoLo", "BOOL", alarm=("high", "Tank level low-low"))
    p.g("Alm_OverTemp", "BOOL", alarm=("high", "Tank overtemperature"))
    p.k("FillStartSP", "REAL", initial="40.0", doc="Open the inlet below this level, %")
    p.k("FillStopSP", "REAL", initial="80.0", doc="Close the inlet above this level, %")
    p.k("HiHiSP", "REAL", initial="90.0", doc="High-high trip, %")
    p.k("LoLoSP", "REAL", initial="10.0", doc="Low-low trip, %")
    p.k("TempSP", "REAL", initial="60.0", doc="Temperature setpoint, degC")
    p.k("OverTempSP", "REAL", initial="80.0", doc="Overtemperature trip, degC")

    prot = p.pou("Protections")
    prot.body = (
        "FBD",
        [
            Fbd("HiHiTrip", ("OR", ("GT", "Level_PV", "HiHiSP"), "LSHH_Tank")),
            Fbd("LoLoTrip", ("LT", "Level_PV", "LoLoSP")),
            Fbd("OverTempTrip", ("GT", "Temp_PV", "OverTempSP")),
            Fbd("HeaterPermit", ("AND", ("GT", "Level_PV", "25.0"), "EStop_OK", ("NOT", "LoLoTrip"))),
            Fbd("Alm_HiHi", "HiHiTrip"),
            Fbd("Alm_LoLo", "LoLoTrip"),
            Fbd("Alm_OverTemp", "OverTempTrip"),
        ],
    )
    ctl = p.pou("TankControl")
    ctl.body = ("ST", TANK_ST)
    pump = p.pou("OutletPumpCtrl")
    pump.body = (
        "LD",
        [Coil(S(C("OutletPumpReq"), C("EStop_OK"), C("LoLoTrip", negated=True)), "OutletPump")],
    )
    p.tasks.append(("Fast", "T#20ms", "0", ["Protections"]))
    p.tasks.append(("Slow", "T#200ms", "5", ["OutletPumpCtrl", "TankControl"]))
    return p


def tank_versions() -> list[tuple[str, ProjectSpec]]:
    v1 = tank_v1()

    v2 = copy.deepcopy(v1)  # to get more product in the tank: high-high raised
    v2.version = "2"
    v2.gvar("HiHiSP").initial = "97.0"

    v3 = copy.deepcopy(v2)  # the independent switch kept tripping: dropped from the trip
    v3.version = "3"
    prot3 = v3.find("Protections")
    assert prot3.body is not None
    fb3 = list(prot3.body[1])
    fb3[0] = Fbd("HiHiTrip", ("GT", "Level_PV", "HiHiSP"))
    prot3.body = ("FBD", fb3)

    v4 = copy.deepcopy(v3)  # overtemperature alarm removed from the HMI list; a door switch added to the heater permit
    v4.version = "4"
    prot4 = v4.find("Protections")
    assert prot4.body is not None
    fb4 = [f for f in prot4.body[1] if f.target != "Alm_OverTemp"]
    fb4 = [
        Fbd("HeaterPermit", ("AND", ("GT", "Level_PV", "25.0"), "EStop_OK", ("NOT", "LoLoTrip"), "PanelDoor_Closed"))
        if f.target == "HeaterPermit"
        else f
        for f in fb4
    ]
    prot4.body = ("FBD", fb4)
    v4.globals = [g for g in v4.globals if g.name != "Alm_OverTemp"]
    v4.g("PanelDoor_Closed", "BOOL", address="%IX2.3", doc="Heater panel door closed")

    v5 = copy.deepcopy(v4)  # heater band changed; low-low no longer stops the outlet pump
    v5.version = "5"
    ctl5 = v5.find("TankControl")
    ctl5.body = ("ST", TANK_ST.replace("TempSP - 2.0", "TempSP - 5.0"))
    pump5 = v5.find("OutletPumpCtrl")
    pump5.body = ("LD", [Coil(S(C("OutletPumpReq"), C("EStop_OK")), "OutletPump")])
    return [("v1", v1), ("v2", v2), ("v3", v3), ("v4", v4), ("v5", v5)]


PROJECTS: dict[str, Callable[[], list[tuple[str, ProjectSpec]]]] = {
    "pump_station": pump_versions,
    "conveyor": conveyor_versions,
    "tank_level": tank_versions,
}


def build() -> dict[Path, bytes]:
    files: dict[Path, bytes] = {}
    for folder, make in PROJECTS.items():
        for tag, spec in make():
            files[OUT / folder / f"{tag}.xml"] = spec.to_xml()
    return files


def main() -> int:
    check = "--check" in sys.argv
    bad = 0
    for path, data in build().items():
        if check:
            if not path.exists() or path.read_bytes() != data:
                print(f"differs: {path.relative_to(ROOT)}")
                bad += 1
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            print(f"wrote {path.relative_to(ROOT)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
