---
name: figures
description: >
  Make plots, charts and diagrams for the user as real images instead of ASCII
  or text charts. Create them with matplotlib through pixi exec (or Graphviz
  for diagrams), save them as PNG, and read the PNG back so the terminal
  shows it inline and the figure can be checked.
  Use whenever the user asks for a plot, graph, chart, trend, histogram,
  figure, diagram, flowchart or visualization, or when data (archiver trends,
  Mimir metrics, Loki counts, network flow, CSV files) would be clearer as a
  picture. Triggers on: plot, graph, chart, trend, histogram, figure, diagram,
  flowchart, visualize, matplotlib, graphviz.
---

# Figures

Never draw ASCII or Unicode charts in the reply. Make a PNG, then read it back
with the `read` tool. In a terminal that can show images (OpenCode 2 with
`session.image_preview` turned on in `cli.json`), the image appears inline under
the `read` step, and you can look at it yourself to check it. Elsewhere the
saved PNG path is the output.

## Make the figure

1. Save to a figures folder the user can find, for example
   `./figures/<topic>/<descriptive-name>.png` (such as
   `./figures/ring-current/2026-10-24-24h.png`), unless the user names a place.
   Use a temporary folder such as `$TMPDIR/figures/<topic>/` only for a quick
   look that the user will not keep. Create the directory first. Do not write
   into a repository's tracked files unless asked.
2. Use matplotlib through pixi (not installed system-wide; the first run
   downloads it, about 20 s). If `pixi` is not found, tell the user; do not
   install it yourself:

   ```bash
   mkdir -p figures/<topic>
   pixi exec -s matplotlib -s numpy python script.py
   ```

   Add `-s pandas` and so on as needed. Keep the script next to the figure
   (for example `figures/<topic>/make_plot.py`) so the user can rerun it.
3. In the script: `matplotlib.use("Agg")`, `figsize=(8, 5)`, `dpi=150`,
   `savefig(path, bbox_inches="tight")`. Write the PNG in one `savefig` call.
   Label axes with units, add a title, and use a legend only when there is more
   than one series. Keep text large enough to read in a terminal.
4. Use a new file name for each variant instead of overwriting, so the user can
   compare versions.

## Diagrams

For flowcharts, architecture and dependency drawings, write Graphviz source
(`.dot`) next to the figure and render it:

```bash
pixi exec -s graphviz dot -Tpng -Gdpi=150 diagram.dot -o diagram.png
```

Keep the `.dot` file with the PNG so the user can edit it. Mermaid needs a
browser-based renderer (`mmdc`), which is not installed here; use Graphviz.

## Pictures that are not data

For a conceptual illustration, a banner or a mood image (never a plot, a
measurement or an accurate diagram), use the `image-generation` skill. Data
figures stay matplotlib or Graphviz from the real numbers.

## Show it and tell the user

- Read the PNG back with the `read` tool. This is what puts the image on the
  user's screen, and it lets you check labels, clipping and empty axes. Fix and
  resave if it is wrong.
- Reply with the full path and one or two sentences on what the figure shows.
  State the data source and time range in the reply, not only in the title.
- Show one figure per reply. Make all the figures for a request first, then
  read back only the first one and list the paths of the others. Show the next
  one when the user asks for it (or says "next"). With several images inline in
  one reply, enlarging one lets the others show through it in the TUI image
  preview.
- If a request really needs figures side by side, combine them into one PNG
  (subplots) rather than reading several PNGs back in the same reply.

## Data sources

Pull the data with the matching skill first, keep the queries small and
size-checked as that skill requires, and read its "Plots" section for how:

- `archiver-appliance`: PV history in bins of about 500 points; `--archiver`
  selects a beamline.
- `mimir-metrics`: `range` queries with a step that gives a few hundred points.
- `loki-logs`: line counts from `count_over_time`, never log lines; use
  `volume-range` only for byte volume, which is not a count of lines.
- `neteng-flow`: the aggregated `top` and `bandwidth` output, one vantage per
  figure.
- `epics-pv-live`: a short `watch`.

Plot the returned numbers; do not paste large raw data into the reply.

## Limits

- The image only appears in the terminal when the model accepts images and the
  TUI has image preview on: `session.image_preview` in OpenCode 2's `cli.json`.
  The saved PNG path is always the reliable output.
- Inside Zellij the preview can show a black box unless the Zellij config has
  `support_kitty_graphics_protocol false`, and a large image can leave a
  scrambled screen after the viewer closes (a known Sixel bug). Resizing the
  terminal clears it for a while.
- Several inline images in one reply overlap when one is enlarged: the other
  previews stay drawn on top. Resizing the terminal clears them.

## Self-Improvement

After making a figure:

1. **If the figure was hard to read** (clipped labels, tiny text, empty axes):
   add the fix to "Make the figure" so the next one is right the first time.
2. **If a data source or output location came up that is not listed:** add it to
   "Data sources" or "Make the figure".
3. **If a terminal or multiplexer shows images badly:** add the setting that
   fixed it to "Limits".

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
