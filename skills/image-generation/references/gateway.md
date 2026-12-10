# How the skill reaches the models

The gateway keeps its image models in `GET /catalog/images` (a separate list
from `GET /catalog`, which is chat models only). Each entry carries `id`,
`name`, `provider`, `create`, `edit`, `routes` (method, path, optional query,
and `body` of `json` or `multipart` per operation), `residency` (`DataZone` or
`Global`), `retires` and `notes`. The skill reads it on every run and uses its
routes; `scripts/image_generation.py` keeps a built-in copy for a gateway that
answers 404.

## The four request shapes

All send the user's key as `x-api-key` and answer with `data[0].b64_json`. The
image can be PNG or JPEG whatever was asked for, so the script detects the
format from the bytes.

| Family | Create | Edit |
| --- | --- | --- |
| FLUX.1 Kontext and FLUX-1.1-pro | `POST /openai/v1/images/generations?api-version=preview`, JSON `model`, `prompt`, `size`, `n` | Kontext only: `POST /deployments/FLUX.1-Kontext-pro/images/edits?api-version=2025-04-01-preview`, multipart `image` and `prompt` only. Do not send `n` or `model`. Any other api-version answers 404 |
| FLUX.2-pro | `POST /providers/blackforestlabs/v1/flux-2-pro?api-version=preview`, JSON `model`, `prompt`, `width`, `height`, `output_format` | Same route, JSON with `input_image` (base64, not a URL); up to eight reference images are allowed by the model, the skill sends one |
| gpt-image | `POST /openai/v1/images/generations?api-version=preview`, JSON `model`, `prompt`, `size`, `n`, optional `quality` | `POST /openai/v1/images/edits?api-version=preview`, multipart `model`, `prompt`, `image`, optional `quality` |
| MAI-Image | `POST /mai/v1/images/generations`, JSON `model`, `prompt`, `width`, `height` | `POST /mai/v1/images/edits`, multipart `model`, `prompt`, `image` (up to five allowed by the model) |

The OpenAI v1 edit route answers 400 "Model not supported with Responses API"
for FLUX, which is why Kontext edits go through the deployments route.

## What was tested

- 2026-10-31, prod: FLUX.1 Kontext and FLUX-1.1-pro create, Kontext edit, and
  the 404 of FLUX.2-pro on the OpenAI route (before the gateway had its own
  route for it).
- 2026-11-01, dev: all seven models create and edit (FLUX-1.1-pro create only)
  through the gateway, with the gateway operators' own smoke test. Times for a
  create plus an edit: FLUX.2-pro 13 s, Kontext 10 s, FLUX-1.1-pro 3 s (create),
  flare 20 s, sunburst 22 s, MAI-Image-2.6 36 s, MAI-Image-2.6-Flash 22 s. The
  gpt-image calls used quality `low`.
- 2026-11-01, prod: the same smoke test passes for all seven models, and the
  skill reads `GET /catalog/images` from the gateway (no fallback). A request
  for MAI with `web_grounding` is refused by the gateway with HTTP 400.
- Not tested live: `--quality` values other than `low`, sizes other than
  1024x1024 on the new models, and the size rules of the new families (they come
  from the vendors' documentation).
- A gateway without `GET /catalog/images` answers 404 and the skill falls back
  to its built-in list; a model in that list may not be deployed there.

## Size rules

| Family | Rule |
| --- | --- |
| FLUX.1 and FLUX-1.1-pro | width and height each 256 to 1440 in steps of 32 (measured: 1536 gave HTTP 422) |
| FLUX.2-pro | each at least 256 and a multiple of 16, at most 4,194,304 pixels in total (Microsoft and Black Forest Labs documentation) |
| gpt-image-2.5 | each a multiple of 16 and at most 3840, long side at most three times the short side, 655,360 to 8,294,400 pixels (OpenAI documentation) |
| MAI-Image-2.6 | each at least 768, at most 2,359,296 pixels in total (Microsoft documentation) |

## Quota

DataZoneStandard (FLUX) is one pool per region, GlobalStandard (gpt-image, MAI)
one pool per subscription; prod and dev share them. The limits are small (12 to
50 requests a minute per model), so the skill keeps `--n` to four and pauses
between requests.

## Not available

`web_grounding` for MAI is refused by the gateway (HTTP 400) because it sends
the prompt to Bing. `FLUX.2-flex`, `gpt-image-2`, `gpt-image-1.5` and the older
MAI models are not deployed.
