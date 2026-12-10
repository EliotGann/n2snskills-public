---
name: image-enhancer
description: >
  Analyse and improve images, mainly screenshots, diagrams and photos for
  slides, docs and web: report resolution, effective dpi, sharpness, noise and
  JPEG artefacts, then upscale, sharpen and denoise, with an optional small AI
  upscaler (FSRCNN, ESPCN, LapSRN, EDSR via OpenCV). Use when an image looks
  blurry or pixelated, a picture is below 150 dpi on a slide (for example a
  bnl-pptx review IMG_UPSCALED finding), the user asks to improve, upscale,
  sharpen or clean up an image, or wants a side-by-side comparison of
  enhancement methods. Never modifies the original file. Adapted from
  TheArchitectit/awesome-opencode-skills (Apache-2.0).
---

# Image enhancer

Makes soft, small or compressed images look cleaner. Runs through one wrapper in
a pinned `pixi` environment (kept in the user's pixi cache, nothing is installed
and nothing uses `pip`); **`pixi` must be on PATH** and the first run needs
network access (both are true on NSLS-II hosts).

```bash
IE=<skill base directory>/scripts/image-enhance      # base directory is shown when the skill loads
$IE analyse FILE... [--at-width-in 5.7]              # size, kind, sharpness, noise, JPEG artefacts, dpi
$IE enhance FILE|DIR [--scale 2 | --width 2400 | --for slides|web|print]
        [--ai fsrcnn|espcn|lapsrn|edsr] [--sharpen auto|off|N] [--denoise auto|off|N]
        [--kind auto|photo|graphics] [--format auto|png|jpg] [--out PATH] [--glob '*.png'] [--force]
$IE compare FILE [--width 840] [--no-edsr]           # side-by-side sheet: original, plain, AI models
```

Results are written next to the original as `name-enhanced.ext` (plain) or
`name-ai-<model>.ext` (AI). **The original is never changed or renamed**, an
existing output is not overwritten without `--force`, and `--out` may be a file
or a folder (a trailing `/`).

## Workflow

1. `analyse` first. Read the dpi line: images on slides want **150 dpi or more**
   at the size they are shown. `--at-width-in` is the width in inches on the
   slide (a half-width picture on a BNL widescreen slide is about 5.7 in, a
   full-width one about 12 in).
2. Choose the method by what the image is:
   - **Screenshots, diagrams, logos, text** (`kind: graphics`): plain `enhance`
     (Lanczos upscale and a light sharpen keep edges crisp). Do **not** use AI
     models on screenshots of data, plots or text.
   - **Photos**: plain `enhance` for a modest gain; `--ai fsrcnn` (fast) or
     `--ai edsr` (best, slow on CPU) for more. Use `compare` when unsure and show
     the sheet to the user before replacing anything.
   - **JPEG artefacts or noise**: `--denoise auto` (default) handles photos; force
     it with a number (1 to 15) if needed.
3. Check the result with your own eyes (read the output image) and report what was
   done, the new size and the output path.
4. Only then use the enhanced file (for example in a `bnl-pptx` deck), and keep
   the
   original beside it.

## Honest limits (tell the user)

- Enhancement cannot restore detail that is not in the picture. A 273x462 px photo
  shown at 5 in wide stays a small photo; the real fix is a better source image.
- **AI upscaling can invent detail** (textures, edges, even text strokes). Fine
  for
  decorative photos; **do not use it for data, plots, measurements, faces or
  anything that must stay accurate**. Output names say `-ai-` so it is obvious.
- `--ai` models are small pretrained OpenCV `dnn_superres` models (FSRCNN, ESPCN,
  EDSR, LapSRN), each downloaded once to `~/.cache/image-enhancer/models/` from
  a
  pinned GitHub commit and **verified against a pinned SHA-256**; a mismatch is
  refused. They run on the CPU: EDSR on a large image is slow (use `--no-edsr` in
  `compare`, or a smaller image).
- Scales: FSRCNN, ESPCN and EDSR support x2, x3, x4; LapSRN x2, x4, x8. The script
  picks the nearest supported scale and resizes to the exact target.
- Transparent images stay PNG; the alpha channel is resized separately.

## Typical uses

- **Blurry picture on a slide** (`bnl-pptx review` reports `IMG_UPSCALED`): get
  the
  pixel width the review suggests, then
  `$IE enhance picture.png --width 840` (or `--ai edsr`); replace the file in the
  deck's media folder and rebuild.
- **Prepare images for a document or web page**: `$IE enhance DIR --glob '*.png'
  --for web`.
- **Pick a method**: `$IE compare photo.jpg --width 1600`, then look at
  `photo-compare.png` (top: whole images; bottom: zoomed centre).

## Troubleshooting

- `image-enhance needs pixi on PATH`: install pixi, or run on a host that has it.
- `could not download ...`: the model download needs network access to github.com;
  plain enhancement (no `--ai`) needs none after the first environment build.
- `checksum mismatch`: the downloaded model was not the pinned file; nothing is
  kept. Do not bypass it.
- Unsupported or corrupt image: the file is skipped and the exit status is 1.

## Provenance

Adapted from the `image-enhancer` skill in
`TheArchitectit/awesome-opencode-skills` (Apache-2.0); see `NOTICE.md` and
`LICENSE.txt`.

## Self-Improvement

After using this skill:

1. **If an enhancement looked wrong or a model invented detail:** add the case to
   "Honest limits" and, if needed, change how `enhance.py` picks the method for
   that kind of image.
2. **If a new model, option or subcommand was added:** document it in the command
   summary at the top, and keep its download pinned to a commit and SHA-256.
3. **If the licence or source changes:** update `NOTICE.md` and `LICENSE.txt`
   together with the Provenance section.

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
