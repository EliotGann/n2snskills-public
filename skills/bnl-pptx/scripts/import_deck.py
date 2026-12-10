"""Import an existing .pptx into a bnl-pptx deck spec (YAML), ready to `build`.

Titles, body text (with indent levels, bold, italic, monospace), tables, charts,
pictures and speaker notes are carried over. Anything that cannot be expressed in
the deck format is reported as a `# TODO:` comment in the YAML and on screen.

usage: import_deck.py old.pptx out.yaml [--slides 3,7-9] [--append-to deck.yaml]
                      [--snapshot 4,6] [--keep-originals] [--max-px 2000] [--arrange auto|original]
"""

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from _common import err, temp_beside
from PIL import Image
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.shapes.picture import Picture

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
TITLE_T = {
    PP_PLACEHOLDER.TITLE,
    PP_PLACEHOLDER.CENTER_TITLE,
    PP_PLACEHOLDER.VERTICAL_TITLE,
}
SKIP_T = {
    PP_PLACEHOLDER.DATE,
    PP_PLACEHOLDER.FOOTER,
    PP_PLACEHOLDER.SLIDE_NUMBER,
    PP_PLACEHOLDER.HEADER,
}
CHART_KINDS = {
    XL_CHART_TYPE.COLUMN_CLUSTERED: "column",
    XL_CHART_TYPE.COLUMN_STACKED: "stacked-column",
    XL_CHART_TYPE.BAR_CLUSTERED: "bar",
    XL_CHART_TYPE.LINE: "line",
    XL_CHART_TYPE.LINE_MARKERS: "line",
    XL_CHART_TYPE.PIE: "pie",
    XL_CHART_TYPE.XY_SCATTER: "scatter",
    XL_CHART_TYPE.XY_SCATTER_LINES: "scatter",
    XL_CHART_TYPE.XY_SCATTER_LINES_NO_MARKERS: "scatter",
    XL_CHART_TYPE.XY_SCATTER_SMOOTH: "scatter",
    XL_CHART_TYPE.XY_SCATTER_SMOOTH_NO_MARKERS: "scatter",
}
MONO = re.compile(r"courier|consolas|menlo|monaco|mono\b|lucida console", re.IGNORECASE)
TODOS = []  # (slide number, message)


def todo(num, msg):
    TODOS.append((num, msg))
    return f"TODO: {msg}"


# ---------- geometry ----------


def child_transform(group, parent):
    """Compose a group's child->slide coordinate map onto its parent's map."""
    ax, bx, ay, by = parent
    off = group._element.xpath("./p:grpSpPr/a:xfrm/a:off")
    ext = group._element.xpath("./p:grpSpPr/a:xfrm/a:ext")
    choff = group._element.xpath("./p:grpSpPr/a:xfrm/a:chOff")
    chext = group._element.xpath("./p:grpSpPr/a:xfrm/a:chExt")
    if not (off and ext and choff and chext):
        return parent
    ox, oy = int(off[0].get("x")), int(off[0].get("y"))
    cx, cy = int(ext[0].get("cx")), int(ext[0].get("cy"))
    cox, coy = int(choff[0].get("x")), int(choff[0].get("y"))
    ccx, ccy = int(chext[0].get("cx")) or 1, int(chext[0].get("cy")) or 1
    sx, sy = cx / ccx, cy / ccy
    return (ax * sx, ax * (ox - cox * sx) + bx, ay * sy, ay * (oy - coy * sy) + by)


def rotated_box(box, sh):
    """Visual bounding box of a shape rotated about its centre (90/270 swap width/height)."""
    rot = (getattr(sh, "rotation", 0) or 0) % 180
    if 45 < rot < 135:
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        w, h = box[2] - box[0], box[3] - box[1]
        return (cx - h / 2, cy - w / 2, cx + h / 2, cy + w / 2)
    return box


def abs_box(sh, xf):
    ax, bx, ay, by = xf
    try:
        left, top, w, h = sh.left or 0, sh.top or 0, sh.width or 0, sh.height or 0
    except (AttributeError, ValueError):
        left = top = w = h = 0
    return (
        ax * left + bx,
        ay * top + by,
        ax * (left + w) + bx,
        ay * (top + h) + by,
    )


# ---------- text ----------


def wrap(text, bold, italic, mono):
    core = text.strip()
    if not core:
        return text
    lead, trail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()) :]
    if mono:
        core = "`" + core.replace("`", "'") + "`"
    else:
        core = core.replace("`", "'").replace("*", "`*`")
        if bold and italic:
            core = f"***{core}***"
        elif bold:
            core = f"**{core}**"
        elif italic:
            core = f"*{core}*"
    return lead + core + trail


def para_markup(p_el, plain_bold=False):
    """One a:p element -> text with **bold**, *italic* and `code` markup.

    plain_bold leaves bold out (a table header is always bold in the new deck).
    """
    segs = []
    for ch in p_el:
        tag = ch.tag.rsplit("}", 1)[-1]
        if tag == "br":
            segs.append((" ", False, False, False))
            continue
        if tag not in ("r", "fld"):
            continue
        t = "".join(x.text or "" for x in ch.findall(f"{{{A}}}t"))
        if not t:
            continue
        rpr = ch.find(f"{{{A}}}rPr")
        bold = italic = mono = False
        if rpr is not None:
            bold = rpr.get("b") in ("1", "true") and not plain_bold
            italic = rpr.get("i") in ("1", "true")
            latin = rpr.find(f"{{{A}}}latin")
            mono = latin is not None and bool(MONO.search(latin.get("typeface", "")))
        segs.append((t, bold, italic, mono))
    merged = []
    for t, b, i, m in segs:
        if merged and merged[-1][1:] == (b, i, m):
            merged[-1] = (merged[-1][0] + t, b, i, m)
        else:
            merged.append((t, b, i, m))
    markup = "".join(wrap(*s) for s in merged)
    # collapse whitespace outside code spans only: spacing inside a code run is literal
    parts = re.split(r"(`[^`]*`)", markup)
    return "".join(
        part if i % 2 else re.sub(r"\s+", " ", part) for i, part in enumerate(parts)
    ).strip()


def text_paras(shape):
    """-> list of (level, markup, has_buNone) for non-empty paragraphs."""
    out = []
    for p in shape.text_frame._txBody.findall(f"{{{A}}}p"):
        text = para_markup(p)
        if not text:
            continue
        ppr = p.find(f"{{{A}}}pPr")
        lvl = int(ppr.get("lvl", "0")) if ppr is not None else 0
        nobu = ppr is not None and ppr.find(f"{{{A}}}buNone") is not None
        out.append((max(0, min(lvl, 4)), text, nobu))
    return out


def plain_item(text, no_bullet):
    """A paragraph as a deck item: plain text, or {text, bullet: false} when the
    source paragraph had its bullet switched off."""
    return {"text": text, "bullet": False} if no_bullet else text


def nest(paras):
    """[(level, text)] -> nested list as used by the deck format."""
    out = []
    for lvl, text in paras:
        cur = out
        for _ in range(lvl):
            if not cur or not isinstance(cur[-1], list):
                cur.append([])
            cur = cur[-1]
        cur.append(text)
    return out


# ---------- slide analysis ----------


def analyse(slide, num, slide_w):
    info = {
        "num": num,
        "layout": slide.slide_layout.name,
        "title": None,
        "subtitle": [],
        "body": [],  # list of (top, left, paras)
        "loose": [],  # list of (top, left, paras)
        "pics": [],
        "tables": [],
        "charts": [],
        "lines": 0,
        "groups": 0,
        "others": 0,
        "boxes": [],  # content boxes, for the snapshot crop
        "title_bottom": 0,
        "notes": "",
    }
    if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
        info["notes"] = slide.notes_slide.notes_text_frame.text.strip()

    def visit(shapes, xf):
        for sh in shapes:
            try:
                st = sh.shape_type
            except NotImplementedError:
                st = None
            box = abs_box(sh, xf)
            if st == MSO_SHAPE_TYPE.GROUP:
                info["groups"] += 1
                visit(sh.shapes, child_transform(sh, xf))
                continue
            ptype = sh.placeholder_format.type if sh.is_placeholder else None
            if ptype in SKIP_T:
                continue
            if ptype in TITLE_T:
                paras = text_paras(sh)
                info["title"] = " ".join(t for _, t, _ in paras) or None
                info["title_bottom"] = box[3]
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                info["tables"].append(sh)
                info["boxes"].append(box)
                continue
            if getattr(sh, "has_chart", False) and sh.has_chart:
                info["charts"].append(sh)
                info["boxes"].append(box)
                continue
            if isinstance(sh, Picture) or sh.__class__.__name__ == "PlaceholderPicture":
                box = rotated_box(box, sh)
                info["pics"].append((sh, box))
                info["boxes"].append(box)
                continue
            if sh.has_text_frame and sh.text_frame.text.strip():
                paras = text_paras(sh)
                if not paras:
                    continue
                info["boxes"].append(box)
                if ptype == PP_PLACEHOLDER.SUBTITLE:
                    info["subtitle"] += [t for _, t, _ in paras]
                elif ptype is not None:
                    info["body"].append((box[1], box[0], paras))
                else:
                    info["loose"].append((box[1], box[0], paras))
                continue
            if st in (MSO_SHAPE_TYPE.LINE,) or sh.__class__.__name__ == "Connector":
                info["lines"] += 1
                info["boxes"].append(box)
            elif ptype is None:
                info["others"] += 1
                info["boxes"].append(box)

    visit(slide.shapes, (1, 0, 1, 0))
    info["body"].sort(key=lambda x: (round(x[0] / 182880), x[1]))
    info["loose"].sort(key=lambda x: (round(x[0] / 182880), x[1]))
    return info


def pic_image(sh):
    """-> (PIL image with crop applied, alt) or (None, reason)."""
    try:
        blob = sh.image.blob
    except Exception as e:  # noqa: BLE001 - linked picture, missing part, ...
        return None, f"{type(e).__name__}"
    try:
        im = Image.open(io.BytesIO(blob))
        im.load()
    except Exception as e:  # noqa: BLE001 - any decoder error means unsupported
        return None, f"unsupported image ({type(e).__name__})"
    im = im.convert("RGBA")
    try:
        cl, cr, ct, cb = sh.crop_left, sh.crop_right, sh.crop_top, sh.crop_bottom
    except AttributeError:
        cl = cr = ct = cb = 0
    if any((cl, cr, ct, cb)):
        w, h = im.size
        im = im.crop((int(w * cl), int(h * ct), int(w * (1 - cr)), int(h * (1 - cb))))
    xf = sh._element.xpath(".//a:xfrm")
    if xf and xf[0].get("flipH") in ("1", "true"):
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if xf and xf[0].get("flipV") in ("1", "true"):
        im = im.transpose(Image.FLIP_TOP_BOTTOM)
    rot = (getattr(sh, "rotation", 0) or 0) % 360
    if rot:
        im = im.rotate(
            -rot, expand=True, resample=Image.BICUBIC
        )  # OOXML rotates clockwise
    return im, None


_ALT_BOILERPLATE = re.compile(
    r"(AI-generated content may be incorrect\.?|Description automatically generated)",
    re.IGNORECASE,
)


def clean_alt(text):
    """Drop the boilerplate PowerPoint's auto-alt-text adds, and collapse whitespace."""
    return re.sub(r"\s+", " ", _ALT_BOILERPLATE.sub("", text)).strip(" .")


def pic_alt(sh):
    v = sh._element.xpath(".//p:cNvPr/@descr")
    return clean_alt(v[0]) if v else ""


# ---------- images out ----------


def save_image(im, stem, max_px, keep=False, orig=None):
    """Write `im` (PIL) next to the YAML; returns the path written."""
    if not keep and max(im.size) > max_px:
        k = max_px / max(im.size)
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    has_alpha = im.mode == "RGBA" and im.getchannel("A").getextrema()[0] < 250
    rgb = im.convert("RGB") if not has_alpha else im
    png = Path(str(stem) + ".png")
    buf = io.BytesIO()
    rgb.save(buf, format="PNG", optimize=True)
    if not has_alpha and buf.tell() > 1_500_000:
        jpg = Path(str(stem) + ".jpg")
        rgb.save(jpg, format="JPEG", quality=85, optimize=True)
        return jpg
    png.write_bytes(buf.getvalue())
    return png


def composite(pics, max_px):
    """Paste several pictures onto one canvas keeping their relative layout."""
    return composite_area(pics, max_px)[0]


def composite_area(pics, max_px):
    """-> (canvas, picture pixels used) for the original arrangement."""
    boxes = [b for _, b in pics]
    l, t = min(b[0] for b in boxes), min(b[1] for b in boxes)
    r, btm = max(b[2] for b in boxes), max(b[3] for b in boxes)
    wemu, hemu = max(r - l, 1), max(btm - t, 1)
    ims = [(pic_image(sh)[0], b) for sh, b in pics]
    dens = [im.width / max(b[2] - b[0], 1) for im, b in ims if im is not None]
    ppe = min(max(dens) if dens else 1e-4, max_px / max(wemu, hemu))
    canvas = Image.new("RGBA", (max(1, round(wemu * ppe)), max(1, round(hemu * ppe))))
    canvas.paste((255, 255, 255, 255), (0, 0, canvas.width, canvas.height))
    used = 0
    for im, b in ims:
        if im is None:
            continue
        w, h = max(1, round((b[2] - b[0]) * ppe)), max(1, round((b[3] - b[1]) * ppe))
        im = im.resize((w, h), Image.LANCZOS)
        canvas.alpha_composite(im, (round((b[0] - l) * ppe), round((b[1] - t) * ppe)))
        used += w * h
    return canvas, used


def stack(pics, direction):
    """Pictures in a row (side by side) or a column (stacked), in reading order."""
    import statistics

    ims = [(pic_image(sh)[0], b) for sh, b in pics]
    ims = [t for t in ims if t[0] is not None]
    key = (lambda t: t[1][0]) if direction == "row" else (lambda t: t[1][1])
    imgs = [im for im, _ in sorted(ims, key=key)]
    if direction == "row":
        h0 = int(statistics.median(im.height for im in imgs))
        sized = [
            im.resize((max(1, round(im.width * h0 / im.height)), h0), Image.LANCZOS)
            for im in imgs
        ]
        gap = max(12, h0 // 30)
        canvas = Image.new(
            "RGBA",
            (sum(i.width for i in sized) + gap * (len(sized) - 1), h0),
            (255, 255, 255, 255),
        )
        x = 0
        for i in sized:
            canvas.alpha_composite(i, (x, 0))
            x += i.width + gap
    else:
        w0 = int(statistics.median(im.width for im in imgs))
        sized = [
            im.resize((w0, max(1, round(im.height * w0 / im.width))), Image.LANCZOS)
            for im in imgs
        ]
        gap = max(12, w0 // 30)
        canvas = Image.new(
            "RGBA",
            (w0, sum(i.height for i in sized) + gap * (len(sized) - 1)),
            (255, 255, 255, 255),
        )
        y = 0
        for i in sized:
            canvas.alpha_composite(i, (0, y))
            y += i.height + gap
    return canvas, sum(i.width * i.height for i in sized)


def displayed_area(canvas, has_text):
    """Picture area (sq in) a canvas would usefully fill on a slide.

    Width is capped by the space the builder gives it and by the pixels it has
    (about 110 dpi), so a low-resolution picture is not stretched to look big.
    """
    aspect = canvas.width / canvas.height
    if (
        has_text
    ):  # the builder sizes the picture column to the aspect (30-50% of 12.08 in)
        room = min(max(aspect * 4.76, 0.30 * 12.08), 0.50 * 12.08)
        room = min(room, aspect * 4.76)
    else:  # full-width slide
        room = min(12.08, aspect * 4.6)
    w = min(room, canvas.width / 110)
    return w * (w / aspect)


def arrange(pics, max_px, has_text, mode="auto"):
    """-> (canvas, arrangement name): the layout that shows the most picture on the slide."""
    cands = {}
    canvas, used = composite_area(pics, max_px)
    cands["original"] = (canvas, used)
    if mode == "auto" and len(pics) > 1:
        for d in ("row", "column"):
            cands[d] = stack(pics, d)
    best = max(
        cands,
        key=lambda k: (
            (cands[k][1] / (cands[k][0].width * cands[k][0].height))
            * displayed_area(cands[k][0], has_text)
        ),
    )
    return cands[best][0], best


# ---------- snapshots (render original slides, crop to content) ----------


def render_snapshots(src, nums, dpi=150):
    """-> {slide number: PIL image of the rendered original slide} (best effort)."""
    from preview import to_pdf

    prs = Presentation(str(src))
    lst = prs.slides._sldIdLst
    keep = set(nums)
    for i, sld in enumerate(list(lst), 1):
        if i not in keep:
            prs.part.drop_rel(sld.rId)
            lst.remove(sld)
    out = {}
    with tempfile.TemporaryDirectory(prefix="bnl-import-") as tmp:
        tmp = Path(tmp)
        small = tmp / "snap.pptx"
        prs.save(str(small))
        try:
            pdf, _ = to_pdf(small, tmp)
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(dpi), str(pdf), str(tmp / "pg")],
                check=True,
                capture_output=True,
                timeout=300,
            )
        except Exception as e:  # noqa: BLE001 - a failed snapshot must not stop the import
            err(f"snapshot rendering failed: {e}")
            return out
        pages = sorted(tmp.glob("pg-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        for num, page in zip(sorted(keep), pages):
            im = Image.open(page)
            im.load()
            out[num] = im
    return out


def crop_snapshot(im, info, slide_w, slide_h):
    k = im.width / slide_w
    boxes = [b for b in info["boxes"] if b[2] > b[0] and b[3] > b[1]]
    if boxes:
        l, t = min(b[0] for b in boxes), min(b[1] for b in boxes)
        r, btm = max(b[2] for b in boxes), max(b[3] for b in boxes)
    else:
        l, t, r, btm = 0, info["title_bottom"], slide_w, slide_h
    t = max(t, info["title_bottom"])
    padx, pady = 0.02 * slide_w, 0.02 * slide_h
    l, t = max(0, l - padx), max(0, t - pady)
    r, btm = min(slide_w, r + padx), min(slide_h, btm + pady)
    if r - l < 1 or btm - t < 1:
        return im
    return im.crop((int(l * k), int(t * k), int(r * k), int(btm * k)))


# ---------- YAML emitter (hand-written so TODO comments survive) ----------


def q(s):
    return json.dumps(s, ensure_ascii=False)


def emit_list(lst, ind):
    lines = []
    for x in lst:
        if isinstance(x, list):
            sub = emit_list(x, ind + "  ")
            sub[0] = ind + "- " + sub[0][len(ind) + 2 :]
            lines += sub
        else:
            lines.append(f"{ind}- {q(x)}")
    return lines


def emit_text(key, value, ind):
    if isinstance(value, list):
        if len(value) == 1 and isinstance(value[0], str):
            return [f"{ind}{key}: {q(value[0])}"]
        return [f"{ind}{key}:"] + emit_list(value, ind + "  ")
    return [f"{ind}{key}: {q(value)}"]


def emit_notes(text, ind):
    lines_ = text.split("\n")
    if (
        "\n" in text
        and "\t" not in text
        and not lines_[0].startswith(" ")
        and not any(ln != ln.rstrip() for ln in lines_)
    ):
        return [f"{ind}notes: |-"] + [f"{ind}  {ln}" for ln in text.split("\n")]
    return [f"{ind}notes: {q(text)}"]


def emit_slide(s):
    ind = "    "
    lines = [f"  - layout: {s['layout']}"]
    for c in s.get("comments", []):
        lines.append(f"{ind}# {c}")
    if s.get("title") is not None:
        lines.append(f"{ind}title: {q(s['title'])}")
    for key in ("presenters", "date", "subtitle"):
        if s.get(key):
            lines += emit_text(key, s[key], ind)
    if s.get("bullets") is False:
        lines.append(f"{ind}bullets: false")
    for key in ("body", "left", "right"):
        if s.get(key):
            lines += emit_text(key, s[key], ind)
    if s.get("image"):
        lines.append(f"{ind}image: {q(s['image'])}")
    if s.get("chart"):
        lines.append(f"{ind}chart: {json.dumps(s['chart'], ensure_ascii=False)}")
    if s.get("table"):
        lines.append(f"{ind}table:")
        for row in s["table"]:
            lines.append(f"{ind}  - {json.dumps(row, ensure_ascii=False)}")
    if s.get("alt"):
        lines.append(f"{ind}alt: {q(s['alt'])}")
    if s.get("notes"):
        lines += emit_notes(s["notes"], ind)
    return lines


# ---------- chart / table extraction ----------


def cache_points(series_el, axis):
    """{index: value} of the cached numbers of a scatter series' xVal or yVal."""
    out = {}
    for pt in series_el.xpath(f"./c:{axis}//c:pt"):
        v = pt.xpath("./c:v/text()")
        if v:
            out[int(pt.get("idx"))] = float(v[0])
    return out


def axis_title(axis):
    if axis.has_title and axis.axis_title.has_text_frame:
        return " ".join(axis.axis_title.text_frame.text.split())
    return None


def chart_spec(num, sh):
    ch = sh.chart
    if ch._chartSpace.xpath(".//c:logBase"):
        # the builder makes linear axes, so the chart would change meaning
        return None, "chart with a logarithmic axis is not supported"
    if len(ch.plots) > 1:
        # a combination chart (columns plus a line, a second axis, ...): the deck format
        # has one plot per chart, so exporting the first would drop the rest silently
        return None, "chart with more than one plot is not supported"
    kind = CHART_KINDS.get(ch.chart_type)
    if kind is None:
        return None, f"chart type {ch.chart_type} is not supported"
    plot = ch.plots[0]
    spec = {"type": kind}
    if ch.has_title and ch.chart_title.has_text_frame:
        spec["title"] = ch.chart_title.text_frame.text
    if kind == "scatter":
        series = []
        for s in plot.series:
            # join X and Y by their cache index: a blank cell leaves a gap in one
            # list, and zipping the lists would pair the wrong values
            xs = cache_points(s._element, "xVal")
            ys = cache_points(s._element, "yVal")
            points = [[xs[i], ys[i]] for i in sorted(xs.keys() & ys.keys())]
            series.append({"name": s.name, "points": points})
        spec["series"] = series
    else:
        spec["categories"] = [str(c) for c in plot.categories]
        # a list, not a mapping: series may share a name, and a missing value stays
        # missing (None) instead of becoming a measured zero
        spec["series"] = [
            {"name": s.name, "values": list(s.values)} for s in plot.series
        ]
    if kind != "pie":
        # the builder takes x_title and y_title for the category (or X) and value axes
        for key, axis in (("x_title", ch.category_axis), ("y_title", ch.value_axis)):
            title = axis_title(axis)
            if title:
                spec[key] = title
    return spec, None


def plain(text):
    """Strip the **bold** / *italic* / `code` markup (for speaker notes)."""
    text = text.replace("`*`", "\x00")
    text = re.sub(r"\*\*\*|\*\*|\*|`", "", text)
    return text.replace("\x00", "*")


def cell_markup(cell, header=False):
    """A table cell as inline markup. The builder parses cell text as markup, so a
    literal * or ` has to be escaped the way the body text importer does it."""
    paras = cell.text_frame._txBody.findall(f"{{{A}}}p")
    texts = (para_markup(p, plain_bold=header) for p in paras)
    return " ".join(t for t in texts if t)


def table_rows(sh):
    return [
        [cell_markup(c, header=(r == 0)) for c in row.cells]
        for r, row in enumerate(sh.table.rows)
    ]


# ---------- build one slide spec ----------


def snapshot_reasons(num, info, force):
    """Why this slide is better imported as a picture of the original (may be empty)."""
    reason = []
    if num in force:
        reason.append("requested")
    n_loose = len(info["loose"])
    if n_loose > 5:
        reason.append(f"{n_loose} loose text boxes")
    unreadable = [w for sh, _ in info["pics"] for w in [pic_image(sh)[1]] if w]
    if unreadable:
        reason.append("picture(s) could not be read: " + ", ".join(unreadable))
    for chart_shape in info["charts"]:
        bad = chart_spec(info["num"], chart_shape)[1]
        if bad:
            reason.append(bad)
    if len(info["tables"]) + len(info["charts"]) > 1:
        reason.append("more than one table/chart")
    if (
        not reason
        and not info["body"]
        and n_loose >= 3
        and (info["lines"] or info["groups"])
    ):
        reason.append("diagram built from shapes and lines")
    return reason


def is_title_or_section(info, first):
    name = info["layout"].lower()
    return (
        "title slide" in name
        or "section" in name
        or (
            info["title"] is not None
            and bool(info["subtitle"])
            and not info["body"]
            and info["num"] == first
            and "content" not in name
        )
    )


def build_slide(info, ctx):
    num, name = info["num"], info["layout"].lower()
    s = {"layout": "content", "comments": [], "title": info["title"]}
    com = s["comments"]
    notes = info["notes"]
    loose = [p for _, _, p in info["loose"]]
    body_groups = [p for _, _, p in info["body"]]

    def paras_of(groups):
        return [(lv, t) for g in groups for lv, t, _ in g]

    def note(msg):
        com.append(todo(num, msg))

    is_section = "section" in name
    is_title = is_title_or_section(info, ctx["first_selected"]) and not is_section
    # a requested snapshot beats the title/section handling, once it has been rendered
    snapped = num in ctx["force_snap"] and ctx["snapshots"].get(num) is not None
    if (is_title or is_section) and not snapped:
        extra = info["subtitle"] + [t for g in body_groups for _, t, _ in g]
        if is_title:
            s["layout"] = "title"
            date = [
                t for t in extra if len(t) < 40 and re.search(r"\b(19|20)\d{2}\b", t)
            ]
            if date:
                s["date"] = date[0]
                extra.remove(date[0])
            if extra:
                s["presenters"] = extra
        else:
            s["layout"] = "section"
            if extra:
                s["subtitle"] = extra
        if loose:
            note(
                f"{len(loose)} extra text box(es) were not imported: "
                + "; ".join(" ".join(t for _, t, _ in p)[:40] for p in loose)
            )
        if info["pics"] or info["tables"] or info["charts"]:
            note("pictures/tables/charts on a title or section slide were dropped")
        if info["title"] is None:
            s["title"] = "TODO: add title"
            note("slide has no title")
        if notes:
            s["notes"] = notes
        return s

    if info["title"] is None:
        s["title"] = "TODO: add title"
        note("slide has no title; add one")

    n_loose = len(loose)
    readable = []
    for sh, box in info["pics"]:
        if pic_image(sh)[0] is not None:
            readable.append((sh, box, None))
    chart = None
    if info["charts"]:
        chart, _ = chart_spec(num, info["charts"][0])
    reason = snapshot_reasons(num, info, ctx["force_snap"])
    snapshot = bool(reason)

    if snapshot and ctx["snapshots"].get(num) is not None:
        im = crop_snapshot(ctx["snapshots"][num], info, ctx["slide_w"], ctx["slide_h"])
        path = save_image(
            im,
            ctx["media"] / f"{ctx['tag']}-s{num:02d}-snapshot",
            ctx["max_px"],
            ctx["keep"],
        )
        s["image"] = os.path.relpath(path, ctx["yaml_dir"])
        s["alt"] = "Snapshot of the original slide " + str(num)
        note(
            f"original slide {num} is a snapshot image ({'; '.join(reason)}); rebuild it as native content if possible"
        )
        text = [plain(t) for g in body_groups + loose for _, t, _ in g]
        if text:
            notes = (
                (notes + "\n\n" if notes else "")
                + "Text from the original slide:\n"
                + "\n".join(text)
            )
        if notes:
            s["notes"] = notes
        return s
    if snapshot:
        note(
            f"original slide could not be snapshotted ({'; '.join(reason)}); content was imported as text only"
        )

    # text
    body_paras = paras_of(body_groups)
    if (
        "two content" in name
        and len(body_groups) >= 2
        and not loose  # loose text would be lost here: the merging branch keeps it
        and not info["pics"]
        and not info["tables"]
        and not info["charts"]
    ):
        s["layout"] = "two-content"
        s["left"] = nest([(lv, plain_item(t, nb)) for lv, t, nb in body_groups[0]])
        s["right"] = nest(
            [(lv, plain_item(t, nb)) for g in body_groups[1:] for lv, t, nb in g]
        )
    else:
        all_nobu = bool(body_paras) and all(nb for g in body_groups for _, _, nb in g)
        # every paragraph plain: one slide-level switch; a mix: flag each plain paragraph
        text = [
            (lv, t if all_nobu else plain_item(t, nb))
            for g in body_groups
            for lv, t, nb in g
        ]
        if loose:
            note(
                f"{n_loose} free-floating text box(es) were merged into the body; check the order"
            )
            text += [(0, t) for g in loose for _, t, _ in g]
        if text:
            s["body"] = nest(text)
        if all_nobu:
            s["bullets"] = False

    # one graphic: chart > table > pictures
    if chart is not None:
        s["chart"] = chart
        s["alt"] = chart.get("title") or "TODO: describe this chart"
    elif info["tables"]:
        s["table"] = table_rows(info["tables"][0])
        s["alt"] = "TODO: describe this table"
        note("table alt text needs a description")
    elif readable:
        tag = f"{ctx['tag']}-s{num:02d}"
        if len(readable) == 1:
            sh, box, _ = readable[0]
            im, _ = pic_image(sh)
            alt = pic_alt(sh)
            blob_ok = (
                sh.image.ext in ("png", "jpg", "jpeg")
                and not any((sh.crop_left, sh.crop_right, sh.crop_top, sh.crop_bottom))
                and not (
                    sh.rotation or sh._element.xpath(".//a:xfrm[@flipH or @flipV]")
                )
                and (ctx["keep"] or max(im.size) <= ctx["max_px"])
            )
            if blob_ok:
                path = (
                    ctx["media"]
                    / f"{tag}-1.{'jpg' if sh.image.ext == 'jpeg' else sh.image.ext}"
                )
                path.write_bytes(sh.image.blob)
            else:
                path = save_image(
                    im, ctx["media"] / f"{tag}-1", ctx["max_px"], ctx["keep"]
                )
        else:
            im, how = arrange(
                [(sh, box) for sh, box, _ in readable],
                ctx["max_px"],
                bool(s.get("body")),
                ctx["arrange"],
            )
            alt = ". ".join(a for a in (pic_alt(sh) for sh, _, _ in readable) if a)
            path = save_image(
                im, ctx["media"] / f"{tag}-combined", ctx["max_px"], ctx["keep"]
            )
            note(
                f"{len(readable)} pictures were combined into one image ({path.name}, arranged as {how}); the builder places one graphic per slide"
            )
            if how != "original":
                note(
                    "the pictures were re-arranged to fit the slide; check the alt text still matches (above/beside)"
                )
        s["image"] = os.path.relpath(path, ctx["yaml_dir"])
        s["alt"] = alt or "TODO: describe this image"
        if not alt:
            note("image alt text needs a description")
    if (chart is not None or info["tables"]) and info["pics"]:
        extra = []
        for k, (sh, box) in enumerate(info["pics"], 1):
            im, _ = pic_image(sh)
            if im is not None:
                p = save_image(
                    im,
                    ctx["media"] / f"{ctx['tag']}-s{num:02d}-extra{k}",
                    ctx["max_px"],
                    ctx["keep"],
                )
                extra.append(p.name)
        note(
            "one graphic per slide: pictures were saved but not placed: "
            + ", ".join(extra)
        )
    if info["lines"] or info["others"]:
        note(
            f"{info['lines']} line(s) and {info['others']} other shape(s) were not imported"
        )
    if notes:
        s["notes"] = notes
    return s


# ---------- main ----------


def parse_slides(text, n):
    if not text:
        return []
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            err(f"bad slide list: {text!r}")
            sys.exit(2)
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        for k in range(a, b + 1) if a <= b else range(a, b - 1, -1):
            if not 1 <= k <= n:
                err(f"slide {k} out of range (deck has {n} slides)")
                sys.exit(2)
            if k not in out:
                out.append(k)
    return out


def append_slides(target, text, chunk, n_new):
    """Add the new slide entries at the end of `target`, or stop with the file untouched.

    Block entries can only follow a block list (`slides:` alone on its line); after
    `slides: []` or a flow list they would make invalid YAML. The result is parsed
    and counted before anything is written, and the write replaces the file in one step.
    """
    last = list(re.finditer(r"^slides:[ \t]*(.*)$", text, re.MULTILINE))[-1]
    if last.group(1).split("#")[0].strip():
        err(
            f"{target}: 'slides:' must be a block list (nothing after the colon) to append"
        )
        sys.exit(2)
    combined = text + "\n".join(chunk)
    try:
        before = yaml.safe_load(text) or {}
        after = yaml.safe_load(combined) or {}
    except yaml.YAMLError as e:
        err(f"{target}: the result would not be valid YAML, nothing written ({e})")
        sys.exit(2)
    old_n = len(before.get("slides") or [])
    new_list = after.get("slides") if isinstance(after, dict) else None
    if not isinstance(new_list, list) or len(new_list) != old_n + n_new:
        err(
            f"{target}: could not append {n_new} slide(s) to its slides list, nothing written"
        )
        sys.exit(2)
    with temp_beside(target) as tmp:
        tmp.write_text(combined, encoding="utf-8")
        tmp.chmod(target.stat().st_mode & 0o777)
        tmp.replace(target)


def unique_tag(tag, media, appending):
    """The prefix of this import's media files.

    Appending to a spec that already has media from another import (2025/talk.pptx,
    then 2026/talk.pptx) must not reuse a name, or the new files would overwrite
    pictures the earlier slides still point to. A fresh spec is rewritten from
    scratch, so it keeps the plain tag.
    """
    if not appending:
        return tag
    base, n = tag, 1
    while any(media.glob(f"{tag}-*")):
        n += 1
        tag = f"{base[:20]}-{n}"
    return tag


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--slides", help="e.g. 3,7-9,22 (default: all)")
    ap.add_argument(
        "--append-to", help="existing deck.yaml; slides are added at its end"
    )
    ap.add_argument("--snapshot", help="slides to import as a picture of the original")
    ap.add_argument("--keep-originals", action="store_true")
    ap.add_argument("--max-px", type=int, default=2000)
    ap.add_argument(
        "--arrange",
        choices=["auto", "original"],
        default="auto",
        help="how to combine several pictures on one slide (default: whichever shows most)",
    )
    a = ap.parse_args()

    src = Path(a.src)
    prs = Presentation(str(src))
    n = len(prs.slides)
    sel = parse_slides(a.slides, n) or list(range(1, n + 1))
    force = set(parse_slides(a.snapshot, n))
    target = Path(a.append_to) if a.append_to else Path(a.out)
    yaml_dir = target.resolve().parent
    media = yaml_dir / f"{target.stem}-media"
    media.mkdir(parents=True, exist_ok=True)
    tag = unique_tag(
        re.sub(r"[^A-Za-z0-9]+", "-", src.stem).strip("-").lower()[:24] or "deck",
        media,
        appending=bool(a.append_to),
    )

    slide_w, slide_h = prs.slide_width, prs.slide_height
    infos = {num: analyse(prs.slides[num - 1], num, slide_w) for num in sel}
    ctx = {
        "first_selected": sel[0],
        "force_snap": force,
        "snapshots": {},
        "slide_w": slide_w,
        "slide_h": slide_h,
        "media": media,
        "yaml_dir": yaml_dir,
        "max_px": a.max_px,
        "keep": a.keep_originals,
        "arrange": a.arrange,
        "tag": tag,
    }
    # decide which slides need a rendered snapshot, render them in one go
    need = [
        num
        for num, info in infos.items()
        if (num in force or not is_title_or_section(info, sel[0]))
        and snapshot_reasons(num, info, force)
    ]
    if need:
        err(f"rendering {len(need)} snapshot(s): {need}")
        ctx["snapshots"] = render_snapshots(src, need)

    slides = [build_slide(infos[num], ctx) for num in sel]
    chunk = []
    for num, s in zip(sel, slides):
        chunk.append(f"  # from slide {num} of {src.name}")
        chunk += emit_slide(s)
        chunk.append("")

    if a.append_to:
        text = target.read_text(encoding="utf-8")
        tops = re.findall(r"^([A-Za-z_]+):", text, re.MULTILINE)
        if not tops or tops[-1] != "slides":
            err(f"{target}: 'slides:' must be the last top-level key to append")
            sys.exit(2)
        if not text.endswith("\n"):
            text += "\n"
        append_slides(target, text, chunk, len(slides))
        print(f"appended {len(slides)} slide(s) to {target}")
    else:
        cp = prs.core_properties
        wide = abs(slide_w / slide_h - 16 / 9) < 0.05
        head = [
            f"template: {'widescreen' if wide else 'standard'}",
            f"title: {q(cp.title or src.stem)}",
            f"author: {q(cp.author or '')}",
            "slide_numbers: true",
            "slides:",
        ]
        target.write_text("\n".join(head + chunk), encoding="utf-8")
        print(f"wrote {target} ({len(slides)} slides)")
    print(f"media: {media}")
    if TODOS:
        print(f"{len(TODOS)} TODO(s):")
        for num, msg in TODOS:
            print(f"  slide {num}: {msg}")


if __name__ == "__main__":
    main()
