"""WAVE look: palette, fonts and drawing helpers (PIL)."""
import functools, glob, os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SHARE = os.environ.get("WAVE_SHARE", "/usr/share/waveos")

# Monochrome: true black, white and neutral greys, after the line-wave artwork. The accent is
# white; colour is kept for meaning only (green ok, amber warning, red error).
BG = (0, 0, 0)
BG2 = (8, 8, 9)
PANEL = (16, 16, 17)
PANEL2 = (28, 28, 30)
LINE = (46, 46, 49)
TEXT = (245, 245, 247)
DIM = (142, 142, 147)
FAINT = (86, 86, 91)
SEL = (242, 242, 244)          # the selection: a white pill with black text
SEL_TEXT = (6, 6, 7)
SEL_DIM = (88, 88, 94)
# the old accent names, now white to silver, so every gradient helper turns monochrome
CYAN = (250, 250, 252)
BLUE = (210, 210, 214)
VIOLET = (150, 150, 156)
PINK = (190, 190, 196)
GREEN = (102, 214, 140)
AMBER = (255, 190, 80)
RED = (255, 96, 88)

# A touch of colour on the black and white: each WAVE app has its own accent, used for its icons,
# the hairline under its title and the selected icon tile. Everything else stays monochrome.
ACCENTS = {
    "terminal": (98, 226, 140),    # green
    "files": (255, 201, 77),       # yellow
    "camera": (186, 230, 80),      # lime
    "ssh": (86, 176, 255),         # blue
    "python": (79, 209, 197),      # teal
    "ir": (255, 156, 72),          # orange
    "claude": (232, 138, 100),     # clay
    "antigravity": (140, 158, 255),  # periwinkle
    "settings": (200, 200, 208),   # silver
    "store": (255, 96, 128),       # pink
    "toolbox": (206, 134, 255),    # violet
}
ACCENT = TEXT


def set_accent(app):
    global ACCENT
    ACCENT = ACCENTS.get(app, TEXT)

FONT_DIRS = [os.path.join(SHARE, "fonts"), "/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/inter",
             "/usr/share/APPLaunch/share/font", "/usr/share/fonts/truetype/dejavu",
             "/usr/share/fonts/truetype/jetbrains-mono", "/usr/share/fonts/opentype/spleen",
             "/usr/share/fonts/opentype/terminus", "/usr/share/fonts/X11/misc"]

UI_FONTS = {
    "regular": ["Inter-Regular.otf", "Inter-Regular.ttf", "InterVariable.ttf", "Inter.ttc", "DejaVuSans.ttf"],
    "medium": ["Inter-Medium.otf", "Inter-Medium.ttf", "Inter-SemiBold.otf", "Montserrat-Bold.ttf", "DejaVuSans.ttf"],
    "semibold": ["Inter-SemiBold.otf", "Inter-SemiBold.ttf", "Inter-Bold.otf", "Montserrat-Bold.ttf",
                 "DejaVuSans-Bold.ttf"],
    "bold": ["Inter-Bold.otf", "Inter-Bold.ttf", "Inter-SemiBold.otf", "Montserrat-Bold.ttf", "DejaVuSans-Bold.ttf"],
    "light": ["InterDisplay-Light.otf", "Inter-Light.otf", "Inter-Regular.otf", "DejaVuSans.ttf"],
    "mono": ["JetBrainsMono-Regular.ttf", "DejaVuSansMono.ttf"],
    "monob": ["JetBrainsMono-Bold.ttf", "DejaVuSansMono-Bold.ttf"],
    # Chinese, Japanese and Korean text (Store app names, file names): Inter has none of it
    "cjk": ["AlibabaPuHuiTi-3-55-Regular.ttf", "NotoSansCJK-Regular.ttc", "DroidSansFallbackFull.ttf",
            "DejaVuSans.ttf"],
}


def has_cjk(s):
    for ch in s:
        o = ord(ch)
        if 0x2E80 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF:
            return True
    return False


def pick(kind, s):
    """the font kind that can draw s"""
    return "cjk" if kind not in ("mono", "monob", "cjk") and has_cjk(s) else kind


@functools.lru_cache(None)
def find_font_file(name):
    for d in FONT_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    hits = glob.glob(f"/usr/share/fonts/**/{name}", recursive=True)
    return hits[0] if hits else None


@functools.lru_cache(None)
def font(kind="regular", size=12):
    for name in UI_FONTS[kind]:
        p = find_font_file(name)
        if p:
            try:
                f = ImageFont.truetype(p, size)
                if name == "InterVariable.ttf":
                    try:
                        f.set_variation_by_name({"regular": "Regular", "medium": "Medium", "bold": "Bold"}[kind])
                    except Exception:
                        pass
                return f
            except OSError:
                continue
    return ImageFont.load_default()


@functools.lru_cache(4096)
def text_w(fnt, s):
    if has_cjk(s) and getattr(fnt, "size", None):          # measured as it will be drawn
        cjk = font("cjk", fnt.size)
        if cjk is not fnt:
            fnt = cjk
    return int(fnt.getlength(s))


@functools.lru_cache(2048)
def ellipsize(fnt, s, w):
    if text_w(fnt, s) <= w:
        return s
    while s and text_w(fnt, s + "…") > w:
        s = s[:-1]
    return s + "…"


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


@functools.lru_cache(64)
def hgradient(w, h, c0=CYAN, c1=VIOLET):
    g = Image.new("RGB", (max(w, 1), 1))
    for x in range(max(w, 1)):
        g.putpixel((x, 0), lerp(c0, c1, x / max(w - 1, 1)))
    return g.resize((max(w, 1), max(h, 1)))


@functools.lru_cache(64)
def dgradient(w, h, c0=CYAN, c1=VIOLET):
    """Diagonal gradient, top-left c0 to bottom-right c1."""
    small = Image.new("RGB", (16, 16))
    for y in range(16):
        for x in range(16):
            small.putpixel((x, y), lerp(c0, c1, (x + y) / 30))
    return small.resize((max(w, 1), max(h, 1)), Image.BILINEAR)


def paste_gradient_mask(img, mask, x, y, c0=CYAN, c1=VIOLET, diagonal=True):
    g = (dgradient if diagonal else hgradient)(mask.width, mask.height, c0, c1)
    img.paste(g, (x, y), mask)


_glow_cache = {}


def glow(img, mask, x, y, color=CYAN, radius=4, strength=0.8):
    # masks come from lru caches, so the object identity is a stable key; keep a
    # reference to the mask so its id can't be reused while cached
    key = (id(mask), radius, strength, color)
    hit = _glow_cache.get(key)
    if hit is None or hit[0] is not mask:
        m = mask.filter(ImageFilter.GaussianBlur(radius))
        if strength != 1:
            m = m.point(lambda v: int(v * strength))
        hit = (mask, m, Image.new("RGB", m.size, color))
        if len(_glow_cache) > 256:
            _glow_cache.clear()
        _glow_cache[key] = hit
    img.paste(hit[2], (x, y), hit[1])


# Symbols command-line tools print that the UI fonts lack (installers, AI CLIs): drawn as the
# closest one the font has instead of an empty box. Other missing characters are left alone.
_GLYPH_FALLBACK = {"✔": "✓", "✖": "✗", "★": "*", "☆": "*", "⏺": "●", "⎿": "└", "✻": "*",
                   "✢": "*", "✳": "*", "✶": "*", "✽": "*", "❯": ">", "❮": "<"}


@functools.lru_cache(None)
def _notdef(fnt):
    m = fnt.getmask("\U0010FFFD")            # never in a font: its "missing glyph" shape
    return m.size, bytes(m)


@functools.lru_cache(4096)
def has_glyph(fnt, ch):
    try:
        m = fnt.getmask(ch)
        return (m.size, bytes(m)) != _notdef(fnt)
    except Exception:                       # a font that cannot even say: draw as it is
        return True


def drawable(fnt, s):
    """s with symbols this font cannot draw swapped for close ones it can."""
    if s.isascii():
        return s
    out = []
    for ch in s:
        if ch.isspace() or ord(ch) < 0x80 or has_glyph(fnt, ch):
            out.append(ch)
            continue
        alt = _GLYPH_FALLBACK.get(ch) or ("·" if 0x2800 <= ord(ch) <= 0x28FF else None)  # braille spinners
        out.append(alt if alt and has_glyph(fnt, alt) else ch)
    return "".join(out)


@functools.lru_cache(512)
def text_sprite(s, kind, size, anchor):
    """Rendered text as (alpha mask, dx, dy) relative to the anchor point; cached so a
    frame only pastes text instead of rasterising it again."""
    fnt = font(pick(kind, s), size)
    s = drawable(fnt, s)
    x0, y0, x1, y1 = fnt.getbbox(s, anchor=anchor)
    m = Image.new("L", (max(x1 - x0, 1), max(y1 - y0, 1)), 0)
    ImageDraw.Draw(m).text((-x0, -y0), s, font=fnt, fill=255, anchor=anchor)
    return m, x0, y0


@functools.lru_cache(64)
def _corner(r, ss=4):
    """The top-left corner (r x r) of an anti-aliased rounded rectangle."""
    m = Image.new("L", (r * ss * 2, r * ss * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, r * ss * 2 - 1, r * ss * 2 - 1], r * ss, fill=255)
    return m.crop((0, 0, r * ss, r * ss)).resize((r, r), Image.LANCZOS)


@functools.lru_cache(512)
def rrect_mask(w, h, r, ss=4):
    """Anti-aliased rounded rectangle mask: a solid block with four ready-made corners (the
    same picture as drawing it 4x larger and scaling down, at a small part of the cost)."""
    r = max(0, min(int(r), w // 2, h // 2))
    m = Image.new("L", (w, h), 255)
    if r:
        c = _corner(r, ss)
        m.paste(c, (0, 0))
        m.paste(c.transpose(Image.FLIP_LEFT_RIGHT), (w - r, 0))
        m.paste(c.transpose(Image.FLIP_TOP_BOTTOM), (0, h - r))
        m.paste(c.transpose(Image.ROTATE_180), (w - r, h - r))
    return m


def background(name=None):
    """Full-screen app background: the chosen wave artwork, dimmed."""
    return _background(name or current_wallpaper())   # the choice can change while apps run


@functools.lru_cache(16)
def _background(name):
    p = os.path.join(SHARE, "bg", f"{name}.png")
    if os.path.exists(p):
        return Image.open(p).convert("RGB")
    im = Image.new("RGB", (320, 170), BG)
    return im


def current_wallpaper():
    """The wallpaper named in settings.json if it is installed, else the line wave (older
    releases had "neon" and "glow"; a saved choice of those falls back here)."""
    name = "mono"
    try:
        import json
        with open(os.path.expanduser("~/.config/waveos/settings.json")) as f:
            name = json.load(f).get("wallpaper", name)
    except (OSError, ValueError, AttributeError):
        pass
    if not isinstance(name, str) or not os.path.exists(os.path.join(SHARE, "bg", f"{name}.png")):
        name = "mono"
    return name
