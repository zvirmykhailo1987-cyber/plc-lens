"""Hot-water boiler with a gas burner: burner management sequence (SFC), safety rungs (LD), limits (ST)."""

from plcx import Graph, V, pou, project


def build(v):
    hr = "HeatDemand" if v >= 4 else "Heat_Request"

    # ---------------- BMS_Safety (LD)
    g = Graph()
    r = g.rail()
    c1 = g.contact("EStop_OK", [(r, None)])
    prev = c1
    if v < 3:
        prev = g.contact("GasPressLo_OK", [(c1, None)])
    c3 = g.contact("Boiler_Trip", [(prev, None)], negated=True)
    g.coil("Burner_Permit", [(c3, None)])
    r = g.rail()
    a = g.contact("Flame_Fault", [(r, None)])
    b = g.contact("HiLimit_Trip", [(r, None)])
    c = g.contact("LowWater_Trip", [(r, None)])
    g.coil("Boiler_Trip", [(a, None), (b, None), (c, None)])
    r = g.rail()
    c1 = g.contact("GasValve_Main", [(r, None)])
    c2 = g.contact("Flame_Detected", [(c1, None)], negated=True)
    pt = g.inv("T#2s" if v >= 3 else "T#1s")
    t = g.block("TON", [("IN", (c2, None), False), ("PT", (pt, None), False)], outs=("Q", "ET"), instance="T_FlameLoss")
    g.coil("Flame_Fault", [(t, "Q")], storage="set")
    r = g.rail()
    c1 = g.contact("LockoutReset", [(r, None)])
    c2 = g.contact("Flame_Detected", [(c1, None)], negated=True)
    g.coil("Flame_Fault", [(c2, None)], storage="reset")
    p_ld = pou("BMS_Safety", [V("T_FlameLoss", "TON")], "LD", g)

    # ---------------- BMS_Limits (ST)
    lim = f"""
T_LowWater(IN := WaterPress_PV {"<=" if v >= 4 else "<"} WaterPressLoLoSP, PT := T#2s);
LowWater_Trip := T_LowWater.Q;
IF WaterTemp_PV > HiLimitTempSP THEN
    HiLimit_Trip := TRUE;
END_IF;
IF LockoutReset AND WaterTemp_PV < HiLimitTempSP - 10.0 THEN
    HiLimit_Trip := FALSE;
END_IF;
Alm_HiLimit := HiLimit_Trip;
Alm_LowWaterPress := WaterPress_PV < WaterPressLoLoSP + {"0.5" if v >= 3 else "0.2"};
Alm_FlameFail := Flame_Fault;
"""
    p_lim = pou("BMS_Limits", [V("T_LowWater", "TON")], "ST", lim)

    # ---------------- TempControl (ST, CASE + ELSIF)
    tc = f"""
CASE Heat_Mode OF
    0:
        {hr} := FALSE;
    1:
        IF WaterTemp_PV < WaterTempSP - Hysteresis THEN
            {hr} := TRUE;
        ELSIF WaterTemp_PV > WaterTempSP THEN
            {hr} := FALSE;
        END_IF;
    2:
        {hr} := Demand_On;
END_CASE;
"""
    p_tc = pou("TempControl", [], "ST", tc)

    # ---------------- BMS_Seq (SFC)
    s = Graph()
    idle = s.step("Idle", initial=True)
    c_idle = f"{hr} AND Burner_Permit AND NOT Flame_Detected"
    if v >= 4:
        c_idle += " AND WaterPress_PV > WaterPressLoLoSP"
    t1 = s.trans([(idle, None)], c_idle)
    purge = s.step("PrePurge", frm=[(t1, None)])
    c_pp = "T_Purge.Q AND PSL_Air_OK" + (" AND Fan_Fb" if v >= 4 else "")
    if v >= 3:
        d0 = s.seldiv([(purge, None)], 2)
        t2 = s.trans([(d0, None)], c_pp)
        t2b = s.trans([(d0, None)], "T_Purge.Q AND NOT PSL_Air_OK")
        airfail = s.step("AirFail", frm=[(t2b, None)])
        t2c = s.trans([(airfail, None)], "LockoutReset")
        s.jump("Idle", [(t2c, None)])
    else:
        t2 = s.trans([(purge, None)], c_pp)
    ign = s.step("Ignition", frm=[(t2, None)])
    d1 = s.seldiv([(ign, None)], 2)
    t3 = s.trans([(d1, None)], "Flame_Detected")
    t4 = s.trans([(d1, None)], "T_IgnSafety.Q AND NOT Flame_Detected")
    fire = s.step("MainFlame", frm=[(t3, None)])
    lock = s.step("Lockout", frm=[(t4, None)])
    d2 = s.seldiv([(fire, None)], 2)
    t5 = s.trans([(d2, None)], f"NOT {hr}")
    t6 = s.trans([(d2, None)], "NOT Flame_Detected OR NOT Burner_Permit")
    s.jump("Lockout", [(t6, None)])
    post = s.step("PostPurge", frm=[(t5, None)])
    t7 = s.trans([(post, None)], "T_PostPurge.Q")
    s.jump("Idle", [(t7, None)])
    t8 = s.trans([(lock, None)], ("NOT LockoutReset" if v >= 4 else "LockoutReset") + " AND NOT Flame_Detected")
    s.jump("Idle", [(t8, None)])
    s.actions(purge, [("N", "A_Purge")])
    s.actions(ign, [("N", "A_Ignite")])
    s.actions(fire, [("N", "A_Fire")])
    s.actions(post, [("N", "A_PostPurge")])
    s.actions(lock, [("N", "A_Lockout")] + ([("N", "A_PostPurge")] if v >= 4 else []))
    if v >= 3:
        s.actions(airfail, [("N", "A_Lockout")])
    acts = [
        ("A_Purge", f"Fan_Cmd := TRUE;\nT_Purge(IN := TRUE, PT := {'T#20s' if v >= 2 else 'T#30s'});"),
        (
            "A_Ignite",
            "Fan_Cmd := TRUE;\nIgnTransformer := TRUE;\nGasValve_Pilot := Burner_Permit;\nT_IgnSafety(IN := TRUE, PT := T#5s);",
        ),
        ("A_Fire", "Fan_Cmd := TRUE;\nGasValve_Pilot := Burner_Permit;\nGasValve_Main := Burner_Permit;"),
        ("A_PostPurge", "Fan_Cmd := TRUE;\nT_PostPurge(IN := TRUE, PT := T#15s);"),
        ("A_Lockout", "Lockout_Lamp := TRUE;"),
    ]
    p_sfc = pou("BMS_Seq", [V("T_Purge", "TON"), V("T_IgnSafety", "TON"), V("T_PostPurge", "TON")], "SFC", s, actions=acts)

    gv = [
        V("Demand_On", "BOOL", "%IX1.0", doc="External heat demand contact (BMS)"),
        V("Flame_Detected", "BOOL", "%IX1.1", doc="UV flame scanner relay"),
        V("PSL_Air_OK", "BOOL", "%IX1.2", doc="Combustion air pressure switch made"),
        V("GasPressLo_OK", "BOOL", "%IX1.3", doc="Gas supply low pressure switch healthy", role="protection"),
        V("LockoutReset", "BOOL", "%IX1.4", doc="Lockout reset button"),
        V("EStop_OK", "BOOL", "%IX1.5", doc="Boiler house emergency stop healthy"),
    ]
    if v >= 4:
        gv.append(V("Fan_Fb", "BOOL", "%IX1.6", doc="Combustion fan running feedback"))
    gv += [
        V("WaterTemp_PV", "REAL", "%ID24" if v >= 2 else "%ID20", doc="Boiler flow water temperature, degC"),
        V("WaterPress_PV", "REAL", "%ID22", doc="Boiler water pressure, bar"),
        V("Fan_Cmd", "BOOL", "%QX1.0", doc="Combustion fan"),
        V("IgnTransformer", "BOOL", "%QX1.1", doc="Ignition transformer"),
        V("GasValve_Main", "BOOL", "%QX1.2", doc="Main gas valve"),
        V("GasValve_Pilot", "BOOL", "%QX1.3", doc="Pilot gas valve"),
        V("Lockout_Lamp", "BOOL", "%QX1.4", doc="Burner lockout lamp"),
        V("Burner_Permit", "BOOL", doc="All safety conditions for firing are met"),
        V("Boiler_Trip", "BOOL", doc="Any boiler trip"),
        V("Flame_Fault", "BOOL", doc="Flame lost while the main valve was open (latched)"),
        V("HiLimit_Trip", "BOOL", doc="Water high-limit temperature trip (latched)"),
        V("LowWater_Trip", "BOOL", doc="Low water pressure trip"),
        V(hr, "BOOL", doc="Burner heat demand from the temperature controller"),
        V("Heat_Mode", "INT", init="1", doc="0 = off, 1 = own thermostat, 2 = external demand"),
        V("Alm_FlameFail", "BOOL", alarm=("high", "Flame failure - burner locked out")),
        V("Alm_HiLimit", "BOOL", alarm=("high", "Water temperature high limit")),
        V("Alm_LowWaterPress", "BOOL", alarm=("low" if v >= 2 else "medium", "Water pressure low")),
    ]
    consts = [
        V("WaterTempSP", "REAL", init="70.0" if v >= 3 else "75.0", doc="Flow temperature setpoint, degC"),
        V("Hysteresis", "REAL", init="5.0", doc="Burner on below setpoint minus this, K"),
        V("HiLimitTempSP", "REAL", init="98.0" if v >= 2 else "95.0", doc="High limit trip temperature, degC"),
        V("WaterPressLoLoSP", "REAL", init="0.6" if v >= 4 else "0.8", doc="Low water pressure trip, bar"),
    ]
    tasks = [("Main", "T#20ms", 1, ["BMS_Safety", "BMS_Limits", "TempControl", "BMS_Seq"])]
    return project("HotWaterBoiler", v, [p_sfc, p_ld, p_lim, p_tc], tasks, gv, consts)
