# Icons: the turtle with a mark in its ring

Every NSLS-II Slack app and workflow icon is the **NSLS-II turtle** with **one
bold mark** in the empty centre of its ring. These icons are for NSLS-II's own
apps; for use outside NSLS-II see "Licence and credit" in SKILL.md. Same turtle,
same colour, same white background, so the apps look like a family and each is
told apart by its mark.

```bash
AW=<skill base directory>/scripts/artwork
$AW marks                                         # the built-in marks
$AW icon --mark key-ai --name aifapim-workflow-icon --out ./assets
$AW icon --mark plane --name travel-workflow-icon --colour cerulean --out ./assets
$AW icon --mark pulse --colour '#FFFFFF' --background transparent \
    --preview-bg '#1A5B7D' --name home-turtle --out ./assets      # for a dark page or band
```

Writes `NAME-1024.png` (upload this), `NAME-512.png` (the smallest size Slack
accepts), `NAME-128.png` (custom emoji) and `NAME-preview.png` (256, 64, 32 and
20 px side by side on white). `--no-preview` skips the preview.

`--background transparent` leaves the icon without a white square, so the page
shows through the ring and the cut-outs in the mark: use it for a light turtle on
a dark page or band (Slack icons keep the default `white`). `--preview-bg COLOUR`
(a `#RRGGBB` value) draws the preview sheet on that colour, so a white turtle
can be checked on the colour it will sit on.

## Workflow

1. **Pick the mark.** Choose the closest built-in mark from the table below, or
   write a new one (see "Adding a mark"). Prefer a mark that is not already used
   by an app the new icon will sit next to in Slack.
2. **Render, then look.** Open `NAME-preview.png` and the 512 px file. A mark that
   is only clear at 256 px fails: Slack shows icons from about 20 px up. Check
   that the mark stays inside the ring and does not touch it.
3. **Show the user** and adjust before saving anywhere in a repo. Colour and mark
   are matters of taste, so ask rather than guess.
4. **Put the files in the repo that owns the app**, and only stage them (load
   `nsls2-commit` for NSLS-II repos):
   - `assets/slack-icon-1024.png` and `assets/slack-icon-512.png` (for a
     workflow, `assets/<name>-workflow-icon-*.png`, and the 128 px file for the
     emoji).
   - If the repo has a Slack app manifest, set `background_color` to the icon
     colour and add a header that names the repo, the manifest path and the icon
     path. Do not write an app id you have not seen.
   - A line in the README: where the icon is and that it is uploaded by hand.
5. **Run the repo's pre-commit** on the changed files, including the PNGs.

## Uploading to Slack

A manifest **cannot** set the icon. Upload it by hand:

- **App icon:** api.slack.com/apps → the app → **Basic Information → Display
  Information → App icon**. Use the 1024 px file.
- **Workflow icon:** Workflow Builder accepts an image or an emoji, depending on
  the workspace. Upload the 1024 px file where an image is offered. Where only
  emoji are offered, add the 128 px file as a custom emoji and pick it.
- The icon is shown on a white square and Slack rounds the corners itself, so the
  files have a **solid white background and square corners**, not a transparent
  background or drawn rounding.

## Design rules (why the icons look the way they do)

- **White background, turtle at 80% of the icon.** The artwork's own coloured
  variants are a colour on white; this matches them.
- **One colour.** The turtle and the mark share one colour, with white used only
  for gaps inside the mark (a gear's hub, a book's lines, a bubble's dots, a
  key's hole).
- **One bold mark, about 60% of the ring opening.** Thin lines and small text
  vanish at 32 px and below. Give strokes a width of at least about 5% of the
  opening. If a mark needs a second idea, keep it to two or three simple shapes.
- **Draw at 2x and downscale** for smooth edges. The script does this.
- **Distinct marks.** Two icons that sit next to each other must not use the same
  mark. A variant (mirror it, change the waves) is enough.
- **Colour:** teal `#105C78` (the BNL primary) unless there is a reason. A beamline
  app can use its beamline's colour: `--colour tab:8-ID`. An alert, outage or error
  icon uses BNL's danger red `#CC0000` (`--mark alert --colour '#CC0000'`).

## Built-in marks

| Mark | Looks like | Used for |
| --- | --- | --- |
| `flow` | two nodes joined by a line, ending in an arrow | `nsls2workflows` app |
| `gear` | eight-tooth gear with a hollow hub | NSLS2 Slack Admin app (`ad-group-management`) |
| `megaphone` | megaphone pointing right, straight sound lines | NSLS-II Operations Monitor app (`opmon`) |
| `megaphone-notify` | megaphone pointing left, curved sound waves | notifications workflow |
| `book` | open book with text lines | DocAssist app (`docassist-slackbot`) |
| `bubble` | speech bubble with three dots | N2SN Docs Messages app (`n2sndocs`) |
| `key-ai` | key with two four-point sparkles above the bow | request-an-AIFAPIM-key workflow (`nsls2workflows`) |
| `plane` | airplane flying up and to the right | travel workflow |
| `alert` | warning triangle with a cut-out exclamation mark | DSSI Outage Notification workflow (`--colour '#CC0000'`) |
| `chat-lines` | speech bubble (tail bottom right) with three lines of text | an app that reads Slack channels |
| `gauge` | half-circle dial with a needle pointing up and right | not used yet (the Grafana home page tried it and chose `pulse`) |
| `pulse` | heartbeat line with one sharp beat | header of the Grafana home page (white, `--background transparent`) |

Keep this table up to date when you add or use a mark.

## Adding a mark

Marks are small functions in `scripts/artwork.py`. A mark draws into a context
whose coordinates are in units of the ring opening's diameter, centred on the
ring, so `(0, 0)` is the middle and the usable area is about `+-0.40`. Helpers:
`poly`, `rect`, `disc`, `line`, `arc`, `sparkle`, and `c.bg` for the gaps.

```python
def lock(c):
    """Padlock: security, access."""
    c.rect(-0.22, -0.02, 0.22, 0.32, radius=0.04)      # body
    c.arc(0, -0.05, 0.14, 180, 360, 0.07)               # shackle
    c.disc(0, 0.14, 0.04, fill=c.bg)                    # keyhole
```

The first line of the docstring is what `marks` prints. Add the function to the
`MARKS` tuple, render it, check the 32 px and 20 px sizes, and add a row to the
table above.

## Checks

The script reproduces the existing icons exactly: render a mark and compare it
with the PNG committed in the app's repo; the difference is zero. After changing
any drawing code, re-render an existing mark and compare before using the change.
