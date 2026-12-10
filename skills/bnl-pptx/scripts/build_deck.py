"""Build a BNL-branded .pptx from a YAML/JSON deck spec.

All slides are created from the official BNL template layouts, so the logo,
coloured bars and theme come from the template master. See
references/deck-spec.md for the spec format.

usage: build_deck.py deck.yaml output.pptx [--template widescreen|standard|path]
"""

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import yaml
from _common import (
    CHART_SERIES,
    LAYOUT_ALIASES,
    NEUTRALS,
    THEME,
    err,
    estimate_height_in,
    is_title,
    level_has_bullet,
    level_size_pt,
    mixed_char_factor,
    resolve_template,
)
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.util import Inches, Pt

EMU_IN = 914400
WARNINGS = []
SPEC_DIR = Path.cwd()  # relative image paths resolve here first (the spec's folder)

# layout alias -> {spec key: placeholder idx}
FIELDS = {
    "Title Slide": {"title": 0, "presenters": 10, "date": 1},
    "1_Title Slide_Print-friendly": {"title": 0, "presenters": 10, "date": 1},
    "Section Header": {"title": 0, "subtitle": 10},
    "1_Section Header_Print-friendly": {"title": 0, "subtitle": 10},
    "Title and Content": {"title": 0, "body": 1},
    "Two Content": {"title": 0, "left": 1, "right": 2},
    "Comparison": {
        "title": 0,
        "left_heading": 1,
        "left": 2,
        "right_heading": 3,
        "right": 4,
    },
    "Title Only": {"title": 0},
    "Blank": {},
    "Content with Caption": {"title": 0, "body": 1, "caption": 2},
    "Picture with Caption": {"title": 0, "image": 1, "caption": 2},
}
FREE_AREA_LAYOUTS = {"Title Only", "Blank"}
COMMON_KEYS = {
    "layout",
    "notes",
    "bullets",
    "badge",
    "split",
    "image_align",
    "image_position",
    "image_caption",
}
# Layouts used by default. Others need `allow_extra_layouts: true` in the spec.
MAIN_LAYOUTS = {
    "Title Slide",
    "1_Title Slide_Print-friendly",
    "Section Header",
    "1_Section Header_Print-friendly",
    "Title and Content",
    "Two Content",
}
GRAPHIC_KEYS = ("image", "chart", "table")


def warn(msg):
    WARNINGS.append(msg)
    err(f"warning: {msg}")


def fail(msg):
    err(f"error: {msg}")
    sys.exit(1)


def color_rgb(spec):
    """Accepts a theme slot (accent1..6), a neutral name (text, tint, ...) or a 6-digit hex."""
    s = str(spec)
    hexv = THEME.get(s) or NEUTRALS.get(s) or s.lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", hexv):
        fail(f"bad colour {spec!r}")
    return RGBColor.from_string(hexv.upper())


# ---------- text ----------

CODE_FONT = "Courier New"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


def parse_items(value):
    """body value -> list of dicts {text, level, bold, italic, color, bullet, code, first}."""
    out = []
    blocks = [0]

    def code_lines(code, level, box=False):
        lines = str(code).rstrip("\n").split("\n")
        blocks[0] += 1
        return [
            {
                "text": ln,
                "level": level,
                "code": True,
                "first": i == 0,
                "box": bool(box),
                "block": blocks[0],
            }
            for i, ln in enumerate(lines)
        ]

    def walk(v, level):
        if v is None:
            return
        if isinstance(v, str):
            out.append({"text": v, "level": level})
        elif isinstance(v, dict):
            if "code" in v:
                out.extend(code_lines(v["code"], level, v.get("box")))
                return
            d = {"level": level, **v}
            if "text" not in d:
                fail(f"text item needs a 'text' or 'code' key: {v!r}")
            out.append(d)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, level + 1 if isinstance(x, (list, tuple)) else level)
        else:
            out.append({"text": str(v), "level": level})

    if isinstance(value, (list, tuple)):
        for x in value:
            walk(x, 1 if isinstance(x, (list, tuple)) else 0)
    else:
        walk(value, 0)
    return out


def add_runs(par, text, item, size=None):
    """Inline markup: **bold**, *italic*, ***both*** and `code` (Courier New).

    Markers inside backticks are literal. Code items are literal.
    """
    if item.get("code"):
        toks = [text]
    else:
        toks = re.split(r"(\*\*\*|\*\*|\*|`)", text)
    bold = italic = code = False
    for tok in toks:
        if not item.get("code"):
            if tok == "`":
                code = not code
                continue
            if not code and tok in ("***", "**", "*"):
                if tok in ("***", "**"):
                    bold = not bold
                if tok in ("***", "*"):
                    italic = not italic
                continue
        if not tok:
            continue
        r = par.add_run()
        r.text = tok
        if bold or item.get("bold"):
            r.font.bold = True
        if code or item.get("code"):
            r.font.name = CODE_FONT
        if italic or item.get("italic"):
            r.font.italic = True
        if item.get("color"):
            r.font.color.rgb = color_rgb(item["color"])
        if size:
            r.font.size = Pt(size)


def _clear_bullets(pPr):
    for tag in ("buNone", "buChar", "buAutoNum", "buFont"):
        for el in pPr.findall(f"{{{A_NS}}}{tag}"):
            pPr.remove(el)


def force_bullet(par):
    pPr = par._p.get_or_add_pPr()
    pPr.set("marL", "228600")
    pPr.set("indent", "-228600")
    _clear_bullets(pPr)
    pPr.append(parse_xml(f'<a:buFont xmlns:a="{A_NS}" typeface="Arial"/>'))
    pPr.append(parse_xml(f'<a:buChar xmlns:a="{A_NS}" char="&#8226;"/>'))


def no_bullet(par, level=0, indent_emu=None):
    pPr = par._p.get_or_add_pPr()
    pPr.set("marL", str(indent_emu if indent_emu is not None else 457200 * level))
    pPr.set("indent", "0")
    _clear_bullets(pPr)
    pPr.append(parse_xml(f'<a:buNone xmlns:a="{A_NS}"/>'))


def fill_text(slide, shape, value, min_pt, bullets=True, no_bullets=False):
    items = parse_items(value)
    if any(it.get("box") for it in items) and not is_title(shape):
        return fill_with_code_boxes(slide, shape, items, min_pt, bullets, no_bullets)
    return fill_items(slide, shape, items, min_pt, bullets, no_bullets)


CODE_BOX_FILL, CODE_BOX_LINE = "F3F7F8", "ACB2AE"  # the palette's tint and border grey
CODE_BOX_PAD_IN, CODE_BOX_GAP_IN = 0.12, 0.12


def code_box_height_in(lines, pt, width_in):
    """Height of a code box for `lines` at `pt` (Courier New: glyph width 0.6 em, line height 1.2 em), with padding."""
    usable = max((width_in - 2 * CODE_BOX_PAD_IN) * 72, 1.0)
    n = sum(max(1, math.ceil(len(ln) * pt * 0.6 / usable)) for ln in lines)
    return n * pt * 1.2 / 72 + 2 * CODE_BOX_PAD_IN


def fill_with_code_boxes(slide, shape, items, min_pt, bullets, no_bullets):
    """Bullets stay in the placeholder; each `code: ..., box: true` block becomes its own text box (light fill, thin
    border, Courier New, no bullets) under them, sized to its lines. With no bullets the placeholder is removed."""
    rest = [it for it in items if not it.get("box")]
    groups = {}
    for it in items:
        if it.get("box"):
            groups.setdefault(it["block"], []).append(it["text"])
    blocks = list(groups.values())
    width_in, height_in = shape.width / EMU_IN, shape.height / EMU_IN
    pt = round(level_size_pt(slide, shape, 0) * 0.8)
    floor = max(min_pt, 14)

    def total(pt_):
        return sum(
            code_box_height_in(b, pt_, width_in) for b in blocks
        ) + CODE_BOX_GAP_IN * (len(blocks) - 1)

    while total(pt) > height_in and pt > floor:
        pt -= 1
    code_h = total(pt)
    if code_h > height_in:
        warn(
            f"code box too tall at the minimum size ({floor}pt); split the slide: {blocks[0][0][:40]!r}"
        )
    top, left, width = shape.top, shape.left, shape.width
    used_in = 0.0
    if rest:
        # an inheriting placeholder needs all four values set, or python-pptx zeroes the others
        shape.left, shape.top, shape.width = left, top, width
        shape.height = Inches(max(height_in - code_h - CODE_BOX_GAP_IN, 0.5))
        need_in = fill_items(slide, shape, rest, min_pt, bullets, no_bullets)
        used_in = min(need_in, shape.height / EMU_IN) + CODE_BOX_GAP_IN
    else:
        shape._element.getparent().remove(shape._element)
    y = top + Inches(used_in)
    for b in blocks:
        h = Inches(code_box_height_in(b, pt, width_in))
        box = slide.shapes.add_textbox(left, y, width, h)
        box.name = "Code block"
        box.fill.solid()
        box.fill.fore_color.rgb = RGBColor.from_string(CODE_BOX_FILL)
        box.line.color.rgb = RGBColor.from_string(CODE_BOX_LINE)
        box.line.width = Pt(0.75)
        tf = box.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.TOP
        pad = Inches(CODE_BOX_PAD_IN)
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = pad
        for i, ln in enumerate(b):
            par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            add_runs(par, ln, {"code": True}, pt)
            par.font.size = Pt(pt)
            par.space_before = Pt(0)
        y += h + Inches(CODE_BOX_GAP_IN)


def fill_items(slide, shape, items, min_pt, bullets=True, no_bullets=False):
    tf = shape.text_frame
    tf.clear()
    base = [level_size_pt(slide, shape, it["level"]) for it in items]
    base = [round(sz * 0.8) if it.get("code") else sz for it, sz in zip(items, base)]
    title = is_title(shape)
    height = shape.height / EMU_IN
    width = shape.width / EMU_IN

    def size_at(sz, scale):
        return sz if scale >= 1 else max(min_pt, round(sz * scale))

    def code_factor(it):
        if it.get("code"):
            return 0.6
        txt = it["text"]
        ticks = sum(len(m) for m in re.findall(r"`([^`]*)`", txt))
        plain = len(re.sub(r"\*+|`", "", txt)) or 1
        return mixed_char_factor(min(1.0, ticks / plain), bool(it.get("bold")))

    def l0_pt(scale):
        lvl0 = [
            sz for it, sz in zip(items, base) if it["level"] == 0 and not it.get("code")
        ]
        return size_at(lvl0[0], scale) if lvl0 else None

    def est(scale):
        paras = [
            (
                re.sub(r"\*+|`", "", it["text"]) if not it.get("code") else it["text"],
                size_at(sz, scale),
                title or bool(it.get("bold")),
                0 if title else 0.25 + 0.5 * it["level"],
                0.6 if it.get("code") else code_factor(it),
                (6 if it.get("first") else 0)
                if it.get("code")
                else (10 if it["level"] == 0 else 5),  # template spcBef per level
                None if it.get("code") or it["level"] == 0 else l0_pt(scale),
            )
            for it, sz in zip(items, base)
        ]
        return estimate_height_in(paras, width, base[0] if base else 18)

    scale = 1.0
    while est(scale) > height and scale > 0.5 and max(base) * scale > min_pt:
        scale = round(scale - 0.05, 2)
    fitted = est(scale) <= height
    lead = items[0]["text"][:40] if items else ""
    if scale < 1:
        if fitted:
            warn(f"slide text shrunk to {round(scale * 100)}% to fit: {lead!r}")
        else:
            warn(
                f"text still too long at minimum size ({min_pt}pt); split the slide: {lead!r}"
            )
    elif not fitted:
        warn(f"text may overflow: {lead!r}")
    for i, (it, sz) in enumerate(zip(items, base)):
        par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        par.level = min(int(it["level"]), 4)
        explicit = size_at(sz, scale) if (scale < 1 or it.get("code")) else None
        add_runs(par, it["text"], it, explicit)
        if (
            explicit
        ):  # line height and bullet follow the shrunk size, not the template's
            par.font.size = Pt(explicit)
        if it.get("code"):
            no_bullet(par, indent_emu=228600 + 457200 * it["level"])
            par.space_before = Pt(6 if it.get("first") else 0)
        elif it.get("bullet") is False or (
            no_bullets and not title and it["level"] == 0
        ):
            no_bullet(par, it["level"], 0 if it["level"] == 0 else None)
        elif (
            bullets
            and not title
            and it["level"] == 0
            and not level_has_bullet(slide, shape, 0)
        ):
            force_bullet(par)
    return est(scale)  # height in inches the text needs


# ---------- graphics placed into a box ----------


def resolve_path(p):
    path = Path(p).expanduser()
    if not path.is_absolute():
        for base in (SPEC_DIR, Path.cwd()):
            if (base / path).exists():
                return base / path
    return path


# ---------- Mermaid diagrams ----------

HERE = Path(__file__).resolve().parent
MERMAID_EXT = (".mmd", ".mermaid")
MERMAID_SCALE = 2  # device scale the `diagram` command renders at


def _mermaid_font_px():
    try:
        cfg = json.loads((HERE / "mermaid-bnl.json").read_text(encoding="utf-8"))
        return float(str(cfg["themeVariables"]["fontSize"]).rstrip("px"))
    except Exception:  # noqa: BLE001 - any unreadable config falls back to the default
        return 22.0


def render_mermaid(src, number, has_text):
    """Render a .mmd file to a PNG next to it (when missing or stale); returns the PNG path."""
    png = src.with_suffix(".png")
    cfg = HERE / "mermaid-bnl.json"
    newest = max(src.stat().st_mtime, cfg.stat().st_mtime)
    if not png.exists() or png.stat().st_mtime < newest:
        err(f"slide {number}: rendering {src.name} with Mermaid ...")
        r = subprocess.run(
            [str(HERE / "bnl-pptx"), "diagram", str(src), str(png)],
            capture_output=True,
            check=False,
            text=True,
        )
        if r.returncode != 0 or not png.exists():
            fail(
                f"slide {number}: Mermaid failed for {src.name}:\n{(r.stderr or r.stdout).strip()[-800:]}"
            )
    with Image.open(png) as im:
        w_px, h_px = im.size
    aspect = w_px / h_px
    if has_text:
        shown = min(min(max(aspect * 4.76, 0.30 * 12.08), 0.50 * 12.08), aspect * 4.76)
    else:
        shown = min(12.08, aspect * 4.6)
    pt = _mermaid_font_px() * MERMAID_SCALE / w_px * shown * 72
    if pt < 14:
        warn(
            f"slide {number}: diagram text will be about {pt:.0f}pt at this size; use fewer or shorter "
            "nodes, `flowchart TB` next to text, or give the diagram its own full-width slide"
        )
    return png


def expand_mermaid(spec, spec_path):
    """Turn `mermaid:` sources and `image: x.mmd` paths into rendered PNG images."""
    out = []
    media = spec_path.resolve().parent / f"{spec_path.stem}-media"
    for n, slide in enumerate(spec["slides"], 1):
        s = dict(slide)

        def is_mmd(v):
            return isinstance(v, str) and v.lower().endswith(MERMAID_EXT)

        text_keys = [
            k for k in ("body", "left") if s.get(k) and not is_graphic(s.get(k))
        ]
        has_text = bool(text_keys)
        if "mermaid" in s:
            media.mkdir(parents=True, exist_ok=True)
            src = media / f"diagram-{n:02d}.mmd"
            body = str(s.pop("mermaid")).strip() + "\n"
            if not src.exists() or src.read_text(encoding="utf-8") != body:
                src.write_text(body, encoding="utf-8")
            png = render_mermaid(src, n, has_text)
            s["image"] = str(png.relative_to(spec_path.resolve().parent))
        elif is_mmd(s.get("image")):
            s["image"] = str(render_mermaid(resolve_path(s["image"]), n, has_text))
        for key in ("body", "left", "right"):
            v = s.get(key)
            if isinstance(v, dict) and is_mmd(v.get("image")):
                s[key] = {
                    **v,
                    "image": str(render_mermaid(resolve_path(v["image"]), n, has_text)),
                }
        out.append(s)
    return {**spec, "slides": out}


def image_aspect(spec):
    """width/height of an image spec, or None if it cannot be read."""
    try:
        with Image.open(resolve_path(spec["image"])) as im:
            return im.width / im.height
    except Exception:  # noqa: BLE001 - any unreadable image means "no aspect"
        return None


def plan_split(by_idx, spec, graphic, number):
    """Text left, picture right: size the two columns to suit the picture.

    The picture's share of the content width follows its aspect ratio (clamped to
    30-50%) unless the slide gives `split:`. Resizes the text placeholder and
    returns the picture box (left, top, width, height), or None to keep the
    template's equal halves.
    """
    left_ph, right_ph, title_ph = by_idx.get(1), by_idx.get(2), by_idx.get(0)
    if left_ph is None or right_ph is None:
        return None
    span_l = left_ph.left
    span_r = (
        (title_ph.left + title_ph.width)
        if title_ph is not None
        else right_ph.left + right_ph.width
    )
    total = span_r - span_l
    gap = right_ph.left - (left_ph.left + left_ph.width)
    top, height = right_ph.top, right_ph.height
    split = spec.get("split")
    if split is not None:
        share = float(split)
        if not 0.1 <= share <= 0.9:
            fail(f"slide {number}: split must be between 0.1 and 0.9, got {split}")
        pw = int(total * share)
    elif "image" in graphic:
        aspect = image_aspect(graphic)
        if aspect is None:
            return None
        pw = int(min(max(aspect * height, 0.30 * total), 0.50 * total))
    else:
        return None
    box_left = span_r - pw
    left_ph.left, left_ph.top = span_l, top
    left_ph.width, left_ph.height = box_left - gap - span_l, height
    return box_left, top, pw, height


def plan_above(by_idx, spec, graphic, number):
    """Picture above the text, full width (a very wide screenshot or timeline).

    The picture takes the full content width at its natural height (at most 55% of the
    content height); the text placeholder shrinks to the space below it. Returns the
    picture box (left, top, width, height).
    """
    left_ph, right_ph, title_ph = by_idx.get(1), by_idx.get(2), by_idx.get(0)
    if left_ph is None or right_ph is None:
        return None
    if "image" not in graphic or isinstance(graphic.get("image"), list):
        fail(f"slide {number}: image_position: above needs a single image")
    aspect = image_aspect(graphic)
    span_l = left_ph.left
    span_r = (
        (title_ph.left + title_ph.width)
        if title_ph is not None
        else right_ph.left + right_ph.width
    )
    total = span_r - span_l
    top, height = left_ph.top, right_ph.height
    gap = Inches(0.12)
    pic_h = int(min(total / aspect, 0.55 * height)) if aspect else int(0.4 * height)
    left_ph.left, left_ph.top = span_l, top + pic_h + gap
    left_ph.width, left_ph.height = total, height - pic_h - gap
    return span_l, top, total, pic_h


def box_of(shape):
    return shape.left, shape.top, shape.width, shape.height


def set_alt(shape_el, alt, what):
    if not alt:
        warn(f"{what} has no alt text (add 'alt:')")
        return
    shape_el.xpath(".//p:cNvPr")[0].set("descr", alt)


def add_image(slide, box, spec):
    spec = spec if isinstance(spec, dict) else {"image": spec}
    path = resolve_path(spec["image"])
    if not path.exists():
        fail(f"image not found: {path}")
    if path.suffix.lower() == ".svg":
        fail(
            f"SVG is not supported by PowerPoint via python-pptx; convert {path.name} to PNG first"
        )
    left, top, w, h = box
    caption = spec.get("caption")
    gap = Inches(0.08)
    cap_h = caption_height(caption, w) + gap if caption else 0
    with Image.open(path) as im:
        iw, ih = im.size
    k = min(w / iw, (h - cap_h) / ih)
    pw, ph = int(iw * k), int(ih * k)
    x = left + {"left": 0, "right": w - pw}.get(spec.get("halign"), (w - pw) // 2)
    valign = "top" if caption else spec.get("valign")
    y = top + {"top": 0, "bottom": h - ph}.get(valign, (h - ph) // 2)
    pic = slide.shapes.add_picture(str(path), x, y, pw, ph)
    set_alt(pic._element, spec.get("alt"), f"image {path.name}")
    if caption:
        add_caption(slide, (x, y + ph + gap, pw, cap_h - gap), caption)
    return pic


CAPTION_PT = 14
TABLE_CAPTION_PT = 14


def caption_height(text, width_emu, pt=CAPTION_PT):
    """Estimated height of a centred caption of `text` in a box `width_emu` wide."""
    plain = re.sub(r"[*`]", "", str(text))
    cpl = max(10, int((width_emu / EMU_IN) * 72 / (pt * 0.52)))
    lines = max(1, -(-len(plain) // cpl))
    return Inches(0.24 * lines + 0.12)


def add_caption(slide, box, text, pt=CAPTION_PT):
    """Caption under a picture: inline markup, template font and colour, centred."""
    left, top, w, h = box
    tb = slide.shapes.add_textbox(left, top, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    par = tf.paragraphs[0]
    par.alignment = PP_ALIGN.CENTER
    add_runs(par, str(text), {}, size=pt)
    return tb


def add_images(slide, box, spec):
    """Two or three pictures of equal size, side by side or stacked.

    Stacked one above the other at the same width by default (house style).
    `arrange: row` puts them side by side at the same height; use it only when the
    user asks for it.
    """
    pics = spec["images"]
    ars = []
    for pic in pics:
        path = resolve_path(pic["image"])
        if not path.exists():
            fail(f"image not found: {path}")
        with Image.open(path) as im:
            ars.append(im.width / im.height)
    left, top, w, h = box
    gap = Inches(0.15)
    n = len(pics)
    # side by side: common height; stacked: common width
    h_row = min(h, (w - gap * (n - 1)) / sum(ars))
    w_col = min(w, (h - gap * (n - 1)) / sum(1 / a for a in ars))
    mode = spec.get("arrange", "auto")
    if mode == "auto":
        mode = "column"  # house style: pictures go one above the other; row only when asked for
    if mode == "row":
        total = sum(a * h_row for a in ars) + gap * (n - 1)
        x = left + (w - total) / 2
        y = top + (h - h_row) / 2
        for pic, a in zip(pics, ars):
            add_image(slide, (int(x), int(y), int(a * h_row), int(h_row)), pic)
            x += a * h_row + gap
    else:
        total = sum(w_col / a for a in ars) + gap * (n - 1)
        x = left + (w - w_col) / 2
        y = top + (h - total) / 2
        for pic, a in zip(pics, ars):
            add_image(slide, (int(x), int(y), int(w_col), int(w_col / a)), pic)
            y += w_col / a + gap


TABLE_HIGHLIGHT_FILL = "accent3"  # the palette's lime: a fill only, text stays dark


def _table_metrics(spec, w):
    """Font size, row height, caption height and the height the table needs."""
    rows = spec["rows"]
    nr = len(rows)
    size = 16 if nr <= 6 else 14 if nr <= 9 else 12
    row_h = Inches(0.5 if size == 16 else 0.42 if size == 14 else 0.36)
    caption = spec.get("caption")
    gap = Inches(0.08)
    cap_h = caption_height(caption, w, TABLE_CAPTION_PT) + gap if caption else 0
    return size, row_h, gap, cap_h, row_h * nr + cap_h


def add_tables(slide, box, specs):
    """Several tables stacked in one box (`table: {tables: [...]}`); each has its own caption and options."""
    left, top, w, h = box
    between = Inches(0.2)
    y = top
    first = None
    for spec in specs:
        spec = spec if isinstance(spec, dict) else {"rows": spec}
        need = _table_metrics(spec, w)[4]
        gf = add_table(slide, (left, y, w, need), spec)
        first = first or gf
        y += need + between
    if y - between > top + h:
        warn(
            "stacked tables are taller than the slide body; shorten the tables or captions"
        )
    return first


def add_table(slide, box, spec):
    """Rows are strings (inline **bold**/*italic* markup works). Options: col_widths, caption, alt and
    highlight_rows: [n, ...] (row 0 is the header), which fills those rows with the lime accent and sets them bold."""
    spec = spec if isinstance(spec, dict) else {"rows": spec}
    if "tables" in spec:
        return add_tables(slide, box, spec["tables"])
    rows = spec["rows"]
    widths = spec.get("col_widths")
    left, top, w, h = box
    nr, nc = len(rows), max(len(r) for r in rows)
    size, row_h, gap, cap_h, _ = _table_metrics(spec, w)
    caption = spec.get("caption")
    highlight = set(spec.get("highlight_rows") or [])
    tbl_h = min(h - cap_h, row_h * nr)
    gf = slide.shapes.add_table(nr, nc, left, top, w, tbl_h)
    tbl = gf.table
    if widths:
        tot = sum(widths)
        for c, wd in enumerate(widths):
            tbl.columns[c].width = int(w * wd / tot)
    for r, row in enumerate(rows):
        tbl.rows[r].height = row_h
        for c in range(nc):
            cell = tbl.cell(r, c)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            if r == 0:
                fill = "accent1"
            elif r in highlight:
                fill = TABLE_HIGHLIGHT_FILL
            else:
                fill = "white" if r % 2 else "tint"
            cell.fill.fore_color.rgb = color_rgb(fill)
            tf = cell.text_frame
            tf.clear()
            val = row[c] if c < len(row) else ""
            text = "" if val is None else str(val)
            par = tf.paragraphs[0]
            item = {
                "bold": r == 0 or r in highlight,
                "color": "white" if r == 0 else "text",
            }
            add_runs(par, text, item, size=size)
            if r > 0 and isinstance(val, (int, float)):
                par.alignment = PP_ALIGN.RIGHT
    if caption:
        add_caption(
            slide,
            (left, top + row_h * nr + gap, w, cap_h - gap),
            caption,
            TABLE_CAPTION_PT,
        )
    if spec.get("alt"):
        set_alt(gf._element, spec["alt"], "table")
    return gf


CHART_TYPES = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "stacked-column": XL_CHART_TYPE.COLUMN_STACKED,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "pie": XL_CHART_TYPE.PIE,
    "scatter": XL_CHART_TYPE.XY_SCATTER,
}


def add_chart(slide, box, spec):
    kind = spec.get("type", "column")
    if kind not in CHART_TYPES:
        fail(f"chart type {kind!r} not in {sorted(CHART_TYPES)}")
    series = spec["series"]
    if isinstance(series, dict):
        series = [
            {"name": k, **({"points": v} if kind == "scatter" else {"values": v})}
            for k, v in series.items()
        ]
    if kind == "scatter":
        data = XyChartData()
        for s in series:
            xy_series = data.add_series(s["name"])
            for x, y in s["points"]:
                xy_series.add_data_point(x, y)
    else:
        data = CategoryChartData()
        data.categories = spec["categories"]
        for s in series:
            data.add_series(s["name"], s["values"])
    gf = slide.shapes.add_chart(CHART_TYPES[kind], *box, data)
    ch = gf.chart
    ch.font.size = Pt(14)
    ch.font.name = "Arial"
    ch.font.color.rgb = color_rgb("text")
    ch.has_title = bool(spec.get("title"))
    if ch.has_title:
        ch.chart_title.text_frame.text = spec["title"]
        f = ch.chart_title.text_frame.paragraphs[0].runs[0].font
        f.size, f.bold = Pt(16), True
    ch.has_legend = spec.get("legend", len(series) > 1 or kind == "pie")
    if ch.has_legend:
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
    plot = ch.plots[0]
    for i, s in enumerate(plot.series):
        col = color_rgb(CHART_SERIES[i % len(CHART_SERIES)])
        if kind == "pie":
            for j in range(len(spec["categories"])):
                pt = s.points[j]
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = color_rgb(
                    CHART_SERIES[j % len(CHART_SERIES)]
                )
        elif kind in ("line", "scatter"):
            s.marker.format.fill.solid()
            s.marker.format.fill.fore_color.rgb = col
            s.marker.format.line.color.rgb = col
            if kind == "line":
                s.format.line.color.rgb = col
                s.format.line.width = Pt(2.5)
                s.smooth = False
            else:
                s.format.line.fill.background()
        else:
            s.format.fill.solid()
            s.format.fill.fore_color.rgb = col
    if spec.get("labels") or kind == "pie":
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(14)
        if spec.get("number_format"):
            plot.data_labels.number_format = spec["number_format"]
            plot.data_labels.number_format_is_linked = False
    if kind != "pie":
        va, ca = ch.value_axis, ch.category_axis
        va.major_gridlines.format.line.color.rgb = RGBColor.from_string("EAEAEA")
        va.format.line.fill.background()
        for ax, key in ((ca, "x_title"), (va, "y_title")):
            if spec.get(key):
                ax.has_title = True
                ax.axis_title.text_frame.text = spec[key]
                ax.axis_title.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
    set_alt(gf._element, spec.get("alt") or spec.get("title"), "chart")
    return gf


def place_graphic(slide, box, value, what):
    if not isinstance(value, dict):
        fail(f"{what}: expected a mapping with image/table/chart, got {value!r}")
    if "images" in value:
        return add_images(slide, box, value)
    if "image" in value:
        return add_image(slide, box, value)
    if "table" in value:
        t = value["table"]
        return add_table(
            slide,
            box,
            t if isinstance(t, dict) else {"rows": t, "alt": value.get("alt")},
        )
    if "chart" in value:
        return add_chart(
            slide,
            box,
            {**value["chart"], "alt": value["chart"].get("alt") or value.get("alt")},
        )
    fail(
        f"{what}: mapping must have one of image/table/chart (or text/bold keys for text)"
    )


def is_graphic(v):
    return isinstance(v, dict) and any(
        k in v for k in ("image", "images", "table", "chart")
    )


ARRANGEMENTS = ("auto", "row", "column")


def picture_group(value, alt, arrange, what):
    """`image: [a, b]` (strings or {image, alt} mappings, plus optional alt list) -> {"images": [...]}."""
    items = list(value)
    if not 2 <= len(items) <= 3:
        fail(f"{what}: image list needs 2 or 3 pictures, got {len(items)}")
    alts = alt if isinstance(alt, list) else [None] * len(items)
    if len(alts) != len(items):
        fail(f"{what}: give one alt per picture ({len(items)}), got {len(alts)}")
    pics = []
    for it, a in zip(items, alts):
        d = dict(it) if isinstance(it, dict) else {"image": it}
        if a and not d.get("alt"):
            d["alt"] = a
        if "image" not in d:
            fail(f"{what}: each picture needs an image path")
        pics.append(d)
    arrange = arrange or "auto"
    if arrange not in ARRANGEMENTS:
        fail(f"{what}: arrange must be one of {ARRANGEMENTS}, got {arrange!r}")
    return {"images": pics, "arrange": arrange}


# ---------- slide assembly ----------


def add_slide_number(slide, number):
    sid = slide.shapes._next_shape_id
    for lph in slide.slide_layout.placeholders:
        if lph.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER:
            xml = (
                '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f'<p:nvSpPr><p:cNvPr id="{sid}" name="Slide Number Placeholder {sid}"/>'
                '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr>'
                f'<p:ph type="sldNum" sz="quarter" idx="{lph.placeholder_format.idx}"/></p:nvPr></p:nvSpPr><p:spPr/>'
                "<p:txBody><a:bodyPr/><a:lstStyle/><a:p>"
                '<a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" type="slidenum"><a:rPr lang="en-US"/>'
                f'<a:t>{number}</a:t></a:fld><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>'
            )
            slide.shapes._spTree.append(parse_xml(xml))
            return


def free_area(prs):
    for lay in prs.slide_layouts:
        if lay.name == "Title and Content":
            for ph in lay.placeholders:
                if ph.placeholder_format.idx == 1:
                    return box_of(ph)
    return Inches(0.62), Inches(2.0), prs.slide_width - Inches(1.24), Inches(4.6)


def normalize(spec, number):
    """Text left / graphic right: turn content+graphic into two-content, and swap reversed two-content."""
    spec = dict(spec)
    exact = LAYOUT_ALIASES.get(spec.get("layout"), spec.get("layout"))
    arrange = spec.pop("arrange", None)
    image_caption = spec.pop("image_caption", None)
    if image_caption and isinstance(spec.get("image"), list):
        fail(
            f"slide {number}: image_caption works with a single image, not a picture list"
        )
    if isinstance(spec.get("image"), list):
        spec["image"] = picture_group(
            spec["image"], spec.pop("alt", None), arrange, f"slide {number}"
        )
        if exact == "Title and Content":
            group = spec.pop("image")
            spec["body"] = group if spec.get("body") is None else spec["body"]
            if spec["body"] is not group:
                spec["layout"] = "two-content"
                spec["left"], spec["right"] = spec.pop("body"), group
            exact = LAYOUT_ALIASES.get(spec.get("layout"), spec.get("layout"))
    for key in ("body", "left", "right"):
        v = spec.get(key)
        if isinstance(v, dict) and isinstance(v.get("image"), list):
            spec[key] = picture_group(
                v["image"],
                v.get("alt"),
                v.get("arrange", arrange),
                f"slide {number} {key}",
            )
    if exact == "Title and Content" and "images" not in (spec.get("body") or {}):
        keys = [k for k in GRAPHIC_KEYS if k in spec]
        if len(keys) > 1:
            fail(f"slide {number}: give only one of image/chart/table, got {keys}")
        if keys:
            k = keys[0]
            val, alt = spec.pop(k), spec.pop("alt", None)
            if k == "image" and isinstance(val, dict):
                graphic = {"alt": alt, **val} if alt else dict(val)
            else:
                graphic = {k: val, "alt": alt}
            if image_caption:
                if k != "image":
                    fail(f"slide {number}: image_caption needs an image")
                graphic["caption"] = image_caption
            if spec.get("body") is None:
                spec["body"] = graphic
            elif is_graphic(spec["body"]):
                fail(f"slide {number}: body is already a graphic; do not also give {k}")
            else:
                spec["layout"] = "two-content"
                spec["left"], spec["right"] = spec.pop("body"), graphic
    elif exact == "Two Content":
        left, right = spec.get("left"), spec.get("right")
        if is_graphic(left) and right is not None and not is_graphic(right):
            spec["left"], spec["right"] = right, left
            warn(
                f"slide {number}: graphic was on the left; swapped so text is left and the graphic is right"
            )
    return spec


def build_slide(prs, spec, number, numbers, allow_extra=False):
    name = spec.get("layout")
    if not name:
        fail(f"slide {number}: missing 'layout'")
    spec = normalize(spec, number)
    name = spec["layout"]
    exact = LAYOUT_ALIASES.get(name, name)
    if exact not in MAIN_LAYOUTS and not allow_extra:
        main = sorted(a for a, n in LAYOUT_ALIASES.items() if n in MAIN_LAYOUTS)
        fail(
            f"slide {number}: layout {name!r} is not a main template layout. Use one of {main} "
            "(put a chart/table/image in the body of 'content', or next to text with image:/chart:/table:), "
            "or set allow_extra_layouts: true in the spec."
        )
    layout = next((lay for lay in prs.slide_layouts if lay.name == exact), None)
    if layout is None:
        fail(
            f"slide {number}: unknown layout {name!r}. Use one of {sorted(LAYOUT_ALIASES)}"
        )
    fields = FIELDS.get(exact, {})
    allowed = (
        set(fields) | COMMON_KEYS | ({"body"} if exact in FREE_AREA_LAYOUTS else set())
    )
    if exact == "Title and Content":
        allowed |= set(GRAPHIC_KEYS) | {"alt"}
    extra = set(spec) - allowed
    if extra:
        fail(
            f"slide {number} ({name}): unknown keys {sorted(extra)}; allowed: {sorted(allowed)}"
        )
    slide = prs.slides.add_slide(layout)
    by_idx = {p.placeholder_format.idx: p for p in slide.placeholders}

    graphic_box = None
    above = spec.get("image_position") == "above"
    if spec.get("image_position") not in (None, "above", "right"):
        fail(
            f"slide {number}: image_position must be 'above' or 'right', got {spec.get('image_position')!r}"
        )
    if exact == "Two Content" and is_graphic(spec.get("right")):
        if above:
            graphic_box = plan_above(by_idx, spec, spec["right"], number)
        else:
            graphic_box = plan_split(by_idx, spec, spec["right"], number)

    badge, badge_box = spec.get("badge"), None
    if badge:  # small picture (logo, icon) at the right end of the title row
        badge = badge if isinstance(badge, dict) else {"image": badge}
        title_ph = by_idx.get(0)
        if title_ph is None:
            warn(f"slide {number}: badge ignored (layout {name!r} has no title)")
        else:
            size, gap = Inches(float(badge.get("size", 1.1))), Inches(0.15)
            bw = (
                Inches(float(badge["width"])) if badge.get("width") else size
            )  # wider than tall
            left, top, width, height = box_of(title_ph)
            title_ph.left, title_ph.top = left, top
            title_ph.width, title_ph.height = width - bw - gap, height
            badge_box = (left + width - bw, top + (height - size) // 2, bw, size)

    for key, idx in fields.items():
        value = spec.get(key)
        ph = by_idx.get(idx)
        if ph is None:
            continue
        if value is None:
            if key == "title":
                warn(f"slide {number} ({name}): no title")
            ph._element.getparent().remove(
                ph._element
            )  # drop unused placeholder; no prompt text left behind
            continue
        if ph.placeholder_format.type == PP_PLACEHOLDER.PICTURE:
            spec_i = value if isinstance(value, dict) else {"image": value}
            pic = ph.insert_picture(str(resolve_path(spec_i["image"])))
            set_alt(pic._element, spec_i.get("alt"), f"slide {number} image")
        elif is_graphic(value):
            box = box_of(ph)
            if key == "right" and graphic_box is not None:
                box = graphic_box
                value = {
                    **value,
                    "halign": "center" if above else "right",
                    "valign": "middle"
                    if spec.get("image_align") == "middle"
                    else "top",
                }
            ph._element.getparent().remove(ph._element)
            place_graphic(slide, box, value, f"slide {number} {key}")
        else:
            floor = 28 if key == "title" else 14
            plain = key in (
                "title",
                "presenters",
                "date",
                "subtitle",
                "caption",
                "left_heading",
                "right_heading",
            )
            fill_text(
                slide,
                ph,
                value,
                32
                if key == "title" and exact.startswith(("Title Slide", "1_"))
                else floor,
                bullets=spec.get("bullets", True) and not plain,
                no_bullets=spec.get("bullets") is False and not plain,
            )

    if badge_box is not None:
        add_image(slide, badge_box, badge)
    if exact in FREE_AREA_LAYOUTS and spec.get("body") is not None:
        if not is_graphic(spec["body"]):
            fail(
                f"slide {number} ({name}): body must be an image/table/chart mapping on this layout"
            )
        place_graphic(slide, free_area(prs), spec["body"], f"slide {number} body")
    if numbers:
        add_slide_number(slide, number)
    if spec.get("notes"):
        slide.notes_slide.notes_text_frame.text = str(spec["notes"])
    return slide


def drop_example_slides(prs):
    lst = prs.slides._sldIdLst
    for sld in list(lst):
        prs.part.drop_rel(sld.rId)
        lst.remove(sld)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("output")
    ap.add_argument(
        "--template", help="widescreen | standard | path (overrides the spec)"
    )
    a = ap.parse_args()
    global SPEC_DIR
    SPEC_DIR = Path(a.spec).resolve().parent
    text = Path(a.spec).read_text(encoding="utf-8")
    spec = json.loads(text) if a.spec.endswith(".json") else yaml.safe_load(text)
    if not isinstance(spec, dict) or not spec.get("slides"):
        fail("spec must be a mapping with a non-empty 'slides' list")
    spec = expand_mermaid(spec, Path(a.spec))
    prs = Presentation(
        str(resolve_template(a.template or spec.get("template", "widescreen")))
    )
    drop_example_slides(prs)
    numbers = spec.get("slide_numbers", True)
    extra = bool(spec.get("allow_extra_layouts", False))
    for i, s in enumerate(spec["slides"], 1):
        build_slide(prs, s, i, numbers, extra)
    cp = prs.core_properties
    cp.title = spec.get("title", "") or ""
    cp.author = spec.get("author", "") or ""
    cp.subject = cp.keywords = cp.comments = cp.last_modified_by = ""
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    print(f"wrote {out} ({len(spec['slides'])} slides, {len(WARNINGS)} warnings)")


if __name__ == "__main__":
    main()
