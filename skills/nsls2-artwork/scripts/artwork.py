"""NSLS-II artwork tools: turtle icons, beamline tab icons, recoloured turtles, favicons.

usage:
  artwork.py icon --mark MARK --name NAME [--colour C] [--background white|transparent]
                  [--preview-bg #RRGGBB] [--out DIR] [--force]
  artwork.py marks
  artwork.py tab BEAMLINE --name NAME [--out DIR] [--keep-corners] [--force]
  artwork.py tab --list
  artwork.py recolour --name NAME --colour C [--background transparent|white] [--sizes 1024,512,128]
  artwork.py favicon --name NAME (--colour C [--mark MARK] | --tab BEAMLINE) [--out DIR]

Colours (--colour): teal (default), cerulean, cornflower, violet, #RRGGBB, or
tab:BEAMLINE (the colour of that beamline's tab, for example tab:8-ID).

All commands take --out DIR, --force (overwrite) and --artwork-dir DIR (a local clone of
NSLS2/artwork, used instead of the downloads). Existing files are not overwritten without
--force.

The artwork comes from the public NSLS2/artwork repository, pinned to a commit. Every
file downloaded is checked against a SHA-256 stored here, then cached in
~/.cache/nsls2-artwork/. Only the turtle's shape (alpha channel) is used, so any colour
variant works.
"""

import argparse
import hashlib
import itertools
import math
import os
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

ARTWORK_REPO = "NSLS2/artwork"
ARTWORK_COMMIT = "6da65cc41ef74f9dee72e8a3bd2ecda156bf42a3"
RAW_URL = f"https://raw.githubusercontent.com/{ARTWORK_REPO}/{ARTWORK_COMMIT}/"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "nsls2-artwork"

TURTLE = (
    "turtle/turtle-teal.png",
    "3336d129054fa38388ee98accc7256e23665758d36f759f0e6c428b1a839ceae",
)

# Beamline tabs at the pinned commit: name -> (file in tabs/, SHA-256, tab colour).
# The names are normalised: upper case, "-" between parts ("23-ID-1" is the file
# 23_ID-1_TopAlign.png). The acronym (ISS, IXS...) is only in the image, not the name.
TABS = {
    "2-ID": (
        "2-ID_TopAlign.png",
        "7d0aa96925dae32f6b9d30da800e8b94369d6a0b575dc91ad821f0d0f2d992dd",
        "#02558B",
    ),
    "3-ID": (
        "3-ID_TopAlign.png",
        "5713a0e7d9111549552beafbcda55c54cf74c8bdb310d393ea812b46ef0327f1",
        "#F8B31D",
    ),
    "4-BM": (
        "4-BM_TopAlign.png",
        "5c4534f39a96bea70a1e6f086b568d8fd3c185aaa3b93c506a8a43eaff564821",
        "#F8B31D",
    ),
    "4-ID": (
        "4-ID_TopAlign.png",
        "670db87252381d87f01cff363a81e421a530558a28d5b93f92961b7012743343",
        "#F8B31D",
    ),
    "5-ID": (
        "5-ID_TopAlign.png",
        "f4eee87024ff6485b4ae953993083291b7cd4bc6f012aadbbc40cc7279e722fe",
        "#F8B31D",
    ),
    "6-BM": (
        "6-BM_TopAlign.png",
        "72505db9088511d00f06f81e6b7a65a5f8eab0b15ecaf71ce4a822cc270d32ce",
        "#F8B31D",
    ),
    "7-BM": (
        "7-BM_TopAlign.png",
        "8305aec3ba088e8fb86dec2f5bc77e04904346e3d3be9fa7db95ea3fc18437c1",
        "#F8B31D",
    ),
    "7-ID-1": (
        "7-ID-1_TopAlign.png",
        "42e2fddffc2e2b080aea3009b7cbb11284be6f0952b9d3fcc90c417bee86ba95",
        "#F8B31D",
    ),
    "7-ID-2": (
        "7-ID-2_TopAlign.png",
        "ae655a8be28ee2a7a4eab4e0e7c7897ef953f13dd8a0813cf526ef9c838222cb",
        "#F8B31D",
    ),
    "8-BM": (
        "8-BM_TopAlign.png",
        "220d65c7871b4333ec1c80cac19403c8588fd307e29714fe3bfce676c9097f21",
        "#F8B31D",
    ),
    "8-ID": (
        "8-ID_TopAlign.png",
        "cca7955295d85a36039df6057fc5a7a0b6fd66d77c13b3c2532082f1dac9481e",
        "#F8B31D",
    ),
    "9-ID": (
        "9-ID_TopAlign.png",
        "381cd99978c41edd66c61f33c1852865e29c5dce4eefe74212968f2f133b507f",
        "#0A8A67",
    ),
    "10-ID": (
        "10-ID_TopAlign.png",
        "8dfc4ccbefc44808ee8f9b4395f3e47e2ae3ab16ecde8d6899c7aeee5e1c2e98",
        "#44695C",
    ),
    "11-BM": (
        "11-BM_TopAlign.png",
        "55089c3f1a8471ffcb18d8137c6198a3b3b35347585224f900c07f92b6af7988",
        "#44695C",
    ),
    "11-ID": (
        "11-ID_TopAlign.png",
        "d202b9ecefb7dd3b8accbdb13afc0f412a923abcf554fb1ccd5fef05e1491303",
        "#44695C",
    ),
    "12-ID": (
        "12-ID_TopAlign.png",
        "0b35f0a54b45302fe47bacc2cff36b6bd8f8bfeb7f2d17fe025e22e1da52dacd",
        "#44695C",
    ),
    "16-ID": (
        "16-ID_TopAlign.png",
        "4050e40a699d3e30a445621ac279bacace7e16ee0b8145b4187120a7b90efd5d",
        "#C55628",
    ),
    "17-BM": (
        "17-BM_TopAlign.png",
        "9f6952e247461345fa014a32f02974f471c3dc55af5afc9689bdf7a92d58c1eb",
        "#C55628",
    ),
    "17-ID-1": (
        "17-ID-1_TopAlign.png",
        "644faf321fc3008200c6029e09fa05c5a84f7ac7f0630c8d7b114c94c12c52f6",
        "#C55628",
    ),
    "17-ID-2": (
        "17-ID-2_TopAlign.png",
        "d5794f0a72a74b171393435ab507e4eb995571a6f4cd984c6198f3226de87762",
        "#C55628",
    ),
    "18-ID": (
        "18-ID_TopAlign.png",
        "608e696b0e9dee25644ea247929346faff02710a1dab1af733ef34386af3b2e2",
        "#C55628",
    ),
    "19-ID": (
        "19-ID_TopAlign.png",
        "c6cdfa8e97c6d829c7c70763a35da6865db7d287dd2fc451c6a4a09da19a554c",
        "#C55628",
    ),
    "21-ID-1": (
        "21-ID-1_TopAlign.png",
        "e10ecd1343bb1e97850a51ca028f4f7de9bdbfe65aaab828f1edcf08e7ef9ce8",
        "#8B2132",
    ),
    "21-ID-2": (
        "21-ID-2_TopAlign.png",
        "7aa29ca46af1d0b9800c265644e881d46b1997f4262b8795de3a599fc0412cf8",
        "#8B2132",
    ),
    "22-IR-1": (
        "22-IR-1_TopAlign.png",
        "3c54bd89442ec75b266cbce7a608033f8b4c04ecf604ba6afed75c58e58b1a56",
        "#8B2132",
    ),
    "22-IR-2": (
        "22-IR-2_TopAlign.png",
        "c29c17f711f354ad15eed2671ece7ecda09dca32b8d7059a80f15f194bd2cd0b",
        "#8B2132",
    ),
    "23-ID-1": (
        "23_ID-1_TopAlign.png",
        "21a89b1f199bbb0a2aa7ebf3154c2561a62025942136f6c73afab3924b910f1b",
        "#8B2132",
    ),
    "23-ID-2": (
        "23_ID-2_TopAlign.png",
        "7fb7d77dfea21b68bd4cee635ce468e265b6cb2e122f26ddc887aafc961e4835",
        "#8B2132",
    ),
    "27-ID": (
        "27-ID_TopAlign.png",
        "191075720279216e08b62d906cb3ffabd463792a96bc4c3005d7cc85a32f0df6",
        "#02558B",
    ),
    "28-ID-1": (
        "28-ID-1_TopAlign.png",
        "ba7bbd82420d153bb3f9eda5234c8ec324514e74e24f94afa58e60a0b6949fd0",
        "#02558B",
    ),
    "28-ID-2": (
        "28-ID-2_TopAlign.png",
        "1d2d449f2e15460bddc5815e6985cb67ddc14c29ba42cd4a8f1b6c72ef0bfd73",
        "#02558B",
    ),
    "29-ID-1": (
        "29-ID-1_TopAlign.png",
        "f77918b326607e19dd614c5487ae5a89cecc8e4e3f31998a577790d9bf3a42f4",
        "#1A61A2",
    ),
    "29-ID-2": (
        "29-ID-2_TopAlign.png",
        "0647b5f8c69f24e56946583e384d340dd63c77f81edd26965599ed4406af19ac",
        "#1A61A2",
    ),
}

# Colours sampled from the turtle PNGs in NSLS2/artwork. teal is the BNL primary.
COLOURS = {
    "teal": "#105C78",
    "cerulean": "#00ADDC",
    "cornflower": "#4881C3",
    "violet": "#51499E",
}

# The ring's empty centre in the 1800 px source image: centre and diameter.
RING_CX, RING_CY, RING_D = 898, 908, 778
SS = 2  # draw at 2x and downscale for smooth edges
WHITE = (255, 255, 255, 255)
CLEAR = (255, 255, 255, 0)
BG = WHITE  # background used by the marks for gaps; set per image in build()
FAVICON_SIZES = (16, 32, 48, 180, 192, 512)
DEFAULT_SIZES = (1024, 512, 128)

ARTWORK_DIR = None  # --artwork-dir: a local clone used instead of downloads


def fetch(path, sha256):
    """Return a local path to a file of the pinned NSLS2/artwork commit, verified."""
    if ARTWORK_DIR is not None:
        local = Path(ARTWORK_DIR).expanduser() / path
        if not local.exists():
            sys.exit(f"{local} not found in --artwork-dir")
        return local
    cached = CACHE / ARTWORK_COMMIT[:12] / path
    if cached.exists():
        return cached
    url = RAW_URL + path
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != sha256:
        sys.exit(f"{url} does not match the pinned SHA-256; not using it.")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return cached


def beamline_key(value):
    return value.strip().upper().replace("_", "-")


def tab_for(value):
    key = beamline_key(value)
    if key not in TABS:
        sys.exit(f"No tab for {value!r}. Run `tab --list` to see the beamlines.")
    return key, TABS[key]


def parse_colour(value):
    """teal|cerulean|cornflower|violet, #RRGGBB, or tab:BEAMLINE."""
    if value.lower().startswith("tab:"):
        value = tab_for(value[4:])[1][2]
    value = COLOURS.get(value.lower(), value)
    if not (value.startswith("#") and len(value) == 7):
        sys.exit(
            f"--colour must be one of {', '.join(COLOURS)}, #RRGGBB or tab:BEAMLINE, not {value!r}"
        )
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5)) + (255,)


class Ctx:
    """Drawing context: coordinates are in units of the ring's inner diameter, centred."""

    def __init__(self, img, cx, cy, d, col):
        self.img, self.draw, self.cx, self.cy, self.D = (
            img,
            ImageDraw.Draw(img),
            cx,
            cy,
            d,
        )
        self.col, self.bg = col, BG

    def P(self, x, y):
        return (self.cx + x * self.D, self.cy + y * self.D)

    def poly(self, pts, fill=None):
        self.draw.polygon([self.P(*p) for p in pts], fill=fill or self.col)

    def rect(self, x0, y0, x1, y1, radius=0.0, fill=None):
        box = (*self.P(x0, y0), *self.P(x1, y1))
        if radius:
            self.draw.rounded_rectangle(
                box, radius=radius * self.D, fill=fill or self.col
            )
        else:
            self.draw.rectangle(box, fill=fill or self.col)

    def disc(self, x, y, r, fill=None):
        self.draw.ellipse(
            (*self.P(x - r, y - r), *self.P(x + r, y + r)), fill=fill or self.col
        )

    def line(self, x0, y0, x1, y1, width):
        self.draw.line(
            (*self.P(x0, y0), *self.P(x1, y1)),
            fill=self.col,
            width=round(width * self.D),
        )

    def arc(self, x, y, r, start, end, width):
        self.draw.arc(
            (*self.P(x - r, y - r), *self.P(x + r, y + r)),
            start,
            end,
            fill=self.col,
            width=round(width * self.D),
        )

    def sparkle(self, x, y, h, k=0.26):
        pts = [
            (0, -h),
            (k * h, -k * h),
            (h, 0),
            (k * h, k * h),
            (0, h),
            (-k * h, k * h),
            (-h, 0),
            (-k * h, -k * h),
        ]
        self.poly([(x + px, y + py) for px, py in pts])


# --- marks: each draws into the ring opening, within about +-0.40 of centre -----------


def flow(c):
    """Two nodes joined by a line, ending in an arrow: workflows, pipelines."""
    c.line(-0.305, 0, 0.15, 0, 0.065)
    for x in (-0.305, -0.045):
        c.disc(x, 0, 0.085)
    c.poly([(0.39, 0), (0.15, -0.135), (0.15, 0.135)])


def gear(c):
    """Eight-tooth gear with a hollow hub: administration, settings."""
    r_body, r_tip, r_hub, tw = 0.265, 0.37, 0.11, 0.145
    c.disc(0, 0, r_body)
    for i in range(8):
        a = 2 * math.pi * i / 8 + math.pi / 8
        ux, uy = math.cos(a), math.sin(a)
        px, py = -uy, ux
        r0 = r_body * 0.9
        c.poly(
            [
                (ux * r0 + px * tw / 2, uy * r0 + py * tw / 2),
                (ux * r_tip + px * tw * 0.38, uy * r_tip + py * tw * 0.38),
                (ux * r_tip - px * tw * 0.38, uy * r_tip - py * tw * 0.38),
                (ux * r0 - px * tw / 2, uy * r0 - py * tw / 2),
            ]
        )
    c.disc(0, 0, r_hub, fill=c.bg)


def megaphone(c):
    """Megaphone pointing right with straight sound lines: announcements, monitoring."""
    s = -0.06  # shift left so the sound lines clear the ring
    c.rect(-0.36 + s, -0.07, -0.22 + s, 0.07, radius=0.03)
    c.poly([(-0.24 + s, -0.09), (0.14 + s, -0.27), (0.14 + s, 0.27), (-0.24 + s, 0.09)])
    c.rect(0.12 + s, -0.31, 0.22 + s, 0.31, radius=0.03)
    c.poly([(-0.20 + s, 0.09), (-0.07 + s, 0.15), (-0.07 + s, 0.31), (-0.20 + s, 0.31)])
    for dy in (-0.17, 0, 0.17):
        c.line(0.28 + s, dy * 1.2, 0.35 + s, dy * 1.5, 0.045)


def megaphone_notify(c):
    """Megaphone pointing left with curved sound waves: notifications and alerts.

    Mirrors the plain megaphone and uses arcs for the waves, so it does not look
    identical to the opmon icon when both are shown together.
    """
    s = 0.06
    c.rect(0.22 + s, -0.07, 0.36 + s, 0.07, radius=0.03)
    c.poly([(0.24 + s, -0.09), (-0.14 + s, -0.27), (-0.14 + s, 0.27), (0.24 + s, 0.09)])
    c.rect(-0.22 + s, -0.31, -0.12 + s, 0.31, radius=0.03)
    c.poly([(0.20 + s, 0.09), (0.07 + s, 0.15), (0.07 + s, 0.31), (0.20 + s, 0.31)])
    for r in (0.13, 0.22):
        c.arc(-0.17 + s, 0, r, 145, 215, 0.05)


def book(c):
    """Open book with text lines: documentation."""
    c.poly(
        [
            (-0.02, -0.17),
            (-0.18, -0.26),
            (-0.38, -0.20),
            (-0.38, 0.20),
            (-0.18, 0.26),
            (-0.02, 0.17),
        ]
    )
    c.poly(
        [
            (0.02, -0.17),
            (0.18, -0.26),
            (0.38, -0.20),
            (0.38, 0.20),
            (0.18, 0.26),
            (0.02, 0.17),
        ]
    )
    lw = round(0.035 * c.D)
    for y in (-0.10, 0.0, 0.10):
        c.draw.line((*c.P(-0.32, y - 0.02), *c.P(-0.10, y + 0.03)), fill=c.bg, width=lw)
        c.draw.line((*c.P(0.10, y + 0.03), *c.P(0.32, y - 0.02)), fill=c.bg, width=lw)


def bubble(c):
    """Speech bubble with three dots: messages, chat."""
    c.rect(-0.36, -0.28, 0.36, 0.16, radius=0.11)
    c.poly([(-0.22, 0.12), (-0.26, 0.34), (0.0, 0.12)])
    for x in (-0.16, 0.0, 0.16):
        c.disc(x, -0.06, 0.045, fill=c.bg)


def key_ai(c):
    """Key with two four-point sparkles above the bow: AI API keys."""
    ky, bx, br, hr, t = 0.12, -0.19, 0.17, 0.07, 0.052
    c.disc(bx, ky, br)
    c.disc(bx, ky, hr, fill=c.bg)
    c.rect(bx + br - 0.03, ky - t, 0.37, ky + t)
    c.rect(0.20, ky, 0.275, ky + 0.17)
    c.rect(0.295, ky, 0.37, ky + 0.125)
    c.sparkle(-0.13, -0.24, 0.15)
    c.sparkle(0.08, -0.17, 0.07)


def plane(c):
    """Airplane flying up and to the right: travel."""
    ang, k = math.radians(45), 0.37

    def T(x, y):
        return (x * math.cos(ang) - y * math.sin(ang)) * k, (
            x * math.sin(ang) + y * math.cos(ang)
        ) * k

    def poly(pts):
        c.poly([T(*p) for p in pts])

    poly(
        [
            (-0.10, 0.95),
            (-0.10, -0.75),
            (-0.06, -0.90),
            (0.0, -1.0),
            (0.06, -0.90),
            (0.10, -0.75),
            (0.10, 0.95),
        ]
    )
    poly(
        [
            (-0.10 * math.cos(t), -0.78 - 0.22 * math.sin(t))
            for t in [i * math.pi / 12 for i in range(13)]
        ]
    )
    for s in (1, -1):
        poly([(s * 0.08, -0.18), (s * 1.0, 0.38), (s * 1.0, 0.58), (s * 0.08, 0.32)])
        poly([(s * 0.06, 0.62), (s * 0.44, 0.92), (s * 0.44, 1.04), (s * 0.06, 0.92)])


def alert(c):
    """Warning triangle with a cut-out exclamation mark: outages, incidents."""
    # Rounded triangle: the outline is an inset triangle grown by `r` (a thick
    # stroke along each edge plus a disc at each corner).
    r = 0.045
    outer = [(0.0, -0.33), (-0.37, 0.29), (0.37, 0.29)]
    a, b, d = (
        math.dist(outer[1], outer[2]),
        math.dist(outer[0], outer[2]),
        math.dist(outer[0], outer[1]),
    )
    per = a + b + d
    ix = (a * outer[0][0] + b * outer[1][0] + d * outer[2][0]) / per
    iy = (a * outer[0][1] + b * outer[1][1] + d * outer[2][1]) / per
    area = (
        abs(
            (outer[1][0] - outer[0][0]) * (outer[2][1] - outer[0][1])
            - (outer[2][0] - outer[0][0]) * (outer[1][1] - outer[0][1])
        )
        / 2
    )
    inradius = 2 * area / per
    k = (inradius - r) / inradius
    inner = [(ix + (x - ix) * k, iy + (y - iy) * k) for x, y in outer]
    c.poly(inner)
    for i in range(3):
        x0, y0 = inner[i]
        x1, y1 = inner[(i + 1) % 3]
        c.line(x0, y0, x1, y1, 2 * r)
        c.disc(x0, y0, r)
    # the exclamation mark, cut out in the background colour
    c.rect(-0.045, -0.13, 0.045, 0.085, radius=0.03, fill=c.bg)
    c.disc(0, 0.17, 0.05, fill=c.bg)


def chat_lines(c):
    """Speech bubble with three lines of text: reading messages (a Slack reader)."""
    c.rect(-0.37, -0.31, 0.37, 0.15, radius=0.11)
    c.poly([(0.24, 0.11), (0.28, 0.35), (0.02, 0.11)])
    for y, x1 in ((-0.20, 0.27), (-0.08, 0.27), (0.04, 0.10)):
        c.rect(-0.27, y - 0.035, x1, y + 0.035, radius=0.035, fill=c.bg)


def gauge(c):
    """Half-circle dial with a needle pointing up and right: status, monitoring home."""
    cy, r, w = 0.15, 0.34, 0.09
    c.arc(0, cy, r, 180, 360, w)
    for a in (180, 360):  # round the arc's ends
        ex, ey = r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
        c.disc(ex, ey, w / 2)
    ang = math.radians(-52)
    tx, ty = 0.27 * math.cos(ang), cy + 0.27 * math.sin(ang)
    c.line(0, cy, tx, ty, 0.08)
    c.disc(tx, ty, 0.04)
    c.disc(0, cy, 0.105)


def pulse(c):
    """Heartbeat line with one sharp beat: health, monitoring."""
    w = 0.075
    pts = [
        (-0.38, 0.04),
        (-0.20, 0.04),
        (-0.11, -0.24),
        (0.03, 0.26),
        (0.13, -0.06),
        (0.19, 0.04),
        (0.38, 0.04),
    ]
    for (x0, y0), (x1, y1) in itertools.pairwise(pts):
        c.line(x0, y0, x1, y1, w)
    for x, y in pts:  # round the ends and the corners
        c.disc(x, y, w / 2)


MARKS = {
    f.__name__.replace("_", "-"): f
    for f in (
        flow,
        gear,
        megaphone,
        megaphone_notify,
        book,
        bubble,
        key_ai,
        plane,
        alert,
        chat_lines,
        gauge,
        pulse,
    )
}


def build(mark, col, background=WHITE, scale=0.80):
    """The turtle in `col` on `background`, with `mark` in its ring (or none), 1024 px."""
    global BG
    BG = background
    src = Image.open(fetch(*TURTLE)).convert("RGBA")
    box = src.getchannel("A").getbbox()
    mask = src.getchannel("A").crop(box)
    size = 1024 * SS
    img = Image.new("RGBA", (size, size), background)
    factor = scale * size / max(mask.size)
    mask = mask.resize(
        (round(mask.width * factor), round(mask.height * factor)), Image.LANCZOS
    )
    layer = Image.new("RGBA", mask.size, col)
    layer.putalpha(mask)
    off = ((size - mask.width) // 2, (size - mask.height) // 2)
    img.alpha_composite(layer, off)
    if mark:
        ctx = Ctx(
            img,
            off[0] + (RING_CX - box[0]) * factor,
            off[1] + (RING_CY - box[1]) * factor,
            RING_D * factor,
            col,
        )
        ctx.bg = background
        MARKS[mark](ctx)
    return img.resize((1024, 1024), Image.LANCZOS)


def tab_image(key, keep_corners=False):
    """A beamline tab, 1800 px. The bottom corners are transparent in the source: fill
    them with the tab colour (a Slack icon is a square) unless keep_corners is set."""
    name, sha, colour = tab_for(key)[1]
    tab = Image.open(fetch(f"tabs/{name}", sha)).convert("RGBA")
    if keep_corners:
        return tab
    base = Image.new("RGBA", tab.size, parse_colour(colour))
    base.alpha_composite(tab)
    return base


def check_targets(paths, force):
    clash = [p for p in paths if p.exists()]
    if clash and not force:
        sys.exit("Not overwriting (use --force): " + ", ".join(str(p) for p in clash))
    paths[0].parent.mkdir(parents=True, exist_ok=True)


def save(img, out, name, sizes, force, preview=True, preview_bg=(255, 255, 255)):
    """Write NAME-<size>.png (and NAME-preview.png) from a square image.

    The preview sheet is drawn on preview_bg, so a light turtle can be checked on a dark one."""
    out = Path(out)
    paths = [out / f"{name}-{n}.png" for n in sizes]
    pv = out / f"{name}-preview.png"
    check_targets(paths + ([pv] if preview else []), force)
    flat = img.convert("RGB") if img.getchannel("A").getextrema()[0] == 255 else img
    for n, path in zip(sizes, paths):
        (flat if n == img.width else flat.resize((n, n), Image.LANCZOS)).save(
            path, optimize=True
        )
        print(path)
    if preview:
        sizes_pv = (256, 64, 32, 20)
        sheet = Image.new(
            "RGB", (sum(sizes_pv) + 20 * (len(sizes_pv) + 1), 280), preview_bg
        )
        x = 20
        for sz in sizes_pv:
            small = img.convert("RGBA").resize((sz, sz), Image.LANCZOS)
            sheet.paste(small, (x, 10), small)
            x += sz + 20
        sheet.save(pv)
        print(pv)


def cmd_icon(a):
    bg = WHITE if a.background == "white" else CLEAR
    img = build(a.mark, parse_colour(a.colour), bg)
    save(
        img,
        a.out,
        a.name,
        DEFAULT_SIZES,
        a.force,
        not a.no_preview,
        parse_colour(a.preview_bg)[:3],
    )


def cmd_marks(a):
    for name, fn in sorted(MARKS.items()):
        print(f"{name:18} {fn.__doc__.splitlines()[0]}")


def cmd_tab(a):
    if a.list:
        for key, (_, _, colour) in TABS.items():
            print(f"{key:8} {colour}")
        return
    if not a.beamline or not a.name:
        sys.exit("tab needs a BEAMLINE and --name (or --list)")
    img = tab_image(a.beamline, a.keep_corners)
    img = img.resize((1024, 1024), Image.LANCZOS)
    save(img, a.out, a.name, DEFAULT_SIZES, a.force, not a.no_preview)


def cmd_recolour(a):
    sizes = tuple(int(x) for x in a.sizes.split(","))
    bg = WHITE if a.background == "white" else CLEAR
    img = build(None, parse_colour(a.colour), bg, a.scale)
    save(img, a.out, a.name, sizes, a.force, not a.no_preview)


def cmd_favicon(a):
    if bool(a.tab) == bool(a.colour):
        sys.exit("favicon needs exactly one of --colour (turtle) or --tab BEAMLINE")
    if a.tab:
        img = tab_image(a.tab, keep_corners=True).resize((1024, 1024), Image.LANCZOS)
    else:
        img = build(a.mark, parse_colour(a.colour), CLEAR)
    out = Path(a.out)
    ico = out / f"{a.name}.ico"
    paths = [out / f"{a.name}-{n}.png" for n in FAVICON_SIZES] + [ico]
    check_targets(paths, a.force)
    for n, path in zip(FAVICON_SIZES, paths):
        img.resize((n, n), Image.LANCZOS).save(path, optimize=True)
        print(path)
    img.resize((256, 256), Image.LANCZOS).save(
        ico, sizes=[(16, 16), (32, 32), (48, 48)]
    )
    print(ico)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, preview=True):
        p.add_argument("--out", default=".", help="output directory (default .)")
        p.add_argument("--force", action="store_true", help="overwrite existing files")
        p.add_argument(
            "--artwork-dir", help="a local NSLS2/artwork clone, not downloads"
        )
        if preview:
            p.add_argument("--no-preview", action="store_true")

    p = sub.add_parser("icon", help="turtle with a mark in the ring")
    p.add_argument("--mark", required=True, choices=sorted(MARKS))
    p.add_argument("--name", required=True, help="file name prefix")
    p.add_argument("--colour", default="teal")
    p.add_argument(
        "--background",
        choices=("white", "transparent"),
        default="white",
        help="white (default, for app icons) or transparent (for dark pages and bands)",
    )
    p.add_argument(
        "--preview-bg",
        default="#FFFFFF",
        help="colour of the preview sheet, to check a light icon (default white)",
    )
    common(p)
    p.set_defaults(fn=cmd_icon)

    p = sub.add_parser("marks", help="list the built-in marks")
    p.add_argument("--artwork-dir", help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_marks)

    p = sub.add_parser("tab", help="icon from a beamline tab")
    p.add_argument("beamline", nargs="?", help="port name, e.g. 8-ID or 23-ID-1")
    p.add_argument("--name", help="file name prefix")
    p.add_argument("--list", action="store_true", help="list beamlines and colours")
    p.add_argument(
        "--keep-corners", action="store_true", help="leave the corners transparent"
    )
    common(p)
    p.set_defaults(fn=cmd_tab)

    p = sub.add_parser("recolour", help="the plain turtle in any colour")
    p.add_argument("--name", required=True)
    p.add_argument("--colour", default="teal")
    p.add_argument(
        "--background", choices=("transparent", "white"), default="transparent"
    )
    p.add_argument("--sizes", default=",".join(map(str, DEFAULT_SIZES)))
    p.add_argument(
        "--scale", type=float, default=0.95, help="turtle size as a share of the image"
    )
    common(p)
    p.set_defaults(fn=cmd_recolour)

    p = sub.add_parser("favicon", help="favicon PNG set and .ico")
    p.add_argument("--name", required=True)
    p.add_argument("--colour", help="turtle colour")
    p.add_argument("--mark", choices=sorted(MARKS), help="mark in the turtle's ring")
    p.add_argument("--tab", help="use this beamline's tab instead of the turtle")
    common(p, preview=False)
    p.set_defaults(fn=cmd_favicon)

    args = ap.parse_args()
    global ARTWORK_DIR
    ARTWORK_DIR = getattr(args, "artwork_dir", None)
    args.fn(args)


if __name__ == "__main__":
    main()
