---
name: bnl-pptx
description: Create Brookhaven National Laboratory (BNL) branded PowerPoint decks (.pptx) from the official BNL Brand Center template. Use when the user asks for a BNL / Brookhaven / NSLS-II presentation, slide deck, talk or slides, wants slides "in the BNL template" or "on-brand", or wants a deck built from an outline, notes, a report or data (bullets, tables, charts, images, speaker notes). Downloads the official widescreen or standard template, builds slides only from its layouts (logo, bars and theme come from the template master), then lints, renders and reviews the result (render, inspect, fix, re-render) and shows the rendered slides inline by reading the PNGs. Can also import an existing .pptx (all or chosen slides) into the same spec so old decks can be rebranded or reused, render Mermaid diagrams (flowcharts, sequence, state, gantt, ER) in the BNL theme straight from the deck spec, and fetch an xkcd comic with its credit and alt text for a slide.
---

# BNL PowerPoint from the official template

Build decks by filling the layouts of the official BNL PowerPoint template
(Brand Center, `bnl.gov/brandcenter/templates.php`). The template master
supplies the logo, coloured bars, fonts and theme, so **never draw your own
logo, bars or backgrounds**. Content goes into placeholders only.

All commands go through one wrapper that runs the scripts in a pinned `pixi`
environment (kept in the user's pixi cache, so the skill directory stays
read-only) and keeps your current directory. **`pixi` must be on PATH.**

```bash
BNL=<skill base directory>/scripts/bnl-pptx     # base directory is shown when the skill loads
$BNL fetch [widescreen|standard|fonts|harper|all]  # download template(s), fonts, grammar checker to ~/.cache/bnl-pptx/
$BNL inspect [widescreen|standard]               # layouts, placeholders, theme colours/fonts
$BNL build deck.yaml out.pptx [--template ...]   # spec -> pptx
$BNL check out.pptx                              # lint (exit 1 on errors)
$BNL prose out.pptx [--style STYLE.md] [--grammar off]   # wording against STYLE.md (warnings only)
$BNL preview out.pptx [--sheet 3,4] [--no-pages]  # PNGs + sheets next to the deck: changed-sheet, sheet-NN, contact-sheet
$BNL review out.pptx                              # render + inspect every slide (exit 1 on errors)
$BNL diagram in.mmd out.png [--width 1600]        # render a Mermaid diagram in the BNL theme
$BNL xkcd N [--out media] [--dry-run]             # one xkcd comic (2x) plus the image/alt/notes snippet
$BNL view out.pptx [N] [--format sixels]         # show slides in the user's terminal (chafa)
$BNL import old.pptx out.yaml [--slides 3,7-9] [--append-to deck.yaml]   # existing deck -> spec
```

The first run builds the environment (needs network once; later runs reuse
the cache). The template files are downloaded from bnl.gov on demand and are
not stored in this skill.

## Workflow

0. **Find the style guide.** Look for a `STYLE.md` in the deck's folder, then in
   each parent folder up to the repository root (stop at the first one found).
   If there is one, read it before you write any text and follow it: it wins
   over the defaults in "Content rules" and over the examples in this skill.
   Tell the user which file you used. If there is none, use the defaults here
   and do not invent a style. If the user gives a style rule in the chat, it
   wins over `STYLE.md`; offer to add it to the file.
1. **Clarify only what you need**: widescreen (16:9, default) or standard
   (4:3); screen or print (print uses the `*-print` layouts: white backgrounds
   instead of the dark photo/teal); audience; any images or data supplied.
2. `$BNL fetch widescreen` (and `fetch fonts` once, so previews wrap text like
   Arial).
3. **Outline first.** One idea per slide, a real title on every slide
   (sentence-style, states the point). Choose from the **main layouts**
   (title, section, content, two-content) in the table below; text left,
   pictures right.
4. Write `deck.yaml` (see [references/deck-spec.md](references/deck-spec.md)).
   Put it and the output beside the user's other files, or in a scratch
   directory the user prefers.
5. `$BNL build deck.yaml out.pptx`. The builder shrinks text that would
   overflow (never below 14pt body / 28pt title) and warns when a slide must be
   split.
6. `$BNL check out.pptx`; fix every ERROR, read every WARN.
7. `$BNL review out.pptx`: it renders the deck, inspects every slide and checks
   the wording against `STYLE.md` (see "Prose check"). Run the **review loop**
   below until it is clean or three rounds are done. Then **show the slides
   inline** (next section): read `changed-sheet.png` (and the other sheets for a
   full review) with the file-read tool, and judge them yourself. The review
   finds measurable problems, not bad taste.
8. Report the output path, slide count, any warnings you left, and what the
   preview could not verify (see Limits).
9. Tell the user they can also see the slides in their own terminal with
   `$BNL view out.pptx` (contact sheet) or `$BNL view out.pptx 3` (slide 3).
   Give them the absolute path; it is a command for them to run (it needs an
   image-capable terminal and a sixel/kitty-capable client), separate from the
   inline images you show with the file-read tool.

## Prose check

`$BNL prose out.pptx` (and every `$BNL review`) checks the wording of the built
deck against the nearest `STYLE.md` (workflow step 0). It reads the `.pptx`, so
it sees bold, italic quotations, code font and the speaker notes. It only
reports: every finding is a WARN with a suggested fix that **changes content, so
ask the user first**. Never "fix" wording the user chose just to clear a
warning.

| Code | What it reports |
| --- | --- |
| `LONG_BULLET`, `LONG_TITLE` | over the word limit (soft: 25 and 8 by default) |
| `TITLE_CASE` | a title in title case when the style says sentence case |
| `MIXED_STOPS` | some bullets of one list end in a full stop and some do not |
| `BOLD_LEADS` | more bullets than the style allows start with a bold lead (deck level) |
| `SPELLING` | UK spellings when US English is set, and common misspellings (codespell, a UK list, Harper) |
| `GRAMMAR` | agreement, sound-alike words, commas, the Oxford comma (Harper; the rule name is in the message) |

Quotations (italic text and text in quotation marks), code, links and file names
are not checked for wording. Numbers and switches come from the `prose:` block
at the end of `STYLE.md` (`dialect`, `bullet_words_warn`, `title_words_warn`,
`title_case`, `bold_lead_share_warn`, `oxford_comma`, `harper_ignore`,
`harper_skip_kinds`). `dialect` is `us` by default; with another dialect such as
`uk` the built-in UK-to-US checks are off, the typo check still runs, and Harper
is given the dialect. Words the checkers must accept go one per line in
`STYLE-words.txt` beside `STYLE.md` (the skill's own list is
`references/prose-words.txt`); the built-in UK list and codespell both honour
them. Harper splits at a hyphen, so list `NSLS` and `II`, not `NSLS-II`.

Grammar uses `harper-cli` (Automattic/harper, a Rust program, no Java), pinned to
one version and a SHA-256, downloaded to `~/.cache/bnl-pptx/` on first use (13 MB;
`$BNL fetch harper`; it is fetched again if the cache is cleared) and
run with `-u` and `-f` pointing at temporary files, so nothing in `$HOME` is read
or written. If it cannot be had (no network, not Linux, a checksum that does
not match) the check says so in a note and carries on without grammar.
`--grammar off` and `review --no-grammar` skip it; `review --no-prose` skips
the whole check.

## Showing the slides inline

When you build, review or change a deck, **look at the rendered slides and show
them**: read the PNG files with the file-read tool (the same tool as for text
files). The terminal UI displays the image inline for the user, and you can
inspect it. Do not just say a slide "looks fine"; read it, then say what you saw.

`preview` (and so `review`, which calls it) writes these next to the slide
images in `out-preview/`; read them in this order of usefulness:

- **`changed-sheet.png`**: only the slides that changed since the previous build
  of this deck, large and labelled, two per row. **Read this first after every
  rebuild.** More than 6 changed slides give `changed-sheet-01.png`, `-02.png`,
  ... Re-running preview on the same file does not move the baseline, and the
  first build of a deck has none.
- **`sheet-01.png`, `sheet-02.png`, ...**: every slide, large and labelled, two
  per row, six per page. Read them for a full review of a deck.
- **`contact-sheet.png`**: every slide small (3 per row), for an overview only.
- **`selected-sheet.png`**: `$BNL preview out.pptx --sheet 3,4,12-14` writes
  only the slides you name, in the same large layout. `--no-pages` skips the
  per-page sheets when you only need the changed or selected ones.
- **One slide in detail:** `out-preview/slide-NN.png`. The number is zero-padded
  to the width of the slide count: `slide-04.png` for a 26-slide deck,
  `slide-4.png` for 9 slides. List the folder if unsure.
- **Before and after:** render the old deck to a second folder
  (`$BNL preview old.pptx --outdir ./before-preview`) and read the same slide
  from both.
- **Images and diagrams you make** (Mermaid or PIL diagrams, enhanced pictures):
  read the PNG before you place it in the deck.
- **Order matters.** Tool calls issued in the same step run in parallel, so a
  `read` in the same step as the `build`/`preview` that writes the PNG fails with
  "File not found" or shows the old image. Run the command first, read in the
  next step.
- After reading, say which slides you looked at and what is still wrong or
  approximate (the preview uses Liberation Sans for Arial; see Limits).
- Large images are shrunk for display; use the selected sheet or a single slide
  rather than the whole-deck sheet when you need to read small text.

## Rebranding or reusing slides from an existing deck

`$BNL import old.pptx out.yaml` converts a .pptx into a deck spec you can edit
and `build`. Titles, body text (levels, **bold**, *italic*, `code`), tables,
supported charts, pictures and speaker notes are carried over; pictures are
copied to `out-media/` (shrunk to 2000 px, `--keep-originals` to skip) and
referenced with `image:`/`alt:`.

- `--slides 3,7-9,22` imports only those slides, in that order.
- `--append-to deck.yaml` adds them to the end of an existing spec (its `slides:`
  must be the last top-level key); media goes to `deck-media/`. Use it to
  assemble a deck from slides of older talks.
- The builder places one graphic per slide, so several pictures on one slide
  are combined into one image keeping their layout. Diagram-like slides (many
  loose text boxes or shapes, or pictures that cannot be read) become a cropped
  picture of the rendered original (a "snapshot"), with the text put into the
  speaker notes. Force one with `--snapshot 4,6`.
- Free-floating text boxes are merged into the body. A missing title becomes
  `TODO: add title`; missing alt text becomes `TODO: describe this image`.
- `--arrange auto|original` (default `auto`) chooses how several pictures are
  combined: as laid out, side by side or stacked, whichever shows most.
- Every limitation is a `# TODO:` comment in the YAML and a line in the report
  printed at the end. **Read the report, fix each TODO, then** `build`, `check`,
  `preview` and look at the result as usual. Dense old slides will trigger
  shrink and "split the slide" warnings.
- Not imported: lines, groups, SmartArt, equations, audio/video, animations,
  positions, custom colours and fonts (the BNL template replaces them). Slide
  snapshots come from the approximate preview renderer.

## Review loop (render, inspect, fix, re-render)

`$BNL review out.pptx` renders the deck (same images as `preview`) and prints
findings per slide with a level and a suggested fix. It also writes
`out-preview/review.json`. Exit status is 1 if there are errors.

| Code | Level | What it means | Layout fix (apply yourself) | Content fix (ask first) |
| --- | --- | --- | --- | --- |
| `SHRINK` | WARN < 80%, ERROR < 60% | body text was shrunk to fit | give the picture its own full-width slide, or use a text-only layout | split the slide, or move detail into the speaker notes |
| `OVERFLOW` | ERROR | estimated text height > 105% of its box | as `SHRINK` | as `SHRINK` |
| `FOOTER_INK` | ERROR | rendered content runs into the footer strip | as `SHRINK` | as `SHRINK` |
| `OVERLAP` | ERROR | text box and picture overlap | use `content` with text + image | |
| `EDGE_INK` | WARN | content touches the left or right edge | check image placement | |
| `IMG_SMALL` | WARN | picture fills < 25% of its area | give it the full body width on its own slide | move the text into the notes |
| `IMG_UPSCALED` | WARN | picture is below 100 dpi at this size | smaller placement or a better source; the `image-enhancer` skill can enhance the file (`enhance FILE --width N`, N is in the message) | |
| `IMG_STRETCHED` | WARN | aspect ratio differs from the file | re-add the image | |
| `IMG_FILL` | INFO | picture fills < 45% of the space right of the text | set `split:` or `image_align: middle` | |
| `HALF_EMPTY` | WARN | a column of a two-content slide is empty | switch to `content` or fill the side | |
| `TITLE_WRAP` / `TITLE_SHRINK` | INFO / WARN | title wraps to 2 lines (WARN at 3+) or was shrunk | | shorten the title |
| `EMPTY` | WARN | almost no content | | add content or merge with a neighbour |
| `SECTION_PAIR` | WARN | two section headers in a row | | remove one or add content between them |
| `SPARSE` / `LOW_FILL` | INFO | little of the slide is used | merge with a neighbour | |
| `NO_RENDER` | ERROR | the preview failed, so the rendered checks did not run | fix the renderer (the message shows why) and run `review` again | |

How to run the loop:

1. `build`, `check`, `review`. Read every finding; `INFO` notes are optional.
2. Fix all ERRORs and as many WARNs as you can, then `build` and `review` again.
   At most **three rounds**, then report what is fixed and what is left.
3. **Layout fixes** (switching layout, moving a picture to its own slide,
   changing image placement) you may apply without asking, as long as no
   wording changes and the number of slides stays the same, except for
   moving a picture to its own slide, which you should mention.
4. **Content fixes** (shortening, splitting a slide, moving text to the notes,
   changing titles) change what the speaker said: **propose them and wait for
   the user's OK**. If the user said to keep slides as they are, report the
   finding and leave the slide alone.
5. Always look at the rendered slide after a fix (read the PNG; see "Showing the
   slides inline"). Numbers can be satisfied while the slide looks wrong.

The shrink percentage is relative to the template's body size (28pt for level 1,
24pt for level 2), so 64% is still about 18pt: read the `(level 1 is about Npt)`
in the message and judge by that; the builder's floor is 14pt.

A `SHRINK` warning on a slide whose large side picture is deliberate (see "Pictures
with text") is accepted down to about 17pt: report it, do not split or shorten
without asking.

The text-fill figures are estimates (about +/-5%); `FOOTER_INK` is measured on
the rendered image and is the more reliable overflow signal.

## Pictures with text: side column or badge

Both styles are accepted house style. Pick by what the picture is for.

**1. Large side picture** (a picture that carries the slide: a joke, a photo, a
screenshot, a figure). Give the slide `body:` and `image:`. The picture goes in
a column on the right, about 40% of the width, top-aligned with the text and
with its right edge on the title edge; the text takes the rest.

```yaml
  - layout: content
    title: Systems engineering needs new skills
    body: [...]
    split: 0.42                      # picture's share of the width (default from its shape, 30-50%)
    image: media/skater-gorge.png    # the full frame, enlarged if small
    alt: "Cartoon frame: a skater in mid-air above a cliff"
```

- **Make the picture big and let the text shrink.** A deliberate large picture
  is worth a text size of about 17-20pt (55-70% of the template size). `review`
  will show a `SHRINK` warning; for these slides report it and leave it unless
  the text falls below about 16pt (then shorten the text, move sub-bullets to
  the notes, or give the picture its own slide, and ask first if wording
  changes).
- Tall pictures get a narrow column and the text a wide one; wide pictures get the
  half-width column. `split:` and `image_align: middle` override.
- Use the **whole frame** when the context is the joke (the cliff under the
  skater); crop only to remove clutter. Do not crop so tight that the subject is
  small in a box.

**2. Small badge beside the title** (a logo, icon or small accent that decorates
the slide and must not cost text size): `badge:` puts the picture at the right end
of the title row, narrows the title box, and leaves the body at full width.

```yaml
    badge: {image: media/tux.png, alt: "Tux, the Linux penguin", size: 1.0}
    # a picture wider than tall also takes a width:
    # badge: {image: media/photo.png, alt: "A wide photo", size: 1.4, width: 2.25}
```

`size` is the height in inches (the title row is 1.45 in tall); `width` is optional
for a wide picture. The title may wrap to two lines because it loses that width.
Choose a badge when the slide is text-heavy and the picture is only a garnish; a
badge image must read at about 1-2 in, so crop to the subject.

**3. Two or three pictures of equal size** (a comparison, a picture and the
chart that explains it): give `image:` a list. The pictures **stack one above the
other at the same width** in the picture column. **Do not put them side by side**
unless the user asks for it (`arrange: row`). One `alt` per picture, as a list or
inside each item.

```yaml
  - layout: content
    title: Same width, stacked
    split: 0.42                      # picture column's share of the width (text gets the rest)
    body: ["A short point", "Another"]
    image: [media/sign.png, media/screenshot.png]
    alt: [A sign ..., A screenshot of ...]
```

Choose pictures of a similar shape, crop screenshots to the part that matters, and
remember the stack shares the slide height: text inside a picture must stay
readable at that size. Without `body:` the stack fills the whole slide.

**4. A caption under a picture:** `image_caption:` puts a short caption (inline
markup, template font and colour, centred) directly under a single image, for
example a quote under a cartoon frame. It takes a few lines of the picture's
height, so the picture is a little smaller.

```yaml
    image: media/frame.jpg
    image_caption: '*"It was the best of times, it was the **blurst** of times?!"* (Mr. Burns)'
```

**5. A very wide picture above the text:** `image_position: above` puts a wide
screenshot or timeline across the full width (at most 55% of the content height)
with the text underneath. Use it when the picture is much wider than tall
(about 3:1 or more), where a side column would make it tiny.

```yaml
  - layout: content
    title: A wide screenshot
    image_position: above
    body: ["First point", "Second point"]
    image: media/wide-screenshot.png
    alt: Screenshot of ...
```

**Preparing any third-party picture** (a clipping, a meme, a cartoon frame):

1. Download or take the file, then **read it and look before naming it**: say
   what is actually in it (a frame labelled "Bart" turned out to be Homer). Do
   not rely on the search result or the file name.
2. Enlarge a small picture with the `image-enhancer` skill, plain Lanczos
   (`enhance FILE --scale 2 --kind graphics`), never an AI model for text, faces
   or cartoon art. Aim for 150 dpi or more at the size shown.
3. Give an `alt:` that describes it, and put the credit in the speaker notes:
   what it is, who owns it ("The Simpsons, copyright Disney / 20th Television"),
   where it came from (URL), and "used for illustration only". Tell the user
   when a picture is copyrighted so they can decide; never claim a licence you
   did not check.
4. Keep the original next to the enlarged copy in the media folder, and render and
   read the slide (see "Showing the slides inline") before reporting it done.

### xkcd comics

A comic is a quick way to land a point, and xkcd's licence (CC BY-NC 2.5) allows
non-commercial reuse with credit, so the wrapper has a helper that does the
fiddly parts:

```bash
$BNL xkcd 1597 --out media      # writes media/xkcd-1597-git.png, prints the snippet
$BNL xkcd 2347 --dry-run        # metadata and snippet only, downloads nothing
```

It reads `https://xkcd.com/N/info.0.json`, downloads the double-resolution image
when xkcd has one (otherwise the normal one), and prints `image:`, `alt:` and
`notes:` (credit, link, licence and the hover text) to paste into a slide. It makes
two requests per comic, talks only to `xkcd.com` and `imgs.xkcd.com`, and refuses
anything else.

- **Read the picture** (the Read tool shows it) before using it; check the joke
  fits the point, and do not rely on the number or title.
- **`alt:`** comes from xkcd's transcript. xkcd's own "alt text" is the hover joke,
  not a description, so it goes in the notes. When there is no transcript the
  snippet says `TODO describe`: look at the picture and write the description.
- Comics are tall or wide line drawings with small text. Use a **side picture**
  (the text is readable); a badge is too small to read.
- **Finding a comic:** xkcd has no search API. Use a web search or
  `explainxkcd.com` to find the number, then confirm by reading the image.
- **Licence:** non-commercial only. For a paid or commercially published deck, ask
  the user to get permission from Randall Munroe first, and say so.

## Illustrations made with AI

A title or section picture that is mood, not data, can come from the
`image-generation` skill, if it is installed (the image models on the AI
gateway). Rules that carry over to the deck: put its credit line
(`"AI-generated image, <model> via the NSLS-II AI gateway"`) in the picture
credits, never use it for data, a logo or a real person. Read the picture before
placing it, and upscale with `image-enhancer` if the `IMG_UPSCALED` check
complains. Do not send a non-public picture to a `Global` model for editing (the
skill says which are which).

## Figures for slides (matplotlib, Graphviz, PIL)

Charts and pictures you generate for a slide (for example with the `figures`
skill) follow the published BNL palette and Arial, so they match the deck. Slide
text itself stays as the template has it.

```python
import logging
from pathlib import Path

import matplotlib
from matplotlib import font_manager

logging.getLogger("matplotlib.font_manager").setLevel(
    logging.ERROR
)  # no "Arial not found" noise
matplotlib.use("Agg")
# Liberation Sans is the metric-compatible stand-in for Arial; `bnl-pptx fetch fonts`
# downloads it to ~/.cache/bnl-pptx/fonts.
for f in (Path.home() / ".cache/bnl-pptx/fonts").rglob("LiberationSans-*.ttf"):
    font_manager.fontManager.addfont(str(f))
BNL = [
    "#105C78",
    "#00ADDC",
    "#B2D33B",
    "#F68B1F",
    "#B72467",
]  # teal, cerulean, lime, orange, fuchsia
TEXT, GRID, LIGHT = "#4C515A", "#858889", "#ACB2AE"
matplotlib.rcParams.update(
    {
        "font.family": ["Arial", "Liberation Sans", "DejaVu Sans"],
        "font.size": 15,
        "axes.prop_cycle": matplotlib.cycler(color=BNL),
        "text.color": TEXT,
        "axes.labelcolor": TEXT,
        "axes.edgecolor": GRID,
        "xtick.color": TEXT,
        "ytick.color": TEXT,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)
```

- Series in the Brand Center order (teal, cerulean, lime, orange, fuchsia); a
  single series is teal. Do not use matplotlib's default blue/orange cycle.
- Text in the neutral `#4C515A`, axes and gridlines in `#858889` or `#ACB2AE`,
  white background, no shadows or gradients.
- Lime and goldenrod are for bars, lines and fills only, never for text.
- Graphviz: `fontname="Arial"`, node outlines teal, fills white or the teal tint
  `#F3F7F8`, edges teal or `#858889`.
- Read the PNG back to check it, name each variant with a new file name, and keep
  the generator script next to the deck so it can be re-run.

## Diagrams with Mermaid

Use Mermaid for flowcharts, sequence diagrams, state machines, ER diagrams,
class diagrams, Gantt charts and timelines. It is text, so it is easy to edit and
review. Put the source in the slide or in a file; the builder renders it with the
BNL theme (teal outlines, light-grey fill, Arial/Liberation Sans) and places it
like any image.

```yaml
  - layout: content
    title: Review comes before every commit
    mermaid: |
      flowchart LR
        A["Write with AI"] --> B["Review every line"]
        B --> C{"Tests pass?"}
        C -->|yes| D["Commit with<br/>Assisted-by"]
        C -->|no| A
    alt: Flow from writing to commit, looping back when tests fail
  - layout: content
    title: Who talks to whom
    image: sequence.mmd        # a .mmd/.mermaid file next to the spec
    alt: Sequence of a request through the gateway
```

- With text (`body:` plus `mermaid:`) the diagram goes in the right column; with
  no body it fills the slide. `alt:` is required, as for any image.
- Sources written from `mermaid:` are saved as
  `<spec>-media/diagram-NN.mmd` with the rendered `.png`; they are re-rendered
  only when the source or the theme changes. `$BNL diagram in.mmd out.png`
  renders one file (also `.svg`, `.pdf`; `--width`, `--scale`, `--theme default`,
  `--background transparent`).
- **Legibility is the limit, not syntax.** The builder warns when diagram text
  would be under 14pt on the slide ("diagram text will be about 13pt"). Fix it
  with fewer and shorter nodes (aim for 8 or fewer), `flowchart LR` for a
  full-width slide and `flowchart TB` next to text, or give the diagram its own
  slide. A diagram that is wider than tall beside text gets a small picture.
- Write labels in quotes (`A["Label (with brackets)"]`), use `<br/>` for line
  breaks, keep them short, and no emoji. Do not set colours in the diagram: the
  theme supplies them (override with `style`/`classDef` only to highlight one
  node, using BNL colours such as `#F68B1F`).
- Rendering runs `mermaid-cli` 11.17.0 with Firefox from conda-forge in a pinned
  `pixi` environment: no `pip`, no Chrome download. The first diagram needs
  network and takes a minute; later ones take about 5 s each. `.mmd` files keep
  the diagram editable, so keep them with the deck.
- Always look at the rendered slide: Mermaid's automatic layout can cross lines
  or produce a very wide diagram. Change the direction, split subgraphs, or
  reorder nodes rather than adding more text.

## Layouts (use the alias in `layout:`)

**Use the main template layouts.** The builder rejects the others unless the
spec sets `allow_extra_layouts: true` (only do that when the user asks for one).

| Alias | Template layout | Keys | Use for |
| --- | --- | --- | --- |
| `title` | Title Slide (dark photo) | `title`, `presenters`, `date` | Opening slide, screen |
| `title-print` | Title Slide, Print-friendly | same | Opening slide, printed/white |
| `section` | Section Header (teal band) | `title`, `subtitle` | Section breaks, screen |
| `section-print` | Section Header, Print-friendly | same | Section breaks, printed |
| `content` | Title and Content | `title`, `body`; optional `image`/`chart`/`table` + `alt` | Default text slide. With a graphic key it becomes Two Content: text left, graphic right |
| `two-content` | Two Content | `title`, `left`, `right` | Two items: text left, picture/chart/table right |

Only on request (`allow_extra_layouts: true`):

| Alias | Template layout | Keys |
| --- | --- | --- |
| `comparison` | Comparison | `title`, `left_heading`, `left`, `right_heading`, `right` |
| `title-only` | Title Only (no logo footer) | `title`, `body` (image/table/chart only) |
| `content-caption` | Content with Caption | `title`, `caption`, `body` |
| `picture-caption` | Picture with Caption | `title`, `caption`, `image` |
| `blank` | Blank | `body` (graphic only) |

Vertical-text layouts exist in the template but are not exposed.
Details and placeholder sizes: [references/layouts.md](references/layouts.md).

## Content rules

- **Text and bullets on the left, pictures/charts/tables on the right.**
  Write a `content` slide with `body:` plus `image:`/`chart:`/`table:` (and
  `alt:`) and the builder makes it a Two Content slide in that order. A graphic
  given on the left of `two-content` is swapped to the right with a warning.
  A graphic with no text goes in the `body` of `content` (full width).
- **Pictures with text: two house styles, both fine** (see "Pictures with text:
  side column or badge" above): a large picture in a side column, or a small
  badge beside the title.
- Text values may be a string, a list of strings, or nested lists
  (a nested list is one indent level deeper).
- Inline markup: `**bold**`, `*italic*` and `` `code` ``. Anything in backticks
  is set in **Courier New** (markers inside backticks are literal).
  Commands, flags, paths, file names, keys and identifiers should always be in
  backticks.
- **Style: quotes in italics.** Set every direct quotation in italics, e.g.
  `*"The human contributor is responsible for every change."*`, with the
  attribution after it in normal type: `(OpenAI)`. Do not use italics for
  emphasis, so a reader can tell a quote from a stressed word.
- **Style: bold for emphasis, inline.** Bold the key word or lead phrase inside
  a bullet (`**Linux kernel:** the submitter reviews all AI code`, `a **High**
  risk`) where it helps the eye find something, and not on most bullets. Do not
  bold whole bullets or more than about one phrase per bullet, or nothing
  stands out.
- **Style: the deck's `STYLE.md` decides the rest.** Voice, title case, words
  per bullet, full stops, spelling (US or UK), acronyms and notes all come from
  it (workflow step 0). Without one: short plain bullets (about 5 to 10 words,
  think twice over 15), a full stop on full sentences only and the same on a
  whole slide, one spelling variant throughout including the notes, and quotes
  untouched.
- Multi-line code: an item `{code: "line1\nline2"}` (or a YAML `|` block) is
  set in Courier New, one paragraph per line, unbulleted, indented to the
  bullet text, with leading spaces kept; about 80% of body size. Keep it to
  a few short lines (about 60 characters or less on a widescreen slide).
- **Boxed code, like a fenced block in Markdown.** Add `box: true` to a code
  item (`- code: |` ... then `box: true`) and it becomes its own text box: light
  tint fill, thin grey border, Courier New, no bullets, sized to its lines and
  placed under the slide's bullets (bullets always come first, whatever the
  order in the spec). With no bullets it fills the body area from the top, and
  several boxed blocks stack. Use it for code, commands and quoted model output
  that should read as a block; use inline backticks for a word or two.
- **Use ASCII in code.** Courier New and its substitutes (LibreOffice, Google
  Slides) lack many arrows, ticks and symbols; the line then renders in another
  font and the monospace look breaks. Write `->` for an arrow, `[ok]` for a tick.
  `check` warns about characters above U+00FF other than common punctuation
  (dashes, curly quotes, bullet, ellipsis). Quote model output as it is, but
  say in the notes that arrows were changed to `->`.
- Flat lists get bullets automatically (the `content` layout's level 1 has
  none by template design; the builder adds one). `bullets: false` on a
  slide or `bullet: false` on an item gives plain lines, e.g. a bold lead
  line (`{text: Heading, bold: true, bullet: false}`) above a nested list.
- Aim for at most 6 bullets of a line or two each; split slides rather than
  shrinking text. Keep body text >= 14pt.
- Images: PNG/JPG only (convert SVG first). Always give `alt:`.
- **Diagrams: prefer Mermaid** (see "Diagrams with Mermaid" above); draw with
  PIL only for bespoke layouts Mermaid cannot do. Diagrams are images: draw them
  with PIL (or any tool) at about 2400 px wide for a full-width slide or
  1200x1000 px for the half-width image, text at least ~38 px so it is 14pt+ on
  the slide, in BNL colours, and keep the generator script next to the deck so
  it can be re-run.
- Charts: `column`, `stacked-column`, `bar`, `line`, `pie`, `scatter`; series
  colours follow the BNL order automatically. Give `alt:` or a chart `title`.
- Speaker notes: `notes:` on any slide.
- Do not invent facts, numbers, dates or names; mark gaps as `TODO:` in the
  slide and tell the user.

## Brand rules (short)

Full list in [references/brand-rules.md](references/brand-rules.md).

- **Slide text (titles, bullets) comes from the template and is never
  recoloured or restyled by the skill.** The brand rules below are for
  generated content: tables, charts, diagrams and figures.
- Published palette (BNL Brand Center, `palette.php`): teal `#105C78`, cerulean
  `#00ADDC`, lime `#B2D33B` first; orange `#F68B1F` and fuchsia `#B72467` only as
  the 4th and 5th colour; goldenrod, crimson, violet, cornflower and jade
  sparingly; neutrals `#4C515A` (figure text), `#858889`, `#ACB2AE`.
- Lime and goldenrod are accents only; never as text on white (check fails this).
- Fonts are the template's Arial (titles are Arial **bold**, not Arial Black),
  which matches the Brand Center's "Helvetica or Arial for PowerPoint". Figures
  you generate also use Arial (Liberation Sans stand-in). The only other font is
  Courier New, for code (backticks / `code:`).
- Square corners, no shadows/gradients/clip-art/emoji, no recoloured or
  redrawn logo.

## Limits to tell the user

- Preview uses `office2pdf` (Rust, approximate), or `soffice` if it is ever on
  PATH. With `fetch fonts` text wraps close to Arial. **Scatter charts, some
  chart details (data labels, axis title sizes) and the exact title font are not
  rendered faithfully**; check those in PowerPoint.
- The check script estimates text fit; it cannot see real PowerPoint rendering.
- `review` inspects the approximate preview render, so a clean review is not a
  guarantee that PowerPoint lays the slides out the same way; check key slides
  in PowerPoint.
- Output is a normal `.pptx` (not `.potx`). Example slides from the template
  are removed; its masters, layouts, and theme are kept.
- The build never touches the original template download.
- `view` draws the same approximate preview images with `chafa`; it is a
  quick look, not PowerPoint's rendering. It needs a terminal that can show
  images (Windows Terminal 1.22+, kitty, WezTerm, iTerm2, foot, ...). Other
  terminals get coloured blocks where slide text is hard to read.

## Troubleshooting

- `view` shows blurry blocks: the terminal or tmux is not passing images
  through. Run outside tmux, or use tmux 3.4+ with `set -g allow-passthrough
  on`. tmux 3.3 and older cannot pass images at all. Windows Terminal needs
  1.22+ for sixel. Force a protocol with `--format sixels|kitty|iterm`, or set
  `BNL_PPTX_VIEW_FORMAT` once in the shell (default: chafa auto-detects).
- `view` shows nothing over ssh from Windows: chafa's auto-detection does not
  pick a graphics format there. Force one: `--format sixels` or
  `BNL_PPTX_VIEW_FORMAT=sixels` once (Windows Terminal 1.22+).
- `view` shows the slide too big or too small: it is at most 120 columns wide
  (and fits the terminal). Change it with `--max-cols N` or
  `BNL_PPTX_VIEW_MAX_COLS=N` (`0` = fill the terminal).
- `view` shows slides too tall or too flat (not 16:9): the terminal draws
  sixel/kitty/iterm images on an assumed 1:2 character cell, and chafa cannot
  see the real cell shape (`--font-ratio` is ignored for these formats).
  Measure once: `chafa -f sixels --stretch -s 40x20 slide-1.png` should look
  square; if it measures w x h, the cell ratio is (w / h) / 2. Then pass
  `--cell-ratio R` or set `BNL_PPTX_VIEW_CELL_RATIO=R` once (Windows Terminal
  with a tall line height measured 0.33). `view` then sizes the picture itself
  (`chafa --stretch -s COLSxROWS`) to fill the terminal at the right shape.
- `view` finds no `chafa`: it falls back to `pixi exec` (chafa 1.18.3 from
  conda-forge, downloaded once). To install it permanently:
  `pixi global install chafa`, then make sure `~/.pixi/bin` is on PATH.

- `Template not cached`: run `$BNL fetch widescreen`.
- Download fails / bnl.gov moved the file: open
  `https://www.bnl.gov/brandcenter/templates.php`, download the PowerPoint
  `.potx` by hand, save it as
  `~/.cache/bnl-pptx/bnl-ppt-template-widescreen.potx` (or `-standard`), then
  run `$BNL fetch widescreen`; it converts the cached file. Tell the user the
  URL in `scripts/_common.py` (`BASE_URL`) needs updating.
- `unknown keys [...]` from build: the key is not valid for that layout; the
  message lists the allowed keys.
- `Mermaid failed for ...`: the message shows Mermaid's parse error with the line
  number; quote labels containing brackets, colons or slashes, and check the first
  line names a diagram type (`flowchart LR`, `sequenceDiagram`, ...). If rendering
  cannot start, check network access (first run) and that `pixi` is on PATH.
- The caches under `~/.cache` (`bnl-pptx` template and fonts, `rattler` pixi
  environments, `image-enhancer` models) can be cleared, for example when an
  agent sandbox restarts:
  `Template not cached` means run `$BNL fetch widescreen` (and `fetch fonts`) again.
- `bnl-pptx needs pixi on PATH`: install pixi (<https://pixi.sh>), or ask the
  user to run the commands on a host that has it.
- Environment build fails offline: run any command once while online so pixi
  caches the packages.

## Self-Improvement

When a build, check or preview behaves unexpectedly, or the user corrects a
brand/layout decision, capture the lesson: the fix is to the script or
reference in the skill's source checkout, never the read-only published copy,
and the lesson is noted in the relevant reference file.
If BNL publishes a new template (layout names change), run
`$BNL fetch all --force` and `$BNL inspect --json`, then update `FIELDS` in
`scripts/build_deck.py` and `references/layouts.md`.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
