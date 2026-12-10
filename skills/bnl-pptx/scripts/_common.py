"""Shared helpers for the bnl-pptx skill."""

import contextlib
import math
import os
import sys
import tempfile
from pathlib import Path

from pptx.util import Emu

CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "bnl-pptx"
FONT_DIR = CACHE / "fonts"
BASE_URL = "https://www.bnl.gov/brandcenter/docs/ppt/"
TEMPLATES = {
    "widescreen": "bnl-ppt-template-widescreen",
    "standard": "bnl-ppt-template-standard",
}

# Colours. Slide text, titles and bullets keep the template's own colours; the
# skill never recolours them. The values below are used only for GENERATED
# content (tables, charts, diagrams) and come from the BNL Brand Center palette,
# https://www.bnl.gov/brandcenter/palette.php (digital palette, hex).
# Theme colours of the BNL template (slot -> hex): the published primary palette
# (teal, cerulean, lime, orange, fuchsia) plus goldenrod.
THEME = {
    "accent1": "105C78",  # teal (principal)
    "accent2": "00ADDC",  # cerulean (principal)
    "accent3": "B2D33B",  # lime (principal; accent only, never text on white)
    "accent4": "F68B1F",  # orange (4th colour)
    "accent5": "B72467",  # fuchsia (5th colour)
    "accent6": "FFCD34",  # goldenrod (secondary; never text on white)
}
# Published secondary palette: use sparingly, after the primaries.
SECONDARY = {
    "crimson": "DB3526",
    "violet": "51499E",  # also the template's followed-hyperlink colour
    "cornflower": "4881C3",  # also the template's hyperlink colour
    "jade": "25B574",
}
# Published neutrals (Brand Center "Neutrals & Utility Grays").
NEUTRALS = {
    "text": "4C515A",  # figure and table text (slide bullets stay template black)
    "dark": "58595B",
    "grey": "858889",
    "border": "ACB2AE",
    "stone": "BDBDB0",
    "sand": "DDDCCB",
    # A tint is allowed by the Brand Center ("overlay white or black"): teal at
    # 5% over white. Used for banded table rows and diagram fills.
    "tint": "F3F7F8",
    "white": "FFFFFF",
    "black": "000000",
}
# EAEAEA and 8CC4D9 appear inside the template itself.
ALLOWED_HEX = (
    set(THEME.values())
    | set(SECONDARY.values())
    | set(NEUTRALS.values())
    | {"EAEAEA", "8CC4D9"}
)
# Brand Center order: the three principal colours first, then orange, then fuchsia.
CHART_SERIES = ["105C78", "00ADDC", "B2D33B", "F68B1F", "B72467"]
LIGHT_ONLY = {"B2D33B", "FFCD34"}  # fail contrast as text on white

# Friendly aliases -> exact layout names in the BNL template.
LAYOUT_ALIASES = {
    "title": "Title Slide",
    "title-print": "1_Title Slide_Print-friendly",
    "content": "Title and Content",
    "section": "Section Header",
    "section-print": "1_Section Header_Print-friendly",
    "two-content": "Two Content",
    "comparison": "Comparison",
    "title-only": "Title Only",
    "blank": "Blank",
    "content-caption": "Content with Caption",
    "picture-caption": "Picture with Caption",
}


@contextlib.contextmanager
def temp_beside(dest):
    """A unique temporary file next to `dest`, for a write that ends with
    `tmp.replace(dest)`. Two runs never share one, and a failed run leaves no
    partial file behind (it is removed on the way out)."""
    dest = Path(dest)
    fd, name = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".part")
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


def err(msg):
    print(msg, file=sys.stderr)


def template_paths(kind):
    """Return (original .potx path, cached .pptx base path) for a template kind."""
    stem = TEMPLATES[kind]
    return CACHE / f"{stem}.potx", CACHE / f"{stem}-base.pptx"


def resolve_template(spec):
    """spec: 'widescreen' | 'standard' | path to .pptx/.potx. Returns a path python-pptx can open."""
    if spec in TEMPLATES:
        _, base = template_paths(spec)
        if not base.exists():
            err(f"Template not cached. Run: bnl-pptx fetch {spec}")
            sys.exit(2)
        return base
    p = Path(spec).expanduser()
    if not p.exists():
        err(f"Template not found: {p}")
        sys.exit(2)
    return p


def inches(v):
    return Emu(int(v * 914400))


def eff_size_pt(run_size, default):
    return run_size.pt if run_size is not None else default


def mixed_char_factor(code_fraction, bold=False):
    """Average glyph width / font size: Arial about 0.52 (0.58 bold), Courier 0.60."""
    base = 0.58 if bold else 0.52
    return base + (0.60 - base) * code_fraction


def run_factor(par, bold=False, code_font="Courier New"):
    """Glyph-width factor of a python-pptx paragraph, counting Courier runs as wider."""
    tot = sum(len(r.text) for r in par.runs) or 1
    code = sum(len(r.text) for r in par.runs if r.font.name == code_font)
    return mixed_char_factor(code / tot, bold)


def estimate_height_in(
    paragraphs, width_in, default_pt, line_spacing=0.9, space_before_pt=10
):
    """Rough text height in inches.

    paragraphs: tuples (text, size_pt, bold, indent_in[, char_width_factor[, space_before_pt
    [, line_pt]]]); line_pt overrides the font size used for the height of each line
    (sub-bullets are laid out with the line height of level 1 by some renderers).
    """
    total = 0.0
    for i, p in enumerate(paragraphs):
        text, size, bold, indent = p[:4]
        k = p[4] if len(p) > 4 and p[4] else (0.58 if bold else 0.52)
        spc = p[5] if len(p) > 5 and p[5] is not None else space_before_pt
        usable = max(width_in - 0.2 - indent, 0.5) * 72
        longest_word = max((len(w) for w in text.split()), default=0)
        lines = max(1, math.ceil(len(text) * size * k / usable))
        if longest_word * size * k > usable:
            lines += 1
        lp = p[6] if len(p) > 6 and p[6] else size
        total += lines * max(size, lp) * 1.2 * line_spacing
        if i:
            total += spc
    return total / 72 + 0.1


# ---- inherited text sizes (slide -> layout placeholder -> master placeholder -> master txStyles) ----
from pptx.enum.shapes import PP_PLACEHOLDER

_TITLE_TYPES = {
    PP_PLACEHOLDER.TITLE,
    PP_PLACEHOLDER.CENTER_TITLE,
    PP_PLACEHOLDER.VERTICAL_TITLE,
}


def is_title(shape):
    return shape.is_placeholder and shape.placeholder_format.type in _TITLE_TYPES


def level_size_pt(slide, shape, level):
    """Effective font size (pt) for paragraph `level` (0-based) of a placeholder shape."""
    n = level + 1
    path = f"p:txBody/a:lstStyle/a:lvl{n}pPr/a:defRPr/@sz"
    nodes = [shape._element]
    layout = slide.slide_layout
    ph = shape.placeholder_format
    nodes += [
        p._element for p in layout.placeholders if p.placeholder_format.idx == ph.idx
    ]
    master = layout.slide_master
    want_title = is_title(shape)
    for mph in master.placeholders:
        if (mph.placeholder_format.type in _TITLE_TYPES) == want_title:
            nodes.append(mph._element)
            break
    for node in nodes:
        found = node.xpath(path)
        if found:
            return int(found[0]) / 100
    style = "titleStyle" if want_title else "bodyStyle"
    found = master._element.xpath(f"p:txStyles/p:{style}/a:lvl{n}pPr/a:defRPr/@sz")
    return int(found[0]) / 100 if found else 18.0


def level_has_bullet(slide, shape, level):
    """True if paragraphs at `level` inherit a bullet (False when the layout says buNone)."""
    n = level + 1
    layout = slide.slide_layout
    nodes = [shape._element]
    nodes += [
        p._element
        for p in layout.placeholders
        if p.placeholder_format.idx == shape.placeholder_format.idx
    ]
    want_title = is_title(shape)
    master = layout.slide_master
    for mph in master.placeholders:
        if (mph.placeholder_format.type in _TITLE_TYPES) == want_title:
            nodes.append(mph._element)
            break
    paths = [f"p:txBody/a:lstStyle/a:lvl{n}pPr"] * len(nodes)
    style = "titleStyle" if want_title else "bodyStyle"
    nodes.append(master._element)
    paths.append(f"p:txStyles/p:{style}/a:lvl{n}pPr")
    for node, path in zip(nodes, paths):
        for lvl in node.xpath(path):
            tags = {c.tag.rsplit("}", 1)[-1] for c in lvl}
            if "buNone" in tags:
                return False
            if tags & {"buChar", "buAutoNum"}:
                return True
    return False
