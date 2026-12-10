---
name: nsls2-artwork
description: Make and use NSLS-II artwork from the public NSLS2/artwork repository, the NSLS-II turtle and the beamline tab images. Use whenever the user wants a logo, icon, favicon, emoji, badge or picture in NSLS-II style, for example a Slack app or workflow icon with a centre mark (key, megaphone, airplane, gear, book), an icon made from a beamline's tab (8-ID, 23-ID-1), the turtle recoloured in a beamline's colour or any hex colour, or a favicon set for a web page or docs site. Also use to find which turtle colours and beamline tabs exist, and for the credit line and licence terms. Scripts make 1024, 512 and 128 px PNGs, a preview and favicons.
---

# NSLS-II artwork

[NSLS2/artwork](https://github.com/NSLS2/artwork) is the public repository of
NSLS-II artwork. This skill is the way to use it: a script that builds icons from
it, and the rules we settled on, so everything looks like one family.

| In the repo | What it is | Covered here |
| --- | --- | --- |
| `turtle/` | The **NSLS-II turtle**: the storage ring drawn as a ring with five legs and a head. Five variants (white on grey, teal, cerulean, cornflower, violet) | Yes: icons, recolouring, favicons |
| `tabs/` | 33 **beamline tabs**: a square in the beamline's colour with its port name and acronym ("8-ID / ISS"), bottom corners rounded | Yes: icons and favicons |
| `photos/` | Photographs of the facility | Found here, not processed |
| `wallpapers/` | Desktop wallpapers (`beamlines/`, `generic/`) | Not covered |

## Licence and credit

The artwork repository's README (at the commit this skill pins) gives
**permission to use the Brookhaven images to people outside NSLS-II**, on these
terms: the images must not be used to endorse, or imply endorsement of, a
product or service; they may not be digitally manipulated except to adjust size,
crop or colour for print production; and the credit line **"Courtesy of
Brookhaven National Laboratory"** goes with the image or next to it. Work out
which of two cases applies before making anything.

**1. Made by or for NSLS-II.** NSLS-II owns the artwork. For its own apps, Slack
workflows, web pages, docs, slides and signs, the house style in this skill is
covered: the turtle with a mark inside the ring, recoloured turtles, beamline-tab
icons and favicons. Include the credit wherever the image is shown outside BNL.

**2. For anyone outside NSLS-II.** For example a collaborator's or a vendor's
website, a partner facility, or a paper or talk by external authors. The README
terms apply exactly: give the original image, or a copy resized, cropped or
colour-adjusted for print, **always with the credit**. Do not add a mark, change
the shape or use it to suggest an endorsement. A marked icon (centre mark, tab
icon) is for NSLS-II's own use, so say so, and do not make one for an external
use without the permission of the NSLS-II owners of the artwork. If it is not
clear who will use the image, ask.

The full terms are in the artwork repository's README.

## Which command

```bash
AW=<skill base directory>/scripts/artwork     # base directory is shown when the skill loads
$AW marks                                     # the built-in marks for icons
$AW icon --mark key-ai --name aifapim-workflow-icon --out ./assets
$AW icon --mark pulse --colour '#FFFFFF' --background transparent --name home-turtle --out ./assets
$AW tab --list                                # beamlines and their colours
$AW tab 8-ID --name iss-slack-icon --out ./assets
$AW recolour --name turtle-iss --colour tab:8-ID --out ./assets
$AW favicon --name favicon --colour teal --mark flow --out ./static
```

| I want... | Command | Read |
| --- | --- | --- |
| a Slack app, workflow or emoji icon with a mark in the turtle | `icon` | [icons.md](references/icons.md) |
| an icon, badge or favicon for a beamline | `tab` | [beamline-tabs.md](references/beamline-tabs.md) |
| the turtle in a chosen colour (slides, pages, print), or the colours | `recolour` | [turtle.md](references/turtle.md) |
| favicons for a web page or docs site | `favicon` | [turtle.md](references/turtle.md) |

`--colour` takes `teal` (default, `#105C78`, the BNL primary), `cerulean`,
`cornflower`, `violet`, any `#RRGGBB`, or `tab:BEAMLINE` for the colour of that
beamline's tab (`tab:8-ID`).

Every command takes `--out DIR` and `--force`, and never overwrites a file
without `--force`. `--artwork-dir DIR` uses a local clone of NSLS2/artwork
(for example `path/to/artwork`) instead of downloading.

## How the script works

- Runs in a pinned `pixi` environment kept in the user's cache: **`pixi` must
  be on PATH** and the first run needs network access. Nothing uses `pip`.
- The artwork is downloaded from the public repository **at a pinned commit**,
  each file checked against a SHA-256 stored in the script, and cached in
  `~/.cache/nsls2-artwork/`. Pinning means an artwork change cannot silently
  change every icon. Without network access, use `--artwork-dir`.
- Only the turtle's shape (its alpha channel) is used, so any colour variant is
  recoloured the same way.
- Icons are drawn at 2x and downscaled, for smooth edges.

## Not for generated pictures

The turtle, the tabs and every other mark here come from the real files. Do not
ask an image model to draw or "improve" them: BNL rules forbid altering the
logo, and a generated copy is a brand problem. For a background, banner or
illustration that is not a mark, use the `image-generation` skill.

## Workflow

1. Work out what the user needs: a mark in the turtle, a beamline's tab, or
   just a colour. Ask when it is a matter of taste (which mark, which colour).
2. Run the command, then **look at the result**: open the `NAME-preview.png`
   (256, 64, 32 and 20 px) and one larger file with the image viewer. Slack and
   browsers show icons small, so an icon that is clear only at 256 px has failed.
3. Show the user and adjust before putting anything in a repo.
4. Put the files in the repo that owns the app or site, and only stage them (for
   NSLS-II repos, load `nsls2-commit`). Run the repo's pre-commit on the files.

## Self-Improvement

After using this skill:

1. **If an image looked wrong at a small size:** tighten the design rules in
   `references/icons.md`, fix the mark, then re-render the existing marks and
   compare with the committed PNGs to see what else changes.
2. **If a new mark, subcommand or option was added:** document it in the table
   above and the matching reference.
3. **If the artwork changes** (new beamline tab, new turtle variant):
   regenerate the `TABS` table and bump `ARTWORK_COMMIT` and the SHA-256 values
   in `scripts/artwork.py` together, then re-render the existing icons on
   purpose.
4. **If a tab is missing or named differently:** `tab --list` shows the names the
   script knows. Add the new tab to `TABS` rather than working around it.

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
