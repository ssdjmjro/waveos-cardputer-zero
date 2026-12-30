"""Line-icon glyphs drawn from vectors on a 100x100 grid, at any pixel size.

glyph_mask(name, px) -> 'L' mask. Used for the launcher icons (100 px) and in-app icons (12-20 px).
"""
import functools, math

from PIL import Image, ImageDraw


class G:
    def __init__(self, px, stroke=8.0, ss=4):
        self.px, self.ss = px, ss
        self.k = px * ss / 100.0
        self.im = Image.new("L", (px * ss, px * ss), 0)
        self.d = ImageDraw.Draw(self.im)
        # thin strokes stay at least ~1.4 px on small icons
        self.w = max(int(1.4 * ss), int(stroke * self.k))

    def P(self, x, y):
        return (x * self.k, y * self.k)

    def line(self, *pts, w=None):
        w = w or self.w
        pts = [self.P(*p) for p in pts]
        self.d.line(pts, fill=255, width=w, joint="curve")
        r = w / 2
        for x, y in (pts[0], pts[-1]):
            self.d.ellipse([x - r, y - r, x + r, y + r], fill=255)

    def rect(self, x0, y0, x1, y1, r=0, fill=False, w=None):
        box = [*self.P(x0, y0), *self.P(x1, y1)]
        if fill:
            self.d.rounded_rectangle(box, r * self.k, fill=255)
        else:
            self.d.rounded_rectangle(box, r * self.k, outline=255, width=w or self.w)

    def circle(self, cx, cy, r, fill=False, w=None):
        box = [*self.P(cx - r, cy - r), *self.P(cx + r, cy + r)]
        if fill:
            self.d.ellipse(box, fill=255)
        else:
            self.d.ellipse(box, outline=255, width=w or self.w)

    def arc(self, cx, cy, r, a0, a1, w=None):
        w = w or self.w
        box = [*self.P(cx - r, cy - r), *self.P(cx + r, cy + r)]
        self.d.arc(box, a0, a1, fill=255, width=w)
        for a in (a0, a1):                     # round caps
            x = cx + r * math.cos(math.radians(a)) - (w / self.k) / 2 * 0
            y = cy + r * math.sin(math.radians(a))
            px, py = self.P(x, y)
            rr = w / 2
            # the arc's stroke is drawn inward from the radius: centre the cap on the stroke
            ix = px - math.cos(math.radians(a)) * rr
            iy = py - math.sin(math.radians(a)) * rr
            self.d.ellipse([ix - rr, iy - rr, ix + rr, iy + rr], fill=255)

    def poly(self, *pts, fill=True):
        p = [self.P(*q) for q in pts]
        if fill:
            self.d.polygon(p, fill=255)
        else:
            self.d.line(p + [p[0]], fill=255, width=self.w, joint="curve")

    def erase_circle(self, cx, cy, r):
        self.d.ellipse([*self.P(cx - r, cy - r), *self.P(cx + r, cy + r)], fill=0)

    def done(self):
        return self.im.resize((self.px, self.px), Image.LANCZOS)


def _speaker(g):
    g.poly((14, 40), (28, 40), (46, 24), (46, 76), (28, 60), (14, 60), fill=False)


def _waves(g, cx, cy, radii, a0, a1):
    for r in radii:
        g.arc(cx, cy, r, a0, a1)


def _sparkle(g, cx, cy, r, fill=True):
    k = r * 0.22
    pts = []
    for i in range(4):
        a = math.radians(i * 90 - 90)
        b = math.radians(i * 90 - 45)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        pts.append((cx + k * math.cos(b), cy + k * math.sin(b)))
    g.poly(*pts, fill=fill)


GLYPHS = {}


def glyph(name):
    def deco(fn):
        GLYPHS[name] = fn
        return fn
    return deco


@glyph("terminal")
def _(g):
    g.rect(10, 18, 90, 82, 12)
    g.line((26, 38), (40, 50), (26, 62))
    g.line((48, 63), (72, 63))


@glyph("ssh")
def _(g):
    g.rect(16, 12, 84, 40, 8)
    g.rect(16, 48, 84, 76, 8)
    g.circle(30, 26, 3.5, fill=True); g.circle(30, 62, 3.5, fill=True)
    g.line((50, 26), (70, 26)); g.line((50, 62), (70, 62))
    g.line((50, 76), (50, 88)); g.line((26, 90), (74, 90))


@glyph("ir")
def _(g):
    g.rect(34, 38, 66, 94, 12)
    g.circle(50, 56, 6, fill=True)
    g.circle(43, 74, 3, fill=True); g.circle(57, 74, 3, fill=True)
    g.circle(43, 84, 3, fill=True); g.circle(57, 84, 3, fill=True)
    _waves(g, 50, 36, (13, 24), 225, 315)


@glyph("claude")
def _(g):
    g.rect(10, 16, 90, 76, 14)
    g.poly((28, 76), (28, 92), (44, 76), fill=True)
    g.line((26, 36), (38, 46), (26, 56))
    # six-spoke asterisk
    cx, cy, r = 64, 46, 13
    for a in (90, 30, 150):
        dx, dy = r * math.cos(math.radians(a)), r * math.sin(math.radians(a))
        g.line((cx - dx, cy - dy), (cx + dx, cy + dy))


@glyph("antigravity")
def _(g):
    # an arch rising off the ground (Antigravity's "lift"): steep sides, a round top,
    # the feet turning outward
    w = int(g.w * 1.6)
    pts = []
    for i in range(49):
        t = i / 48
        pts.append((20 + 60 * t, 82 - 60 * math.sin(math.pi * t) ** 0.55))
    g.line(*pts, w=w)
    g.line((20, 82), (11, 86), w=w)
    g.line((80, 82), (89, 86), w=w)


@glyph("python")
def _(g):
    g.rect(16, 14, 58, 56, 12)
    g.rect(42, 44, 84, 86, 12)
    g.circle(28, 26, 4, fill=True); g.circle(72, 74, 4, fill=True)


@glyph("settings")
def _(g):
    for i in range(8):
        a = math.radians(i * 45)
        g.line((50 + 30 * math.cos(a), 50 + 30 * math.sin(a)), (50 + 40 * math.cos(a), 50 + 40 * math.sin(a)), w=int(g.w * 1.7))
    g.circle(50, 50, 28)
    g.circle(50, 50, 10)


@glyph("store")
def _(g):
    g.rect(18, 36, 82, 88, 10)
    g.arc(50, 36, 15, 180, 360)
    g.line((38, 56), (50, 66), (62, 56))


@glyph("files")
def _(g):
    g.poly((12, 24), (40, 24), (48, 34), (88, 34), (88, 80), (12, 80), fill=False)
    g.line((12, 44), (88, 44))


@glyph("camera")
def _(g):
    g.rect(12, 32, 88, 82, 12)
    g.line((36, 32), (42, 20), (58, 20), (64, 32))
    g.circle(50, 57, 15)


@glyph("music")
def _(g):
    g.line((38, 72), (38, 22), (80, 14), (80, 64))
    g.line((38, 34), (80, 26))
    g.circle(28, 74, 11, fill=True); g.circle(70, 66, 11, fill=True)


@glyph("mic")
def _(g):
    g.rect(37, 10, 63, 60, 13)
    g.arc(50, 46, 26, 20, 160)
    g.line((50, 72), (50, 88)); g.line((34, 89), (66, 89))


@glyph("piano")
def _(g):
    g.rect(12, 20, 88, 82, 10)
    for x in (31, 50, 69):
        g.line((x, 52), (x, 82))
    for x in (31, 50, 69):
        g.rect(x - 6, 20, x + 6, 54, 2, fill=True)


@glyph("compass")
def _(g):
    g.circle(50, 50, 38)
    g.poly((50, 20), (60, 50), (50, 80), (40, 50), fill=False)
    g.poly((50, 20), (60, 50), (40, 50), fill=True)


@glyph("irchat")
def _(g):
    g.rect(10, 30, 70, 78, 12)
    g.poly((22, 78), (22, 92), (36, 78), fill=True)
    g.circle(26, 54, 4, fill=True); g.circle(40, 54, 4, fill=True); g.circle(54, 54, 4, fill=True)
    _waves(g, 74, 28, (10, 20), 270, 360)


@glyph("calculator")
def _(g):
    g.rect(22, 10, 78, 90, 12)
    g.rect(32, 20, 68, 38, 4)
    for y in (52, 66, 80):
        for x in (36, 50, 64):
            g.circle(x, y, 4, fill=True)


@glyph("game")
def _(g):
    g.rect(8, 32, 92, 76, 22)
    g.line((24, 54), (40, 54)); g.line((32, 46), (32, 62))
    g.circle(66, 48, 5, fill=True); g.circle(76, 60, 5, fill=True)


@glyph("tank")
def _(g):
    g.circle(50, 50, 34)
    g.circle(50, 50, 8, fill=True)
    g.line((50, 6), (50, 24)); g.line((50, 76), (50, 94))
    g.line((6, 50), (24, 50)); g.line((76, 50), (94, 50))


@glyph("ippanel")
def _(g):
    g.circle(50, 50, 38)
    g.d.ellipse([*g.P(32, 12), *g.P(68, 88)], outline=255, width=g.w)
    g.line((14, 38), (86, 38)); g.line((14, 62), (86, 62))


@glyph("keyboard")
def _(g):
    g.rect(8, 26, 92, 76, 10)
    for y in (40, 52):
        for x in range(22, 82, 12):
            g.circle(x, y, 3.5, fill=True)
    g.line((32, 64), (68, 64))


@glyph("factorytest")
def _(g):
    g.rect(16, 12, 84, 88, 10)
    g.line((28, 34), (34, 40), (44, 28)); g.line((54, 34), (72, 34))
    g.line((28, 62), (34, 68), (44, 56)); g.line((54, 62), (72, 62))


@glyph("lora")
def _(g):
    g.line((50, 44), (50, 90)); g.circle(50, 38, 6, fill=True)
    _waves(g, 50, 38, (16, 28), 140, 220)
    _waves(g, 50, 38, (16, 28), -40, 40)


@glyph("nfc")
def _(g):
    g.rect(12, 22, 56, 80, 8)
    _waves(g, 52, 51, (16, 28, 40), -45, 45)


@glyph("radio")
def _(g):
    g.line((30, 90), (50, 36), (70, 90)); g.line((38, 68), (62, 68))
    g.circle(50, 32, 6, fill=True)
    _waves(g, 50, 32, (16,), 140, 220); _waves(g, 50, 32, (16,), -40, 40)


@glyph("gps")
def _(g):
    g.arc(50, 40, 26, 150, 390)
    g.line((27, 53), (50, 90), (73, 53))
    g.circle(50, 40, 8, fill=True)


@glyph("claw")
def _(g):
    g.rect(16, 30, 84, 84, 16)
    g.line((50, 30), (50, 16)); g.circle(50, 12, 5, fill=True)
    g.circle(36, 54, 6, fill=True); g.circle(64, 54, 6, fill=True)
    g.line((38, 70), (62, 70))


@glyph("hello")
def _(g):
    g.line((34, 16), (24, 20), (24, 44), (14, 50), (24, 56), (24, 80), (34, 84))
    g.line((66, 16), (76, 20), (76, 44), (86, 50), (76, 56), (76, 80), (66, 84))
    g.circle(50, 50, 5, fill=True)


# ---- UI glyphs ----
@glyph("power")
def _(g):
    g.arc(50, 54, 32, -50, 230)
    g.line((50, 12), (50, 48))


@glyph("tv")
def _(g):
    g.rect(10, 20, 90, 72, 8)
    g.line((50, 72), (50, 86)); g.line((32, 87), (68, 87))


@glyph("volup")
def _(g):
    _speaker(g); g.line((62, 50), (88, 50)); g.line((75, 37), (75, 63))


@glyph("voldown")
def _(g):
    _speaker(g); g.line((62, 50), (88, 50))


@glyph("mute")
def _(g):
    _speaker(g); g.line((62, 38), (86, 62)); g.line((86, 38), (62, 62))


@glyph("audio")
def _(g):
    _speaker(g); _waves(g, 48, 50, (16, 30), -50, 50)


@glyph("up")
def _(g):
    g.line((22, 64), (50, 36), (78, 64))


@glyph("down")
def _(g):
    g.line((22, 36), (50, 64), (78, 36))


@glyph("left")
def _(g):
    g.line((62, 20), (34, 50), (62, 80))


@glyph("right")
def _(g):
    g.line((38, 20), (66, 50), (38, 80))


@glyph("input")
def _(g):
    g.rect(28, 16, 88, 84, 10)
    g.line((8, 50), (56, 50)); g.line((42, 36), (56, 50), (42, 64))


@glyph("learn")
def _(g):
    g.line((50, 10), (50, 58)); g.line((32, 42), (50, 60), (68, 42))
    g.line((16, 64), (16, 86), (84, 86), (84, 64))


@glyph("send")
def _(g):
    g.poly((12, 50), (88, 14), (66, 88), (48, 58), fill=False)
    g.line((48, 58), (88, 14))


@glyph("plus")
def _(g):
    g.line((50, 18), (50, 82)); g.line((18, 50), (82, 50))


@glyph("trash")
def _(g):
    g.line((16, 26), (84, 26)); g.line((38, 26), (40, 14), (60, 14), (62, 26))
    g.poly((24, 26), (76, 26), (70, 88), (30, 88), fill=False)


@glyph("edit")
def _(g):
    g.poly((20, 80), (24, 62), (66, 20), (80, 34), (38, 76), fill=False)


@glyph("key")
def _(g):
    g.circle(30, 50, 16)
    g.line((46, 50), (90, 50)); g.line((76, 50), (76, 64)); g.line((88, 50), (88, 62))


@glyph("qr")
def _(g):
    for x, y in ((14, 14), (60, 14), (14, 60)):
        g.rect(x, y, x + 26, y + 26, 4)
        g.rect(x + 9, y + 9, x + 17, y + 17, 1, fill=True)
    for x, y in ((62, 62), (78, 62), (62, 78), (78, 78), (70, 70)):
        g.rect(x, y, x + 8, y + 8, 1, fill=True)


@glyph("phone")
def _(g):
    g.rect(28, 8, 72, 92, 10)
    g.line((44, 80), (56, 80))


@glyph("download")
def _(g):
    g.line((50, 12), (50, 62)); g.line((32, 46), (50, 64), (68, 46))
    g.line((16, 74), (16, 88), (84, 88), (84, 74))


@glyph("wifi")
def _(g):
    _waves(g, 50, 82, (22, 42, 62), 225, 315)
    g.circle(50, 80, 6, fill=True)


@glyph("check")
def _(g):
    g.line((18, 52), (40, 74), (84, 28))


@glyph("cross")
def _(g):
    g.line((24, 24), (76, 76)); g.line((76, 24), (24, 76))


@glyph("play")
def _(g):
    g.poly((30, 16), (82, 50), (30, 84), fill=True)


@glyph("list")
def _(g):
    for y in (26, 50, 74):
        g.circle(18, y, 5, fill=True); g.line((34, y), (86, y))


@glyph("star")
def _(g):
    _sparkle(g, 50, 50, 38, fill=False)


@glyph("signal")
def _(g):
    for i, h in enumerate((20, 40, 60, 80)):
        x = 18 + i * 21
        g.line((x, 88), (x, 88 - h))


@glyph("clock")
def _(g):
    g.circle(50, 50, 38); g.line((50, 26), (50, 50), (66, 60))


@glyph("macro")
def _(g):
    g.poly((58, 8), (20, 56), (48, 56), (40, 92), (80, 40), (52, 40), fill=False)


@glyph("home")
def _(g):
    g.line((12, 48), (50, 14), (88, 48))
    g.line((24, 40), (24, 86), (76, 86), (76, 40))


@glyph("ac")
def _(g):
    for a in (90, 30, 150):
        dx, dy = 38 * math.cos(math.radians(a)), 38 * math.sin(math.radians(a))
        g.line((50 - dx, 50 - dy), (50 + dx, 50 + dy))
    g.circle(50, 50, 8, fill=True)


@glyph("projector")
def _(g):
    g.rect(8, 34, 92, 76, 10)
    g.circle(66, 55, 12)
    g.line((20, 48), (44, 48)); g.line((20, 62), (40, 62))


@glyph("library")
def _(g):
    g.rect(12, 18, 30, 86, 4); g.rect(36, 18, 54, 86, 4)
    g.poly((60, 24), (76, 18), (92, 80), (76, 86), fill=False)


@glyph("eye")
def _(g):
    g.arc(50, 82, 50, 228, 312); g.arc(50, 18, 50, 48, 132)
    g.circle(50, 50, 11, fill=True)


@glyph("wave")
def _(g):
    pts = [(8 + i * 2.1, 50 - 22 * math.sin((i / 40) * 2 * math.pi)) for i in range(41)]
    g.line(*pts)


@glyph("folder")
def _(g):
    GLYPHS["files"](g)


@glyph("back")
def _(g):
    g.line((58, 20), (28, 50), (58, 80)); g.line((30, 50), (86, 50))


@glyph("update")
def _(g):
    g.arc(50, 50, 34, 200, 520 - 40)
    g.line((76, 22), (82, 40), (64, 44))


@glyph("folderopen")
def _(g):
    GLYPHS["files"](g)


@glyph("bolt")
def _(g):
    GLYPHS["macro"](g)


@glyph("fan")
def _(g):
    for a in (0, 120, 240):
        g.arc(50 + 18 * math.cos(math.radians(a)), 50 + 18 * math.sin(math.radians(a)), 18, a + 90, a + 270)
    g.circle(50, 50, 6, fill=True)


@glyph("light")
def _(g):
    g.arc(50, 40, 26, 140, 400)
    g.line((38, 70), (62, 70)); g.line((40, 82), (60, 82))


def _page(g):
    """A page with a folded corner (the file glyphs draw on it)."""
    g.line((26, 12), (60, 12), (78, 30), (78, 88), (26, 88), (26, 12))
    g.line((58, 12), (58, 32), (78, 32))


@glyph("file")
def _(g):
    _page(g)


@glyph("doc")
def _(g):
    _page(g)
    g.line((38, 50), (66, 50)); g.line((38, 62), (66, 62)); g.line((38, 74), (56, 74))


@glyph("code")
def _(g):
    _page(g)
    g.line((44, 50), (36, 62), (44, 74)); g.line((60, 50), (68, 62), (60, 74))


@glyph("image")
def _(g):
    g.rect(12, 20, 88, 80, 10)
    g.circle(66, 38, 7, fill=True)
    g.line((16, 74), (40, 50), (58, 68), (68, 58), (86, 76))


@glyph("video")
def _(g):
    g.rect(12, 26, 68, 74, 10)
    g.poly((70, 44), (88, 32), (88, 68), (70, 56))


@glyph("archive")
def _(g):
    g.rect(16, 18, 84, 84, 10)
    g.line((16, 38), (84, 38))
    g.rect(42, 50, 58, 64, 3)


@glyph("usb")
def _(g):
    g.rect(30, 34, 70, 90, 8)
    g.rect(38, 10, 62, 34, 3)
    g.line((45, 20), (45, 24)); g.line((55, 20), (55, 24))


@glyph("drive")
def _(g):
    g.rect(12, 30, 88, 74, 10)
    g.line((12, 56), (88, 56))
    g.circle(72, 65, 4, fill=True)


@glyph("cut")
def _(g):
    g.circle(30, 72, 12); g.circle(70, 72, 12)
    g.line((38, 62), (70, 14)); g.line((62, 62), (30, 14))


@glyph("copy")
def _(g):
    g.rect(34, 30, 84, 88, 8)
    g.line((18, 70), (18, 20), (64, 20))


@glyph("paste")
def _(g):
    g.rect(20, 20, 80, 90, 8)
    g.rect(36, 10, 64, 28, 4, fill=True)


@glyph("info")
def _(g):
    g.circle(50, 50, 38)
    g.circle(50, 32, 5, fill=True)
    g.line((50, 46), (50, 70))


@glyph("apps")
def _(g):
    for x, y in ((16, 16), (54, 16), (16, 54), (54, 54)):
        g.rect(x, y, x + 30, y + 30, 8)


@glyph("search")
def _(g):
    g.circle(42, 42, 24)
    g.line((60, 60), (84, 84))


@glyph("sort")
def _(g):
    g.line((30, 16), (30, 84)); g.line((16, 70), (30, 84), (44, 70))
    g.line((58, 30), (86, 30)); g.line((58, 50), (80, 50)); g.line((58, 70), (72, 70))


@glyph("question")
def _(g):
    g.arc(50, 36, 20, 180, 400)
    g.line((60, 52), (50, 60), (50, 66))
    g.circle(50, 82, 5, fill=True)


ATLAS_SIZES = (10, 12, 14, 16, 18, 20, 24, 28, 32)
_atlas = None


def source_hash():
    import hashlib
    with open(__file__, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:16]


def _load_atlas():
    """Every glyph drawn ahead in the usual sizes (glyphs.bin, made when the package is
    built): drawing one from its vectors takes ~0.2 s on the device, reading it ~nothing.
    Ignored if it was made from another version of this file."""
    global _atlas
    _atlas = {}
    try:
        import json, os, struct
        from . import theme
        with open(os.path.join(theme.SHARE, "glyphs.bin"), "rb") as f:
            data = f.read()
        n = struct.unpack_from("<I", data)[0]
        head = json.loads(data[4:4 + n])
        if head.get("source") != source_hash():
            return
        base = 4 + n
        _atlas = {k: (data, base + off, px) for k, (off, px) in head["glyphs"].items()}
    except Exception:
        _atlas = {}


def write_atlas(path):
    import json, struct
    index, blob = {}, bytearray()
    for name in sorted(GLYPHS):
        for px in ATLAS_SIZES:
            g = G(px)
            GLYPHS[name](g)
            index[f"{name}/{px}"] = (len(blob), px)
            blob += g.done().tobytes()
    head = json.dumps({"source": source_hash(), "glyphs": index}).encode()
    with open(path, "wb") as f:
        f.write(struct.pack("<I", len(head)) + head + bytes(blob))
    return len(index)


@functools.lru_cache(512)
def glyph_mask(name, px, stroke=8.0):
    if stroke == 8.0:
        if _atlas is None:
            _load_atlas()
        hit = _atlas.get(f"{name if name in GLYPHS else 'question'}/{px}")
        if hit:
            data, off, n = hit
            return Image.frombytes("L", (n, n), bytes(data[off:off + n * n]))
    g = G(px, stroke)
    GLYPHS.get(name, GLYPHS["question"])(g)
    return g.done()


# ---- WAVE Settings
@glyph("bluetooth")
def _(g):
    g.line((30, 32), (70, 68), (50, 86), (50, 14), (70, 32), (30, 68))


@glyph("battery")
def _(g):
    g.rect(12, 30, 80, 70, 10)
    g.rect(82, 42, 90, 58, 3, fill=True)
    g.rect(22, 40, 56, 60, 4, fill=True)


@glyph("sun")
def _(g):
    g.circle(50, 50, 16)
    for i in range(8):
        a = math.radians(i * 45)
        g.line((50 + 28 * math.cos(a), 50 + 28 * math.sin(a)), (50 + 40 * math.cos(a), 50 + 40 * math.sin(a)))


@glyph("moon")
def _(g):
    g.circle(48, 52, 36, fill=True)
    g.erase_circle(68, 36, 30)


@glyph("lock")
def _(g):
    g.rect(20, 44, 80, 88, 10)
    g.arc(50, 44, 20, 180, 360)
    g.line((30, 44), (30, 40)); g.line((70, 44), (70, 40))
    g.line((50, 60), (50, 72))


@glyph("user")
def _(g):
    g.circle(50, 34, 18)
    g.arc(50, 96, 38, 200, 340)


@glyph("cpu")
def _(g):
    g.rect(24, 24, 76, 76, 8)
    g.rect(38, 38, 62, 62, 4)
    for t in (38, 50, 62):
        g.line((t, 10), (t, 22)); g.line((t, 78), (t, 90)); g.line((10, t), (22, t)); g.line((78, t), (90, t))


@glyph("globe")
def _(g):
    g.circle(50, 50, 38)
    g.line((12, 50), (88, 50))
    g.arc(50, 50, 38, 0, 360)
    g.d.ellipse([*g.P(32, 12), *g.P(68, 88)], outline=255, width=g.w)


@glyph("restart")
def _(g):
    g.arc(50, 52, 32, -30, 250)
    g.poly((70, 12), (86, 30), (64, 36))


@glyph("grid")
def _(g):
    for x in (14, 56):
        for y in (14, 56):
            g.rect(x, y, x + 30, y + 30, 7)


@glyph("toolbox")
def _(g):
    g.rect(10, 34, 90, 82, 9)
    g.line((34, 34), (34, 22), (66, 22), (66, 34))
    g.line((10, 56), (40, 56)); g.line((60, 56), (90, 56))
    g.rect(41, 48, 59, 65, 4)
