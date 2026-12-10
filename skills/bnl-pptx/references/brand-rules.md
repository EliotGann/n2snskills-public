# BNL brand rules for slides

Sources: the template's own theme (`bnl-pptx inspect`) and the BNL Brand Center,
[colour palette](https://www.bnl.gov/brandcenter/palette.php) and
[typography](https://www.bnl.gov/brandcenter/typography.php). Where the two
differ, **the template wins** for slides.

## Slide text comes from the template

Titles, bullets and other slide text keep the template's own fonts, colours,
sizes and title style (Arial, black, titles bold). **The skill never recolours
or restyles them**, and does not impose Title Case or any other title rule.
Colour and typography rules below apply only to **generated content**: tables,
charts, diagrams and figures made for a slide.

## Colour for generated content

The published digital palette (hex):

| Group | Colour | Hex | Use |
| --- | --- | --- | --- |
| Primary | Teal | `105C78` | first colour; headers, series 1, outlines |
| Primary | Cerulean | `00ADDC` | second colour; series 2 |
| Primary | Lime | `B2D33B` | third colour; fills and bars only |
| Primary | Orange | `F68B1F` | only when a 4th colour is needed |
| Primary | Fuchsia | `B72467` | only when a 5th colour is needed |
| Secondary | Goldenrod | `FFCD34` | accents, sparingly; fills only |
| Secondary | Crimson / Violet / Cornflower / Jade | `DB3526` / `51499E` / `4881C3` / `25B574` | accents, sparingly, after the primaries |
| Neutral | Dark grey | `4C515A`, `58595B` | text inside figures and tables |
| Neutral | Greys and sand | `858889`, `ACB2AE`, `BDBDB0`, `DDDCCB` | axes, grid, borders, backgrounds |
| Tint | Teal at 5% over white | `F3F7F8` | banded rows, diagram fills (the Brand Center allows tints made by overlaying white) |

- Hierarchy from the Brand Center: teal, cerulean and lime first and foremost;
  orange and fuchsia only if a 4th and 5th colour are needed; secondaries only
  as sparing accents. Pair one bright accent with a neutral and use
  minimalism; do not combine many colours in one figure.
- Chart series order (applied automatically): `105C78`, `00ADDC`, `B2D33B`,
  `F68B1F`, `B72467`.
- Never put lime `B2D33B` or goldenrod `FFCD34` **text** on white (contrast
  fails). They are fine as bars, lines, fills and rules, and for text on the
  dark title/section slides.
- bnl.gov website styling uses other colours (for example `494B4D`, `1A5B7D`,
  `25728D`, `769E2D`). They are not in the published palette: do not use them
  in slide graphics.
- `check` warns on any colour outside this palette.

## Type

- Slide text: the template's Arial (see above). The Brand Center names Helvetica
  Neue LT Std as the primary typeface for external communications and
  **Helvetica or Arial for PowerPoint and Word**, so Arial is correct here.
  Text is left-aligned.
- Generated figures use **Arial** (Liberation Sans, its metric-compatible
  stand-in, where Arial is not installed), never DejaVu or a default font.
- Code (commands, flags, paths, file names, identifiers) is set in Courier New
  via `` `backticks` `` or `code:` blocks. This is the skill's one exception to
  the brand fonts.
- Body text 14pt or larger; titles at the template size where they fit.
- Prefer titles that state the point ("Uptime reached 96%") when writing new
  slides, but keep the user's own titles as they are.

## Layout and graphics

- Keep the template's logo, bars and footer untouched; do not move, recolour,
  stretch or recreate the BNL / DOE logos.
- Square corners, no drop shadows, gradients, clip-art, emoji or stock icons.
- One idea per slide; at most about six bullets; use charts/tables for data
  instead of long lists.
- Text and bullets go on the left, pictures/charts/tables on the right
  (`content` with `image:`/`chart:`/`table:`, or `two-content`).
- Use the main layouts (title, section, content, two-content). `title-only`
  has no logo footer and the caption/comparison layouts are only for when the
  user asks for them (`allow_extra_layouts: true`).
- Screen deck: `title` and `section`. Printed deck or PDF handout:
  `title-print` and `section-print` (white backgrounds, ink-friendly), and use
  them consistently for the whole deck.
- Give every image and chart alt text.

## Content hygiene

- Do not invent numbers, quotes, dates or names. Mark unknowns `TODO:`.
- Data sources and figure credits go on the slide in small (at least 12pt)
  text or in the notes.
- Public or external talks may need institutional approval for content; that is
  outside this skill.
