"""Approximate PNG preview of a deck: pptx -> pdf -> png, plus sheets to read.

Uses `soffice` if it is on PATH (accurate), otherwise office2pdf (approximate:
Arial / Arial Black are replaced by whatever fonts the host has).

Sheets written next to the slide images (read them with the file-read tool):
  contact-sheet.png       every slide, small (overview)
  sheet-01.png, ...       every slide, large, 2 per row, 6 per page, labelled with slide numbers
  changed-sheet.png       only the slides that changed since the previous build of this deck
                          (changed-sheet-01.png, ... when more than 6)
  selected-sheet.png      only the slides given with --sheet

usage: preview.py deck.pptx [--outdir DIR] [--dpi 80] [--cols 3] [--sheet 3,4,12-14] [--no-pages]
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from _common import FONT_DIR, err
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.shapes.group import GroupShape


def to_pdf(pptx, outdir):
    pdf = outdir / (pptx.stem + ".pdf")
    if shutil.which("soffice"):
        cmd = [
            "soffice",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(outdir),
            str(pptx),
        ]
        engine = "LibreOffice"
    elif shutil.which("office2pdf"):
        cmd = ["office2pdf", str(pptx), "-o", str(pdf)]
        if FONT_DIR.exists():
            cmd += ["--font-path", str(FONT_DIR)]
        engine = "office2pdf (approximate; " + (
            "Liberation Sans for Arial)"
            if FONT_DIR.exists()
            else "run `fetch fonts` for Arial-like metrics)"
        )
    else:
        err(
            "No renderer found (soffice or office2pdf). Preview skipped; run `bnl-pptx check` instead."
        )
        sys.exit(3)
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    return pdf, engine


def contact_sheet(pngs, out, cols, width=480, labels=None):
    thumbs = [Image.open(p).convert("RGB") for p in pngs]
    w = width
    thumbs = [t.resize((w, int(t.height * w / t.width))) for t in thumbs]
    h = max(t.height for t in thumbs)
    rows = -(-len(thumbs) // cols)
    pad = 12
    sheet = Image.new(
        "RGB", (cols * (w + pad) + pad, rows * (h + 28 + pad) + pad), "#DDDDDD"
    )
    d = ImageDraw.Draw(sheet)
    for i, t in enumerate(thumbs):
        x = pad + (i % cols) * (w + pad)
        y = pad + (i // cols) * (h + 28 + pad)
        d.text((x, y + 2), f"Slide {labels[i] if labels else i + 1}", fill="#222222")
        sheet.paste(t, (x, y + 20))
        d.rectangle([x, y + 20, x + t.width, y + 20 + t.height], outline="#888888")
    sheet.save(out)


PER_PAGE = 6  # 2 columns x 3 rows


def write_sheets(prefix, nums, pngs, outdir, always_number=False):
    """Large labelled sheets (2 per row, 6 per page) for the given slide numbers.

    One page -> <prefix>.png, several -> <prefix>-01.png, ... Old files with this prefix are removed.
    With always_number, one page is still <prefix>-01.png (the full-review sheets are
    always numbered).
    """
    for old in list(outdir.glob(f"{prefix}.png")) + list(
        outdir.glob(f"{prefix}-[0-9]*.png")
    ):
        old.unlink()
    pages = [nums[i : i + PER_PAGE] for i in range(0, len(nums), PER_PAGE)]
    out = []
    for k, chunk in enumerate(pages, 1):
        numbered = always_number or len(pages) > 1
        name = f"{prefix}-{k:02d}.png" if numbered else f"{prefix}.png"
        path = outdir / name
        contact_sheet(
            [pngs[n - 1] for n in chunk], path, 2 if len(chunk) > 1 else 1, 800, chunk
        )
        out.append((path, chunk))
    return out


def _shape_blobs(shapes):
    """Yield the bytes of every picture and chart (XML and embedded workbook), groups included."""
    for sh in shapes:
        if isinstance(sh, GroupShape):
            yield from _shape_blobs(sh.shapes)
            continue
        if getattr(sh, "has_chart", False) and sh.has_chart:
            part = sh.chart.part
            yield part.blob
            workbook = part.chart_workbook.xlsx_part
            if workbook is not None:
                yield workbook.blob
        try:
            yield sh.image.blob
        except Exception:  # noqa: BLE001, S112 - shapes without an image have no blob
            continue


def _part_blobs(part):
    """The part's own bytes and those of the parts it points to (logos, theme images)."""
    yield part.blob
    for rel in part.rels.values():
        if not rel.is_external:
            yield rel.target_part.blob


def _layout_hash(layout):
    """Hash of everything a layout inherits: itself, its master and theme, and their pictures."""
    h = hashlib.sha1()
    master = layout.slide_master
    for part in (layout.part, master.part):
        for blob in _part_blobs(part):
            h.update(hashlib.sha1(blob).digest())
    return h.digest()


def slide_hashes(pptx):
    """One hash per slide: its XML, pictures and charts, and what it inherits from its
    layout, master and theme, plus the slide size (so edits to any show up)."""
    from lxml import etree

    prs = Presentation(str(pptx))
    size = f"{prs.slide_width}x{prs.slide_height}".encode()
    layouts = {}
    out = []
    for slide in prs.slides:
        h = hashlib.sha1(etree.tostring(slide._element))
        h.update(size)
        layout = slide.slide_layout
        if layout.part.partname not in layouts:
            layouts[layout.part.partname] = _layout_hash(layout)
        h.update(layouts[layout.part.partname])
        h.update(layout.name.encode())
        for blob in _shape_blobs(slide.shapes):
            h.update(hashlib.sha1(blob).digest())
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            h.update(slide.notes_slide.notes_text_frame.text.encode())
        out.append(h.hexdigest())
    return out


def changed_slides(pptx, outdir):
    """Slide numbers that differ from the previous build of this deck ([] on the first run).

    State lives in outdir/.slides.json. Re-rendering the same file does not move the baseline,
    so `review` followed by `preview` shows the same changes both times.
    """
    state_file = outdir / ".slides.json"
    deck_sha = hashlib.sha1(pptx.read_bytes()).hexdigest()
    now = slide_hashes(pptx)
    prev = None
    if state_file.exists():
        try:
            st = json.loads(state_file.read_text())
        except ValueError:
            st = {}
        if st.get("deck_sha") == deck_sha:
            prev = st.get("prev_slides")
        else:
            prev = st.get("slides")
            state_file.write_text(
                json.dumps({"deck_sha": deck_sha, "slides": now, "prev_slides": prev})
            )
    else:
        state_file.write_text(
            json.dumps({"deck_sha": deck_sha, "slides": now, "prev_slides": None})
        )
    if prev is None:
        return []
    return [i + 1 for i, h in enumerate(now) if i >= len(prev) or prev[i] != h]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pptx")
    ap.add_argument("--outdir")
    ap.add_argument("--dpi", type=int, default=80)
    ap.add_argument("--cols", type=int, default=3)
    ap.add_argument(
        "--sheet",
        help="also write selected-sheet.png: only these slides (e.g. 3,4,12-14), large, 2 per row",
    )
    ap.add_argument(
        "--no-pages",
        action="store_true",
        help="skip the large per-page sheets (faster)",
    )
    a = ap.parse_args()
    pptx = Path(a.pptx).resolve()
    outdir = Path(a.outdir) if a.outdir else pptx.with_name(pptx.stem + "-preview")
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("slide-*.png"):
        old.unlink()
    try:
        pdf, engine = to_pdf(pptx, outdir)
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(a.dpi), str(pdf), str(outdir / "slide")],
            check=True,
            timeout=180,
        )
    except subprocess.CalledProcessError as e:
        err(f"render failed: {(e.stderr or b'').decode()[:500]}")
        sys.exit(1)
    pngs = sorted(outdir.glob("slide-*.png"))
    if not pngs:
        err("no slides rendered")
        sys.exit(1)
    sheet = outdir / "contact-sheet.png"
    contact_sheet(pngs, sheet, a.cols)
    lines = []
    for stale in list(outdir.glob("selected-sheet*.png")):
        stale.unlink()
    if a.no_pages:
        for stale in [outdir / "sheet.png", *outdir.glob("sheet-[0-9]*.png")]:
            stale.unlink(missing_ok=True)
    else:
        pages = write_sheets(
            "sheet", list(range(1, len(pngs) + 1)), pngs, outdir, always_number=True
        )
        lines.append(
            "sheets (large, 2 per row): "
            + ", ".join(f"{p.name} [{c[0]}-{c[-1]}]" for p, c in pages)
        )
    try:
        changed = changed_slides(pptx, outdir)
    except Exception as e:  # noqa: BLE001 - state problems must never break a preview
        err(f"could not compare with the previous build: {e}")
        changed = []
    for old in list(outdir.glob("changed-sheet*.png")):
        old.unlink()
    if changed:
        pages = write_sheets("changed-sheet", changed, pngs, outdir)
        lines.append(
            f"changed since the previous build: slides {', '.join(map(str, changed))} -> "
            + ", ".join(p.name for p, _ in pages)
        )
    else:
        lines.append("changed since the previous build: none (or first build)")
    if a.sheet:
        want = []
        for part in a.sheet.split(","):
            lo, _, hi = part.strip().partition("-")
            try:
                lo_i, hi_i = int(lo), int(hi or lo)
            except ValueError:
                err(f"bad --sheet value: {a.sheet!r}")
                sys.exit(2)
            want += [
                n
                for n in range(lo_i, hi_i + 1)
                if 1 <= n <= len(pngs) and n not in want
            ]
        if want:
            pages = write_sheets("selected-sheet", want, pngs, outdir)
            lines.append(
                f"selected: slides {', '.join(map(str, want))} -> "
                + ", ".join(p.name for p, _ in pages)
            )
    print(f"engine: {engine}")
    print(f"slides: {len(pngs)}  dir: {outdir}")
    print(f"contact sheet: {sheet}")
    for ln in lines:
        print(ln)


if __name__ == "__main__":
    main()
