"""Render a deck and inspect every slide for layout problems.

Combines exact checks from the .pptx (text shrink, how full each text box is,
picture size and sharpness, overlaps, titles that wrap, empty slides) with
checks on the rendered PNGs (content in the footer strip or touching the edges,
an empty half on two-column slides, sparse slides). Each finding carries a
suggested fix, marked as a layout change (safe to apply) or a content change
(ask the user first).

The wording is checked too (prose_deck.py: lengths, sentence case, full stops, bold leads, spelling,
grammar against the nearest STYLE.md). Those findings are always warnings.

usage: review_deck.py deck.pptx [--dpi 80] [--json PATH] [--no-prose] [--no-grammar]
exit status: 0 = no errors (warnings allowed), 1 = errors found, 2 = bad usage
"""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import prose_deck
from _common import estimate_height_in, is_title, level_size_pt, run_factor
from PIL import Image, ImageChops
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

HERE = Path(__file__).resolve().parent
IN = 914400
# The region boxes below are in widescreen inches (13.333 x 7.5). The standard template
# is 10 x 7.5 with the same vertical bands. The logo, side bars and slide number keep
# their size on both templates, so x values are anchored to the nearest side by default;
# the two columns of "Two Content" scale with the slide width (scale_x=True).
WIDE_W = 13.333333
SLIDE_H = 7.5
CODE_FONT = "Courier New"
DARK_LAYOUTS = ("Title Slide", "Section Header", "1_Title Slide", "1_Section Header")

# thresholds (see SKILL.md, Review loop)
SHRINK_WARN, SHRINK_ERROR = 80, 60  # percent of the template size
FILL_ERROR = 1.05  # estimated text height / box height (the estimate is rough: +/-5%)
FILL_LOW = 0.3
IMG_AREA_WARN = 0.25  # picture area / the area it was given
IMG_MIN_DPI = 100
ASPECT_TOL = 0.03

# findings: code -> (fix that only changes layout, fix that changes content)
FIXES = {
    "SHRINK": (
        "give the picture its own full-width slide, or use a text-only layout",
        "split the slide, or move detail into the speaker notes",
    ),
    "OVERFLOW": (
        "give the picture its own full-width slide, or use a text-only layout",
        "split the slide, or move detail into the speaker notes",
    ),
    "FOOTER_INK": (
        "give the picture its own full-width slide, or use a text-only layout",
        "split the slide, or move detail into the speaker notes",
    ),
    "EDGE_INK": ("check image placement; keep content inside the margins", None),
    "OVERLAP": (
        "use `content` with text + image (text left, image right) instead of free placement",
        None,
    ),
    "IMG_SMALL": (
        "give the image the full body width (body: image) on its own slide",
        "move the text into the speaker notes",
    ),
    "IMG_UPSCALED": (
        "use a smaller placement, or a higher-resolution source; the image-enhancer skill can soften the blur",
        None,
    ),
    "IMG_STRETCHED": ("re-add the image so it keeps its aspect ratio", None),
    "IMG_FILL": (
        "set `split:` on the slide (picture's share of the width, 0.1-0.9) or `image_align: middle`",
        None,
    ),
    "TITLE_WRAP": (None, "shorten the title"),
    "TITLE_SHRINK": (None, "shorten the title"),
    "EMPTY": (None, "add content, or merge the slide with a neighbour"),
    "SECTION_PAIR": (None, "remove one header, or add content between them"),
    "HALF_EMPTY": (
        "switch to `content` (single column), or add what is missing on the empty side",
        None,
    ),
    "SPARSE": ("consider merging the slide with a neighbour", None),
    "LOW_FILL": ("use a layout with a larger picture, or merge with a neighbour", None),
    "NO_RENDER": (None, None),
}


# ---------- helpers ----------


def box_in(shape):
    return (
        shape.left / IN,
        shape.top / IN,
        (shape.left + shape.width) / IN,
        (shape.top + shape.height) / IN,
    )


def overlap_area(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def is_picture(sh):
    return sh.shape_type == MSO_SHAPE_TYPE.PICTURE or (
        sh.is_placeholder and sh.placeholder_format.type == PP_PLACEHOLDER.PICTURE
    )


def is_graphic(sh):
    return (
        is_picture(sh)
        or getattr(sh, "has_table", False)
        or getattr(sh, "has_chart", False)
    )


def para_size(par, default):
    """Explicit size (pt) of a paragraph's text runs, ignoring code runs."""
    sizes = [
        r.font.size.pt
        for r in par.runs
        if r.font.size and r.font.name != CODE_FONT and r.text.strip()
    ]
    if not sizes:  # code-only paragraph: use its own (smaller) size
        sizes = [r.font.size.pt for r in par.runs if r.font.size and r.text.strip()]
    return max(sizes) if sizes else default


def layout_box(slide, idx):
    for ph in slide.slide_layout.placeholders:
        if ph.placeholder_format.idx == idx:
            return box_in(ph)
    return None


# ---------- structural checks (from the .pptx) ----------


def check_structure(slide, n, add):
    lname = slide.slide_layout.name
    dark = lname.startswith(DARK_LAYOUTS)
    xscale = slide.part.package.presentation_part.presentation.slide_width / IN / WIDE_W
    texts, graphics, titles = [], [], []
    for sh in slide.shapes:
        if is_graphic(sh) and sh.width:
            graphics.append(sh)
        if not sh.has_text_frame or not sh.width:
            continue
        if (
            sh.is_placeholder
            and sh.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER
        ):
            continue
        if not sh.text_frame.text.strip():
            continue
        (titles if is_title(sh) else texts).append(sh)

    # --- text: shrink and fill
    for sh in texts + titles:
        if not sh.is_placeholder:
            continue
        title = is_title(sh)
        paras, ratios = [], []
        l0_size = next(
            (
                para_size(q, base_)
                for q in sh.text_frame.paragraphs
                if (q.level or 0) == 0 and "".join(r.text for r in q.runs).strip()
                for base_ in [level_size_pt(slide, sh, 0)]
            ),
            None,
        )
        for par in sh.text_frame.paragraphs:
            ptxt = "".join(r.text for r in par.runs)
            if not ptxt.strip():
                continue
            level = par.level or 0
            base = level_size_pt(slide, sh, level)
            size = para_size(par, base)
            if not all(r.font.name == CODE_FONT for r in par.runs if r.text.strip()):
                ratios.append(size / base)
            runs_ = [r for r in par.runs if r.text.strip()]
            bold = title or (bool(runs_) and all(r.font.bold for r in runs_))
            # build_deck.py puts no space before the lines of a code block, so the estimate must not add any
            code_only = bool(runs_) and all(r.font.name == CODE_FONT for r in runs_)
            spacing = 0 if code_only else (10 if level == 0 else 5)
            paras.append(
                (
                    ptxt,
                    size,
                    bold,
                    0 if title else 0.25 + 0.5 * level,
                    run_factor(par, bold),
                    spacing,
                    l0_size if level else None,
                )
            )
        if not paras:
            continue
        pct = round(100 * min(ratios)) if ratios else 100
        name = "title" if title else "text"
        pt = f" (level 1 is about {round(paras[0][1])}pt)" if not title else ""
        eff = pct + 2  # font sizes are rounded to whole points
        if eff < SHRINK_ERROR and not title:
            add(
                "ERROR",
                "SHRINK",
                f"{name} shrunk to {pct}% of the template size{pt}",
                layout=bool(graphics),
            )
        elif eff < SHRINK_WARN:
            add(
                "WARN",
                "TITLE_SHRINK" if title else "SHRINK",
                f"{name} shrunk to {pct}% of the template size{pt}",
                layout=bool(graphics),
            )
        if title:
            size = paras[0][1]
            one = size * 1.08 / 72
            need = estimate_height_in(paras, sh.width / IN, size)
            lines = max(1, round((need - 0.1) / one))
            if lines >= 3:
                add("WARN", "TITLE_WRAP", f"title wraps to about {lines} lines")
            elif lines == 2 and not dark:
                add("INFO", "TITLE_WRAP", "title wraps to 2 lines")
            continue
        need = estimate_height_in(paras, sh.width / IN, paras[0][1])
        have = sh.height / IN
        fill = need / have if have else 0
        if fill > FILL_ERROR:
            add(
                "ERROR",
                "OVERFLOW",
                f"text needs about {need:.1f}in but its box is {have:.1f}in ({round(fill * 100)}% full)",
                layout=bool(graphics),
            )
        elif fill < FILL_LOW and not dark and len(texts) == 1 and not graphics:
            add("INFO", "LOW_FILL", f"text fills only {round(fill * 100)}% of its box")

    # --- pictures: size, sharpness, aspect
    two = lname == "Two Content"
    ref = (
        layout_box(slide, 2 if two else 1)
        if lname in ("Two Content", "Title and Content")
        else None
    )
    for g in graphics:
        if not is_picture(g):
            continue
        try:
            px_w, px_h = g.image.size
        except Exception:  # noqa: BLE001, S112 - unreadable image: skip the dpi check
            continue
        w_in, h_in = g.width / IN, g.height / IN
        crop_w = (
            1 - (getattr(g, "crop_left", 0) or 0) - (getattr(g, "crop_right", 0) or 0)
        )
        crop_h = (
            1 - (getattr(g, "crop_top", 0) or 0) - (getattr(g, "crop_bottom", 0) or 0)
        )
        # Only the visible part of the picture counts: a heavily cropped image shown
        # large has far fewer pixels per inch than the whole file suggests.
        vis_w = px_w * crop_w if crop_w > 0 else px_w
        vis_h = px_h * crop_h if crop_h > 0 else px_h
        dpi_w = vis_w / w_in if w_in > 0 else None
        dpi_h = vis_h / h_in if h_in > 0 else None
        dpi = min(d for d in (dpi_w, dpi_h) if d is not None) if w_in > 0 else None
        if dpi is not None and dpi < IMG_MIN_DPI:
            # the source must grow by 150/dpi on both axes; --width sets the new width
            need_w = math.ceil(px_w * 150 / dpi)
            add(
                "WARN",
                "IMG_UPSCALED",
                f"image is {round(dpi)} dpi at this size (blurry); "
                f"{round(vis_w)}x{round(vis_h)} visible px "
                f"shown at {w_in:.1f}x{h_in:.1f}in. "
                f"Stopgap: image-enhancer `enhance FILE --width {need_w}` (or `--ai edsr` for photos; see that skill)",
            )
        if crop_w > 0 and crop_h > 0 and h_in > 0 and px_h > 0:
            src_aspect = (px_w * crop_w) / (px_h * crop_h)
            if abs((w_in / h_in) / src_aspect - 1) > ASPECT_TOL:
                add(
                    "WARN",
                    "IMG_STRETCHED",
                    "image is stretched (aspect ratio differs from the file)",
                )
        if two and g.top / IN >= 1.9 and texts:
            left_text = [t for t in texts if t.left < g.left]
            if left_text:
                col_l = max((t.left + t.width) / IN for t in left_text)
                col_w, col_h = (WIDE_W - 0.62 - col_l / xscale), 4.76
                fill = (w_in / xscale * h_in) / (col_w * col_h) if col_w > 0 else 1
                if fill < 0.45:
                    add(
                        "INFO",
                        "IMG_FILL",
                        f"picture fills only {round(fill * 100)}% of the space right of the text",
                    )
        if ref and not dark and g.top / IN >= 1.9:  # skip badges in the title row
            ref_area = (ref[2] - ref[0]) * (ref[3] - ref[1])
            if ref_area and (w_in * h_in) / ref_area < IMG_AREA_WARN:
                add(
                    "WARN",
                    "IMG_SMALL",
                    f"image fills only {round(100 * w_in * h_in / ref_area)}% of its area",
                )

    # --- overlaps between text and graphics
    for g in graphics:
        for t in texts + titles:
            a = overlap_area(box_in(g), box_in(t))
            if a > 0.15:
                add(
                    "ERROR",
                    "OVERLAP",
                    f"'{g.name}' overlaps text box '{t.name}' ({a:.1f} sq in)",
                )
                break

    # --- empty content slides
    if not dark:
        chars = sum(len(t.text_frame.text.strip()) for t in texts)
        if chars < 40 and not graphics and lname not in ("Blank",):
            add(
                "WARN",
                "EMPTY",
                f"slide has almost no content ({chars} characters, no picture)",
            )
    return lname


# ---------- rendered checks (from the PNGs) ----------


def ink_mask(png):
    im = Image.open(png).convert("RGB")
    diff = ImageChops.difference(im, Image.new("RGB", im.size, "white")).convert("L")
    return diff.point(lambda v: 255 if v > 45 else 0), im.size


def region(mask, size, box_in_, scale_x=False):
    """Crop a region given in widescreen inches; see the note at WIDE_W."""
    sw, sh = size
    k = sh / SLIDE_H  # pixels per inch (square pixels)
    slide_w = sw / k

    def to_x(x):
        if scale_x:
            return x * slide_w / WIDE_W
        return x if x <= WIDE_W / 2 else x - WIDE_W + slide_w

    x0, y0, x1, y1 = box_in_
    x0, x1, y0, y1 = int(to_x(x0) * k), int(to_x(x1) * k), int(y0 * k), int(y1 * k)
    return mask.crop((max(0, x0), max(0, y0), min(sw, x1), min(sh, y1)))


def ink_pixels(m):
    return m.histogram()[255]


def check_render(png, lname, n, add, has_graphic=True):
    if lname.startswith(DARK_LAYOUTS):
        return
    mask, size = ink_mask(png)
    # between the logo and the slide number, below the body area
    foot = region(mask, size, (2.6, 6.82, 12.0, 7.4))
    if ink_pixels(foot) > 30:
        add(
            "ERROR",
            "FOOTER_INK",
            "content runs into the footer strip (text or picture too tall)",
            layout=has_graphic,
        )
    right = region(mask, size, (12.95, 0.2, 13.33, 6.8))
    left = region(mask, size, (0.30, 1.95, 0.50, 6.8))
    if ink_pixels(right) > 30 or ink_pixels(left) > 30:
        add("WARN", "EDGE_INK", "content touches the left or right edge of the slide")
    if lname == "Two Content":
        lh = region(mask, size, (0.62, 2.0, 6.29, 6.76), scale_x=True)
        rh = region(mask, size, (6.67, 2.0, 12.34, 6.76), scale_x=True)
        total = lh.width * lh.height
        for side, m in (("left", lh), ("right", rh)):
            if ink_pixels(m) < 0.005 * total:
                add("WARN", "HALF_EMPTY", f"the {side} column is empty")
    else:
        body = region(mask, size, (0.5, 1.9, 12.8, 6.8))
        bb = body.getbbox()
        if bb:
            frac = ((bb[2] - bb[0]) * (bb[3] - bb[1])) / (body.width * body.height)
            if frac < 0.15:
                add(
                    "INFO",
                    "SPARSE",
                    f"content covers only {round(frac * 100)}% of the body area",
                )


# ---------- main ----------


def render(deck, dpi):
    r = subprocess.run(
        [sys.executable, str(HERE / "preview.py"), str(deck), "--dpi", str(dpi)],
        capture_output=True,
        check=False,
        text=True,
    )
    outdir = Path(deck).resolve().with_name(Path(deck).stem + "-preview")
    return r.returncode, outdir, (r.stderr or r.stdout).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--dpi", type=int, default=80)
    ap.add_argument(
        "--json",
        help="where to write the findings (default: <deck>-preview/review.json)",
    )
    ap.add_argument("--no-prose", action="store_true", help="skip the wording checks")
    ap.add_argument(
        "--no-grammar",
        action="store_true",
        help="skip the grammar check (no harper-cli download)",
    )
    a = ap.parse_args()
    deck = Path(a.deck)
    if not deck.exists():
        print(f"no such deck: {deck}", file=sys.stderr)
        sys.exit(2)
    prs = Presentation(str(deck))
    rc, outdir, msg = render(deck, a.dpi)
    pngs = (
        sorted(outdir.glob("slide-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        if rc == 0
        else []
    )
    slides = []
    prev_section = False
    for n, slide in enumerate(prs.slides, 1):
        found = []

        def add(level, code, message, layout=True, found=found):
            lay, con = FIXES.get(code, (None, None))
            if not layout:
                lay = None
            found.append(
                {
                    "level": level,
                    "code": code,
                    "message": message,
                    "fix_layout": lay,
                    "fix_content": con,
                }
            )

        lname = check_structure(slide, n, add)
        section = lname.startswith(("Section Header", "1_Section Header"))
        if section and prev_section:
            add("WARN", "SECTION_PAIR", "two section headers in a row")
        prev_section = section
        if pngs and n <= len(pngs):
            check_render(
                pngs[n - 1], lname, n, add, any(is_graphic(sh) for sh in slide.shapes)
            )
        slides.append({"slide": n, "layout": lname, "findings": found})

    if not pngs:
        slides[0]["findings"].append(
            {
                "level": "ERROR",
                "code": "NO_RENDER",
                "message": "no rendered images, so the rendered checks did not run "
                "(only the structural checks did)" + (f": {msg[:80]}" if msg else ""),
                "fix_layout": None,
                "fix_content": None,
            }
        )

    prose_style = None
    if not a.no_prose:
        try:
            rep_prose = prose_deck.run(deck, "off" if a.no_grammar else "auto")
        except Exception as e:  # noqa: BLE001 - the wording check must never stop the layout review
            rep_prose = {
                "style": None,
                "findings": {},
                "notes": [f"wording check failed ({type(e).__name__})"],
            }
        prose_style = rep_prose["style"]
        for s in slides:
            s["findings"] += rep_prose["findings"].get(s["slide"], [])
        for note in rep_prose["notes"]:
            slides[0]["findings"].append(
                {
                    "level": "INFO",
                    "code": "PROSE_NOTE",
                    "message": note,
                    "fix_layout": None,
                    "fix_content": None,
                }
            )
        print(f"style guide: {prose_style or 'none found (defaults)'}")

    counts = {"ERROR": 0, "WARN": 0, "INFO": 0}
    attention = []
    for s in slides:
        for f in s["findings"]:
            counts[f["level"]] += 1
        if any(f["level"] != "INFO" for f in s["findings"]):
            attention.append(s["slide"])
        if not s["findings"]:
            continue
        print(f"slide {s['slide']} [{s['layout']}]")
        for f in s["findings"]:
            print(f"  {f['level']:<5} {f['code']}: {f['message']}")
            if f["level"] != "INFO":
                if f["fix_layout"]:
                    print(f"        fix (layout, safe to apply): {f['fix_layout']}")
                if f["fix_content"]:
                    print(
                        f"        fix (content, ask the user first): {f['fix_content']}"
                    )
    print(
        f"{len(slides)} slides reviewed: {counts['ERROR']} error(s), "
        f"{counts['WARN']} warning(s), {counts['INFO']} note(s)"
    )
    if attention:
        print("slides needing attention: " + ", ".join(str(x) for x in attention))
    out = Path(a.json) if a.json else outdir / "review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "deck": str(deck),
                "style": prose_style,
                "summary": counts,
                "slides": slides,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"findings: {out}")
    sys.exit(1 if counts["ERROR"] else 0)


if __name__ == "__main__":
    main()
