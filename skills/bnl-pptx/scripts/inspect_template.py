"""List layouts, placeholders, theme colours and fonts of a BNL template.

usage: inspect_template.py [widescreen|standard|path.pptx] [--json]
"""

import argparse
import json
import re
import sys

from _common import resolve_template
from pptx import Presentation

IN = 914400


def theme_info(prs):
    master = prs.slide_masters[0]
    for rel in master.part.rels.values():
        if rel.reltype.endswith("/theme"):
            xml = rel.target_part.blob.decode("utf-8")
            colors = dict(
                re.findall(
                    r'<a:(dk1|lt1|dk2|lt2|accent\d|hlink|folHlink)><a:srgbClr val="([0-9A-Fa-f]{6})"',
                    xml,
                )
            )
            fonts = re.findall(
                r'<a:(?:major|minor)Font><a:latin typeface="([^"]*)"', xml
            )
            return {
                "colors": colors,
                "major_font": fonts[0] if fonts else None,
                "minor_font": fonts[1] if len(fonts) > 1 else None,
            }
    return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template", nargs="?", default="widescreen")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    prs = Presentation(str(resolve_template(a.template)))
    out = {
        "slide_size_in": [
            round(prs.slide_width / IN, 2),
            round(prs.slide_height / IN, 2),
        ],
        "theme": theme_info(prs),
        "layouts": [],
    }
    for i, lay in enumerate(prs.slide_layouts):
        phs = []
        for ph in lay.placeholders:
            f = ph.placeholder_format
            phs.append(
                {
                    "idx": f.idx,
                    "type": str(f.type).split(".")[-1].split(" ")[0],
                    "name": ph.name,
                    "box_in": [
                        round(v / IN, 2) for v in (ph.left, ph.top, ph.width, ph.height)
                    ],
                }
            )
        out["layouts"].append({"index": i, "name": lay.name, "placeholders": phs})
    if a.json:
        json.dump(out, sys.stdout, indent=2)
        return
    print(f"slide size: {out['slide_size_in'][0]} x {out['slide_size_in'][1]} in")
    print(
        f"theme fonts: heading={out['theme'].get('major_font')} body={out['theme'].get('minor_font')}"
    )
    print(
        "theme colours:",
        ", ".join(f"{k}={v}" for k, v in out["theme"].get("colors", {}).items()),
    )
    for lay in out["layouts"]:
        print(f"\n[{lay['index']}] {lay['name']}")
        for p in lay["placeholders"]:
            print(
                f"    idx={p['idx']:<2} {p['type']:<14} {p['name']:<32} box(l,t,w,h)={p['box_in']}"
            )


if __name__ == "__main__":
    main()
