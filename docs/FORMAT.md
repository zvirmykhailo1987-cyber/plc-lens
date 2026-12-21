# The PLCopen XML that plc-lens reads

Standard: IEC 61131-3 TC6 XML, version 2.01 (namespace `http://www.plcopen.org/xml/tc6_0201`). The parser matches
elements by local name, so a file with or without the namespace reads the same. The files in `samples/` are written
by `scripts/make_samples.py` and show every construct below.

## Read

* `<contentHeader name=".." version="..">`: project name and version.
* `<types><pous><pou name pouType>`: `program`, `functionBlock`, `function`.
  * `<interface>` with `inputVars`, `outputVars`, `inOutVars`, `localVars`, `tempVars`, `externalVars`; each
    `<variable name address>` with `<type>` (`<BOOL/>`, `<REAL/>`, `<derived name="TON"/>` ...),
    `<initialValue><simpleValue value=".."/></initialValue>`, `<documentation>`, `<addData>`.
  * `<body>` with one of:
    * `<ST><xhtml:p>...</xhtml:p></ST>`: assignments, `IF/ELSIF/ELSE`, `CASE`, function block calls
      (`T1(IN := x, PT := T#5s);`, outputs with `=>`), all IEC operators and literals. `FOR`, `WHILE`, `REPEAT`
      are kept as text.
    * `<LD>`: `leftPowerRail`, `contact` (`negated`, `edge`), `coil` (`negated`, `storage="set|reset|none"`),
      `rightPowerRail`, `block` (functions and FB instances), `inVariable`, `outVariable`, `connector` and
      `continuation`. Series = a chain of `connectionPointIn` references; parallel = several `<connection>` in one
      `connectionPointIn`.
    * `<FBD>`: `block` (`AND OR XOR NOT GT GE LT LE EQ NE MOVE`, any other function as a call, FB instances with
      `instanceName`), `inVariable`, `outVariable`, `negated` on variables and block pins.
    * `<SFC>`: `step` (`initialStep`), `transition` with `<condition><inline><ST>..</ST></inline></condition>`
      or `<reference name>`, `selectionDivergence/Convergence`, `simultaneousDivergence/Convergence`, `jumpStep`,
      `actionBlock` with `<action qualifier><reference name/></action>` or inline bodies.
    * `<IL>` is kept as text.
  * `<actions><action name><body>`: SFC actions, read like any body.
* `<instances><configurations><configuration><resource>`: `globalVars` (also directly under `configuration`),
  `<task name interval priority>` with `<pouInstance name typeName>`.

## Our extension: alarms and roles

PLCopen has no alarm element. plc-lens reads two `addData` blocks on a variable (other tools ignore them, as the
standard says for unknown `addData`):

```xml
<variable name="Alm_HighLevel">
  <type><BOOL/></type>
  <addData>
    <data name="urn:plc-lens:alarm" handleUnknown="discard">
      <alarm priority="high" message="Sump level high-high"/>
    </data>
    <data name="urn:plc-lens:role" handleUnknown="discard">
      <role>protection</role>
    </data>
  </addData>
</variable>
```

Priorities: `high`, `medium`, `low`. A BOOL variable named `Alm_*` or `Alarm_*` is also treated as an alarm.

## Not read

Vendor formats (Siemens TIA Portal / SimaticML, Rockwell L5X, CODESYS native archives, ABB, Schneider): only through
an adapter that produces PLCopen XML, none is included. User data types, arrays of structures, pointers, OOP
extensions (methods, interfaces), graphical SFC conditions (`<condition><connectionPointIn>`) and comments in LD/FBD
are not interpreted. The XML is not validated against the official TC6 schema file.
