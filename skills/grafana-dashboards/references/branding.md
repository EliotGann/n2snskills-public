# Branding an NSLS-II dashboard

Every dashboard for the NSLS-II Grafana carries the same banner at the top, and
a dashboard about one product adds that product's badges to it. Add them with
the kit or the tool the site file names, not by writing the HTML again.

## Look

- Dark, BNL branding. The accent is cerulean `#00ADDC`; the banner band is
  `#2B2F33`; the line under the title is grey `#A8ADB3`.
- Show every live number and curve in the accent colour. Use red only for a
  problem. The one exception is data going out on a link, drawn light grey so it
  can be told from data coming in.
- When you move a dashboard that someone else made, keep its chart colours and
  add only the banner or header. Say so in the hand-over.

## The banner

From left to right: the NSLS-II turtle, the product badges (if any), the title
and a line under it, the white BNL logo, and a 5 px accent rule under the band.

- It is one text panel in HTML mode, at the top (`y` 0), the full width of the
  page (24 columns) and 4 rows high. Move every other panel down by the same
  number of rows, including panels inside collapsed rows.
- The title is the variable `$__dashboard`, so the banner shows the name of the
  dashboard it is on and a pasted copy needs no editing. Grafana fills it in for
  text panels in both Markdown and HTML mode.
- The line under the title says in one sentence what the dashboard shows.
- A dashboard about a product (Tiled, the AI gateway, Copilot) puts the product's
  logo on a small white tile, with its name below, right after the turtle. Under
  the banner it adds a row of definition cards for the product's terms and a
  footer line with a link to the how-to. The banner is then about 10 rows high
  in all.

## Adding it

There are two routes, and the site file names the kit dashboard and the
repository.

1. **In Grafana:** copy the banner panel from the kit dashboard, then in your own
   dashboard choose Edit, then Paste panel, and place it at the top.
2. **For a dashboard kept as JSON:** the dashboards repository has a one-file
   tool, `tools/nsls2_banner.py`, with no dependencies and both logos embedded.
   `add FILE.json` puts the banner on top and moves the other panels down;
   `--dry-run` says what would change; `--subtitle` and `--title` set the
   text; `html TITLE [SUBTITLE]` prints just the HTML. Read the repository's
   README for the current options. The tool handles classic dashboard JSON (a
   top-level `panels` list). It does not handle Grafana's newer v2 format
   (`apiVersion: dashboard.grafana.app/v2`) and stops with a message. For a v2
   dashboard, use the kit in Grafana.

When you write a file for the repository, run the tool on it instead of
pasting HTML into the file.

## Limits of text panels

- Grafana strips some style rules from a text panel: the `flex` shorthand,
  `line-height` and `opacity` are dropped. Use `flex-grow` and `flex-basis`, fixed
  colours and no opacity. A preview made outside Grafana (a PDF or PNG render)
  does not apply this stripping, so a render that looks right can still look
  different in Grafana. Say that the final look was not checked in Grafana.
- Embed images as data URIs, so the dashboard needs no other file.
- **Use PNG, not SVG, for the logos.** SVG data images are the most likely to
  be refused when a dashboard is saved or uploaded, and a pasted banner that
  will not save is often caused by one. Read the site file for any restrictions
  on saving a dashboard (a filter in front of Grafana, a size limit) and for how
  they show up. If someone cannot save a pasted banner, look for an SVG image
  first.

## Logos

- Use the BNL logo unchanged: do not recolour, stretch, crop or redraw it. A PNG
  render of the official white logo is the same artwork in another file format.
  Get the official files and rules from the `bnl-branding` skill.
- The NSLS-II turtle and its colour variants come from the `nsls2-artwork` skill
  (the public NSLS2/artwork repository). It may be resized and cropped, and
  its colour adjusted only as the licence allows, which is to optimise it for
  print production. Use the published colour variants, and ask for explicit
  permission for any other change. It may not be used to endorse a product or a
  service. Put the credit line "Courtesy of
  Brookhaven National Laboratory" with the logos or in a line next to them, on
  every dashboard, whether or not it is shown outside BNL: the artwork licence has
  no exception for internal use.
- A product badge is that product's own logo as published, on a white tile, with
  its licence checked. For example the Tiled logo is BSD 3-Clause, copyright
  Brookhaven National Laboratory, and keeps its notice.
- Keep a note of where each embedded image came from and on what terms, beside
  the generator or in the repository README.
