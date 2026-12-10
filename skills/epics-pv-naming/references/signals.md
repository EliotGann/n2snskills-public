<!--
Generated from the naming workbook LT-PRJ-STD-CO-NAM-001 by a maintainer tool
kept outside this repository. Do not edit by hand.
-->

# Signal codes, domains and modifiers

Source: LT-PRJ-STD-CO-NAM-001 (NSLS-II naming convention workbook, revised
2018) under NSLSII-DPT-STD-002 Rev. 4.

## Signal names (Sg)

| Code | Meaning | Notes |
| --- | --- | --- |
| `Addr` | Address | Was Adr |
| `Alrm` | Alarm | |
| `Alpha` | Alpha (physics calc) | |
| `Angle` | Angle | |
| `Beta` | Beta (physics calc) | |
| `Btn` | Button | |
| `ByPs` | Bypass | |
| `Chan` | Channel | |
| `Cmd` | Command | |
| `Cnt` | Count/number | |
| `Conc` | Concentration | |
| `Contrib` | Contribution | |
| `DB` | Database internal record | |
| `DI` | Digital input | |
| `Dir` | Direction | |
| `Div` | Divider | |
| `DO` | Digital output | |
| `Dsbl` | Disable | |
| `Dose` | Accumulated Radiation Dose | |
| `DoseRate` | Instantaneous (or average) radiation dose rate | |
| `DP` | Differential Pressure | |
| `E` | Voltage | Analog signal |
| `Emis` | Emission | |
| `Emit` | Emittance (physics calc) | |
| `Enbl` | Enable | |
| `Enrgy` | Energy | |
| `Err` | Error | Added |
| `EStop` | Emergency Stop | |
| `EU` | Engineering Units | |
| `Evt` | Event | |
| `F` | Flow | Analog signal |
| `FileName` | FileName | Added |
| `Fld` | Field (magnetic) | |
| `Flt` | Fault | |
| `Freq` | Frequency | |
| `Gain` | Gain (e.g., control loop) | |
| `I` | Current | Analog Signal |
| `ID` | Identifier (e.g. serial number) | |
| `In` | Input (e.g., from PLC) | |
| `Ind` | Indicator (e.g. lamp, light, LED) | |
| `Inh` | Inhibit | |
| `Int` | Intensity | |
| `L` | Level | Analog signal |
| `Lck` | Lock | |
| `Lim` | Limit | |
| `Mark` | Mark (position indicator) | |
| `Mass` | Mass | |
| `Mode` | Mode | |
| `Name` | Name | Added |
| `Offset` | Offset | |
| `Out` | Output (e.g., from PLC) | |
| `P` | Pressure | Analog signal |
| `PD` | Pressure differential | |
| `Permit` | Permit | |
| `Phs` | Phase | |
| `Pol` | Polarity | |
| `Pos` | Position | Digital Signal |
| `Pwr` | Power | |
| `Rdy` | Ready | |
| `R` | Resistance (electrical) - Placeholder | |
| `Req` | Request | |
| `Res` | Resolution | |
| `RH` | Relative humidity | |
| `Ri` | Resistivity | |
| `Rslt` | Result | |
| `Rslv` | Resolver | |
| `Rsrv` | Reserved | |
| `Rst` | Reset | |
| `S` | Speed | Analog signal |
| `Secure` | Secure | |
| `Src` | Source | |
| `Siren` | Alarm siren | Move from device list |
| `Size` | Size | |
| `Slope` | Slope | |
| `State` | State (step in sequence) | |
| `Step` | Step | |
| `Sts` | Status | |
| `Sw` | Switch | Digital signal |
| `T` | Temperature | Analog signal |
| `Tbl` | Table | |
| `TD` | Temperature differential | |
| `Time` | Time | Replaces K |
| `Trig` | Trigger | |
| `Trip` | Interlock trip | |
| `Type` | Type (of device) | |
| `Undo` | Undo | |
| `Vib` | Vibration | Analog signal; Replaces V |
| `Val` | Value (generic signal name) | |
| `Ver` | Version | |
| `W` | Weight or Force | Analog signal |
| `Width` | Width | Added |

## Signal domains (SD): Device/database domains

| Code | Meaning | Notes |
| --- | --- | --- |
| `Arg` | Argument | Server stored value |
| `Cmd` | Command | Momentary binary digital signal to device/database |
| `FIrst` | First out | First out signal in set for protection system |
| `I` | Indicator | Non-enumerated value read from a field device/calculation |
| `Latch` | Latch | Latched signal from protection system PLC |
| `Sel` | Select | Enumerated value sent to device/database |
| `RB` | Readback | Confirmation of setpoint sent to field device |
| `SP` | Setpoint | Non-enumerated value sent to field device |
| `Sts` | Status | Enumerated value read from a device/database |

## Signal domains (SD): Record based domains

| Code | Meaning | Notes |
| --- | --- | --- |
| `ASub` | Array subroutine | |
| `Buf` | Buffer | |
| `Calc` | Calculation | |
| `FOut` | Fanout | |
| `Max` | Maximum | |
| `Min` | Minimum | |
| `PID` | PID record | |

## Instance modifiers

| Code | Meaning | Notes |
| --- | --- | --- |
| `Arr` | Array | Used for multiple values (as in waveforms) |
| `Avg` | Average | |
| `Cor` | Correction | |
| `Err` | Error | |
| `G` | Geometric (for emittance) | |
| `Hi` | High | |
| `Lo` | Low | |
| `N` | Normalised (for emittance) | |
| `Offset` | Offset | |
| `Orb` | Orbit | |

## Removed or renamed

| Code | Was | Replaced by |
| --- | --- | --- |
| `V` | Vibration | Vib |
| `Volt` | Voltage | E |
| `Cfg` | Configuration | Arg |
