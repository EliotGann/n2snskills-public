"""Lint a deck for BNL-template problems: leftover template text, empty
placeholders, likely text overflow, off-palette colours, lime/yellow text on
white, odd fonts, tiny text, missing alt text, shapes off the slide.

usage: check_deck.py deck.pptx
exit status: 0 = no errors (warnings allowed), 1 = errors found
"""

import re
import sys

from _common import (
    ALLOWED_HEX,
    LIGHT_ONLY,
    THEME,
    estimate_height_in,
    is_title,
    level_size_pt,
    run_factor,
)
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

IN = 914400
LEFTOVER = re.compile(
    r"^(presentation title|slide header|body text|bullet tier \d|section break|subtitle|presenter\(s\)|date|"
    r"print-friendly (title slide|section break)|blank slide \(no logo\))$|click to (edit|add)",
    re.IGNORECASE,
)
OK_FONTS = {"Arial", "Arial Black", "Courier New", "+mn-lt", "+mj-lt"}
# Characters above U+00FF that Courier New and its metric-compatible substitutes have (general punctuation)
MONO_SAFE = set("\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u2026\u2030\u20ac\u2122")
DARK_LAYOUTS = {"Title Slide", "Section Header"}
LIGHT_SCHEME = {k for k, v in THEME.items() if v in LIGHT_ONLY}


def run_info(run):
    info = {"srgb": None, "scheme": None, "font": None}
    rPr = run._r.rPr
    if rPr is None:
        return info
    for el in rPr.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "srgbClr" and info["srgb"] is None:
            info["srgb"] = el.get("val", "").upper()
        elif tag == "schemeClr" and info["scheme"] is None:
            info["scheme"] = el.get("val")
        elif tag == "latin" and info["font"] is None:
            info["font"] = el.get("typeface")
    return info


def needs_alt(shape):
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE or getattr(shape, "has_chart", False):
        return True
    return (
        shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.PICTURE
    )


def is_graphic(shape):
    return needs_alt(shape) or getattr(shape, "has_table", False)


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    prs = Presentation(sys.argv[1])
    sw, sh = prs.slide_width, prs.slide_height
    errors, warns = [], []

    def E(n, m):
        errors.append(f"ERROR slide {n}: {m}")

    def W(n, m):
        warns.append(f"WARN  slide {n}: {m}")

    layouts = []
    for n, slide in enumerate(prs.slides, 1):
        lname = slide.slide_layout.name
        layouts.append(lname)
        dark = lname in DARK_LAYOUTS
        has_title = False
        body_text, graphics = [], []
        for shape in slide.shapes:
            label = f"'{shape.name}'"
            if shape.left is not None and (
                shape.left < 0
                or shape.top < 0
                or shape.left + shape.width > sw
                or shape.top + shape.height > sh
            ):
                E(n, f"{label} extends beyond the slide")
            if (
                shape.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
                and "roundRect" in shape._element.xml
            ):
                W(n, f"{label} has rounded corners; BNL style is square")
            if needs_alt(shape):
                cnv = shape._element.xpath(".//p:cNvPr")
                if cnv and not cnv[0].get("descr"):
                    W(n, f"{label} has no alt text")
            if is_graphic(shape) and shape.width:
                graphics.append(shape)
            if not shape.has_text_frame:
                continue
            is_ph = shape.is_placeholder
            if is_ph and shape.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER:
                continue
            title = is_ph and is_title(shape)
            text = shape.text_frame.text.strip()
            if text and not title and shape.width:
                body_text.append(shape)
            if title:
                has_title = bool(text)
            if is_ph and not text:
                E(n, f"{label} is an empty placeholder (fill it or remove it)")
                continue
            paras = []
            for par in shape.text_frame.paragraphs:
                ptxt = "".join(r.text for r in par.runs)
                if not ptxt.strip():
                    continue
                if LEFTOVER.search(ptxt.strip()):
                    E(n, f"{label} still has template text: {ptxt.strip()[:40]!r}")
                size = None
                runs_ = [r for r in par.runs if r.text.strip()]
                bold = title or (bool(runs_) and all(r.font.bold for r in runs_))
                for r in par.runs:
                    info = run_info(r)
                    if r.font.size and size is None:
                        size = r.font.size.pt
                    if r.font.name == "Courier New":
                        odd = sorted(
                            {c for c in r.text if ord(c) > 0xFF and c not in MONO_SAFE}
                        )
                        if odd:
                            W(
                                n,
                                f"{label} code uses {''.join(odd)!r}, which Courier New (and its substitutes, in "
                                "LibreOffice and Google Slides) may lack, so the line renders in another font and "
                                "the monospace look breaks; use ASCII, for example -> for an arrow",
                            )
                    if info["font"] and info["font"] not in OK_FONTS:
                        W(
                            n,
                            f"{label} uses font {info['font']!r}; template fonts are Arial / Arial Black",
                        )
                    if info["srgb"] and info["srgb"] not in ALLOWED_HEX:
                        W(n, f"{label} uses off-palette colour #{info['srgb']}")
                    if (
                        info["srgb"] in LIGHT_ONLY or info["scheme"] in LIGHT_SCHEME
                    ) and r.text.strip():
                        msg = f"{label} lime/yellow text {r.text.strip()[:25]!r} fails contrast on white"
                        if dark:
                            W(n, msg + " (ok only on the dark background)")
                        else:
                            E(n, msg)
                level = par.level or 0
                if size is None:
                    size = level_size_pt(slide, shape, level) if is_ph else 18.0
                if size < 14:
                    W(n, f"{label} text is {size:g}pt; aim for 14pt or more")
                # build_deck.py puts no space before the lines of a code block, so the estimate must not add any
                runs_ = [r for r in par.runs if r.text.strip()]
                code_only = bool(runs_) and all(
                    r.font.name == "Courier New" for r in runs_
                )
                spacing = 0 if code_only else (10 if level == 0 else 5)
                paras.append(
                    (
                        ptxt,
                        size,
                        bold,
                        0 if title else 0.25 + 0.5 * level,
                        run_factor(par, bold),
                        spacing,
                        (paras[0][1] if paras and level else None),
                    )
                )
            if paras and shape.width and shape.height:
                need = estimate_height_in(paras, shape.width / IN, paras[0][1])
                have = shape.height / IN
                if need > have * 1.05:
                    W(
                        n,
                        f"{label} text may overflow its box (needs ~{need:.1f}in, box is {have:.1f}in)",
                    )
        for g in graphics:
            for t in body_text:
                if g.left + g.width <= t.left + 0.1 * IN:
                    W(
                        n,
                        f"'{g.name}' sits left of text '{t.name}'; BNL decks put text/bullets left, pictures right",
                    )
                    break
        if not has_title and lname not in (
            "Blank",
            "Title Slide",
            "1_Title Slide_Print-friendly",
        ):
            W(n, f"no title on '{lname}' slide")
    print(
        f"{len(prs.slides)} slides; layouts: "
        + ", ".join(f"{i}:{n}" for i, n in enumerate(layouts, 1))
    )
    for line in errors + warns:
        print(line)
    print(f"{len(errors)} error(s), {len(warns)} warning(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
