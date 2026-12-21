"""Batch mixer: two-component dosing on load cells, agitator, jacket heater, discharge."""

from plcx import Graph, V, pou, project


def build(v):
    ol = "Agitator_OL" if v >= 2 else "Agit_OL"

    # ---------------- MixSeq (SFC)
    s = Graph()
    idle = s.step("Idle", initial=True)
    c0 = ["Start_Batch", "Auto_Mode"] + ([] if v >= 2 else ["Door_Closed"]) + ["NOT Mixer_Trip"]
    t1 = s.trans([(idle, None)], " AND ".join(c0))
    da = s.step("DoseA", frm=[(t1, None)])
    t2 = s.trans([(da, None)], "Weight_PV >= TargetA_kg")
    db = s.step("DoseB", frm=[(t2, None)])
    t3 = s.trans([(db, None)], "Weight_PV >= TargetA_kg + TargetB_kg")
    mix = s.step("Mix", frm=[(t3, None)])
    if v < 4:
        d = s.seldiv([(mix, None)], 2)
        t4 = s.trans([(d, None)], "T_Mix.Q")
        t5 = s.trans([(d, None)], "Mixer_Trip")
        hold = s.step("Hold", frm=[(t5, None)])
        t6 = s.trans([(hold, None)], "NOT Mixer_Trip AND Start_Batch")
        s.jump("Mix", [(t6, None)])
    else:
        t4 = s.trans([(mix, None)], "T_Mix.Q")
    dis = s.step("Discharge", frm=[(t4, None)])
    t7 = s.trans([(dis, None)], f"Weight_PV < {'2.0' if v >= 4 else '5.0'}")
    s.jump("Idle", [(t7, None)])
    s.actions(da, [("N", "A_DoseA")])
    s.actions(db, [("N", "A_DoseB")])
    s.actions(mix, [("N", "A_Mix")])
    s.actions(dis, [("N", "A_Discharge")])
    acts = [
        ("A_DoseA", "Dose_ValveA := Weight_PV < TargetA_kg;"),
        ("A_DoseB", "Dose_ValveB := Weight_PV < TargetA_kg + TargetB_kg;"),
        ("A_Mix", f"Agitator_Run := Agit_Permit;\nT_Mix(IN := Agitator_Run, PT := {'T#6m' if v >= 3 else 'T#8m'});"),
        ("A_Discharge", "Discharge_Valve := TRUE;\nAgitator_Run := Agit_Permit;"),
    ]
    if v < 4:
        s.actions(hold, [("N", "A_Hold")])
        acts.append(("A_Hold", "Agitator_Run := FALSE;"))
    p_sfc = pou("MixSeq", [V("T_Mix", "TON")], "SFC", s, actions=acts)

    # ---------------- MixerSafety (FBD)
    f = Graph()
    i_ol = f.inv(ol)
    i_t = f.inv("Temp_PV")
    i_sp = f.inv("OverTempSP")
    cmp_ = f.block("GE" if v >= 5 else "GT", [("IN1", (i_t, None), False), ("IN2", (i_sp, None), False)])
    ins = [("IN1", (i_ol, None), False), ("IN2", (cmp_, "OUT"), False)]
    if v < 3:
        i_lsh = f.inv("LSH_Tank")
        ins.append(("IN3", (i_lsh, None), False))
    o = f.block("OR", ins)
    f.outv("Mixer_Trip", (o, "OUT"))
    i_door = f.inv("Door_Closed")
    i_trip = f.inv("Mixer_Trip")
    ins = [("IN1", (i_door, None), False), ("IN2", (i_trip, None), True)]
    if v >= 5:
        i_es = f.inv("EStop_Mixer")
        ins.append(("IN3", (i_es, None), False))
    a = f.block("AND", ins)
    f.outv("Agit_Permit", (a, "OUT"))
    i_trip2 = f.inv("Mixer_Trip")
    f.outv("Alm_MixerTrip", (i_trip2, None))
    i_lsh2 = f.inv("LSH_Tank")
    pt = f.inv("T#3s")
    t = f.block("TON", [("IN", (i_lsh2, None), False), ("PT", (pt, None), False)], outs=("Q", "ET"), instance="T_Overfill")
    f.outv("Alm_Overfill", (t, "Q"))
    p_fbd = pou("MixerSafety", [V("T_Overfill", "TON")], "FBD", f)

    # ---------------- HeatCtl (ST, CASE + ELSIF + CTU)
    hc = f"""
CASE Heat_Mode OF
    0:
        Heater_On := FALSE;
    1:
        IF Temp_PV < HeatSP - 2.0 THEN
            Heater_On := TRUE;
        ELSIF Temp_PV > HeatSP THEN
            Heater_On := FALSE;
        END_IF;
END_CASE;
IF {"Mixer_Trip" if v >= 5 else "Mixer_Trip OR NOT Agit_Permit"} THEN
    Heater_On := FALSE;
END_IF;
C_Clean(CU := Discharge_Valve, RESET := CIP_Done, PV := {"25" if v >= 3 else "20"});
"""
    if v < 4:
        hc += "Alm_CIP_Due := C_Clean.Q;\n"
    p_hc = pou("HeatCtl", [V("C_Clean", "CTU")], "ST", hc)

    pous = [p_sfc, p_fbd, p_hc]
    order = ["MixSeq", "MixerSafety", "HeatCtl"]
    # ---------------- Signals (ST), removed in v4
    if v < 4:
        pous.append(pou("Signals", [], "ST", "Beacon := LampTest_PB OR Mixer_Trip OR Agitator_Run;"))
        order.append("Signals")
    # ---------------- ScaleCheck (ST), added in v3
    if v >= 3:
        sc = """
T_Settle(IN := NOT Dose_ValveA AND NOT Dose_ValveB, PT := T#2s);
Weight_Stable := T_Settle.Q;
IF Weight_Stable THEN
    LastWeight := Weight_PV;
END_IF;
"""
        pous.append(pou("ScaleCheck", [V("T_Settle", "TON"), V("Weight_Stable", "BOOL"), V("LastWeight", "REAL")], "ST", sc))
        order.append("ScaleCheck")

    gv = [
        V("Start_Batch", "BOOL", "%IX2.0", doc="Batch start from the operator panel"),
        V("Door_Closed", "BOOL", "%IX2.1", doc="Mixer access door closed and locked"),
        V(ol, "BOOL", "%IX2.2", doc="Agitator motor overload"),
        V("LSH_Tank", "BOOL", "%IX2.3", doc="Vessel high level switch"),
        V("CIP_Done", "BOOL", "%IX2.4", doc="Cleaning-in-place finished (from CIP skid)"),
    ]
    if v < 4:
        gv.append(V("LampTest_PB", "BOOL", "%IX2.5", doc="Lamp test button"))
    if v >= 5:
        gv.append(V("EStop_Mixer", "BOOL", "%IX2.6", doc="Local emergency stop at the mixer platform"))
    gv += [
        V("Weight_PV", "REAL", "%ID30", doc="Vessel net weight from load cells, kg"),
        V("Temp_PV", "REAL", "%ID32", doc="Product temperature, degC"),
        V("Dose_ValveA", "BOOL", "%QX2.0", doc="Component A dosing valve"),
        V("Dose_ValveB", "BOOL", "%QX2.1", doc="Component B dosing valve"),
        V("Agitator_Run", "BOOL", "%QX2.2", doc="Agitator motor"),
        V("Discharge_Valve", "BOOL", "%QX2.3", doc="Bottom discharge valve"),
        V("Heater_On", "BOOL", "%QX2.4", doc="Jacket heater contactor"),
    ]
    if v < 4:
        gv.append(V("Beacon", "BOOL", "%QX2.5", doc="Status beacon on the mixer"))
    gv += [
        V("Agit_Permit", "BOOL", doc="Agitator allowed to run"),
        V("Mixer_Trip", "BOOL", doc="Any mixer trip"),
        V("Auto_Mode", "BOOL", init="FALSE" if v >= 5 else "TRUE", doc="Automatic batch mode selected"),
        V("Heat_Mode", "SINT" if v >= 5 else "INT", init="1", doc="0 = heater off, 1 = temperature control"),
        V("Alm_MixerTrip", "BOOL", alarm=("high", "Mixer tripped")),
        V("Alm_Overfill", "BOOL", alarm=("high", "Vessel high level")),
    ]
    if v < 4:
        gv.append(V("Alm_CIP_Due", "BOOL", alarm=("high" if v >= 3 else "low", "Cleaning due")))
    consts = [
        V("TargetA_kg", "REAL", init="420.0" if v >= 2 else "400.0", doc="Component A batch weight, kg"),
        V("TargetB_kg", "REAL", init="150.0", doc="Component B batch weight, kg"),
        V("HeatSP", "REAL", init="55.0", doc="Product temperature setpoint, degC"),
        V("OverTempSP", "REAL", init="70.0" if v >= 2 else "75.0", doc="Product over-temperature trip, degC"),
    ]
    tasks = [("Main", "T#50ms", 1, order)]
    return project("BatchMixer", v, pous, tasks, gv, consts)
