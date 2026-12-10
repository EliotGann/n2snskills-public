# Worked examples

Every name below is copied from NSLSII-DPT-STD-002 Rev. 4 or from the naming
workbook LT-PRJ-STD-CO-NAM-001, and the source (a section of the standard or a
sheet of the workbook) is given. Descriptions are the source's own where it
has one; otherwise they read the name with the code lists. The workbook marks
its insertion-device examples as not approved. These names show the pattern;
they are not a list of PVs that exist.

## Composition (STD-002 section 6)

The worked example transcribes the lattice name `SH1G2C12A` into the PV name
`SR:C12-MG{PS:QH1A}I:Ps1DCCT1-I`: primary system `SR` instance `C12`,
secondary system `MG`, device `PS` instance `QH1A`, signal `I` instance
`Ps1DCCT1`, domain `I` (indicator).

| PV | Source |
| --- | --- |
| `SR:C12-MG{PS:QH1A}I:Ps1DCCT1-I` | section 6, composed example |
| `SR:C12-MG{PS:QH1A}I:Sp1-SP` | section 6, table of power supply current setpoints (quadrupoles) |
| `SR:C12-MG{PS:SH1-P4}I:Sp1-SP` | section 6, same table (sextupoles) |
| `SR:C12-MG{PS:CM1A}I:Sp1-SP` | section 6, same table (slow correctors) |

## Process utilities (STD-002 section 6; workbook, Draft Entry Development)

| PV | Description |
| --- | --- |
| `UT:SB1-Al{Pump:1}` | The 1 instance of a pump of the 1 (first pentant) Aluminum Process Utility system of the storage ring (device identifier only, no signal name part) |
| `UT:SB1-Al{}DP:1-I` | Pressure from differential pressure sensor on the Aluminum Process Utility system for pentant 1 of the storage ring |
| `UT:SB1-Al{Pump:1-VFD}E-SP` | VFD controller output voltage for pump 1 (set the variable frequency drive speed) |
| `UT:SB1-Al{Pump:1-VFD}Sts` | VFD operation status for pump 1 |
| `UT:SB1-Al{Pump:C-VFD}E-SP` | the same, for pump C (workbook) |
| `UT:SB1-Al{Pump:C-VFD}-Sts` | VFD operation status for pump C; the signal name is left out because it would repeat the domain |

The standard and the workbook spell the pump `Pump`; the workbook's device
list has `Pmp`.

## Vacuum (workbook, Vacuum examples; STD-002 section 8.7)

| PV | Description |
| --- | --- |
| `SR:C12-VA:G1{GV:1}Pos:Open-Cmd` | Cell 12 vacuum gate valve 1 open position command |
| `SR:C03-VA:G1{GV:2}Pos:Open-Sts` | Cell 3 vacuum gate valve 2 open position status |
| `SR:C03-VA:G1{GV:2}Pos:Closed-Sts` | Cell 3 vacuum gate valve 2 closed position status |
| `SR:C03-VA:G1{GV:2}Pos-Calc` | Cell 3 vacuum gate valve 2 composite position status (open/closed/moving/fault) |
| `FE:C05A-VA{GV:1}` | Cell 5 front end A vacuum gate valve 1 |
| `LN:KLY-VA{IP:3}` | Linac klystron ion pump 3 |
| `SR:C03-VA:G2{IP}P-I` | Cell 3, girder 2 ion pump pressure |
| `SR:C29-VA:G4{IP:2}P:Hi-Sts` | Cell 29, girder 4 ion pump 2 high pressure status |
| `SR:C29-VA:G4{IP:2}On-Sts` | Cell 29, girder 4 ion pump 2 running status (`On` is in no signal list) |
| `FE:C23A-VA{CCG:1}P:Log-I` | Cell 23 front end A cold cathode gauge 1 pressure logarithm |
| `SR:C24-VA:G5{TCG}P-I` | Cell 24, girder 5 thermocouple gauge pressure |
| `SR:C03-VA{IPC:1}` | Ion pump controller |
| `SR:C03-VA{VGC:2}` | Vacuum gauge controller |
| `SR:C03-VA{TPSC:4}` | TSP controller (the device list has `TSPC`, not `TPSC`) |
| `SR:C23-VA:G5{TSP:1}` | Storage ring cell 23 vacuum device located on girder 5, titanium sublimation pump instance 1 (STD-002 section 8.7) |

## Magnets, lattice and beam position (workbook, Lattice examples and BPM Examples)

| PV | Note |
| --- | --- |
| `SR:C11-MG:G2A{Sext:H1}Fld-SP` | cell 11, girder 2A, sextupole `H1` (the Instances sheet: first sextupole adjacent a high beta straight), field setpoint |
| `SR:C12-MG:G2B{Quad:L1}Fld-SP` | cell 12, girder 2B, quadrupole `L1`, field setpoint |
| `SR:C12-MG:G2B{HCor:L1}Fld-SP` | horizontal corrector, field setpoint |
| `SR:C11-BI:G2A{BPM:0}Pos:X-I` | BPM 0, X position indicator |
| `V:1-SR:C01-MG:G04B{Sext:M2}Fld-I` | simulation name of the real name `SR:C01-MG:G04B{Sext:M2}Fld-I` (Simulation examples sheet) |

The BPM Examples sheet overloads one signal name, `Pos`, with signal instances:

| PV | Description |
| --- | --- |
| `SR:C02-BI:G2A{BPM:L1}Pos:X-I` | Calculated value (from BPM) |
| `SR:C02-BI:G2A{BPM:L1}Pos:XRaw-I` | Raw value (from BPM) |
| `SR:C02-BI:G2A{BPM:L1}Pos:XOffset-SP` | Offset (sent to BPM) |
| `SR:C02-BI:G2A{BPM:L1}Pos:XOffset-RB` | Offset (read back from BPM) |

## Transfer lines (workbook, Transfer lines sheet)

| PV | Description |
| --- | --- |
| `LTB-BI{ICT:1}Trig:Dly-SP` | ICT:1 trigger delay setpoint |
| `LTB-BI{ICT:1}Trig:Dly-RB` | ICT:1 trigger delay readback |
| `LTB-BI{ICT:1}Trig:Cnt-I` | ICT:1 trigger count |
| `LTB-CT{Dig:HR1}` | High Resolution digitizer 1 |

## Controls, racks, PPS and insertion devices

| PV | Description | Source |
| --- | --- | --- |
| `SR:P1-CT{IOC:VA}` | Pentant 1 Vacuum IOC | IOC Examples |
| `SR:C01-CT{IOC:PS}` | Cell 1 Power Supply IOC | IOC Examples |
| `SR:C25-CT{TSrv:E2}` | Cell 25, Rack E2 terminal server | Terminal server examples |
| `XF:11IDA-CT{RG:A1}` | First rack associated with CHX A hutch (short name `11ID-RG:A1`) | Equipment rack names |
| `SR:P1-PPS:A` | PPS chain A, pentant 1 | PPS Examples |
| `LN-PPS:B` | PPS chain B, linac | PPS Examples |
| `SR:C23-ID:G1{EPU:1}` | CSX EPU 1 (not approved) | Insertion device examples |
| `SR:C05-ID:G1{IVU:2}` | SRX IVU 2 (not approved) | Insertion device examples |
| `{EPU:1-Cor:TO1}` | Top, outboard, first (numbered from upstream) corrector coil | Insertion device examples |
| `{DCM:1-Crystal:2}` | crystal 2 of monochromator DCM 1 (a device hierarchy) | STD-002 section 4.2 |
| `{IVU:1-Cor:1}` | corrector that is an integral part of an insertion device | STD-002 section 4.2 |

## Beamline names (STD-002 sections 7.7 and 7.10; workbook, Motor examples)

In beamline prefix PV names, the character after `ID` is a letter (such as
`A`, `B`, `C` or `D`) or the branch number `1` or `2`.

| PV | Source and description |
| --- | --- |
| `XF:10IDD-CT{MC:9}` | 7.7: the PV name of the motion controller with host name `xf10id1-rgd1-mc9` |
| `XF:10IDA-CT{MC:1}` | 7.7: the PV name of the motion controller with host name `xf10id1-rga2-mc1` |
| `XF:23ID1-ES{Dif-Ax:Del}Mtr` | 7.10: a beamline with only an FOE hutch has no hutch letter; the branch number is in the name |
| `XF:11ID1-OP{Slt:1-Ax:X1}Mtr` | Motor examples |
| `XF:11ID1-OP{Slt:1-Ax:Y2}Mtr` | CHX Slit 1 Y2 motor (top blade) motor record |
| `XF:23ID2-OP{DCM:1A-Ax:Bragg}Mtr` | CSX Coherence branch DCM Bragg axis motor record |

`Ax` and `DCM` are in no device code list, and `Mtr` is in neither the signal
nor the domain list; `check` reports them as such. `Slt` is a listed device code.

## Instances (workbook, Instances sheet)

| System or device | Instance | Description |
| --- | --- | --- |
| SR | `C03` | Cell 3 |
| SR | `P1` | Pentant 1 |
| FE | `C04A` | Cell 4, Front End A |
| CF | `MzP1` | Mezzanine Pentant 1 |
| CF | `EF_P2` | Experimental Floor Pentant 2 |
| CF | `LOB1` | Lab Office Building 1 |
| CF | `SB1` | Service Building 1 |
| CF | `CR` | Control Room |
| MG, VA | `G2A` | Girder 2A |
| PPS | `A`, `B` | A Chain, B Chain |
| Sext | `H1` | First sextupole adjacent a high beta straight |
| Sext | `L2` | Second sextupole adjacent a low beta straight |
| Quad | `H1` | First quadrupole adjacent a high beta straight |

The sheet also proposes a numbering scheme: start at 1 at the lowest x, y, z
values and increment first in x, then in y, finally in z. For an EPU it
proposes gap motors `Y1` (upstream, lower array), `Y2` (upstream, upper),
`Y3` (downstream, lower) and `Y4` (downstream, upper), and phase motors `Z1`
(inboard lower array), `Z2` (outboard lower), `Z3` (inboard upper) and `Z4`
(outboard upper); the sheet introduces them with "Propose numbering scheme".
