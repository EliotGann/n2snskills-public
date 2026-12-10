# Deck spec (YAML or JSON)

```yaml
template: widescreen        # widescreen (default) | standard | path to .pptx
title: Beamline Review      # document title (file properties)
author: Your Name
slide_numbers: true         # default true; adds the layout's slide-number field
allow_extra_layouts: false  # default false; true allows comparison/title-only/blank/caption layouts
slides:
  - layout: title
    title: Beamline Performance Review
    presenters: Name, Beamline, NSLS-II
    date: 24 October 2026
    notes: Speaker notes for this slide.

  - layout: section
    title: Operations
    subtitle: Reliability and uptime

  - layout: content
    title: Uptime reached 96% this cycle
    body:
      - "**Uptime** 96% across all beamlines"
      - Detector upgrades completed
      - [Pilatus replaced, Eiger2 commissioned]   # nested list = indented
      - {text: Fine print, italic: true}           # item with options
    bullets: true                                  # default; false = plain paragraphs

  - layout: two-content
    title: Before and after
    left: [Manual alignment, Two-hour setup]
    right: {image: figures/ring.png, alt: Blue ring on grid}

  - layout: content                  # text + graphic => Two Content: text left, graphic right
    title: Delivered hours rose every quarter
    body: [Delivered above schedule in Q2 and Q4, "Run with `opencode2 -c`"]
    image: figures/ring.png          # or chart: {...} or table: [[...]]
    alt: Blue ring on grid

  - layout: content                  # graphic only => full-width body
    title: Beamtime by quarter (hours)
    chart:
      type: column              # column | stacked-column | bar | line | pie | scatter
      categories: [Q1, Q2, Q3, Q4]
      series:                   # mapping name: values, or a list of {name, values}
        Delivered: [1200, 1350, 1280, 1420]
        Scheduled: [1300, 1400, 1300, 1450]
      y_title: Hours
      x_title: Quarter
      labels: false             # data labels
      number_format: '0'        # with labels
      legend: true              # default: on when >1 series or pie
      title: Chart title        # optional; also used as alt text
      alt: Describes the chart for screen readers

  - layout: content
    title: Detector inventory
    table:
      - [Beamline, Detector, Status]        # first row = header
      - [CSX, Eiger2 9M, Operational]
    alt: Table of detectors by beamline

  - layout: content                  # code: inline `backticks` and a code block
    title: Run a single prompt
    body:
      - "Use `opencode2 run` for one-shot prompts"
      - code: |
          opencode2 run "summarise this repo"
```

Extra layouts (need `allow_extra_layouts: true`):

```yaml
  - layout: comparison
    title: Old vs new
    left_heading: Old
    left: [Spreadsheet logs]
    right_heading: New
    right: [Tiled catalogue]

  - layout: picture-caption
    title: Ring diagram
    image: {image: figures/ring.png, alt: Blue ring on grid}   # cropped to fill
    caption: [Schematic only, Not to scale]
```

## Two or three pictures on one slide

`image:` may be a list of 2 or 3 pictures. They **stack one above the other at
the same width** in the picture column (never side by side unless `arrange: row`
is set, and only when the user asks for it). Give one alt per picture (`alt:` as
a list, or `{image: ..., alt: ...}` items). With `body:` text the stack goes in
the right column (set `split:` for its share); without text it fills the slide.

```yaml
  - layout: content
    title: Sign and screenshot
    split: 0.4
    body: [One short point]
    image: [media/sign.png, media/screenshot.png]
    alt: [A sign ..., A screenshot of ...]
```

## Caption under a picture, and a picture above the text

```yaml
    image: media/frame.jpg
    image_caption: '*"A quote"* (Speaker)'      # centred under a single image, inline markup
```

```yaml
  - layout: content
    title: A very wide screenshot
    image_position: above                        # full width on top, text below (default: right)
    body: [First point, Second point]
    image: media/wide.png
    alt: Screenshot of ...
```

## Picture next to text: how the width is chosen

On a `content` + `image:` slide (Two Content) the template's equal halves are
not used. The picture's column takes a share of the content width that follows
the picture's shape (aspect ratio x the 4.76 in body height, kept between 30% and
50%), the text gets the rest, and the picture is top-aligned against the right
margin. Override per slide:

```yaml
    split: 0.4              # picture's share of the width, 0.1-0.9
    image_align: middle     # top (default) or middle
```

Tables and charts keep equal halves unless `split:` is given.

## Mermaid diagrams

A slide may carry `mermaid:` (the diagram source as a string) instead of `image:`,
or `image:` may name a `.mmd`/`.mermaid` file (also inside `body`/`left`/`right`
mappings). The builder renders it with the BNL theme (`scripts/mermaid-bnl.json`)
through `bnl-pptx diagram`, writes `<spec>-media/diagram-NN.mmd` and `.png` for
inline sources, and places the picture like any image (so `alt:`, `split:` and
`image_align:` apply). It warns when the diagram's text would be below 14pt on the
slide. See SKILL.md, "Diagrams with Mermaid".

## Badge (small picture beside the title)

Any slide with a title may add `badge:` (an image path, or a mapping with
`image`, `alt`, optional `size` (height in inches, default 1.1) and optional
`width` in inches for a picture wider than tall, e.g. `size: 1.4, width: 2.3`).
The picture sits at the right end of the title row and the title box is narrowed
to make room, so the body keeps its full width. Use it for a logo or an icon,
not for content.

```yaml
  - layout: content
    title: Reviewed by humans
    badge: {image: media/tux.png, alt: "Tux, the Linux penguin", size: 1.0}
    body: [...]
```

## Rules

- `layout` is an alias (see SKILL.md) or an exact template layout name. Only
  the main layouts (title, section, content, two-content and print versions)
  are accepted unless `allow_extra_layouts: true`.
- `content` + `image`/`chart`/`table` (+ `alt`) with a `body` becomes Two
  Content (text left, graphic right). Without `body` the graphic fills the
  body area. `two-content` with a graphic on the left is swapped (warning).
- Inline markup in any text value: `**bold**`, `*italic*`, `***bold italic***`
  and `` `code` ``. Markers inside backticks are literal, so put a literal `*`
  (a glob, a multiplication sign) in backticks. Style: quotes in italics, bold
  for emphasis (see SKILL.md, Content rules).
- Code: `` `inline` `` runs and `{code: ...}` blocks use Courier New;
  `{code: ...}` lines are unbulleted and about 80% of the body size.
- Boxed code: `{code: ..., box: true}` (a YAML mapping with `code:` and `box: true`)
  is drawn as its own text box (fill `F3F7F8`, border `ACB2AE` 0.75 pt, 0.12 in
  padding, Courier New, no bullets) under the bullets, sized to its lines and
  shrunk (to 14 pt at the least) to fit. Without bullets it replaces the text
  placeholder; several boxed blocks stack with a small gap. It works in any
  text placeholder (`content`, and the left side of `two-content`).

  ```yaml
  body:
    - "**What does this print?**"
    - code: |
        x = 0.1 + 0.2
        print(x == 0.3)
      box: true
  ```

- Code characters: use ASCII. `check` warns when a Courier New run has a
  character above U+00FF other than common punctuation (arrows, ticks and
  crosses are the usual ones), because the renderer then falls back to another
  font for that line. Write `->` instead of an arrow.
- `bullet: false` on an item (or `bullets: false` on a slide) removes the
  bullet, e.g. bold lead lines above a nested list.
  Unknown keys for a layout are an error; the message lists the valid ones.
- Placeholders with no value are removed from the slide (no leftover prompt
  text). Titles missing from the spec produce a warning.
- Scatter charts use `series: [{name: Run, points: [[x, y], ...]}]` and no
  `categories`.
- `table` also accepts `{rows: [[...]], col_widths: [2, 3, 1], alt: ...}`.
  Numbers are right-aligned; header row is BNL blue with white text; body rows
  alternate white and light tint. Font is 16/14/12pt by row count; more than
  about 10 rows should be split across slides. Add `caption: "small text"` to
  that mapping for a 14 pt centred line under the table (inline markup works);
  keep the cells short so no row wraps, as the caption sits under the
  estimated table height (10 rows plus a header and a two-line caption fit).
- **Table cell markup and highlighted rows.** Cell text takes the same inline
  markup as bullets (`**bold**`, `*italic*`). `highlight_rows: [1]` fills those
  rows (row 0 is the header) with the lime accent and sets them bold, to mark
  the row the slide is about; the text stays dark.
- **Several tables on one slide.** `table: {tables: [ {rows: ..., caption: ...,
  highlight_rows: [1], alt: ...}, {...} ]}` stacks the tables vertically in the
  body, each with its own caption, `col_widths`, `highlight_rows` and `alt`
  (every table needs alt text). Keep the total to what fits the body height
  (about 9 rows including headers and captions at 14 pt); the builder warns
  if it does not.
- In `content` / `two-content` / `comparison` / `content-caption`, a value that
  is a mapping with `image`, `table` or `chart` replaces the text placeholder
  with that graphic, fitted inside the placeholder box (images keep aspect
  ratio).
- `title-only` and `blank` (extra layouts) accept `body` only as an image/table/chart
  mapping; it uses the Title-and-Content body area.
- Item options: `text` (or `code`), `level`, `bold`, `italic`, `bullet`
  (false = no bullet), `color` (theme slot, neutral name, or hex).
- Text that would overflow is shrunk stepwise (to a floor of 14pt body,
  28pt title, 32pt on title/section slides). Warnings say when it was shrunk or
  when the slide must be split.

## Importing an existing deck

```bash
bnl-pptx import old.pptx out.yaml [--slides 3,7-9] [--append-to deck.yaml] \
  [--snapshot 4,6] [--keep-originals] [--max-px 2000] [--arrange auto|original]
```

This writes a spec in this format. Image paths in the spec are relative to the spec
file (the builder looks there first, then in the current directory). Imported
slides carry `# from slide N of old.pptx` comments, and anything that needs
attention is a `# TODO:` comment (plus `TODO:` text in a title or `alt:` when
the value is missing), so search the file for `TODO` before building.

Pictures go to `<spec>-media/`, named after the source deck. When you append a
deck whose file name is already used there (`2025/talk.pptx`, then
`2026/talk.pptx`), its pictures get a numbered prefix (`talk-2-...`), so the
earlier slides keep theirs. Content the format cannot hold is imported as a
snapshot picture of the slide, with its text in the notes: a chart with more
than one plot (a combination chart) or a logarithmic axis, for example.
`--snapshot N` asks for that on any slide, a title or section slide included.
Charts keep their series names, axis titles and any missing values, table cells
keep their bold and italic text, and a paragraph whose bullet was switched off
stays plain (`bullet: false` on the item).

`--append-to` needs a spec whose `slides:` is a block list (the key alone on its
line). It refuses `slides: []` and flow-style lists, and leaves the file as it
was, rather than write invalid YAML.

`--arrange auto` (default) combines several pictures on one slide either as they
were laid out, side by side, or stacked, whichever shows the most picture on the
new slide (pixels count: a low-resolution picture is not stretched). `original`
keeps the old layout.
