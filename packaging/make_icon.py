# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=10"]
# ///
"""Draw the Binjari icon (a server rack: two free GPUs, one busy) for every platform.

    uv run packaging/make_icon.py

Writes:
  macos/AppIcon.icns     the classic icon: the rack on Apple's squircle tile
  macos/AppIcon.icon/    the macOS 26+ icon (full-bleed artwork that the system masks);
                         macos/build_app.sh compiles it with actool when Xcode is present
  windows/binjari.ico    the rack on a rounded tile that fills the frame
"""

import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
S = 1024
TOP, BOTTOM = (40, 56, 96), (14, 20, 38)


def gradient() -> Image.Image:
    column = Image.new("RGB", (1, S))
    for y in range(S):
        t = y / (S - 1)
        column.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    return column.resize((S, S)).convert("RGBA")


def squircle_mask(margin: int = 100, exponent: float = 5.0, oversample: int = 4) -> Image.Image:
    """Superellipse |x|^n + |y|^n <= 1 on Apple's grid (an 824 px tile 100 px from each edge).
    macOS shows a classic icon unframed only when its opaque shape is this tile."""
    big = S * oversample
    half = (S - 2 * margin) * oversample / 2
    mask = Image.new("L", (big, big), 0)
    px = mask.load()
    c = big / 2
    for y in range(big):
        dy = abs((y + 0.5 - c) / half)
        if dy > 1:
            continue
        dx_max = (1 - dy**exponent) ** (1 / exponent) * half
        for x in range(int(c - dx_max), int(c + dx_max) + 1):
            px[x, y] = 255
    return mask.resize((S, S), Image.LANCZOS)


def draw_rack(icon: Image.Image, scale: float = 1.0) -> Image.Image:
    """Three rack units centred on the canvas; scale grows them for full-bleed artwork."""
    def v(n: float) -> int:
        return round(n * scale)

    d = ImageDraw.Draw(icon)
    width, height, gap = v(564), v(150), v(46)
    left, right = (S - width) // 2, (S + width) // 2
    top0 = (S - (3 * height + 2 * gap)) // 2
    leds = [(52, 211, 153), (52, 211, 153), (251, 191, 36)]  # two free, one busy
    for i, led in enumerate(leds):
        top = top0 + i * (height + gap)
        d.rounded_rectangle((left, top + v(8), right, top + height + v(8)), v(34), fill=(6, 10, 22))  # unit shadow
        d.rounded_rectangle((left, top, right, top + height), v(34), fill=(226, 232, 240))
        d.rounded_rectangle((left + v(10), top + v(10), right - v(10), top + v(40)), v(24), fill=(241, 245, 249))
        for k in range(4):  # vent slots
            x = left + v(70) + k * v(46)
            d.rounded_rectangle((x, top + v(45), x + v(22), top + height - v(45)), v(11), fill=(148, 163, 184))
        cx, cy, r = right - v(90), top + height // 2, v(26)  # status LED with glow
        glow = Image.new("L", (S, S), 0)
        ImageDraw.Draw(glow).ellipse((cx - r - v(14), cy - r - v(14), cx + r + v(14), cy + r + v(14)), fill=150)
        icon.paste(led + (255,), (0, 0), glow.filter(ImageFilter.GaussianBlur(v(12))))
        d = ImageDraw.Draw(icon)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=led)
        d.ellipse((cx - r + v(9), cy - r + v(7), cx - v(2), cy - v(4)), fill=(255, 255, 255, 140))
    return icon


def write_icns(master: Image.Image, path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            master.resize((size, size), Image.LANCZOS).save(iconset / f"icon_{size}x{size}.png")
            master.resize((size * 2, size * 2), Image.LANCZOS).save(iconset / f"icon_{size}x{size}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(path)], check=True)


def write_icon_composer(artwork: Image.Image, folder: Path) -> None:
    (folder / "Assets").mkdir(parents=True, exist_ok=True)
    artwork.save(folder / "Assets" / "artwork.png")
    spec = {
        "groups": [{"layers": [{"image-name": "artwork.png", "name": "artwork"}]}],
        "supported-platforms": {"squares": ["macOS"]},
    }
    (folder / "icon.json").write_text(json.dumps(spec, indent=2) + "\n")


def main() -> None:
    classic = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    classic.paste(gradient(), (0, 0), squircle_mask())
    classic = draw_rack(classic)

    # Windows: crop to the tile so the icon fills its frame like other Windows apps.
    tile = classic.crop((100, 100, 924, 924)).resize((256, 256), Image.LANCZOS)
    (HERE / "windows").mkdir(exist_ok=True)
    tile.save(HERE / "windows" / "binjari.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])

    if Path("/usr/bin/iconutil").exists():
        write_icns(classic, HERE / "macos" / "AppIcon.icns")
    write_icon_composer(draw_rack(gradient(), scale=1.22), HERE / "macos" / "AppIcon.icon")
    print("wrote packaging/macos/AppIcon.icns, packaging/macos/AppIcon.icon, packaging/windows/binjari.ico")


if __name__ == "__main__":
    main()
