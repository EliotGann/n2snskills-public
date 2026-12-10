"""Fetch one xkcd comic for a slide: the image, plus a ready-to-paste deck snippet.

usage: fetch_xkcd.py N [--out DIR] [--dry-run]

Reads https://xkcd.com/N/info.0.json (xkcd's public JSON endpoint), downloads the
double-resolution image when xkcd has one (otherwise the normal image) into DIR
(default: the current directory), and prints a YAML snippet with `image:`, `alt:`
and `notes:` (credit, link and licence). One request for the JSON and one for the
image; nothing else is contacted.

xkcd is licensed CC BY-NC 2.5: free to reuse non-commercially with credit
(https://xkcd.com/license.html). The notes carry the credit; for anything
published commercially, ask Randall Munroe first.

The `alt:` text is built from xkcd's transcript when it has one. xkcd's own
"alt text" is the hover joke, not a description, so it goes in the notes. When
there is no transcript the snippet says TODO: look at the picture and describe it.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

JSON_URL = "https://xkcd.com/{n}/info.0.json"
ALLOWED_HOSTS = {"xkcd.com", "www.xkcd.com", "imgs.xkcd.com"}
MAX_JSON = 256 * 1024
MAX_IMAGE = 10 * 1024 * 1024
TIMEOUT = 30
UA = "bnl-pptx-skill/1.0 (one comic per call; https://xkcd.com/license.html)"


def err(msg):
    print(f"xkcd: {msg}", file=sys.stderr)
    sys.exit(1)


class AllowedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to an allowed host over https. The check runs before
    the next request is sent, so no request ever reaches another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlparse(newurl)
        if target.scheme != "https" or target.hostname not in ALLOWED_HOSTS:
            raise urllib.error.URLError(f"redirect to {newurl} refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(AllowedRedirects)


def get(url, limit):
    host = urllib.parse.urlparse(url).hostname
    if host not in ALLOWED_HOSTS:
        err(f"refusing to fetch from {host}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with OPENER.open(req, timeout=TIMEOUT) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, ""
        err(f"HTTP {e.code} for {url}")
    except OSError as e:
        err(f"cannot reach {url}: {e}")
    if len(data) > limit:
        err(f"{url} is larger than {limit} bytes, refusing")
    return data, ctype


def slug(title):
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s or "comic"


def clean_transcript(text):
    """xkcd transcripts use [[scene]], {{alt}} and Name: line markup; flatten it."""
    t = re.sub(
        r"\{\{.*?\}\}", " ", text, flags=re.DOTALL
    )  # the hover text, shown in notes
    t = re.sub(r"\[\[(.*?)\]\]", r"\1.", t, flags=re.DOTALL)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def yq(s):
    """A YAML double-quoted scalar (JSON strings are valid YAML)."""
    return json.dumps(s, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("number", help="xkcd comic number, for example 1597")
    ap.add_argument("--out", default=".", help="directory for the image (default: .)")
    ap.add_argument(
        "--dry-run", action="store_true", help="print the snippet, download nothing"
    )
    a = ap.parse_args()
    if not re.fullmatch(r"[1-9][0-9]{0,5}", a.number):
        err(f"not a comic number: {a.number!r}")
    n = int(a.number)

    raw, _ = get(JSON_URL.format(n=n), MAX_JSON)
    if raw is None:
        err(f"no comic number {n}")
    try:
        meta = json.loads(raw)
        title, alt_hover, img = meta["title"], meta["alt"], meta["img"]
        y, m, d = int(meta["year"]), int(meta["month"]), int(meta["day"])
    except (ValueError, KeyError) as e:
        err(f"unexpected JSON for comic {n}: {e}")
    if urllib.parse.urlparse(img).hostname != "imgs.xkcd.com":
        err(f"unexpected image host in {img}")

    stem, dot, ext = img.rpartition(".")
    candidates = [f"{stem}_2x.{ext}", img] if dot else [img]
    if a.dry_run:
        chosen, data = candidates[0], None
    else:
        chosen, data = None, None
        for url in candidates:
            blob, ctype = get(url, MAX_IMAGE)
            if blob and ctype.startswith("image/"):
                chosen, data = url, blob
                break
        if data is None:
            err(f"could not download the image for comic {n}")
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        dest = out / f"xkcd-{n}-{slug(title)}.{chosen.rpartition('.')[2]}"
        dest.write_bytes(data)
        print(
            f"wrote {dest}  ({len(data) // 1024} KB, {'2x' if '_2x' in chosen else '1x'})",
            file=sys.stderr,
        )

    transcript = clean_transcript(meta.get("transcript", ""))
    if transcript:
        alt = f'xkcd comic "{title}": {transcript}'
        if len(alt) > 700:
            alt = alt[:697].rstrip() + "..."
    else:
        alt = f'xkcd comic "{title}": TODO describe what the picture shows'
        print(
            "xkcd: no transcript for this comic; look at the picture and write the alt text",
            file=sys.stderr,
        )

    shown = (
        dest if not a.dry_run else Path(a.out) / f"xkcd-{n}-{slug(title)}.png"
    ).as_posix()
    print(f"    image: {yq(shown)}")
    print(f"    alt: {yq(alt)}")
    print("    notes: |-")
    print(
        f'      xkcd {n}, "{title}" by Randall Munroe ({y:04d}-{m:02d}-{d:02d}): https://xkcd.com/{n}/'
    )
    print(
        "      Licence: CC BY-NC 2.5 (https://xkcd.com/license.html), reused here for a non-commercial talk with credit."
    )
    print(f'      Hover text: "{alt_hover}"')


if __name__ == "__main__":
    main()
