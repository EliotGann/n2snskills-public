#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Make or edit pictures with the image models on the NSLS-II AI gateway.

It reads the gateway host and key from AIFAPIM_HOST and AIFAPIM_API_KEY, never prints the key, and
writes every picture with its provenance (model, prompt, date, "AI-generated") inside the file and in
a .json sidecar. It makes few images on purpose: the default is 1 and the most is 4 per call.

The models and their routes come from the gateway's GET /catalog/images. A gateway that does not have
that endpoint yet (404) is served from the built-in copy below, which is the gateway's image-catalog.json.

Run it as `scripts/image_generation.py` (uv provides Python). Output is JSON on stdout.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import socket
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
import zlib
from base64 import b64decode, b64encode
from pathlib import Path

MAX_IMAGES = 4
MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_PROMPT_CHARS = 4000
TIMEOUT_S = 180
CATALOG_TIMEOUT_S = 15
PAUSE_BETWEEN_IMAGES_S = 3.0
GLOBAL_WARNING = (
    "This model has no US data zone option: the prompt, and for an edit your picture, may be "
    "processed outside the US. Do not send sensitive or unpublished material."
)
QUALITIES = ("auto", "low", "medium", "high", "xhigh", "max")
DEFAULT_MODEL = "FLUX.1-Kontext-pro"

# Built-in copy of the list the gateway serves at GET /catalog/images, used only when
# GET /catalog/images answers 404. Keep it equal to that file.
BUILT_IN_CATALOG = [
    {
        "id": "FLUX.2-pro",
        "name": "FLUX.2 [pro]",
        "provider": "Black Forest Labs",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/providers/blackforestlabs/v1/flux-2-pro",
                "body": "json",
                "query": "api-version=preview",
            },
            "edit": {
                "method": "POST",
                "path": "/providers/blackforestlabs/v1/flux-2-pro",
                "body": "json",
                "query": "api-version=preview",
            },
        },
        "residency": "DataZone",
        "notes": "Black Forest Labs route: JSON with model, prompt, width, height, output_format. To edit, add input_image (and input_image_2 and so on, up to eight) as base64, not URLs. Synchronous; one image in data[0].b64_json.",
    },
    {
        "id": "FLUX.1-Kontext-pro",
        "name": "FLUX.1 Kontext [pro]",
        "provider": "Black Forest Labs",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/openai/v1/images/generations",
                "body": "json",
                "query": "api-version=preview",
            },
            "edit": {
                "method": "POST",
                "path": "/deployments/FLUX.1-Kontext-pro/images/edits",
                "body": "multipart",
                "query": "api-version=2025-04-01-preview",
            },
        },
        "residency": "DataZone",
        "notes": "Edit takes multipart image and prompt only: do not send n. Returns PNG; keeps the aspect ratio but picks its own pixel size. The OpenAI v1 edit route does not work for FLUX.",
    },
    {
        "id": "FLUX-1.1-pro",
        "name": "FLUX1.1 [pro]",
        "provider": "Black Forest Labs",
        "create": True,
        "edit": False,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/openai/v1/images/generations",
                "body": "json",
                "query": "api-version=preview",
            }
        },
        "residency": "DataZone",
        "notes": "Creates only. Width and height at most 1440. Returns JPEG.",
    },
    {
        "id": "gpt-image-2.5-flare",
        "name": "GPT Image 2.5 Flare",
        "provider": "OpenAI",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/openai/v1/images/generations",
                "body": "json",
                "query": "api-version=preview",
            },
            "edit": {
                "method": "POST",
                "path": "/openai/v1/images/edits",
                "body": "multipart",
                "query": "api-version=preview",
            },
        },
        "residency": "Global",
        "retires": "2027-09-08",
        "notes": "OpenAI's fast model for everyday images. Billed by token, so the quality setting affects the cost. Sizes are WIDTHxHEIGHT, both multiples of 16, at most 3840, ratio at most 3:1, 655,360 to 8,294,400 pixels (OpenAI documentation). Always returns base64.",
    },
    {
        "id": "gpt-image-2.5-sunburst",
        "name": "GPT Image 2.5 Sunburst",
        "provider": "OpenAI",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/openai/v1/images/generations",
                "body": "json",
                "query": "api-version=preview",
            },
            "edit": {
                "method": "POST",
                "path": "/openai/v1/images/edits",
                "body": "multipart",
                "query": "api-version=preview",
            },
        },
        "residency": "Global",
        "retires": "2027-09-08",
        "notes": "OpenAI's most capable image model; slower; best for precise edits that must keep the rest of the picture. Same limits and billing as Flare.",
    },
    {
        "id": "MAI-Image-2.6",
        "name": "MAI Image 2.6",
        "provider": "Microsoft",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/mai/v1/images/generations",
                "body": "json",
            },
            "edit": {
                "method": "POST",
                "path": "/mai/v1/images/edits",
                "body": "multipart",
            },
        },
        "residency": "Global",
        "retires": "2027-05-01",
        "notes": "Always one PNG. Width and height at least 768, total at most 2,359,296 pixels. Edits take up to five reference images (repeat the image field). web_grounding is refused by the gateway.",
    },
    {
        "id": "MAI-Image-2.6-Flash",
        "name": "MAI Image 2.6 Flash",
        "provider": "Microsoft",
        "create": True,
        "edit": True,
        "routes": {
            "create": {
                "method": "POST",
                "path": "/mai/v1/images/generations",
                "body": "json",
            },
            "edit": {
                "method": "POST",
                "path": "/mai/v1/images/edits",
                "body": "multipart",
            },
        },
        "residency": "Global",
        "retires": "2027-05-01",
        "notes": "Faster, cheaper variant of MAI Image 2.6, with the same limits.",
    },
]

ALIASES = {
    "kontext": "FLUX.1-Kontext-pro",
    "flux-kontext": "FLUX.1-Kontext-pro",
    "flux2": "FLUX.2-pro",
    "flux-2": "FLUX.2-pro",
    "flux-2-pro": "FLUX.2-pro",
    "flux1.1": "FLUX-1.1-pro",
    "flux-1.1": "FLUX-1.1-pro",
    "flare": "gpt-image-2.5-flare",
    "sunburst": "gpt-image-2.5-sunburst",
    "mai": "MAI-Image-2.6",
    "mai-flash": "MAI-Image-2.6-Flash",
}


class ImageError(Exception):
    pass


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def image_format(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    raise ImageError(f"the image is neither PNG nor JPEG (first bytes {data[:8]!r})")


def png_size(data: bytes):
    return struct.unpack(">II", data[16:24])


def slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].strip("-")) or "image"


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return (
        struct.pack(">I", len(body))
        + kind
        + body
        + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    )


def _itxt(keyword: str, text: str) -> bytes:
    body = keyword.encode("latin-1") + b"\x00\x00\x00\x00\x00" + text.encode("utf-8")
    return _png_chunk(b"iTXt", body)


def embed_png(data: bytes, comment: str, provenance_json: str) -> bytes:
    end_of_ihdr = 8 + 8 + 13 + 4
    extra = _itxt("Comment", comment) + _itxt("ai-provenance", provenance_json)
    return data[:end_of_ihdr] + extra + data[end_of_ihdr:]


def embed_jpeg(data: bytes, comment: str, provenance_json: str) -> bytes:
    text = (comment + " | " + provenance_json).encode("utf-8")[:65000]
    segment = b"\xff\xfe" + struct.pack(">H", len(text) + 2) + text
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xFF and 0xE0 <= data[pos + 1] <= 0xEF:
        pos += 2 + struct.unpack(">H", data[pos + 2 : pos + 4])[0]
    return data[:pos] + segment + data[pos:]


def embed(data: bytes, comment: str, provenance: dict) -> bytes:
    pj = json.dumps(provenance, ensure_ascii=False, sort_keys=True)
    return (
        embed_png(data, comment, pj)
        if image_format(data) == "png"
        else embed_jpeg(data, comment, pj)
    )


def multipart(fields: dict, files: dict):
    boundary = "----imagegen" + uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
        ).encode()
    for k, (filename, data, ctype) in files.items():
        out += (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'
            ).encode()
            + data
            + b"\r\n"
        )
    out += (f"--{boundary}--\r\n").encode()
    return out, "multipart/form-data; boundary=" + boundary


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
HOST_RE = re.compile(r"^(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?$")
# A connection that never opened: nothing was sent, so sending again cannot make a second picture.
NOT_SENT = (ConnectionRefusedError, socket.gaierror)
RETRY_CODES = (429, 503)  # the gateway says it did not start the work


def gateway():
    host = os.environ.get("AIFAPIM_HOST", "").strip()
    key = os.environ.get("AIFAPIM_API_KEY", "").strip()
    if not host or not key:
        raise ImageError(
            "AIFAPIM_HOST and AIFAPIM_API_KEY must both be set (the NSLS-II AI gateway host and your key)"
        )
    match = HOST_RE.match(host)
    if not match:
        raise ImageError(
            "AIFAPIM_HOST must be a host name with an optional port, without a scheme or a path"
        )
    name = match.group(1)
    name = name[1:-1] if name.startswith("[") else name
    # Plain HTTP only for the exact loopback names: a prefix check would accept localhost.example.org.
    loopback = name.lower() in LOOPBACK_HOSTS
    return ("http://" if loopback else "https://") + host, key


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect would resend the key (and a picture) to another host


def _open(req, timeout):
    """Every request to the gateway goes through here, and no redirect is followed."""
    return urllib.request.build_opener(NoRedirect).open(req, timeout=timeout)


def retry_wait(value: str | None, attempt: int) -> float:
    """Seconds to wait before sending again. Retry-After is a number of seconds or an HTTP date; anything else, or
    nothing, gives a bounded back-off. Never more than 60 seconds and never negative."""
    fallback = 5.0 * (attempt + 1)
    if not value or not value.strip():
        return fallback
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        from email.utils import parsedate_to_datetime  # only for this rare form

        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return fallback
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.UTC)
        seconds = (when - dt.datetime.now(dt.UTC)).total_seconds()
    if not math.isfinite(seconds):
        return fallback
    return min(max(seconds, 0.0), 60.0)


def refused_redirect(e: urllib.error.HTTPError) -> ImageError:
    e.close()
    return ImageError(
        f"the gateway answered HTTP {e.code} (a redirect); not following it, so the key stays with the gateway"
    )


def post(path: str, body: bytes, content_type: str, sleep=_sleep) -> dict:
    """POST once. It retries only when the gateway says it did not start the work (HTTP 429 or 503) or the
    connection never opened: a timeout or a reset leaves it unknown whether the picture was made, and sending the
    request again could make and bill it twice."""
    base, key = gateway()
    last = ""
    for attempt in range(4):
        req = urllib.request.Request(
            base + path,
            data=body,
            method="POST",
            headers={"x-api-key": key, "Content-Type": content_type},
        )
        try:
            with _open(req, TIMEOUT_S) as resp:
                return parse_answer(resp.read())
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                raise refused_redirect(e)
            raw = e.read()[:600].decode("utf-8", "replace").replace(key, "REDACTED")
            last = f"HTTP {e.code}: {' '.join(raw.split())}"
            if e.code in RETRY_CODES and attempt < 3:
                sleep(retry_wait(e.headers.get("Retry-After"), attempt))
                continue
            raise ImageError(last)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            detail = str(e).replace(key, "REDACTED")
            reason = e.reason if isinstance(e, urllib.error.URLError) else e
            if isinstance(reason, NOT_SENT) and attempt < 3:
                last = f"could not connect: {detail}"
                sleep(5 * (attempt + 1))
                continue
            raise ImageError(
                f"the request failed ({detail}). It may have reached the gateway, which may have made and billed "
                "the picture, so it is not sent again. Check the gateway before trying once more."
            )
    raise ImageError(last)


def parse_answer(raw: bytes) -> dict:
    """The gateway's answer to a successful POST, as an object. The request was accepted and may have been billed,
    so a bad answer is reported and the request is never sent again."""
    try:
        data = json.loads(raw)
    except ValueError:  # includes JSONDecodeError and a body that is not UTF-8
        raise ImageError(
            "the gateway answered 200 but not with JSON; the picture may have been made and billed, so the "
            "request is not sent again"
        ) from None
    if not isinstance(data, dict):
        raise ImageError(
            "the gateway answered with JSON that is not an object; the request is not sent again"
        )
    return data


def first_image(response: dict) -> bytes:
    items = response.get("data")
    first = items[0] if isinstance(items, list) and items else None
    picture = first.get("b64_json") if isinstance(first, dict) else None
    if not isinstance(picture, str) or not picture.strip():
        raise ImageError(
            "the gateway returned no image (the content filter may have blocked the prompt)"
        )
    try:
        return b64decode("".join(picture.split()), validate=True)
    except (ValueError, TypeError):  # binascii.Error is a ValueError
        raise ImageError("the gateway's picture is not valid base64") from None


def write_image(
    out_dir: Path, stem: str, data: bytes, provenance: dict, comment: str, force: bool
) -> dict:
    ext = image_format(data)
    path = out_dir / (f"{stem}.{ext}")
    sidecar = out_dir / (f"{stem}.json")
    if (path.exists() or sidecar.exists()) and not force:
        raise ImageError(f"{path} already exists (use --force to overwrite)")
    out_dir.mkdir(parents=True, exist_ok=True)
    provenance = dict(provenance, format=ext, file=path.name)
    if ext == "png":
        provenance["pixels"] = "{}x{}".format(*png_size(data))
    path.write_bytes(embed(data, comment, provenance))
    provenance["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    sidecar.write_text(
        json.dumps(provenance, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    )
    return {
        "image": str(path.resolve()),
        "sidecar": str(sidecar.resolve()),
        "format": ext,
    }


def family(model: dict) -> str:
    """Which request shape the model needs: flux (v1 route), bfl, gptimage or mai."""
    mid = model["id"]
    if mid.startswith("gpt-image-"):
        return "gptimage"
    if mid.startswith("MAI-Image-"):
        return "mai"
    if mid.startswith("FLUX.2"):
        return "bfl"
    return "flux"


def size_rule(model: dict) -> str:
    return {
        "flux": "WIDTHxHEIGHT, each 256 to 1440 in steps of 32",
        "bfl": "WIDTHxHEIGHT, each at least 256 and a multiple of 16, at most 4,194,304 pixels in total",
        "gptimage": "WIDTHxHEIGHT, each a multiple of 16 and at most 3840, long side at most 3 times the short, 655,360 to 8,294,400 pixels in total",
        "mai": "WIDTHxHEIGHT, each at least 768, at most 2,359,296 pixels in total",
    }[family(model)]


def check_size(model: dict, size: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)x(\d+)", size)
    if not m:
        raise ImageError("--size must be WIDTHxHEIGHT, for example 1024x1024")
    w, h = int(m.group(1)), int(m.group(2))
    fam = family(model)
    ok = True
    if fam == "flux":
        ok = all(256 <= v <= 1440 and v % 32 == 0 for v in (w, h))
    elif fam == "bfl":
        ok = all(v >= 256 and v % 16 == 0 for v in (w, h)) and w * h <= 4194304
    elif fam == "gptimage":
        ok = (
            all(v % 16 == 0 and 0 < v <= 3840 for v in (w, h))
            and max(w, h) <= 3 * min(w, h)
            and 655360 <= w * h <= 8294400
        )
    elif fam == "mai":
        ok = all(v >= 768 for v in (w, h)) and w * h <= 2359296
    if not ok:
        raise ImageError(
            "--size {} does not fit {}: {}".format(size, model["id"], size_rule(model))
        )
    return w, h


class CatalogError(ValueError):
    """The gateway's image catalog is malformed."""


def _check_route(model_id: str, name: str, route) -> None:
    where = f"{model_id}: {name} route"
    if not isinstance(route, dict):
        raise CatalogError(f"{where} is not an object")
    path = route.get("path")
    if not isinstance(path, str) or not path.startswith("/") or re.search(r"\s", path):
        raise CatalogError(f"{where} has no valid path")
    if "query" in route and not isinstance(route["query"], str):
        raise CatalogError(f"{where} has a query that is not text")
    if name == "edit" and route.get("body") not in ("json", "multipart"):
        raise CatalogError(f"{where} has no body type of json or multipart")


def validate_catalog(data) -> list[dict]:
    """Check what generation and editing use from each entry, so a malformed catalog is one clean error and not a
    KeyError or a TypeError later."""
    if not isinstance(data, list) or not data:
        raise CatalogError("not a list")
    for m in data:
        if not isinstance(m, dict):
            raise CatalogError("an entry is not an object")
        model_id = m.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            raise CatalogError("an entry has no text id")
        routes = m.get("routes")
        if not isinstance(routes, dict):
            raise CatalogError(f"{model_id}: no routes")
        _check_route(model_id, "create", routes.get("create"))
        if m.get("edit") or "edit" in routes:
            _check_route(model_id, "edit", routes.get("edit"))
        if "name" in m and not isinstance(m["name"], str):
            raise CatalogError(f"{model_id}: name is not text")
    return data


def load_catalog() -> tuple[list[dict], str]:
    """The gateway's image catalog and where it came from ("gateway" or "built-in").

    The built-in copy is only for a gateway that has no such route (HTTP 404). Any other failure is reported, so
    `models` does not claim the route does not exist when the gateway is failing, and a request does not go on with
    routes that may be out of date."""
    base, key = gateway()
    req = urllib.request.Request(base + "/catalog/images", headers={"x-api-key": key})
    try:
        with _open(req, CATALOG_TIMEOUT_S) as resp:
            return validate_catalog(json.loads(resp.read())), "gateway"
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return BUILT_IN_CATALOG, "built-in"
        if 300 <= e.code < 400:
            raise refused_redirect(e)
        if e.code in (401, 403):
            raise ImageError(f"the gateway refused the key (HTTP {e.code})")
        raise ImageError(f"the gateway answered HTTP {e.code} for /catalog/images")
    except ValueError:
        raise ImageError("the gateway's image catalog is not valid")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ImageError(
            "could not reach the gateway: {}".format(str(e).replace(key, "REDACTED"))
        )


def resolve_model(catalog: list[dict], name: str) -> dict:
    key = name.strip().lower()
    key = ALIASES.get(key, key).lower()
    for m in catalog:
        if m["id"].lower() == key:
            return m
    raise ImageError(
        "unknown model {!r}; choose from: {}".format(
            name, ", ".join(m["id"] for m in catalog)
        )
    )


def credit_line(model: dict) -> str:
    return "AI-generated image, {} via the NSLS-II AI gateway".format(
        model.get("name", model["id"])
    )


def route_url(route: dict) -> str:
    return route["path"] + (("?" + route["query"]) if route.get("query") else "")


def create_request(model: dict, prompt: str, size: str, quality: str | None):
    """(path, body bytes, content type) for creating one image."""
    w, h = check_size(model, size)
    fam = family(model)
    if quality and fam != "gptimage":
        raise ImageError("--quality is only used with the gpt-image models")
    if fam in ("flux", "gptimage"):
        body = {
            "model": model["id"],
            "prompt": prompt,
            "size": f"{w}x{h}",
            "n": 1,
        }
        if quality:
            body["quality"] = quality
    elif fam == "bfl":
        body = {
            "model": model["id"],
            "prompt": prompt,
            "width": w,
            "height": h,
            "output_format": "png",
        }
    else:
        body = {"model": model["id"], "prompt": prompt, "width": w, "height": h}
    return (
        route_url(model["routes"]["create"]),
        json.dumps(body).encode(),
        "application/json",
    )


def edit_request(
    model: dict,
    prompt: str,
    image: bytes,
    filename: str,
    size: str | None,
    quality: str | None,
):
    """(path, body bytes, content type) for editing one picture."""
    route = model["routes"].get("edit")
    if not model.get("edit") or not route:
        raise ImageError(
            "{} cannot edit images; choose a model that can".format(model["id"])
        )
    fam = family(model)
    if quality and fam != "gptimage":
        raise ImageError("--quality is only used with the gpt-image models")
    if size and fam != "bfl":
        raise ImageError(
            "--size is only used when editing with FLUX.2-pro; the other models keep the picture's own size"
        )
    path = route_url(route)
    mime = "image/png" if image_format(image) == "png" else "image/jpeg"
    if route["body"] == "json":
        body = {
            "model": model["id"],
            "prompt": prompt,
            "input_image": b64encode(image).decode(),
            "output_format": "png",
        }
        if size:
            body["width"], body["height"] = check_size(model, size)
        return path, json.dumps(body).encode(), "application/json"
    if route["path"].startswith("/deployments/"):
        fields = {"prompt": prompt}
    else:
        fields = {"model": model["id"], "prompt": prompt}
        if quality:
            fields["quality"] = quality
    body, ctype = multipart(fields, {"image": (filename, image, mime)})
    return path, body, ctype


def base_provenance(model: dict, operation: str, prompt: str, source: str) -> dict:
    return {
        "ai_generated": True,
        "credit": credit_line(model),
        "model": model["id"],
        "operation": operation,
        "prompt": prompt,
        "created_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "residency": model.get("residency", "unknown"),
        "catalog_source": source,
        "tool": "opencode image-generation skill",
    }


def check_prompt(prompt: str) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        raise ImageError("the prompt is empty")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ImageError(
            f"the prompt is {len(prompt)} characters; the limit is {MAX_PROMPT_CHARS}"
        )
    return prompt


def result_header(model: dict) -> dict:
    out = {
        "credit": credit_line(model),
        "residency": model.get("residency", "unknown"),
    }
    if model.get("residency") == "Global":
        out["warning"] = GLOBAL_WARNING
    return out


def cmd_generate(args, sleep=_sleep) -> dict:
    prompt = check_prompt(args.prompt)
    if not 1 <= args.n <= MAX_IMAGES:
        raise ImageError(f"--n must be between 1 and {MAX_IMAGES}")
    catalog, source = load_catalog()
    model = resolve_model(catalog, args.model)
    path, body, ctype = create_request(model, prompt, args.size, args.quality)
    if args.dry_run:
        return {
            "dry_run": True,
            "model": model["id"],
            "route": path,
            "request": json.loads(body),
            "images": args.n,
            "catalog_source": source,
        }
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")
    results = []
    for i in range(args.n):
        if i:
            sleep(PAUSE_BETWEEN_IMAGES_S)
        t0 = time.time()
        data = first_image(post(path, body, ctype, sleep))
        prov = base_provenance(model, "generate", prompt, source)
        prov["size_requested"] = args.size
        if args.quality:
            prov["quality"] = args.quality
        entry = write_image(
            Path(args.out),
            f"{slug(prompt)}-{stamp}-{i + 1}",
            data,
            prov,
            credit_line(model),
            args.force,
        )
        entry["seconds"] = round(time.time() - t0, 1)
        results.append(entry)
    return dict(
        result_header(model),
        model=model["id"],
        files=results,
        next="Read each image to check it before using it, and keep the credit line with it.",
    )


def cmd_edit(args, sleep=_sleep) -> dict:
    prompt = check_prompt(args.prompt)
    src = Path(args.image)
    if not src.is_file():
        raise ImageError(f"input image not found: {src}")
    data = src.read_bytes()
    if len(data) > MAX_INPUT_BYTES:
        raise ImageError(
            f"input image is {len(data) >> 20} MB; "
            f"the limit is {MAX_INPUT_BYTES >> 20} MB"
        )
    image_format(data)
    catalog, source = load_catalog()
    model = resolve_model(catalog, args.model)
    path, body, ctype = edit_request(
        model, prompt, data, src.name, args.size, args.quality
    )
    if args.dry_run:
        return {
            "dry_run": True,
            "model": model["id"],
            "route": path,
            "bytes": len(body),
            "images": 1,
            "catalog_source": source,
        }
    t0 = time.time()
    out = first_image(post(path, body, ctype, sleep))
    prov = base_provenance(model, "edit", prompt, source)
    prov["source_image"] = src.name
    prov["source_sha256"] = hashlib.sha256(data).hexdigest()
    if args.quality:
        prov["quality"] = args.quality
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")
    entry = write_image(
        Path(args.out),
        f"{slug(prompt)}-edit-{stamp}",
        out,
        prov,
        credit_line(model),
        args.force,
    )
    entry["seconds"] = round(time.time() - t0, 1)
    return dict(
        result_header(model),
        model=model["id"],
        files=[entry],
        next="Read the image to check it against the original before using it.",
    )


def cmd_models(args) -> dict:
    catalog, source = load_catalog()
    note = None
    if source == "built-in":
        note = (
            "This gateway has no GET /catalog/images yet, so this is the built-in list. A model listed "
            "here may not be deployed on it: a request for it answers HTTP 404."
        )
    return {
        "catalog_source": source,
        "note": note,
        "default_model": DEFAULT_MODEL,
        "aliases": ALIASES,
        "max_images_per_call": MAX_IMAGES,
        "models": [
            {
                "id": m["id"],
                "name": m.get("name"),
                "create": bool(m.get("create")),
                "edit": bool(m.get("edit")),
                "residency": m.get("residency"),
                "retires": m.get("retires"),
                "size": size_rule(m),
                "notes": m.get("notes"),
            }
            for m in catalog
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="image_generation.py", description=__doc__.splitlines()[0]
    )
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp):
        sp.add_argument(
            "--model",
            default=DEFAULT_MODEL,
            help=f"a model id or alias (see `models`); default {DEFAULT_MODEL}",
        )
        sp.add_argument(
            "--quality",
            choices=QUALITIES,
            help="gpt-image models only; higher costs more",
        )
        sp.add_argument(
            "--out",
            default="ai-images",
            help="directory for the pictures (default ./ai-images)",
        )
        sp.add_argument("--force", action="store_true", help="overwrite existing files")
        sp.add_argument(
            "--dry-run", action="store_true", help="show the request without sending it"
        )

    g = sub.add_parser("generate", help="make a picture from a prompt")
    g.add_argument("prompt")
    g.add_argument(
        "--n",
        type=int,
        default=1,
        help=f"how many pictures, 1 to {MAX_IMAGES} (default 1)",
    )
    g.add_argument(
        "--size",
        default="1024x1024",
        help="WIDTHxHEIGHT; the limits depend on the model (see `models`)",
    )
    common(g)
    g.set_defaults(func=cmd_generate)

    e = sub.add_parser("edit", help="change a picture you supply")
    e.add_argument("image", help="PNG or JPEG, up to 10 MB")
    e.add_argument("prompt", help="what to change; say what to keep")
    e.add_argument(
        "--size",
        help="output size; only for FLUX.2-pro, the others keep the picture's size",
    )
    common(e)
    e.set_defaults(func=cmd_edit)

    m = sub.add_parser(
        "models", help="list the models, their limits and where the list came from"
    )
    m.set_defaults(func=cmd_models)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = args.func(args)
    except ImageError as e:
        print(json.dumps({"error": str(e)}, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
