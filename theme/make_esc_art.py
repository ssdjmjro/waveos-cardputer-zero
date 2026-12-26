#!/usr/bin/env python3
"""The "hold Esc" pill the launcher draws over an app while Esc is held: pre-rendered here
(smooth edges, the WAVE font) into a C header of RGBA pixels plus, for the ring, each pixel's
angle, so the launcher only blends and fills the ring clockwise as the 3 s pass.

Writes launcher/src/ext_components/cp0_lvgl/src/cp0/cp0_esc_hold_art.h and a preview PNG."""
import math, os, sys
from PIL import Image, ImageDraw, ImageFilter
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("WAVE_SHARE", os.path.join(ROOT, "build/theme/share/waveos"))
from wavekit import theme

SS = 4
W, H = 178, 36                     # the pill
RX, RY, RR, RT = 18, 18, 10.5, 2.6  # ring centre, radius, thickness
TEXT = "Hold Esc to close"


def card():
    big = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    d.rounded_rectangle((0, 0, W * SS - 1, H * SS - 1), radius=H * SS // 2, fill=(70, 70, 76, 255))
    d.rounded_rectangle((SS, SS, W * SS - 1 - SS, H * SS - 1 - SS), radius=H * SS // 2 - SS, fill=(16, 16, 18, 244))
    d.ellipse(((RX - RR) * SS, (RY - RR) * SS, (RX + RR) * SS, (RY + RR) * SS), outline=(58, 58, 64, 255),
              width=int(RT * SS))
    img = big.resize((W, H), Image.LANCZOS)
    f = theme.font("medium", 13)
    d = ImageDraw.Draw(img)
    tw = theme.text_w(f, TEXT)
    x0 = RX + RR + 9
    d.text((x0 + (W - 10 - x0 - tw) / 2, H / 2), TEXT, font=f, fill=(244, 244, 246, 255), anchor="lm")
    return img


def ring():
    """coverage (0-255) of the ring and each pixel's angle (0-255 clockwise from 12 o'clock)"""
    big = Image.new("L", (W * SS, H * SS), 0)
    ImageDraw.Draw(big).ellipse(((RX - RR) * SS, (RY - RR) * SS, (RX + RR) * SS, (RY + RR) * SS),
                                outline=255, width=int(RT * SS))
    cov = big.resize((W, H), Image.LANCZOS)
    ang = Image.new("L", (W, H), 0)
    px = ang.load()
    for y in range(H):
        for x in range(W):
            a = math.atan2(x + 0.5 - RX, -(y + 0.5 - RY)) % (2 * math.pi)
            px[x, y] = min(255, int(a / (2 * math.pi) * 256))
    return cov, ang


def main():
    c = card()
    cov, ang = ring()
    out = os.path.join(ROOT, "launcher/src/ext_components/cp0_lvgl/src/cp0/cp0_esc_hold_art.h")
    rows = []
    cp, kp, ap = c.load(), cov.load(), ang.load()
    for y in range(H):
        for x in range(W):
            r, g, b, a = cp[x, y]
            rows.append(f"{r},{g},{b},{a},{kp[x, y]},{ap[x, y]}")
    with open(out, "w") as f:
        f.write("/* made by theme/make_esc_art.py: do not edit */\n#pragma once\n#include <cstdint>\n\n"
                "namespace cp0_esc_hold_art {\n"
                f"inline constexpr int W = {W}, H = {H};\n"
                "/* per pixel: card R, G, B, A, ring coverage, ring angle (0-255 clockwise from the top) */\n"
                "inline constexpr std::uint8_t kPixels[] = {\n")
        for i in range(0, len(rows), 8):
            f.write("    " + ",".join(rows[i:i + 8]) + ",\n")
        f.write("};\n} // namespace cp0_esc_hold_art\n")
    # previews at 0, 40 %, 80 % over a busy background
    prev = Image.new("RGB", (320, 3 * 48), (30, 60, 90))
    dd = ImageDraw.Draw(prev)
    for i in range(0, 320, 16):
        dd.line((i, 0, i + 80, 144), fill=(200, 200, 120), width=3)
    for k, p in enumerate((0.0, 0.4, 0.8)):
        lay = c.copy()
        fill = Image.new("RGBA", (W, H), (245, 245, 247, 0))
        m = Image.eval(ang, lambda v, p=p: 255 if v < p * 256 else 0)
        alpha = Image.composite(cov, Image.new("L", (W, H), 0), m)
        fill.putalpha(alpha)
        lay = Image.alpha_composite(lay, fill)
        prev.paste(lay, ((320 - W) // 2, 6 + 48 * k), lay)
    prev.save(os.path.join(ROOT, "theme/out/esc-hold-preview.png"))
    print(out)


if __name__ == "__main__":
    main()
