---
name: image-generation
description: >
  Make or edit decorative and conceptual pictures with the image models on the NSLS-II AI gateway
  (FLUX, GPT Image and MAI): a title-slide or section illustration, a banner, a background, a header
  picture for a docs page or a Slack channel, a mood image for outreach, or a colour or style change
  to a picture the user supplies. Use when the user asks for an illustration, a generated or AI
  image, artwork that is not a logo, or to restyle an existing picture. Never use it for data,
  plots, diagrams that must be accurate, photographs of real people, logos, the NSLS-II turtle or
  any official BNL mark (use figures, nsls2-artwork and bnl-branding for those). Every picture is
  labelled AI-generated and carries its model, prompt and date.
---

# Image generation

Pictures come from the image models on the AI gateway. They make attractive
generic art. They get technical subjects wrong: a request for "a synchrotron
storage ring" gave a radial diagram and a walled cylinder, neither of them a
ring. So this skill is for **mood and decoration, never for facts**.

## Use and do not use

| Use it for | Do not use it for |
| --- | --- |
| Illustration for a slide, doc page, poster or newsletter | Plots, charts, measurements, detector images, anything shown as data (use `figures`) |
| Abstract backgrounds, banners, textures | Accurate diagrams of the accelerator, a beamline or a setup |
| Slack channel or workflow art that is not a logo | Logos, the turtle, beamline tabs, BNL marks (use `nsls2-artwork`; BNL rules forbid altering the logo) |
| Restyling or recolouring a picture the user supplies | Real people, named people, or edits of photographs of people |
| Several rough ideas to choose from (2 to 4) | Words in the picture unless you check them: most models garble letters. Add real text afterwards with a proper tool |

If a request is borderline (for example "show our storage ring"), say what the
model will and will not get right and offer the alternative (`nsls2-artwork`, a
real photograph from the artwork repository, or a Graphviz diagram).

**Residency.** Some models have no US data zone option, and the catalog marks
them `Global`: the prompt, and for an edit **your picture**, may be processed
outside the US. Never send anything unpublished or sensitive to a `Global`
model; use a `DataZone` model (the FLUX family) for any edit of a picture that
is not already public. The script prints a `warning` for `Global` models: pass
it on to the user.

## Commands

```bash
IG=<skill base directory>/scripts/image_generation.py   # the base directory is shown when the skill loads
$IG models                                           # models, limits and where the list came from
$IG generate "PROMPT" [--model ID_OR_ALIAS] [--size 1024x1024] [--n 1] [--quality low] [--out DIR]
$IG edit INPUT.png "WHAT TO CHANGE, AND WHAT TO KEEP" [--model ID_OR_ALIAS] [--size WxH] [--quality low] [--out DIR]
```

It is a Python script that runs with `uv` and uses only the standard library. It
needs the environment variables `AIFAPIM_HOST` and `AIFAPIM_API_KEY` (the
gateway host and the user's key, already set in the agent sandbox). It never
prints the key. Output is JSON: the path of each picture and
its `.json` sidecar, the credit line and the residency.
`--dry-run` shows the request without sending it. Pictures go to `./ai-images/`
unless `--out` is given; it never overwrites a file without `--force`.

The models and their routes come from the gateway's `GET /catalog/images`. Only
a gateway without that endpoint (HTTP 404) is served from a built-in copy, and
`models` says so: a model in that list may not be deployed there, and asking for
it answers HTTP 404. Any other failure of the catalog request (a timeout, HTTP
429 or 5xx, an invalid answer) is reported as an error, not hidden by the copy.
The script never follows a redirect, so the key stays with the gateway.

This table is advice on choosing and can lag the gateway: `models` lists what is
deployed now and is the authority. A model missing here is still usable by its
id.

| Model (alias) | Residency | Edit | Good for |
| --- | --- | --- | --- |
| `FLUX.1-Kontext-pro` (`kontext`, default) | DataZone | yes | Edits that keep the layout; follows instructions well. Returns PNG, and may pick its own size with the same aspect ratio |
| `FLUX.2-pro` (`flux2`) | DataZone | yes | The newest FLUX; sizes up to 4 megapixels. An edit sends the picture; add `--size` to choose the output size (untested without it) |
| `FLUX-1.1-pro` (`flux1.1`) | DataZone | no | Fastest creation; JPEG |
| `gpt-image-2.5-flare` (`flare`) | Global | yes | Fast everyday images from OpenAI. Billed by token |
| `gpt-image-2.5-sunburst` (`sunburst`) | Global | yes | OpenAI's most capable; slower; for precise edits that must keep the rest of the picture. Billed by token |
| `MAI-Image-2.6` (`mai`) | Global | yes | Microsoft's best MAI model; Microsoft rates its text rendering highest (still check any lettering); always PNG |
| `MAI-Image-2.6-Flash` (`mai-flash`) | Global | yes | Faster, cheaper MAI |

The sizes differ by model (`models` prints the rule). For example MAI needs each
side of at least 768 and at most 2,359,296 pixels in total, FLUX.1 each side of
256 to 1440 in steps of 32. A size that does not fit is refused before anything
is sent. `--quality` is for the gpt-image models only: the default is the
model's own choice, `low` is cheapest, `xhigh` and `max` cost the most. Edits
return one picture; only FLUX.2-pro edits take `--size`. Edit inputs are PNG or
JPEG up to 10 MB. `--n` is 1 to 4 and sends separate requests with a pause: the
quota is small and shared by everyone (a few requests a minute per model), so
make one picture, look at it, and only then ask for more.

## Workflow

1. **Check the request is allowed** (table above). Say so if it is not.
2. **Pick the model.** Default to the FLUX family. Use `flare` or `mai` for a
   fast second opinion on a style, `sunburst` for a careful edit, but only with
   non-sensitive material (see Residency).
3. **Write the prompt.** Describe subject, style, palette, composition and what
   to leave out, in plain sentences: "Calm abstract illustration of teal light
   beams crossing a dark blue background, soft gradient, minimal, wide empty
   area on the left for a title, no text, no people". For a BNL deck, take the
   palette from `bnl-branding`.
4. **Make one picture.** Run `generate` (or `edit`), keeping the output folder
   where the user can find it. For edits, say what must stay the same ("keep the
   composition and background exactly the same") as well as what changes.
5. **Read the picture back** with the `read` tool and look at it. Check for
   garbled text, wrong or distorted objects, odd hands or faces, and anything
   that looks like a real logo or a real person. Say what is wrong. Refine the
   prompt and try again, at most three rounds before asking the user.
6. **Disclose.** Report the credit line from the output, the residency and the
   file's path. Wherever the picture is used, it is labelled AI-generated.

## Disclosure and provenance

- Every picture has the line **`AI-generated image, MODEL via the NSLS-II AI
  gateway`** inside the file (PNG text chunk or JPEG comment) and in a `.json`
  next to it with the model, prompt, date, residency, quality, source picture
  (for edits), pixel size and SHA-256. Keep the pair together.
- In a slide deck give the credit line in the picture credits; in a docs page
  put it in the caption. Do not present the picture as a photograph, a result or
  an instrument image.
- Do not strip the embedded metadata or the sidecar.
- **Policy:** use and sharing of generated pictures follows the
  [BNL AI Policy](https://intranet.bnl.gov/itd/ai-policy.php). Read it before
  you share one.
- **Cost:** the gateway counts images per model (the `Image Count` metric) but
  no price is set yet. The gpt-image models are billed by token, so quality and
  size change the cost. Keep the number of pictures small.

## Fits with other skills

- `bnl-pptx`: a title or section illustration, placed with the picture layouts.
  Upscale with `image-enhancer` if it is under 150 dpi on the slide.
- `figures`: conceptual illustration only. Data stays matplotlib.
- `nsls2-artwork`: backgrounds and banners, never the turtle or tabs.
- `n2sndocs-writing`: header pictures and diagrams-as-illustration, with the
  credit in the caption.

## Errors

| Message | Meaning and fix |
| --- | --- |
| `AIFAPIM_HOST and AIFAPIM_API_KEY must both be set` | Not running inside the sandbox, or the key is missing. Ask the user |
| `the gateway refused the key` | The key is wrong, expired or not allowed on this product. Ask the user |
| `HTTP 400 ... content filter`, or "returned no image" | The prompt or picture was blocked. Reword it; do not try to get around the filter |
| `HTTP 429` or `503` | The shared limit was hit, or the gateway did not start the work. The script waits and retries up to 3 times; after that, wait a minute |
| `the request failed (...) ... may have made and billed the picture` | A timeout or a reset after the request was sent. The script does **not** send it again, because the gateway may already have made (and billed) the picture. Check the gateway or the output folder, then try once more yourself |
| `the gateway answered 200 but not with JSON`, `... not an object`, `... not valid base64` | The gateway accepted the request and sent something unusable. The picture may have been made and billed, so it is **not** sent again. Report it to the gateway operators |
| `HTTP 500`, `502`, `504` | Not retried, for the same reason. Report it |
| `the gateway answered HTTP 3xx (a redirect)` | The script will not follow it, so the key is not sent elsewhere. Check `AIFAPIM_HOST` |
| `AIFAPIM_HOST must be a host name` | The host has a scheme, a path or credentials in it. It is a bare host name with an optional port |
| `HTTP 404` | The model is not deployed on this gateway, or the gateway has no such route. Run `models` and tell the user |
| `--size ... does not fit` | The size rule of that model; `models` prints it |

More about routes, versions and what was tested is in `references/gateway.md`.

## Self-Improvement

After a run:

1. **If a prompt style worked well, or a request type failed:** propose adding it
   to "Workflow" or to the table above.
2. **If the gateway's models changed:** the built-in catalog in
   `scripts/image_generation.py` must equal the list the gateway serves at
   `GET /catalog/images`. When the gateway's operators add or remove a model,
   update the built-in copy and keep the table above in step with it.
3. **If a workaround was needed:** propose documenting it inline where the
   original guidance was.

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
