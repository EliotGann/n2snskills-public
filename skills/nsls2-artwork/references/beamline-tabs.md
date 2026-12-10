# Beamline tabs

`tabs/` in NSLS2/artwork has one tab image per beamline: 33 files, 1800 x 1800 px.
Each is a square in the beamline's colour with the **port name** in bold white
on top, a white rule, then the **acronym** below ("8-ID" over "ISS"). The
**bottom corners are rounded** and transparent; the top corners are square,
because it is a tab.

```bash
AW=<skill base directory>/scripts/artwork
$AW tab --list                                   # every beamline and its colour
$AW tab 8-ID --name iss-slack-icon --out ./assets
$AW tab 23_ID-1 --name nsls2-23id-1 --out ./assets --keep-corners
$AW favicon --name favicon --tab 17-ID-1 --out ./static
```

## Naming

- Give the **port name**: `8-ID`, `17-ID-1`, `22-IR-1`. Case does not matter
  and `_` works for `-`, so `23_id-1` finds the file `23_ID-1_TopAlign.png` (two
  of the files use `_`; the script knows).
- The acronym is only in the image, not in any file name, so the script cannot look
  a beamline up by acronym. To get the port for a beamline's name ("ISS"), use the
  `nsls2api` skill, or read the tab.
- A port that has no tab (`No tab for ...`): run `tab --list` and check the
  name. A new beamline needs its tab added to NSLS2/artwork first, then the
  `TABS` table in `scripts/artwork.py` (see Self-Improvement in `SKILL.md`).

## Colours

The tabs are coloured by sector, not by beamline:

| Colour | Beamlines |
| --- | --- |
| `#02558B` blue | 2-ID, 27-ID, 28-ID-1, 28-ID-2 |
| `#F8B31D` amber | 3-ID, 4-BM, 4-ID, 5-ID, 6-BM, 7-BM, 7-ID-1, 7-ID-2, 8-BM, 8-ID |
| `#0A8A67` green | 9-ID |
| `#44695C` dark green | 10-ID, 11-BM, 11-ID, 12-ID |
| `#C55628` orange | 16-ID, 17-BM, 17-ID-1, 17-ID-2, 18-ID, 19-ID |
| `#8B2132` burgundy | 21-ID-1, 21-ID-2, 22-IR-1, 22-IR-2, 23-ID-1, 23-ID-2 |
| `#1A61A2` blue | 29-ID-1, 29-ID-2 |

`--colour tab:8-ID` (on `icon`, `recolour` and `favicon`) uses a beamline's colour
for the turtle, so a beamline's app can carry the beamline's colour without
copying its tab.

## What `tab` writes

- `NAME-1024.png`, `-512.png`, `-128.png` and `NAME-preview.png`, as for `icon`.
- **Corners:** by default the two transparent bottom corners are filled with the
  tab's colour, so the icon is a full square (right for Slack, which rounds the
  corners itself). `--keep-corners` leaves them transparent: use it for a web
  page or a slide that shows the tab shape. Then the 1024 and 512 files are RGBA
  PNGs.
- `favicon --tab` always keeps the tab shape.

## Limits

- The port name stays clear down to about 64 px, and the **acronym blurs at 32
  px and below**. The preview shows exactly this. For a small icon, such as a
  favicon or an emoji, use the turtle in the beamline's colour instead:
  `recolour --colour tab:8-ID`, or `icon` with a mark.
- Do not redraw or retype a tab. Its lettering is part of the artwork, so the
  script only resizes it and fills its corners.
