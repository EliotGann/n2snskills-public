# The turtle: colours, recolouring and favicons

The NSLS-II turtle in `turtle/` is the storage ring drawn as a thick ring with
five legs and a head, with an empty circle in the middle. The repository has
five 1800 x 1800 px variants:

| File | Colour | Notes |
| --- | --- | --- |
| `turtle.png` | white on `#58585A` grey | a rounded square, already in app-icon form |
| `turtle-teal.png` | `#105C78` | the **BNL primary colour**; the default here |
| `turtle-cerulean.png` | `#00ADDC` | |
| `turtle-cornflower.png` | `#4881C3` | |
| `turtle-violet.png` | `#51499E` | |

The four coloured files are the same shape on a transparent background, so the
script uses one of them for its **shape** and paints it in any colour.

## Recolour the turtle

```bash
AW=<skill base directory>/scripts/artwork
$AW recolour --name turtle-navy --colour '#0B3A57' --out ./img
$AW recolour --name turtle-iss --colour tab:8-ID --out ./img
$AW recolour --name turtle-white-bg --colour cerulean --background white --sizes 512
```

- `--colour` is `teal`, `cerulean`, `cornflower`, `violet`, `#RRGGBB` or
  `tab:BEAMLINE`.
- `--background` is `transparent` (default) or `white`. Transparent suits slides,
  pages and print; white suits places that show a square, such as an icon upload.
- `--sizes` is a comma list (default `1024,512,128`). `--scale` is the turtle's
  share of the image (default `0.95`).
- Writes `NAME-<size>.png` and `NAME-preview.png` (`--no-preview` skips it).

Pick **teal** unless there is a reason: it is the BNL primary, and it is the colour
of the NSLS-II Slack icons. A darker colour than teal reads better on white; the
cerulean and cornflower variants are lighter.

For an alert, outage or error use BNL's **danger red `#CC0000`** (from the BNL
branding tokens), for example `recolour --colour '#CC0000'`. It is not one of the
artwork repository's variants, so it is always passed as a hex value.

## Favicons

```bash
$AW favicon --name favicon --colour teal --out ./static
$AW favicon --name favicon --colour teal --mark flow --out ./static
$AW favicon --name favicon --tab 17-ID-1 --out ./static
```

Writes `NAME-16.png`, `-32`, `-48`, `-180` (Apple touch icon), `-192` and `-512`
(web manifest icons), plus `NAME.ico` holding the 16, 32 and 48 px images. The
background is **transparent**. `--mark` puts a mark from `icon` in the ring (it
needs a bold mark to stay visible at 16 px); `--tab` makes the favicon from a
beamline's tab.

The turtle with no mark stays readable at 16 px. A mark inside the ring blurs
below about 32 px, so for a 16 px favicon prefer the plain turtle.

## Using it in slides and pages

- For NSLS-II slides and pages in the BNL style, the `bnl-branding` and
  `bnl-pptx` skills carry the BNL colours, fonts and logos. Use this skill only
  for the **turtle** and the **beamline tabs**.
- For NSLS-II's own material, include the credit "Courtesy of Brookhaven National
  Laboratory" wherever an image is shown outside BNL. For anyone outside NSLS-II,
  always include it, and use only the original or a resized, cropped or
  colour-adjusted copy (see "Licence and credit" in SKILL.md).
