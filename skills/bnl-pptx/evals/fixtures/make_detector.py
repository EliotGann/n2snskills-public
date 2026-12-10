"""Write detector.png, the picture used by eval 2: a synthetic 1200x800 "detector" image.

Run from this folder: pixi exec --quiet -s pillow -- python make_detector.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

W, H = 1200, 800
img = Image.new("RGB", (W, H), "#dde7ec")
d = ImageDraw.Draw(img)
d.rectangle([150, 100, 1050, 700], fill="#494b4d", outline="#105c78", width=12)
for i in range(6):
    for j in range(4):
        x, y = 190 + i * 140, 140 + j * 140
        d.rectangle(
            [x, y, x + 120, y + 120], fill="#105c78", outline="#00addc", width=4
        )
d.ellipse([560, 330, 640, 410], fill="#f68b1f")
img.save(Path(__file__).with_name("detector.png"), optimize=True)
