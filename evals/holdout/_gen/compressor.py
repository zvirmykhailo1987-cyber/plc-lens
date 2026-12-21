"""Oil-injected screw air compressor package. v1 base, v2..v4 accumulate site edits."""

from plcx import Graph, V, pou, project


def build(v):
    estop = "EStop_Healthy" if v >= 4 else "EStop_OK"

    # ---------------- Protection (ST)
    trip_terms = [f"NOT {estop}"]
    if v < 3:
        trip_terms.append("Motor_OL")
    trip_terms += ["T_OilLo.Q", "DischPress_PV > DischPressHiHiSP", "DischTemp_PV > DischTempTripSP"]
    if v >= 2:
        trip_terms.append("PSH_Disch")
    prot = f"""
T_OilLo(IN := Motor_Run AND OilPress_PV < OilPressLoSP, PT := {"T#10s" if v >= 3 else "T#5s"});
Comp_Trip := {" OR ".join(trip_terms)};
Alm_HiDischTemp := DischTemp_PV > DischTempTripSP - {"3.0" if v >= 2 else "5.0"};
"""
    if v < 4:
        prot += "Alm_OilPress := T_OilLo.Q;\n"
    if v >= 4:
        prot += "Alm_HiDischPress := DischPress_PV > DischPressHiHiSP - 0.5;\n"
    p_prot = pou("Protection", [V("T_OilLo", "TON")], "ST", prot)

    # ---------------- MotorStart (LD)
    g = Graph()
    r = g.rail()
    c1 = g.contact(estop, [(r, None)])
    c2 = g.contact("Comp_Trip", [(c1, None)], negated=True)
    c3 = g.contact("Motor_OL", [(c2, None)], negated=(v < 4))
    g.coil("Run_Permit", [(c3, None)])
    r = g.rail()
    c1 = g.contact("StartPB", [(r, None)])
    c2 = g.contact("Run_Permit", [(c1, None)])
    g.coil("Motor_Run", [(c2, None)], storage="set")
    r = g.rail()
    c1 = g.contact("StopPB", [(r, None)])
    c2 = g.contact("Run_Permit", [(r, None)], negated=True)
    g.coil("Motor_Run", [(c1, None), (c2, None)], storage="reset")
    r = g.rail()
    c1 = g.contact("Motor_Run", [(r, None)])
    pt = g.inv("T#6s")
    b = g.block("TON", [("IN", (c1, None), False), ("PT", (pt, None), False)], outs=("Q", "ET"), instance="T_StarDelta")
    g.coil("Delta_Cont", [(b, "Q")])
    r = g.rail()
    c1 = g.contact("Motor_Run", [(r, None)])
    c2 = g.contact("Delta_Cont", [(c1, None)], negated=True)
    g.coil("Star_Cont", [(c2, None)])
    p_ld = pou("MotorStart", [V("T_StarDelta", "TON")], "LD", g)

    # ---------------- CompControl (ST, ELSIF)
    cc = f"""
IF NOT Motor_Run THEN
    Loaded := FALSE;
ELSIF DischPress_PV < LoadPressSP THEN
    Loaded := TRUE;
ELSIF DischPress_PV > UnloadPressSP THEN
    Loaded := FALSE;
END_IF;
LoadValve := Loaded AND Motor_Run;
T_DrainCycle(IN := Motor_Run AND NOT Drain_Valve, PT := T#10m);
T_DrainOpen(IN := Drain_Valve, PT := {"T#5s" if v >= 2 else "T#3s"});
IF T_DrainCycle.Q THEN
    Drain_Valve := TRUE;
END_IF;
IF T_DrainOpen.Q THEN
    Drain_Valve := FALSE;
END_IF;
"""
    if v >= 3:
        cc += "Cooler_Fan2 := Fan_Run AND DischTemp_PV > FanOnTempSP + 10.0;\n"
    p_cc = pou("CompControl", [V("T_DrainCycle", "TON"), V("T_DrainOpen", "TON")], "ST", cc)

    # ---------------- FanControl (FBD)
    f = Graph()
    i1 = f.inv("Motor_Run")
    i2 = f.inv("DischTemp_PV")
    i3 = f.inv("FanOnTempSP")
    cmp_ = f.block("GE" if v >= 4 else "GT", [("IN1", (i2, None), False), ("IN2", (i3, None), False)])
    a = f.block("AND", [("IN1", (i1, None), False), ("IN2", (cmp_, "OUT"), False)])
    f.outv("Fan_Run", (a, "OUT"))
    i4 = f.inv("SepDP_PV")
    i5 = f.inv("SepDPWarnSP")
    gt = f.block("GT", [("IN1", (i4, None), False), ("IN2", (i5, None), False)])
    pt = f.inv("T#30s")
    t = f.block("TON", [("IN", (gt, "OUT"), False), ("PT", (pt, None), False)], outs=("Q", "ET"), instance="T_SepDP")
    f.outv("SepFilter_Warn", (t, "Q"))
    i6 = f.inv("SepFilter_Warn")
    f.outv("Alm_SepFilter", (i6, None))
    p_fbd = pou("FanControl", [V("T_SepDP", "TON")], "FBD", f)

    gv = [
        V("StartPB", "BOOL", "%IX0.0", doc="Start pushbutton on the package panel"),
        V("StopPB", "BOOL", "%IX0.1", doc="Stop pushbutton"),
        V(estop, "BOOL", "%IX0.2", doc="Emergency stop chain healthy"),
        V("Motor_OL", "BOOL", "%IX0.3", doc="Main motor thermal overload relay"),
    ]
    if v >= 2:
        gv.append(V("PSH_Disch", "BOOL", "%IX0.4", doc="Mechanical high discharge pressure switch"))
    gv += [
        V("OilPress_PV", "REAL", "%ID10", doc="Oil injection pressure, bar"),
        V("DischPress_PV", "REAL", "%ID12", doc="Package discharge pressure, bar"),
        V("DischTemp_PV", "REAL", "%ID14", doc="Airend discharge temperature, degC"),
        V("SepDP_PV", "REAL", "%ID16", doc="Oil separator differential pressure, bar"),
        V("Motor_Run", "BOOL", "%QX0.0", doc="Main motor line contactor"),
        V("LoadValve", "BOOL", "%QX0.1", doc="Inlet valve load solenoid"),
        V("Fan_Run", "BOOL", "%QX0.2", doc="Oil cooler fan"),
        V("Drain_Valve", "BOOL", "%QX0.7" if v >= 4 else "%QX0.3", doc="Condensate drain solenoid"),
        V("Star_Cont", "BOOL", "%QX0.4", doc="Star contactor"),
        V("Delta_Cont", "BOOL", "%QX0.5", doc="Delta contactor"),
        V("Cooler_Fan2", "BOOL", "%QX0.6", doc="Second cooler fan (spare output in v1)"),
        V("Comp_Trip", "BOOL", doc="Any shutdown trip"),
        V("Run_Permit", "BOOL", doc="Motor is allowed to run"),
        V("Loaded", "BOOL", doc="Compressor running loaded"),
        V("SepFilter_Warn", "BOOL", doc="Separator element needs replacing"),
        V("Alm_HiDischTemp", "BOOL", alarm=("high", "Discharge temperature high")),
        V("Alm_SepFilter", "BOOL", alarm=("medium" if v >= 2 else "low", "Separator element dP high")),
    ]
    gv.append(V("Alm_OilPress", "BOOL", alarm=("high", "Oil pressure low - compressor tripped")))
    if v >= 4:
        gv.append(V("Alm_HiDischPress", "BOOL", alarm=("medium", "Discharge pressure approaching trip")))
    consts = [
        V("DischPressHiHiSP", "REAL", init="10.0" if v >= 2 else "10.5", doc="Discharge pressure trip, bar"),
        V("LoadPressSP", "REAL", init="6.5" if v >= 2 else "7.0", doc="Load below this pressure, bar"),
        V("UnloadPressSP", "REAL", init="7.8", doc="Unload above this pressure, bar"),
        V("DischTempTripSP", "REAL", init="110.0", doc="Discharge temperature trip, degC"),
        V("OilPressLoSP", "REAL", init="0.8" if v >= 3 else "1.2", doc="Minimum oil pressure while running, bar"),
        V("FanOnTempSP", "REAL", init="85.0", doc="Cooler fan on above this temperature, degC"),
        V("SepDPWarnSP", "REAL", init="0.8", doc="Separator dP warning, bar"),
    ]
    tasks = [
        ("Fast", "T#10ms", 1, ["Protection", "MotorStart"]),
        ("Slow", "T#200ms" if v >= 3 else "T#100ms", 5, ["CompControl", "FanControl"]),
    ]
    return project("AirCompressorPackage", v, [p_prot, p_ld, p_cc, p_fbd], tasks, gv, consts)
