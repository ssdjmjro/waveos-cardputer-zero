#!/usr/bin/env python3
"""Build the WAVE OS look from the three wave artworks.

out/share/waveos/      bg/*.png (dimmed app backgrounds), wallpapers/*.png (lock screen), icons/*.png
out/applaunch/images/  replacements for APPLaunch's share/images (same names and sizes)
"""
import os, sys

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
from wavekit import theme as T                     # noqa: E402
from wavekit.glyphs import glyph_mask              # noqa: E402

ART = os.path.join(ROOT, "art")
STOCK = os.path.join(HERE, "stock-images")        # the stock APPLaunch images (MIT, M5Stack)
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "theme")
FONTS = os.path.join(ROOT, "fonts")
VARIANTS = {"neon": "wave-neon.jpg", "mono": "wave-mono.jpg", "glow": "wave-glow.jpg"}


def bold_font(px):
    for f in ("Inter-Bold.otf", "Inter-Bold.ttf", "Montserrat-Bold.ttf", "DejaVuSans-Bold.ttf"):
        for d in (FONTS, "/usr/share/fonts/truetype/dejavu"):
            p = os.path.join(d, f)
            if os.path.exists(p):
                return ImageFont.truetype(p, px)
    return ImageFont.load_default()


def crop_wave(src, w, h, zoom=1.0, cy=0.50):
    """Crop around the wave (centre of the artwork) to w:h and resize."""
    W0, H0 = src.size
    cw = int(W0 * 0.86 / zoom)
    ch = int(cw * h / w)
    cx, cyp = W0 * 0.50, H0 * cy
    box = (int(cx - cw / 2), int(cyp - ch / 2), int(cx + cw / 2), int(cyp + ch / 2))
    return src.crop(box).resize((w, h), Image.LANCZOS)


def vignette(im, strength=0.55):
    w, h = im.size
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).ellipse([-w * 0.25, -h * 0.45, w * 1.25, h * 1.45], fill=255)
    m = m.filter(ImageFilter.GaussianBlur(w / 6))
    dark = ImageEnhance.Brightness(im).enhance(1 - strength)
    return Image.composite(im, dark, m)


def lock_wallpaper(src):
    """Full-screen (320x170) lock screen backdrop for the WAVE launcher: the wave is centred on
    the screen (measured from the artwork's bright pixels), with a soft dark halo behind the
    clock and date so they stay readable over it."""
    g = src.convert("L").point(lambda v: 255 if v > 60 else 0)
    x0, y0, x1, y1 = g.getbbox()
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    cw = int(src.width * 0.86)
    ch = int(cw * 170 / 320)
    im = src.crop((int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2)))
    im = ImageEnhance.Brightness(im.resize((320, 170), Image.LANCZOS)).enhance(0.85)
    tint = Image.new("RGB", (1, 170))
    for y in range(170):
        t = y / 169
        tint.putpixel((0, y), (int(6 + 10 * t), int(8 + 2 * t), int(18 + 22 * t)))
    im = ImageChops.add(im, tint.resize((320, 170)))
    halo = Image.new("L", (320, 170), 0)
    ImageDraw.Draw(halo).rounded_rectangle([70, 22, 250, 100], 30, fill=120)
    halo = halo.filter(ImageFilter.GaussianBlur(18))
    im = Image.composite(Image.new("RGB", im.size, (4, 5, 12)), im, halo)
    return vignette(im, 0.3)


def save(im, *parts):
    p = os.path.join(OUT, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    im.save(p, optimize=True)
    return p


def gradient_fill(mask_rgba, c0=T.CYAN, c1=T.VIOLET, diagonal=False):
    """Recolour a monochrome image: keep its shape (alpha x brightness), fill with the gradient."""
    im = mask_rgba.convert("RGBA")
    a = im.split()[3]
    lum = im.convert("L")
    # white/grey artwork: use luminance inside alpha; coloured: alpha only
    shape = ImageChops.multiply(a, lum.point(lambda v: min(255, int(v * 1.6) + 40)))
    g = (T.dgradient if diagonal else T.hgradient)(im.width, im.height, c0, c1).convert("RGBA")
    g.putalpha(shape)
    return g


def icon(name, px, stroke=7.0):
    """App icon: gradient line glyph with a soft glow, transparent background."""
    ss = 2
    big = px * ss
    m = glyph_mask(name, int(big * 0.70), stroke)
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    off = (big - m.width) // 2
    full = Image.new("L", (big, big), 0)
    full.paste(m, (off, off))
    glow = full.filter(ImageFilter.GaussianBlur(big * 0.045)).point(lambda v: int(v * 0.75))
    gl = Image.new("RGBA", (big, big), T.CYAN + (0,))
    gl.putalpha(glow)
    canvas = Image.alpha_composite(canvas, gl)
    g = T.dgradient(big, big, T.CYAN, T.VIOLET).convert("RGBA")
    g.putalpha(full)
    canvas = Image.alpha_composite(canvas, g)
    return canvas.resize((px, px), Image.LANCZOS)


def pill(w, h, border0=T.CYAN, border1=T.VIOLET, fill=(14, 17, 30)):
    ss = 4
    im = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    g = T.hgradient(w * ss, h * ss, border0, border1).convert("RGBA")
    outer = T.rrect_mask(w * ss, h * ss, h * ss // 2 - 2, 1)
    g.putalpha(outer)
    im = Image.alpha_composite(im, g)
    inner = Image.new("RGBA", (w * ss - 2 * ss, h * ss - 2 * ss), fill + (255,))
    inner.putalpha(T.rrect_mask(w * ss - 2 * ss, h * ss - 2 * ss, h * ss // 2 - 3, 1))
    im.alpha_composite(inner, (ss, ss))
    return im.resize((w, h), Image.LANCZOS)


def wordmark(text, w, h, c0=T.CYAN, c1=T.VIOLET):
    ss = 4
    f = bold_font(int(h * ss * 1.0))
    m = Image.new("L", (w * ss * 2, h * ss * 2), 0)
    d = ImageDraw.Draw(m)
    d.text((0, 0), text, font=f, fill=255)
    bb = m.getbbox()
    m = m.crop(bb)
    scale = min(w * ss / m.width, h * ss / m.height)
    m = m.resize((max(1, int(m.width * scale)), max(1, int(m.height * scale))), Image.LANCZOS)
    out = Image.new("L", (w * ss, h * ss), 0)
    out.paste(m, (0, (h * ss - m.height) // 2))
    out = out.resize((w, h), Image.LANCZOS)
    g = T.hgradient(w, h, c0, c1).convert("RGBA")
    g.putalpha(out)
    return g


# stock APPLaunch image name -> glyph
ICON_MAP = {
    "cli": "terminal", "python": "python", "ssh": "ssh", "setting": "settings", "store": "store",
    "appstore": "store", "file": "files", "files": "files", "camera": "camera", "camera1": "camera",
    "camera_app_icon": "camera", "music": "music", "rec": "mic", "m5cardputerzero-recorder": "mic",
    "piano": "piano", "m5cardputerzero-compass": "compass", "ir_remote": "ir", "ir-chat": "irchat",
    "calculator": "calculator", "math": "calculator", "game": "game", "tank": "tank",
    "ip_panel": "ippanel", "Keyboard": "keyboard", "factory_test": "factorytest", "lora": "lora",
    "cap-lora-1262": "lora", "cap-lora-1262-gps": "gps", "cap-cc1101-nfc": "nfc",
    "cap-cc1101-subg-chat": "radio", "claw": "claw",
}
RECOLOR = ["status_ethernet", "carousel_left_arrow", "carousel_right_arrow", "carousel_left_badge",
           "carousel_right_badge", "carousel_up_hint", "carousel_down_hint", "setting_right_arrow",
           "store_arrow_down", "store_arrow_left", "store_arrow_right", "store_arrow_up",
           "carousel_zero_wordmark", "store_wordmark"]


def stock_base(fname):
    b = fname[:-4]
    for suf in ("_100", "_80"):
        if b.endswith(suf):
            return b[: -len(suf)]
    return b


def main():
    os.makedirs(OUT, exist_ok=True)
    arts = {k: Image.open(os.path.join(ART, v)).convert("RGB") for k, v in VARIANTS.items()}

    # app backgrounds (behind menus: dim) and lock screen wallpapers (full strength)
    for k, src in arts.items():
        bg = crop_wave(src, 320, 170, zoom=1.0, cy=0.53)
        bg = ImageEnhance.Brightness(bg).enhance(0.42)
        save(vignette(bg, 0.35), "share", "waveos", "bg", f"{k}.png")
        lock = crop_wave(src, 320, 150, zoom=1.05, cy=0.52)
        lock = ImageEnhance.Contrast(lock).enhance(1.08)
        save(lock, "share", "waveos", "wallpapers", f"{k}.png")
        save(crop_wave(src, 320, 170, zoom=1.0, cy=0.52), "share", "waveos", "wallpapers", f"{k}-full.png")

    # boot / logo screen: neon wave + wordmark
    logo = crop_wave(arts["neon"], 320, 170, zoom=1.12, cy=0.50)
    logo = vignette(ImageEnhance.Brightness(logo).enhance(0.95), 0.3)
    wm = wordmark("WAVE", 92, 22)
    logo = logo.convert("RGBA")
    logo.alpha_composite(wm, ((320 - 92) // 2, 120))
    sub = Image.new("RGBA", (320, 20), (0, 0, 0, 0))
    ImageDraw.Draw(sub).text((160, 10), "CardputerZero", font=bold_font(9), fill=(150, 160, 190, 255), anchor="mm")
    logo.alpha_composite(sub, (0, 144))
    save(logo.convert("RGB"), "applaunch", "images", "logo_lcd.png")

    # APPLaunch replacements, same names and sizes as stock
    made = []
    for fname in sorted(os.listdir(STOCK)):
        if not fname.endswith(".png"):
            continue
        base = stock_base(fname)
        src = Image.open(os.path.join(STOCK, fname))
        w, h = src.size
        if base in ICON_MAP and w == h:
            save(icon(ICON_MAP[base], w), "applaunch", "images", fname); made.append(fname)
        elif base in ICON_MAP:
            # non-square stock icon (e.g. appstore 73x64): centre a square icon
            s = min(w, h)
            canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            canvas.alpha_composite(icon(ICON_MAP[base], s), ((w - s) // 2, (h - s) // 2))
            save(canvas, "applaunch", "images", fname); made.append(fname)
        elif base in RECOLOR:
            save(gradient_fill(src), "applaunch", "images", fname); made.append(fname)
    save(lock_wallpaper(arts["neon"]), "applaunch", "images", "lockscreen.png"); made.append("lockscreen.png")
    save(wordmark("WAVE", 49, 12), "applaunch", "images", "launcher_brand_logo.png"); made.append("launcher_brand_logo.png")
    save(pill(36, 16, T.VIOLET, T.PINK), "applaunch", "images", "status_battery_background.png")
    save(pill(40, 16, T.CYAN, T.BLUE), "applaunch", "images", "status_time_background.png")
    save(pill(45, 16, T.CYAN, T.BLUE), "applaunch", "images", "time.png")
    made += ["status_battery_background.png", "status_time_background.png", "time.png", "logo_lcd.png"]

    # WAVE app icons
    for name in ("terminal", "ssh", "ir", "claude", "gemini"):
        save(icon(name, 100), "share", "waveos", "icons", f"{name}.png")
    with open(os.path.join(OUT, "applaunch", "replaced.txt"), "w") as f:
        f.write("\n".join(sorted(set(made))) + "\n")
    print(f"theme: {len(set(made))} launcher images, 3 wallpapers, 5 app icons -> {OUT}")


if __name__ == "__main__":
    main()
