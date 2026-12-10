# NSLS-II Nomenclature Standard (NSLSII-DPT-STD-002, Rev. 4)

A summary of the governing standard, Rev. 4, 30 July 2018 (previously
LT-ENG-RSI-STD-002). Every statement here is in the standard or in the naming
workbook LT-PRJ-STD-CO-NAM-001; the section or sheet is given. The standard
says that the controlled lists of codes are in the workbook (section 4), and
that the official copy of the standard is the one on the NSLS-II SharePoint
Document Center.

## Revision history that matters (STD-002 revision history)

| Rev. | Date | Change |
| --- | --- | --- |
| 3 | 27 Oct 2014 | Device delimiters changed from `<>` to `{}`; device hierarchy added; FE promoted to primary; ID and CT demoted to secondary; LBT and BST changed to LTB and BTS; number of signal domains reduced |
| 4 | 30 Jul 2018 | GRF removed; PCW demoted to device; `Inj` changed to `INJ`; UT added; device names updated (LN2 and PCW added); vibration signal changed from `V` to `Vib`; Tables 4 and 5 made examples that point to the workbook; sections 7, 8 and 9 added |

The workbook's own revisions (Revisions sheet) for 2018 add: RF cavity (`Cav`)
demoted to a device from a tertiary system; `INJ` changed from `Inj`; GRF
removed from the primary systems; list updated for compatibility with
STD-002.

## The name (section 3, Table 2; Table 1 for stewards)

```text
PSy:PI-SSy:SI-TSy:TI {PDev:PDI-SDev:SDI-...} Sg:SgI-SD
```

- Allowed characters: `a-z A-Z 0-9 _ - : [ ] < > ; { }` (rule 1).
- Reserved delimiters, not to be used in name elements (rule 2): `{`
  System{Device; `}` Device}Signal; `:` precedes an instance when used; `-`
  delimits system Primary-Secondary-Tertiary and device-subdevice; `-`
  delimits signal instance-domain.
- Total length: 60 characters including delimiters (rule 3).
- When a name is required it consists at a minimum of `{Dev}`, including the
  delimiters, if that is a unique identifier (section 3). Rule 5: include only
  the parts and elements needed; the device part is the required minimum; the
  minimum within the parts is the primary system (system part), none if the
  system adequately describes the source of the signal (device part) and the
  signal domain (signal part); system elements are added in order, with
  Primary-Secondary allowed and Primary-Tertiary forbidden.
- Stewards (Table 1): Division Director for primary systems; group leaders for
  secondary and tertiary systems and for primary and secondary device names;
  the system's person in charge (PIC) for system and device instances; the
  Controls PIC for signals, signal instances and signal domains.
- Section 4: name elements are unique within a part. Duplication across the
  system, device and signal parts is permitted but should be minimised. A
  secondary name must be in use before a tertiary name is applied, and a
  primary name before a secondary.
- Section 4: the primary system typically describes the physical location and
  the secondary system the functional subsystem.

## Devices (section 4.2) and signals (section 4.3)

- Devices should always be replaceable components, typically with individual
  serial numbers. A device hierarchy is allowed, similar to the system
  hierarchy but without the strict primary, secondary and tertiary status: a
  crystal in a monochromator, `{DCM:1-Crystal:2}`, or a corrector magnet that
  is an integral part of an insertion device, `{IVU:1-Cor:1}`.
- Whether something is a system or a device depends on how it interacts with
  the control system: a cryopump that records only operational or
  not-operational could be a device.
- The list of signal domains is substantially reduced; many elements that were
  considered domains are now instances.
- The key rule is to keep names unambiguous; the person in charge of the
  equipment gives the best guidance on how a name is formulated.

## Instances (section 5)

1. Where a common naming convention has been established and formally
   captured, use its elements in composing the name (the storage ring uses the
   physics lattice names, section 6).
2. Otherwise number sequentially in the direction of propagation of the system:
   valves on a beamline start at 1 nearest the storage ring. Where the numbers
   reach 10 or more, add a leading zero to all instance numbers below 10.
3. Where the topology suits an array, use a concatenated letter and number:
   `A1` for the first instance on the A (outside) branch, `B1` for a comparable
   device on the branch clockwise from A.
4. Renumbering a whole system when something is added is strongly discouraged:
   a new valve between 1 and 2 becomes `1A`; on an A line that has `A1` and
   `A2`, a new component becomes `A1A`.

## Storage ring lattice names (section 6)

The physics convention names a lattice element `TtLnmGpCqI`: `Tt` element
type, `L` girder indicator, `I` symmetry index, with `nm` the element, `p` the
girder and `q` the cell (`G` and `C` are fixed delimiters). The standard's
worked example transcribes the sextupole `SH1G2C12A` (the first sextupole next
to the high-beta straight, girder 2, cell 12, symmetry index A) into the PV
name `SR:C12-MG{PS:QH1A}I:Ps1DCCT1-I`: primary system `SR`, instance `C12`;
secondary system `MG`; device `PS`, instance `QH1A`; signal `I`, signal
instance `Ps1DCCT1`, domain `I`. The workbook's Lattice examples sheet gives
the lattice names written as PVs, for example `SR:C11-MG:G2A{Sext:H1}Fld-SP`.

## Sections that are not PV names

- Section 7, network devices: beamline IP ranges, host names and switch names.
  Section 7.7 relates a motion controller's host name to its PV
  (`xf10idd-mc1` is `XF:10IDD-CT{MC:9}`) and section 7.10 gives the form for a
  beamline with no hutches, `XF:23ID1-ES{Dif-Ax:Del}Mtr`.
  In beamline prefix PV names, the character after `ID` is a letter (such as
  `A`, `B`, `C` or `D`) or the branch number `1` or `2`.
- Section 8, mezzanine equipment: racks, wiring, cable trays, conduits and
  mechanical utilities devices (`SB1-ALSK-PMP-1301`).
- Section 9, beamline structure wiring: cable labels.

## Where the standard disagrees with itself

- Section 4.2 calls an RF cavity a tertiary system; the Rev. 4 revision history
  and the workbook say `Cav` is a device.
- The section 6 utilities examples write the pump `Pump`; the workbook device
  list has `Pmp`.
- The section 6 examples `UT:SB1-Al{Pump:1-VFD}Sts` leave out the `-` before
  the domain; the workbook's Draft Entry Development sheet writes
  `UT:SB1-Al{Pump:C-VFD}-Sts`. The text after them calls the system
  `SR:SB1-Al`, where the example names say `UT:SB1-Al`.
- Section 8.8 writes `SR:C16-ID-{IVU:1}` (a `-` before the brace), the workbook
  `SR:C03-ID:G1{IVU}` (no dash), and the wiring labels in 8.8 write
  `SR:16-ID-{IVU:1}` without the `C`.
- The section 6 worked example gives the device instance `QH1A` for a
  sextupole (`SH1G2C12A`); `QH` is the quadrupole in the physics convention.
- Table 2 gives 60 characters as the limit; the workbook's Draft Entry
  Development sheet says 36 or less.
