"""Download the official BNL PowerPoint template into ~/.cache/bnl-pptx/ and
make a python-pptx-readable copy (.potx content type -> .pptx).

usage: fetch_template.py [widescreen|standard|fonts|harper|all] [--force]

`fonts` fetches Liberation Sans (metric-compatible with Arial, SIL OFL) so that
previews wrap text like PowerPoint does. It is not embedded in any deck.

`harper` fetches harper-cli (grammar checker, pinned version and SHA-256, see
prose_deck.py) for `bnl-pptx prose` and `review`; they also fetch it on first use.
"""

import argparse
import io
import sys
import tarfile
import urllib.request
import zipfile

from _common import (
    BASE_URL,
    CACHE,
    FONT_DIR,
    TEMPLATES,
    err,
    temp_beside,
    template_paths,
)

MAX_BYTES = 40 * 1024 * 1024
TEMPLATE_CT = (
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml"
)
PRESENTATION_CT = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
)


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "bnl-pptx-skill/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status} for {url}")
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise RuntimeError("download larger than expected, refusing")
    with temp_beside(dest) as tmp:
        tmp.write_bytes(data)
        if not zipfile.is_zipfile(tmp):
            raise RuntimeError("download is not a valid Office file")
        tmp.chmod(0o644)
        tmp.replace(dest)


def make_pptx(potx, out):
    """Copy potx -> pptx, switching the main content type so python-pptx opens it.

    The copy is written to a unique temporary file and replaces `out` only when it is
    complete, so a failure leaves any earlier valid copy alone and a concurrent build
    never opens a half-written one.
    """
    with temp_beside(out) as tmp:
        with (
            zipfile.ZipFile(potx) as zin,
            zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout,
        ):
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "[Content_Types].xml":
                    text = data.decode("utf-8")
                    if TEMPLATE_CT not in text:
                        raise RuntimeError("unexpected template content type")
                    data = text.replace(TEMPLATE_CT, PRESENTATION_CT).encode("utf-8")
                zout.writestr(item, data)
        tmp.chmod(0o644)
        tmp.replace(out)


def fetch(kind, force):
    potx, base = template_paths(kind)
    CACHE.mkdir(parents=True, exist_ok=True)
    if force or not potx.exists():
        print(f"Downloading {kind} template ...")
        download(BASE_URL + potx.name, potx)
    if force or not base.exists():
        make_pptx(potx, base)
    print(f"{kind}: {base}")


FONT_URL = "https://github.com/liberationfonts/liberation-fonts/files/7261482/liberation-fonts-ttf-2.1.5.tar.gz"


def fetch_fonts(force):
    if FONT_DIR.exists() and any(FONT_DIR.glob("LiberationSans-*.ttf")) and not force:
        print(f"fonts: {FONT_DIR}")
        return
    req = urllib.request.Request(FONT_URL, headers={"User-Agent": "bnl-pptx-skill/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read(10 * 1024 * 1024)
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for m in tar.getmembers():
            name = m.name.rsplit("/", 1)[-1]
            if (
                m.isfile()
                and name.startswith("LiberationSans-")
                and name.endswith(".ttf")
            ):
                dest = FONT_DIR / name
                with temp_beside(dest) as tmp:
                    tmp.write_bytes(tar.extractfile(m).read())
                    tmp.chmod(0o644)
                    tmp.replace(dest)
    print(f"fonts: {FONT_DIR}")


def fetch_harper(force):
    from prose_deck import HARPER_VERSION, harper_binary

    exe, why = harper_binary(force=force)
    if not exe:
        raise RuntimeError(why)
    print(f"harper-cli {HARPER_VERSION}: {exe}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "kind",
        nargs="?",
        default="widescreen",
        choices=[*TEMPLATES, "fonts", "harper", "all"],
    )
    ap.add_argument("--force", action="store_true", help="re-download even if cached")
    a = ap.parse_args()
    try:
        if a.kind in ("fonts", "all"):
            fetch_fonts(a.force)
        if a.kind in ("harper", "all"):
            fetch_harper(a.force)
        for k in (
            TEMPLATES
            if a.kind == "all"
            else []
            if a.kind in ("fonts", "harper")
            else [a.kind]
        ):
            fetch(k, a.force)
    except Exception as e:  # noqa: BLE001
        err(f"fetch failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
