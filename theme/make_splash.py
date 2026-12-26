#!/usr/bin/env python3
"""The WAVE OS boot splash: what the LCD shows from power-on until the launcher starts.

Writes theme/out/splash/waveos-splash.png (320x170, as seen) and waveos-splash.rgb565: the
picture in the panel's own order (portrait 170x320, rotated, RGB565 big-endian), which
src/system/wave-splash puts into M5's boot splash file on the device.

All drawn here: black, a few thin white wave lines, the WAVE OS wordmark (Inter, OFL).
"""
import math
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from make_theme import ui_font                      # noqa: E402

W, H, SS = 320, 170, 4
OUT = os.path.join(HERE, "out", "splash")


def waves(img):
    """Thin lines that swell and fade like the home screen's wave, drawn as polylines."""
    d = ImageDraw.Draw(img)
    big_w, big_h = img.size
    for k in range(7):
        amp = (17 + 4.5 * k) * SS
        phase = 0.55 * k
        base = (H * 0.70 + 2.2 * k) * SS
        pts = []
        for i in range(0, big_w + 1, SS):
            t = i / big_w
            env = math.sin(math.pi * t) ** 1.6              # thin at the edges, full in the middle
            y = base - amp * env * math.sin(2 * math.pi * (0.85 * t) + phase)
            pts.append((i, y))
        shade = int(150 - 17 * k)
        d.line(pts, fill=(shade, shade, shade + 4), width=max(1, int(SS * (1.1 if k == 0 else 0.8))))


def splash():
    big = Image.new("RGB", (W * SS, H * SS), (0, 0, 0))
    waves(big)
    img = big.resize((W, H), Image.LANCZOS)
    # fade the lines towards the edges so the wordmark sits on black
    fade = Image.new("L", (W, H), 0)
    fd = ImageDraw.Draw(fade)
    for x in range(W):
        e = min(1.0, min(x, W - 1 - x) / 70)
        fd.line([(x, 0), (x, H)], fill=int(255 * e))
    img = Image.composite(img, Image.new("RGB", (W, H)), fade)

    d = ImageDraw.Draw(img)
    word = ui_font(34, "display")
    text = "WAVE OS"
    spacing = 5
    widths = [d.textlength(c, font=word) for c in text]
    total = sum(widths) + spacing * (len(text) - 1)
    x = (W - total) / 2
    top = 44
    for c, w in zip(text, widths):
        d.text((x, top), c, font=word, fill=(245, 245, 247))
        x += w + spacing
    small = ui_font(10, "medium")
    cap = "C A R D P U T E R   Z E R O"
    d.text(((W - d.textlength(cap, font=small)) / 2, top + 44), cap, font=small, fill=(120, 120, 126))
    return img


def panel_rgb565(img):
    """The panel is portrait 170x320; the landscape picture reads upright turned 90 degrees."""
    portrait = img.rotate(90, expand=True)              # (170, 320), like M5's splash.bmp
    assert portrait.size == (170, 320)
    out = bytearray()
    for r, g, b in portrait.getdata():
        v = ((r * 31 + 127) // 255) << 11 | ((g * 63 + 127) // 255) << 5 | ((b * 31 + 127) // 255)
        out += v.to_bytes(2, "big")
    return bytes(out)


def panel_bmp(img):
    """The same picture as a 16-bit BMP (170x320, RGB565 bitfields, rows bottom-up): the format
    M5's fb_load draws on the LCD once Linux starts, the step after the bootloader's splash."""
    import struct
    portrait = img.rotate(90, expand=True)
    w, h = portrait.size
    px = portrait.load()
    rows = bytearray()
    # fb_load copies the rows in file order (top row first) although the header says
    # bottom-up: its own built-in M5 logo is stored that way (checked: it is M5's
    # splash.bmp flipped top to bottom), so the rows go top first here too
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y][:3]
            v = ((r * 31 + 127) // 255) << 11 | ((g * 63 + 127) // 255) << 5 | ((b * 31 + 127) // 255)
            rows += v.to_bytes(2, "little")
    off = 14 + 124
    head = struct.pack("<2sIHHI", b"BM", off + len(rows), 0, 0, off)
    v5 = struct.pack("<IiiHHIIiiII", 124, w, h, 1, 16, 3, len(rows), 2835, 2835, 0, 0)
    v5 += struct.pack("<IIII", 0xF800, 0x07E0, 0x001F, 0) + b"BGRs" + bytes(36) + bytes(12)
    v5 += struct.pack("<IIII", 2, 0, 0, 0)
    assert len(v5) == 124
    return head + v5 + bytes(rows)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    img = splash()
    img.save(os.path.join(OUT, "waveos-splash.png"))
    with open(os.path.join(OUT, "waveos-splash.rgb565"), "wb") as f:
        f.write(panel_rgb565(img))
    with open(os.path.join(OUT, "waveos-splash.bmp"), "wb") as f:
        f.write(panel_bmp(img))
    print(os.path.join(OUT, "waveos-splash.png"))
