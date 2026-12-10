---
name: epics-pv-naming
description: Name and decode NSLS-II EPICS PVs using only the facility Nomenclature Standard (NSLSII-DPT-STD-002 Rev. 4) and its code lists, the naming workbook LT-PRJ-STD-CO-NAM-001 (2018 revision). Use to decode or explain a PV such as SR:C03-VA:G2{IP}P-I (system, device, signal and domain), to check a name against the standard's syntax rules (characters, delimiters, 60-character limit), to design or review a new PV, device or signal name, or to find the code for something (for example the device code for a turbopump, or what -SP, -RB, -I and -Sts mean). Offline; it knows only what the standard and workbook say, and cannot tell whether a PV exists (use archiver-appliance or epics-pv-live for that).
---

# EPICS PV naming (NSLS-II)

This skill follows **only** the NSLS-II Nomenclature Standard
NSLSII-DPT-STD-002 Rev. 4 (30 July 2018) and its controlled code lists, the
naming workbook LT-PRJ-STD-CO-NAM-001 (revision of 2018-08-20). It does not use
names or codes seen in live systems: a code that is in neither document is
reported as "not in the workbook lists", never given a meaning. The official
copies are on the NSLS-II SharePoint site, so these local copies can be out of
date. See [references/standard.md](references/standard.md).

`scripts/pvname.py` is standard library only, offline and read-only. It starts
with `uv run --script`, so `uv` picks a supported Python (the system `python3`
is 3.6 on RHEL 8). Run it by full path (`scripts/` is not on `PATH`) and quote
names, they contain `{}`.

```bash
scripts/pvname.py decode 'SR:C03-VA:G2{IP}P-I'   # split the name, look up each code
scripts/pvname.py check  'SR:C03-VA:G2{IP}P-I'   # rules only; exit 1 on an error
scripts/pvname.py lookup TMP                      # what does this code mean?
scripts/pvname.py search turbo pump               # which code is for ...?
```

`decode` and `check` take several names, or one per line on stdin. `check
--strict` also fails on warnings. Output is an error (breaks a rule), a warning
(a code not in the lists, a removed code, a missing domain) or a note. Do not
call a name wrong unless the script reports an **error**.

## Name structure

```text
PSy:PI-SSy:SI-TSy:TI {PDev:PDI-SDev:SDI-...} Sg:SgI-SD
 System part          Device part             Signal part
```

| Element | Meaning | Example |
| --- | --- | --- |
| PSy / PI | primary system (physical location) and instance | `SR:C03` storage ring, cell 3 |
| SSy / SI | secondary system (functional subsystem) and instance | `VA:G2` vacuum, girder 2 |
| TSy / TI | tertiary system and instance | none is listed in the workbook |
| PDev / PDI | device and instance | `IP` sputter ion pump |
| SDev / SDI | sub-device and instance | `Dif-Ax:Del` axis `Del` of a diffractometer |
| Sg / SgI | signal and signal instance | `P` pressure |
| SD | signal domain | `-I` indicator |

A leading `V:<instance>-` marks a simulation name (workbook, Simulation
examples sheet: `V:1-SR:C01-MG:G04B{Sext:M2}Fld-I`).

## Syntax rules (STD-002 Table 2)

1. Allowed characters: `a-z A-Z 0-9 _ - : [ ] < > ; { }`.
2. Reserved delimiters, not to be used inside an element: `{` system and
   device, `}` device and signal, `:` precedes an instance, `-` between
   system levels (primary-secondary-tertiary) and between a device and its
   sub-device, and between the signal instance and the domain.
3. Total length: 60 characters including delimiters. (The workbook's Draft
   Entry Development sheet counts "36 or less"; the script reports 37 to 60 as
   a warning and more than 60 as an error.)
4. A name consists of parts, which consist of elements.
5. Required elements:
   - include only the parts and elements needed to give a unique identifier;
   - if a name is needed, the device part is the required minimum (`{Dev}`,
     braces included);
   - within the parts the minimum is: system part, the primary system; device
     part, none if the system describes the source of the signal (`{}`);
     signal part, the signal domain;
   - system elements are added in order: Primary-Secondary is allowed,
     Primary-Tertiary is **forbidden**.

Section 4 adds that an element is unique within a part, and a name element may
be reused across the system, device and signal parts only if unavoidable.

## Guidelines (workbook, Naming guidelines sheet)

- System hierarchy is geographic (primary) followed by functional (secondary).
- A device should be a replaceable component, ideally with a serial number.
- Use sub-devices where appropriate to avoid too much information in the
  signal or device instance.
- The device name may be omitted if the system part adequately describes the
  source of the signal: use `{}`.
- Overload the signal instance in preference to creating new signal names (BPM
  Examples sheet: `Pos:X`, `Pos:XRaw`, `Pos:XOffset` all use signal `Pos`).
- If several signals relate to one measurement type, reflect it in the signal
  instance.
- If the signal name would duplicate the signal domain (for example `Sts`,
  `Cmd`), the signal name can be left out (`-Sts`).

Instance rules (STD-002 section 5) are in
[references/standard.md](references/standard.md).

## Signal domains (workbook, Signal Domains sheet)

| Domain | Meaning |
| --- | --- |
| `SP` | Setpoint: non-enumerated value sent to a field device |
| `RB` | Readback: confirmation of a setpoint sent to a field device |
| `I` | Indicator: non-enumerated value read from a field device or calculation |
| `Sel` | Select: enumerated value sent to a device or database |
| `Sts` | Status: enumerated value read from a device or database |
| `Cmd` | Command: momentary binary digital signal to a device or database |

The sheet also lists `Arg`, `FIrst`, `Latch` and the record-based domains
`ASub`, `Buf`, `Calc`, `FOut`, `Max`, `Min`, `PID`; see
[references/signals.md](references/signals.md).

## Naming a new PV

1. Pick the primary system (location) and its instance, then the secondary
   system (function) and instance, from [references/systems.md](references/systems.md).
2. Pick the device from [references/devices.md](references/devices.md) (or
   `scripts/pvname.py search <words>`), with its instance. Use a sub-device for
   detail instead of packing it into an instance.
3. Pick the signal from [references/signals.md](references/signals.md); put
   variants in the signal instance, not in a new signal name.
4. Pick the domain by direction: written to the device `SP`, `Sel` or `Cmd`;
   read from it `RB`, `I` or `Sts`.
5. Run `scripts/pvname.py check '<name>'` and fix errors.
6. If no code fits, do not invent one. Tell the user: the standard names who
   owns each element (STD-002 Table 1: primary systems, the Division
   Director; secondary and tertiary systems and device names, group leaders;
   system and device instances, the system's person in charge; signals,
   signal instances and domains, the Controls person in charge), and the
   workbook is controlled on the NSLS-II Controls SharePoint site.

Worked examples, all taken from the standard and the workbook, are in
[references/examples.md](references/examples.md).

## Decoding a PV

1. Run `scripts/pvname.py decode '<PV>'` and read the table; reword it for
   the user.
2. Report a code marked "not in the code lists" as exactly that. Do not guess
   a meaning, and do not say the name is wrong: the standard's own examples use
   such codes (see below).
3. Instances are free: the standard gives conventions (section 5, and the
   workbook's Instances sheet) but no list. State instance meanings only when
   [references/examples.md](references/examples.md) gives them.
4. The standard's sections 7 to 9 (network device, rack, cable, conduit,
   mechanical utilities and wiring names, such as `SB1-ALSK-PMP-1301`) are
   not PV names. Do not run them through `decode` or `check`, which would read
   them as PV names; read the standard for their rules.
5. To see whether a PV exists, its value or its history, use the
   `epics-pv-live` or `archiver-appliance` skill.

## Known gaps in the standard and workbook

These come from running `check` over every example name in the workbook.

- Codes in the standard's or workbook's own examples that are in no code list:
  `Pump` (the list has `Pmp`), `Sl`, `Ax`, `MC`, `DCM`, `ICT`, `Sext_P1`,
  `SQuad_P1`, `BBA`, `On`, `Mtr` (the workbook writes it as the domain
  `-Mtr`, STD-002 section 7.10 as a signal with no domain), `LBT` and `BST`
  (the lists have `LTB` and `BTS`) and `TPSC` (the list has `TSPC`).
- The workbook's PPS example `LBT-PPS:B{DP:1-Shunt:1)Pwr-Sts` closes the
  braces with `)`; `check` reports it.
- STD-002 disagrees with itself in a few places; they are listed in
  [references/standard.md](references/standard.md).
- `ID` is both insertion devices (secondary system) and identifier (signal);
  position in the name decides which.

## Maintaining the code tables

`references/codes.json` is the workbook's code lists (sheets System Names,
Device Names, Signal Names, Signal Domains, Instance modifiers), with the
workbook's removed and renamed codes. `systems.md`, `devices.md` and
`signals.md` are generated from it. Do not edit them by hand: when the
workbook changes, tell the skill's maintainers so the tables are regenerated
and proposed in a pull request. Add nothing that the workbook does not state.
