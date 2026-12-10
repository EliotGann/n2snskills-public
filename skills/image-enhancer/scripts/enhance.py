"""Analyse, enhance and compare images (screenshots, diagrams, photos).

Adapted from the image-enhancer skill in TheArchitectit/awesome-opencode-skills
(Apache-2.0); see NOTICE.md. The original files are never modified: results are
written next to them as `<name>-enhanced.<ext>` or `<name>-ai-<model>.<ext>`.

usage:
  enhance.py analyse PATH... [--at-width-in 5.7]
  enhance.py enhance PATH... [--scale 2 | --width 2400 | --for slides|web|print]
             [--ai fsrcnn|espcn|lapsrn|edsr] [--sharpen auto|off|AMOUNT]
             [--denoise auto|off|STRENGTH] [--kind auto|photo|graphics]
             [--format auto|png|jpg] [--out PATH] [--glob '*.png'] [--force]
  enhance.py compare PATH [--scale ... | --width ...] [--no-edsr] [--out FILE]

Plain enhancement uses OpenCV/Pillow only. --ai uses OpenCV's dnn_superres with a
small pretrained model downloaded once to ~/.cache/image-enhancer/models/ and
checked against a pinned SHA-256. AI upscaling can invent detail: do not use it for
data, plots or anything that must stay accurate.
"""

import argparse
import hashlib
import math
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

CACHE = (
    Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    / "image-enhancer"
    / "models"
)
IMG_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
OUTPUT_MARKS = ("-enhanced", "-ai-", "-compare")
FOR_WIDTH = {"slides": 2400, "web": 1600, "print": 4800}

# model -> (OpenCV name, file stem, GitHub repo, commit, path template, {scale: sha256})
MODELS = {
    "fsrcnn": (
        "fsrcnn",
        "FSRCNN",
        "Saafke/FSRCNN_Tensorflow",
        "6a4812c4ef1c4f5947d79beafa32a05a6eb4a94d",
        "models/FSRCNN_x{s}.pb",
        {
            2: "366b33f0084c7b3f2bf6724f0a2c77bca94fcec9d7b6d72389d330073b380d5c",
            3: "efd38655a815908c6c8954db6052f128e76a735f1de657894c477d0dc0b64481",
            4: "5c68d18db561aed8ead4ffedf1b897ea615baaf60ebf6c35f8e641f8fa4a21bf",
        },
    ),
    "espcn": (
        "espcn",
        "ESPCN",
        "fannymonori/TF-ESPCN",
        "5c628eca82028161a53e1265cc3a5b571ab8625f",
        "export/ESPCN_x{s}.pb",
        {
            2: "59f77351e1d7c0057bf6fe088b4a8a07e42c468c8c8aebb674a6b4ea1823221d",
            3: "0e667db7a431d14c32568ed79bf21701a64df8b1d162e48ca1f8800affe2c2b3",
            4: "e403f06309229cf36009cd8fb0da032ba7643fae9f15cf94fe562e8edf8fef47",
        },
    ),
    "edsr": (
        "edsr",
        "EDSR",
        "Saafke/EDSR_Tensorflow",
        "06c7bd65b0305c2955328f8f2721ea86c341f660",
        "models/EDSR_x{s}.pb",
        {
            2: "585623221baa070279a0d1e7e113a4c3faba0f318ca7fdd9a65d9afc0763d9b4",
            3: "3baa3740fdb8ee9c52f1a41d69fa74cb9feef0fa9bfeec24f0ee58b928068e9a",
            4: "dd35ce3cae53ecee2d16045e08a932c3e7242d641bb65cb971d123e06904347f",
        },
    ),
    "lapsrn": (
        "lapsrn",
        "LapSRN",
        "fannymonori/TF-LapSRN",
        "fc51c90af1b5801a357abc919160d7ff4f24b997",
        "export/LapSRN_x{s}.pb",
        {
            2: "f59c86e6835bbca646dbd81588f07820dfe3bd09e3702976ae2d90b5fc0f0b21",
            4: "d3e95c93cafae5ce5a8ed57ce9abf07f2de58da8c5d6d656b766774969835ee2",
            8: "a00211938b2b4c7d23691525a9267d9d0bbb345cdb9f38a7fc917414a5a1884f",
        },
    ),
}


def log(msg):
    print(msg, file=sys.stderr)


def fail(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------- image I/O ----------


def load(path):
    """-> (BGR uint8 array, alpha uint8 array or None, source format string)."""
    im = Image.open(path)
    fmt = (im.format or "").upper()
    im = ImageOps.exif_transpose(im)
    has_alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
    if has_alpha:
        rgba = np.array(im.convert("RGBA"))
        return (
            cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR),
            rgba[:, :, 3].copy(),
            fmt,
        )
    return cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2BGR), None, fmt


def save(path, bgr, alpha, fmt, quality):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    # The format is passed explicitly: without it Pillow follows the file suffix.
    if alpha is not None:
        Image.fromarray(np.dstack([rgb, alpha]), "RGBA").save(
            path, format="PNG", optimize=True
        )
    elif fmt == "jpg":
        Image.fromarray(rgb).save(
            path, format="JPEG", quality=quality, optimize=True, subsampling=0
        )
    else:
        Image.fromarray(rgb).save(path, format="PNG", optimize=True)


# ---------- measurements ----------


def classify(bgr):
    """'graphics' (screenshot, diagram, logo: few distinct colours) or 'photo'."""
    h, w = bgr.shape[:2]
    k = min(1.0, 512 / max(h, w))
    small = cv2.resize(
        bgr, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_NEAREST
    )
    q = (small >> 3).astype(np.uint32)
    packed = (q[:, :, 0] << 10) | (q[:, :, 1] << 5) | q[:, :, 2]
    return "graphics" if len(np.unique(packed)) < 4000 else "photo"


def sharpness(gray):
    """Variance of the Laplacian: high is sharp, low is soft."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def noise_sigma(gray):
    """Immerkaer's fast noise estimate (standard deviation, 0-255 scale)."""
    h, w = gray.shape
    if h < 4 or w < 4:
        return 0.0
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float64)
    conv = cv2.filter2D(gray.astype(np.float64), -1, kernel)[1:-1, 1:-1]
    return float(math.sqrt(math.pi / 2) / 6 * np.abs(conv).mean())


def blockiness(gray):
    """Ratio of gradients across 8x8 block borders to those inside blocks (JPEG artefacts > ~1.15)."""
    g = gray.astype(np.float64)
    if g.shape[1] < 32:
        return 1.0
    d = np.abs(np.diff(g, axis=1))
    cols = np.arange(d.shape[1])
    border = d[:, cols % 8 == 7].mean()
    inner = d[:, cols % 8 != 7].mean()
    return float(border / inner) if inner > 0 else 1.0


def gather(path):
    bgr, alpha, fmt = load(path)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return {
        "bgr": bgr,
        "alpha": alpha,
        "fmt": fmt,
        "kind": classify(bgr),
        "sharp": sharpness(gray),
        "noise": noise_sigma(gray),
        "block": blockiness(gray) if fmt == "JPEG" else None,
    }


# ---------- models ----------


def model_file(name, scale):
    _cvname, stem, repo, commit, tmpl, shas = MODELS[name]
    dest = CACHE / f"{stem}_x{scale}.pb"
    want = shas[scale]

    def ok(p):
        return p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() == want

    if ok(dest):
        return dest
    url = f"https://github.com/{repo}/raw/{commit}/{tmpl.format(s=scale)}"
    log(f"downloading {stem} x{scale} model (one time) from {url}")
    CACHE.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        url, headers={"User-Agent": "image-enhancer-skill/1.0"}
    )
    with tempfile.NamedTemporaryFile(dir=CACHE, suffix=".part", delete=False) as tmp:
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                tmp.write(resp.read())
        except Exception as e:  # noqa: BLE001 - network errors come in many types
            Path(tmp.name).unlink(missing_ok=True)
            fail(f"could not download {url}: {e}")
    part = Path(tmp.name)
    if not ok(part):
        part.unlink(missing_ok=True)
        fail(
            f"checksum mismatch for {stem} x{scale}: refusing to use the downloaded file"
        )
    part.replace(dest)
    return dest


def choose_scale(name, factor):
    scales = sorted(MODELS[name][5])
    for s in scales:
        if s >= math.ceil(factor - 1e-9):
            return s
    return scales[-1]


def upscale_ai(bgr, name, factor):
    scale = choose_scale(name, factor)
    path = model_file(name, scale)
    sr = cv2.dnn_superres.DnnSuperResImpl_create()
    sr.readModel(str(path))
    sr.setModel(MODELS[name][0], scale)
    if bgr.shape[0] * bgr.shape[1] > 1_500_000:
        log("warning: a large image with an AI model will be slow on the CPU")
    return sr.upsample(bgr), scale


# ---------- processing ----------


def target_size(shape, args):
    h, w = shape[:2]
    if getattr(args, "width", None):
        s = args.width / w
    elif getattr(args, "scale", None):
        s = args.scale
    elif getattr(args, "for_", None):
        s = max(1.0, FOR_WIDTH[args.for_] / w)
    else:
        s = 2.0
    return max(1, round(w * s)), max(1, round(h * s)), s


def unsharp(bgr, amount, radius):
    if amount <= 0:
        return bgr
    blur = cv2.GaussianBlur(bgr, (0, 0), radius)
    return cv2.addWeighted(bgr, 1 + amount, blur, -amount, 0)


def process(info, args, ai=None):
    """-> (bgr, alpha, report lines)."""
    bgr, alpha, kind = (
        info["bgr"],
        info["alpha"],
        args.kind if args.kind != "auto" else info["kind"],
    )
    notes = [f"kind: {kind}"]

    # 1. denoise at the original size
    h = None
    if args.denoise == "auto":
        if kind == "photo" and info["noise"] > 3:
            h = min(10.0, max(3.0, info["noise"]))
        elif kind == "photo" and info["block"] and info["block"] > 1.15:
            h = 4.0
    elif args.denoise != "off":
        h = float(args.denoise)
    if h:
        bgr = cv2.fastNlMeansDenoisingColored(bgr, None, h, h, 7, 21)
        notes.append(f"denoised (strength {h:.1f})")

    # 2. upscale
    tw, th, factor = target_size(bgr.shape, args)
    if ai:
        up, used = upscale_ai(bgr, ai, max(factor, 1.0001))
        notes.append(f"AI upscaled with {ai} x{used}")
        if up.shape[1] != tw or up.shape[0] != th:
            up = cv2.resize(up, (tw, th), interpolation=cv2.INTER_LANCZOS4)
            notes.append(f"resized to {tw}x{th}")
        bgr = up
    elif factor > 1.0001:
        interp = cv2.INTER_LANCZOS4 if kind == "graphics" else cv2.INTER_CUBIC
        bgr = cv2.resize(bgr, (tw, th), interpolation=interp)
        notes.append(
            f"upscaled to {tw}x{th} ({'Lanczos' if kind == 'graphics' else 'bicubic'})"
        )
    elif (tw, th) != (bgr.shape[1], bgr.shape[0]):
        # an explicit --width or --scale below 1 (--for never asks for less than 1x)
        bgr = cv2.resize(bgr, (tw, th), interpolation=cv2.INTER_AREA)
        notes.append(f"downscaled to {tw}x{th} (area averaging)")
    if alpha is not None and alpha.shape[:2] != bgr.shape[:2]:
        alpha = cv2.resize(
            alpha, (bgr.shape[1], bgr.shape[0]), interpolation=cv2.INTER_LINEAR
        )

    # 3. sharpen
    if args.sharpen == "auto":
        if kind == "graphics":
            amount, radius = 0.3, 1.0
        else:
            amount = 0.6 if info["sharp"] < 80 else 0.4 if info["sharp"] < 300 else 0.2
            radius = 1.2
    elif args.sharpen == "off":
        amount, radius = 0, 1.0
    else:
        amount, radius = float(args.sharpen), 1.2
    if amount > 0:
        bgr = unsharp(bgr, amount, radius)
        notes.append(f"sharpened (amount {amount})")
    return bgr, alpha, notes


def out_name(path, args, ai, bgr_alpha):
    mark = f"-ai-{ai}" if ai else "-enhanced"
    fmt = args.format
    if fmt == "auto":
        src = path.suffix.lower()
        fmt = "jpg" if src in (".jpg", ".jpeg") else "png"
    if bgr_alpha is not None:
        fmt = "png"
    return fmt, path.with_name(
        path.stem + mark + "." + ("jpg" if fmt == "jpg" else "png")
    )


def gather_paths(paths, pattern):
    """-> (image paths, number of requested paths that do not exist)."""
    out = []
    missing = 0
    for p in map(Path, paths):
        if p.is_dir():
            for f in sorted(p.glob(pattern or "*")):
                if f.suffix.lower() in IMG_EXT and not any(
                    m in f.stem for m in OUTPUT_MARKS
                ):
                    out.append(f)
        elif p.is_file():
            out.append(p)
        else:
            log(f"not found: {p}")
            missing += 1
    return out, missing


# ---------- commands ----------


def cmd_analyse(args):
    paths, missing = gather_paths(args.paths, args.glob)
    status = 1 if missing else 0
    for p in paths:
        try:
            info = gather(p)
        except Exception as e:  # noqa: BLE001 - corrupt files raise many types
            log(f"{p}: cannot read ({e})")
            status = 1
            continue
        h, w = info["bgr"].shape[:2]
        print(f"{p}")
        print(
            f"  size: {w}x{h} ({w * h / 1e6:.2f} MP), format {info['fmt'] or '?'}, "
            f"{'with' if info['alpha'] is not None else 'no'} alpha, file {p.stat().st_size / 1024:.0f} KB"
        )
        print(f"  kind: {info['kind']}")
        s = info["sharp"]
        verdict = "soft/blurry" if s < 80 else "fairly sharp" if s < 300 else "sharp"
        if info["kind"] == "graphics":
            verdict += " (flat graphics: this number matters less)"
        print(f"  sharpness: {s:.0f} (Laplacian variance), {verdict}")
        n = info["noise"]
        print(f"  noise: {n:.1f} (std dev), {'noticeable' if n > 3 else 'low'}")
        if info["block"] is not None:
            b = info["block"]
            print(
                f"  JPEG blockiness: {b:.2f}, {'visible artefacts' if b > 1.15 else 'low'}"
            )
        if args.at_width_in:
            print(
                f"  at {args.at_width_in:g} in wide: {w / args.at_width_in:.0f} dpi "
                f"(want 150+; {math.ceil(150 * args.at_width_in)} px wide would reach it)"
            )
    return status


def cmd_enhance(args):
    ai = args.ai
    paths, missing = gather_paths(args.paths, args.glob)
    status = 1 if missing else 0
    if not paths:
        fail("no images found")
    inputs = {p.resolve() for p in paths}  # none of these may be overwritten
    for p in paths:
        try:
            info = gather(p)
            # processing never adds or removes the alpha channel, so the output name
            # is known now and an existing output is found before any slow work
            alpha = info["alpha"]
            fmt, out = out_name(p, args, ai, alpha)
            if args.out:
                o = Path(args.out)
                as_dir = (
                    args.out.endswith(("/", os.sep)) or o.is_dir() or len(paths) > 1
                )
                out = o / out.name if as_dir else o
                out.parent.mkdir(parents=True, exist_ok=True)
                if not as_dir and alpha is None and args.format == "auto":
                    # an explicit output file name decides the format
                    fmt = {".jpg": "jpg", ".jpeg": "jpg", ".png": "png"}.get(
                        out.suffix.lower(), fmt
                    )
                ok_suffix = (".jpg", ".jpeg") if fmt == "jpg" else (".png",)
                if out.suffix.lower() not in ok_suffix:
                    fixed = out.with_suffix(".jpg" if fmt == "jpg" else ".png")
                    log(
                        f"{out.name}: writing {fmt.upper()}, so it is named {fixed.name}"
                    )
                    out = fixed
            if out.resolve() in inputs:
                fail(f"refusing to overwrite an input file: {out}")
            if out.exists() and not args.force:
                log(f"{out} exists; use --force to overwrite")
                status = 1
                continue
            bgr, alpha, notes = process(info, args, ai)
            save(out, bgr, alpha, fmt, args.quality)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001 - corrupt files raise many types
            log(f"{p}: failed ({e})")
            status = 1
            continue
        h0, w0 = info["bgr"].shape[:2]
        h1, w1 = bgr.shape[:2]
        print(f"{p} -> {out}")
        print(
            f"  {w0}x{h0} -> {w1}x{h1}; "
            + "; ".join(notes)
            + f"; {out.stat().st_size / 1024:.0f} KB"
        )
        print("  original left untouched")
    return status


def label_font(size):
    for f in (
        Path.home() / ".cache" / "bnl-pptx" / "fonts" / "LiberationSans-Bold.ttf",
    ):
        if f.exists():
            return ImageFont.truetype(str(f), size)
    return ImageFont.load_default()


def cmd_compare(args):
    p = Path(args.paths[0])
    out = Path(args.out) if args.out else p.with_name(p.stem + "-compare.png")
    if out.resolve() == p.resolve():
        fail("refusing to overwrite the input file")
    if out.exists() and not args.force:
        fail(f"{out} exists; use --force to overwrite")
    info = gather(p)
    tw, th, _ = target_size(info["bgr"].shape, args)
    base = argparse.Namespace(
        **{**vars(args), "denoise": "auto", "sharpen": "auto", "kind": "auto"}
    )
    panels = [
        (
            "original (nearest)",
            cv2.resize(info["bgr"], (tw, th), interpolation=cv2.INTER_NEAREST),
        )
    ]
    plain, _, _ = process(info, base, None)
    panels.append(("plain enhance", plain))
    models = ["fsrcnn"] + ([] if args.no_edsr else ["edsr"])
    for m in models:
        enhanced, _, _ = process(info, base, m)
        panels.append((f"AI {m} (can invent detail)", enhanced))

    pw = 520
    font = label_font(24)
    crop_w, crop_h = int(tw * 0.35), int(th * 0.35)
    cx, cy = (tw - crop_w) // 2, (th - crop_h) // 2
    cells = []
    for label, img in panels:
        full = cv2.resize(
            img, (pw, max(1, round(pw * th / tw))), interpolation=cv2.INTER_AREA
        )
        crop = img[cy : cy + crop_h, cx : cx + crop_w]
        crop = cv2.resize(
            crop,
            (pw, max(1, round(pw * crop_h / crop_w))),
            interpolation=cv2.INTER_NEAREST,
        )
        cells.append((label, full, crop))
    fh = max(c[1].shape[0] for c in cells)
    ch = max(c[2].shape[0] for c in cells)
    pad, head = 12, 36
    W = len(cells) * (pw + pad) + pad
    H = pad + head + fh + pad + head + ch + pad
    sheet = Image.new("RGB", (W, H), "#DDDDDD")
    d = ImageDraw.Draw(sheet)
    for i, (label, full, crop) in enumerate(cells):
        x = pad + i * (pw + pad)
        d.text((x, pad), label, fill="#222222", font=font)
        sheet.paste(
            Image.fromarray(cv2.cvtColor(full, cv2.COLOR_BGR2RGB)), (x, pad + head)
        )
        d.text((x, pad + head + fh + pad), "centre, zoomed", fill="#222222", font=font)
        sheet.paste(
            Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)),
            (x, pad + head + fh + pad + head),
        )
    sheet.save(out, format="PNG", optimize=True)
    print(
        f"wrote {out}  (target {tw}x{th}; panels: "
        + ", ".join(l for l, _ in panels)
        + ")"
    )
    return 0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def size_opts(s):
        g = s.add_mutually_exclusive_group()
        g.add_argument("--scale", type=float, help="upscale factor (default 2)")
        g.add_argument("--width", type=int, help="target width in pixels")
        g.add_argument(
            "--for",
            dest="for_",
            choices=sorted(FOR_WIDTH),
            help="target use: slides 2400 px, web 1600, print 4800 (never downsizes)",
        )

    a = sub.add_parser("analyse")
    a.add_argument("paths", nargs="+")
    a.add_argument(
        "--at-width-in",
        type=float,
        help="show the dpi if the image is this many inches wide",
    )
    a.add_argument("--glob")
    a.set_defaults(fn=cmd_analyse)

    e = sub.add_parser("enhance")
    e.add_argument("paths", nargs="+")
    size_opts(e)
    e.add_argument(
        "--ai", choices=sorted(MODELS), help="AI upscaling model (off by default)"
    )
    e.add_argument("--sharpen", default="auto")
    e.add_argument("--denoise", default="auto")
    e.add_argument("--kind", choices=["auto", "photo", "graphics"], default="auto")
    e.add_argument("--format", choices=["auto", "png", "jpg"], default="auto")
    e.add_argument("--quality", type=int, default=90, help="JPEG quality (default 90)")
    e.add_argument("--out")
    e.add_argument("--glob")
    e.add_argument("--force", action="store_true")
    e.set_defaults(fn=cmd_enhance)

    c = sub.add_parser("compare")
    c.add_argument("paths", nargs=1)
    size_opts(c)
    c.add_argument("--no-edsr", action="store_true", help="skip the slow EDSR panel")
    c.add_argument("--out")
    c.add_argument("--force", action="store_true")
    c.add_argument("--quality", type=int, default=90)
    c.add_argument("--format", default="auto")
    c.add_argument("--ai", default=None)
    c.set_defaults(fn=cmd_compare)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
