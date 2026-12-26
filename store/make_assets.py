#!/usr/bin/env python3
"""The App Store icon (store/icon.png, 256x256): WAVE's own line glyph on a dark rounded tile.

(Screenshots in store/screenshots/ are taken from the emulator running the package: 320x170.)
"""
import os, sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "theme"))
from wavekit import theme as T                     # noqa: E402
from make_theme import icon                        # noqa: E402

PX, SS = 256, 4


def store_icon():
    big = PX * SS
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=int(big * 0.22), fill=255)
    bg = T.dgradient(big, big, (38, 40, 46), (10, 10, 12)).convert("RGBA")
    tile.paste(bg, (0, 0), mask)
    # hairline edge, like the launcher's tiles
    ImageDraw.Draw(tile).rounded_rectangle((SS, SS, big - 1 - SS, big - 1 - SS), radius=int(big * 0.21),
                                           outline=(255, 255, 255, 34), width=SS * 2)
    tile = tile.resize((PX, PX), Image.LANCZOS)
    g = icon("wave", 176, stroke=7.5)
    tile.alpha_composite(g, ((PX - g.width) // 2, (PX - g.height) // 2))
    return tile


if __name__ == "__main__":
    out = os.path.join(HERE, "icon.png")
    store_icon().save(out, optimize=True)
    print(out)
