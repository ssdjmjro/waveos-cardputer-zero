#!/usr/bin/env python3
"""Build the WAVE OS look (monochrome: black, white, greys) from the line-wave artwork.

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
FONTS = os.path.join(HERE, "fonts")               # Inter (OFL-1.1), so every build machine matches
VARIANTS = {"mono": "wave-mono.jpg"}


def ui_font(px, kind="semibold"):
    names = {"semibold": ("Inter-SemiBold.otf",), "medium": ("Inter-Medium.otf",),
             "light": ("InterDisplay-Light.otf",), "display": ("InterDisplay-Medium.otf",)}[kind]
    for f in names + ("DejaVuSans-Bold.ttf",):
        for d in (FONTS, "/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/dejavu"):
            p = os.path.join(d, f)
            if os.path.exists(p):
                return ImageFont.truetype(p, px)
    return ImageFont.load_default()


bold_font = ui_font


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


def wave_low(src, w=320, h=170, width=1.45, margin=0.06):
    """The artwork cropped so the wave is centred left-right and sits in the lower part of the
    screen, leaving the top free for a clock or a list (measured from its bright pixels)."""
    g = src.convert("L").point(lambda v: 255 if v > 80 else 0)
    x0, y0, x1, y1 = g.getbbox()
    cw = int((x1 - x0) * width)
    ch = int(cw * h / w)
    cx = (x0 + x1) / 2
    top = y1 + int(ch * margin) - ch
    return src.crop((int(cx - cw / 2), top, int(cx + cw / 2), top + ch)).resize((w, h), Image.LANCZOS)


def wave_mid(src, w=320, h=170, width=1.22):
    """The artwork cropped so the wave sits exactly in the middle of the screen, both ways
    (measured from its bright pixels)."""
    g = src.convert("L").point(lambda v: 255 if v > 80 else 0)
    x0, y0, x1, y1 = g.getbbox()
    cw = int((x1 - x0) * width)
    ch = int(cw * h / w)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return src.crop((int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy - ch / 2) + ch)).resize(
        (w, h), Image.LANCZOS)


def neutral(im):
    """Drop the artwork's faint colour cast: pure greys on the LCD. The photo's dark background
    carries JPEG grain, which dimming and the panel's 16-bit colour turn into blotches: it is
    smoothed (its soft glow stays), while the bright wave lines are kept sharp."""
    from PIL import ImageFilter
    g = im.convert("L")
    soft = g.filter(ImageFilter.GaussianBlur(radius=max(2, g.width / 64)))
    keep = g.point(lambda v: 0 if v < 45 else 255 if v > 95 else int((v - 45) * 255 / 50))
    g = Image.composite(g, soft, keep)
    # the faint haze far from the wave would band into blotches: true black there, a smooth
    # ramp up to the halo around the lines
    return g.point(lambda v: 0 if v <= 22 else int(255 * ((v - 22) / 233) ** 1.05)).convert("RGB")


def lock_wallpaper(src):
    """Full-screen (320x170) lock screen backdrop: the wave in the middle, with a soft dark
    hollow where the launcher draws the clock (always HH:MM, centred), so the lines pass behind
    the digits instead of through them."""
    im = ImageEnhance.Brightness(neutral(wave_mid(src, width=1.18))).enhance(0.85)
    # shaped like the digits: the launcher centres a 56 px InterDisplay Medium clock on the screen
    hollow = Image.new("L", im.size, 0)
    ImageDraw.Draw(hollow).text((im.width // 2, im.height // 2), "88:88", font=ui_font(56, "display"),
                                fill=255, anchor="mm")
    hollow = hollow.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6))
    im.paste((0, 0, 0), (0, 0), hollow.point(lambda v: min(255, v * 2)))
    return im


def save(im, *parts):
    p = os.path.join(OUT, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    im.save(p, optimize=True)
    return p


def gradient_fill(mask_rgba, c0=T.TEXT, c1=T.TEXT, diagonal=False):
    """Recolour a monochrome image: keep its shape (alpha x brightness), fill with the gradient."""
    im = mask_rgba.convert("RGBA")
    a = im.split()[3]
    lum = im.convert("L")
    # white/grey artwork: use luminance inside alpha; coloured: alpha only
    shape = ImageChops.multiply(a, lum.point(lambda v: min(255, int(v * 1.6) + 40)))
    g = (T.dgradient if diagonal else T.hgradient)(im.width, im.height, c0, c1).convert("RGBA")
    g.putalpha(shape)
    return g


def icon(name, px, stroke=7.5):
    """App icon: a white line glyph on a transparent background (the launcher draws it in the
    app's accent colour on a dark tile)."""
    ss = 2
    big = px * ss
    m = glyph_mask(name, int(big * 0.70), stroke)
    full = Image.new("L", (big, big), 0)
    off = (big - m.width) // 2
    full.paste(m, (off, off))
    out = Image.new("RGBA", (big, big), T.TEXT + (0,))
    out.putalpha(full)
    return out.resize((px, px), Image.LANCZOS)


def pill(w, h, border0=(70, 70, 74), border1=(70, 70, 74), fill=(16, 16, 17)):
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


def wordmark(text, w, h, c0=T.TEXT, c1=T.TEXT, kind="semibold", spacing=0.32, center=False):
    """Letter-spaced wordmark, scaled to fit w x h."""
    ss = 4
    f = ui_font(int(h * ss * 1.0), kind)
    m = Image.new("L", (w * ss * 3, h * ss * 2), 0)
    d = ImageDraw.Draw(m)
    x = 0
    for ch in text:
        d.text((x, 0), ch, font=f, fill=255)
        x += d.textlength(ch, font=f) + h * ss * spacing
    bb = m.getbbox()
    m = m.crop(bb)
    scale = min(w * ss / m.width, h * ss / m.height)
    m = m.resize((max(1, int(m.width * scale)), max(1, int(m.height * scale))), Image.LANCZOS)
    out = Image.new("L", (w * ss, h * ss), 0)
    out.paste(m, ((w * ss - m.width) // 2 if center else 0, (h * ss - m.height) // 2))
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

    # app backgrounds (behind menus: the wave low and faint, so rows stay crisp) and wallpapers
    for k, src in arts.items():
        bg = ImageEnhance.Brightness(neutral(wave_mid(src, width=1.30))).enhance(0.40)
        save(bg, "share", "waveos", "bg", f"{k}.png")
        if k == "mono":         # the launcher's home list (below its 20 px bar): the same wave, in place
            save(bg.crop((0, 20, 320, 170)), "share", "waveos", "bg", "home.png")
        save(neutral(wave_mid(src, 320, 150)), "share", "waveos", "wallpapers", f"{k}.png")
        save(lock_wallpaper(src), "share", "waveos", "wallpapers", f"{k}-full.png")

    # boot / logo screen: the wave, a spaced WAVE wordmark above it
    logo = neutral(wave_low(arts["mono"], width=1.6, margin=0.10)).convert("RGBA")
    wm = wordmark("WAVE", 120, 18, kind="light", spacing=0.55, center=True)
    logo.alpha_composite(wm, ((320 - wm.width) // 2, 40))
    sub = Image.new("RGBA", (320, 20), (0, 0, 0, 0))
    ImageDraw.Draw(sub).text((160, 10), "CARDPUTERZERO", font=ui_font(8, "medium"), fill=(120, 120, 126, 255),
                             anchor="mm")
    logo.alpha_composite(sub, (0, 64))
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
    save(lock_wallpaper(arts["mono"]), "applaunch", "images", "lockscreen.png"); made.append("lockscreen.png")
    save(wordmark("WAVE", 49, 12), "applaunch", "images", "launcher_brand_logo.png"); made.append("launcher_brand_logo.png")
    save(pill(36, 16), "applaunch", "images", "status_battery_background.png")
    save(pill(40, 16), "applaunch", "images", "status_time_background.png")
    save(pill(45, 16), "applaunch", "images", "time.png")
    made += ["status_battery_background.png", "status_time_background.png", "time.png", "logo_lcd.png"]

    # WAVE app icons
    for name in ("terminal", "files", "camera", "ssh", "python", "ir", "claude", "antigravity", "settings", "store", "toolbox", "wave"):
        save(icon(name, 100), "share", "waveos", "icons", f"{name}.png")
    save(icon("apps", 100), "share", "waveos", "icons", "m5stack.png")    # the home's M5Stack folder
    with open(os.path.join(OUT, "applaunch", "replaced.txt"), "w") as f:
        f.write("\n".join(sorted(set(made))) + "\n")
    print(f"theme: {len(set(made))} launcher images, {len(arts)} wallpaper, 12 app icons -> {OUT}")


if __name__ == "__main__":
    main()
