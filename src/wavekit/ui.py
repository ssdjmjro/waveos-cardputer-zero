"""App framework for WAVE apps: a screen stack, header/footer chrome and widgets."""
import os, select, signal, subprocess, threading, time

from PIL import Image, ImageDraw

from . import theme as T
from .display import W, H, open_display
from .glyphs import glyph_mask
from .keys import open_keyboard
from . import sysinfo

HEADER = 22
FOOTER = 14


@__import__("functools").lru_cache(256)
def _solid(w, h, color):
    return Image.new("RGB", (max(w, 1), max(h, 1)), color)


@__import__("functools").lru_cache(64)
def _alpha(w, h, a):
    return Image.new("L", (max(w, 1), max(h, 1)), a)


@__import__("functools").lru_cache(16)
def _fade_mask(w, h, top=False):
    """Vertical alpha ramp: 0 -> 255 going down (or 255 -> 0 when top)."""
    m = Image.new("L", (1, h))
    for y in range(h):
        v = int(255 * ((y + 1) / h) ** 1.6)
        m.putpixel((0, h - 1 - y if top else y), v)
    return m.resize((w, h))


@__import__("functools").lru_cache(8)
def _rule(w, color=(255, 255, 255)):
    return Image.new("RGB", (w, 1), color)


@__import__("functools").lru_cache(8)
def _rule_mask(w, strong=False):
    m = Image.new("L", (w, 1))
    for x in range(w):
        m.putpixel((x, 0), int((200 if strong else 70) * (1 - x / w) ** 1.5) + 8)
    return m


def draw_status(img, x_right, y, small=False):
    """Battery and clock, right-aligned at x_right with their tops at y: "87%", a drawn battery
    (white; green while charging, amber at 20 %, red at 10 %), then the time. -> left edge x."""
    d = ImageDraw.Draw(img)
    t = time.strftime("%H:%M")
    ts, ps = (9, 9) if small else (11, 10)
    ft, fp = T.font("semibold", ts), T.font("medium", ps)
    x = x_right - T.text_w(ft, t)
    Canvas(img).text((x, y), t, "semibold", ts, T.TEXT)
    cap, chg = sysinfo.battery()
    if cap is None:
        return x
    bw, bh = (14, 7) if small else (17, 8)
    bx, by = x - (6 if small else 8) - bw, y + (2 if small else 3)
    d.rounded_rectangle([bx, by, bx + bw - 1, by + bh - 1], 2, outline=(150, 150, 156), width=1)
    d.rectangle([bx + bw, by + 2, bx + bw, by + bh - 3], fill=(150, 150, 156))
    fill = T.GREEN if chg else T.RED if cap <= 10 else T.AMBER if cap <= 20 else T.TEXT
    lw = max(1, round((bw - 4) * max(0, min(100, cap)) / 100))
    d.rectangle([bx + 2, by + 2, bx + 1 + lw, by + bh - 3], fill=fill)
    pct = f"{cap}%"
    px = bx - 4 - T.text_w(fp, pct)
    Canvas(img).text((px, y + (0 if small else 1)), pct, "medium", ps, T.DIM)
    return px


class Canvas:
    def __init__(self, img):
        self.img = img
        self.d = ImageDraw.Draw(img)

    def text(self, xy, s, kind="regular", size=12, fill=T.TEXT, anchor="la"):
        if not s:
            return
        if "\n" in s:                       # multi-line: let PIL lay it out
            fnt = T.font(kind, size)
            self.d.text(xy, T.drawable(fnt, s), font=fnt, fill=fill, anchor=anchor)
            return
        m, dx, dy = T.text_sprite(s, kind, size, anchor)
        fill = tuple(fill) if not isinstance(fill, str) else fill
        self.img.paste(_solid(m.width, m.height, fill), (int(xy[0]) + dx, int(xy[1]) + dy), m)

    def rect(self, box, r=0, fill=None, outline=None, width=1):
        self.d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)

    def icon(self, name, x, y, px=16, color=None, gradient=False, glow=False):
        """A line glyph: white by default (the monochrome look has no glows; `glow` is
        accepted for older callers)."""
        m = glyph_mask(name, px)
        if gradient and not color:
            T.paste_gradient_mask(self.img, m, x, y)
        else:
            self.img.paste(_solid(m.width, m.height, tuple(color or T.TEXT)), (x, y), m)

    def gradient_rect(self, box, r=6, c0=T.CYAN, c1=T.VIOLET):
        x0, y0, x1, y1 = [int(v) for v in box]
        w, h = x1 - x0, y1 - y0
        self.img.paste(T.hgradient(w, h, c0, c1), (x0, y0), T.rrect_mask(w, h, r))

    def tile(self, box, r, fill, edge):
        """Anti-aliased rounded square with a 1 px edge (icon tiles)."""
        x0, y0, x1, y1 = [int(v) for v in box]
        w, h = x1 - x0, y1 - y0
        self.img.paste(_solid(w, h, tuple(edge)), (x0, y0), T.rrect_mask(w, h, r))
        self.img.paste(_solid(w - 2, h - 2, tuple(fill)), (x0 + 1, y0 + 1), T.rrect_mask(w - 2, h - 2, max(r - 1, 1)))

    def gradient_outline(self, box, r=7, width=1, fill=T.PANEL2):
        x0, y0, x1, y1 = [int(v) for v in box]
        self.gradient_rect((x0, y0, x1, y1), r)
        iw, ih = x1 - x0 - 2 * width, y1 - y0 - 2 * width
        self.img.paste(_solid(iw, ih, tuple(fill)), (x0 + width, y0 + width), T.rrect_mask(iw, ih, max(r - width, 1)))

    def background(self):
        self.img.paste(T.background())

    def header(self, title, icon=None, right=None):
        img = self.img
        img.paste(_solid(W, HEADER, (0, 0, 0)), (0, 0), _alpha(W, HEADER, 150))
        x = 7
        if icon:
            self.icon(icon, x, 4, 14, color=T.ACCENT)
            x += 19
        self.text((x, 4), title, "semibold", 13)
        if right is not None:
            self.text((W - 7, 5), right, "medium", 11, T.DIM, "ra")
        else:
            draw_status(img, W - 8, 5)
        img.paste(_rule(W, tuple(T.ACCENT)), (0, HEADER - 1), _rule_mask(W, T.ACCENT != T.TEXT))

    def footer(self, hints):
        y = H - FOOTER
        self.img.paste(_solid(W, FOOTER, (0, 0, 0)), (0, y), _alpha(W, FOOTER, 170))
        x = 7
        for key, label in hints:
            f = T.font("medium", 9)
            kw = T.text_w(f, key) + 6
            self.rect((x, y + 2, x + kw, y + 12), 3, fill=T.PANEL2)
            self.text((x + 3, y + 2), key, "semibold", 9, T.TEXT)
            x += kw + 3
            self.text((x, y + 2), label, "regular", 9, T.DIM)
            x += T.text_w(T.font("regular", 9), label) + 9

    def wrap(self, xy, s, width_px, kind="regular", size=11, fill=T.TEXT, line_h=None, max_lines=99):
        f = T.font(kind, size)
        x, y = xy
        line_h = line_h or size + 3
        lines = []
        for para in s.split("\n"):
            cur = ""
            for word in para.split(" "):
                t = (cur + " " + word).strip()
                if T.text_w(f, t) <= width_px:
                    cur = t
                else:
                    if cur:
                        lines.append(cur)
                    while T.text_w(f, word) > width_px:          # very long words (URLs, keys)
                        cut = len(word)
                        while cut > 1 and T.text_w(f, word[:cut]) > width_px:
                            cut -= 1
                        lines.append(word[:cut]); word = word[cut:]
                    cur = word
            lines.append(cur)
        for i, ln in enumerate(lines[:max_lines]):
            self.d.text((x, y + i * line_h), ln, font=f, fill=fill)
        return y + min(len(lines), max_lines) * line_h


class Screen:
    title = ""
    icon = None
    hints = ()
    tick = None            # seconds between redraws while shown (animations / clock)
    animating = False      # True while a transition runs: the app renders at up to 60 fps

    def __init__(self):
        self.app = None

    def on_show(self):
        pass

    def on_hide(self):
        pass

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.pop()

    def fds(self):
        return []

    def on_fd(self, fd):
        pass

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        if self.hints:
            c.footer(self.hints)

    def invalidate(self):
        if self.app:
            self.app.dirty = True


class App:
    def __init__(self, name="WAVE"):
        self.name = name
        self.disp = open_display()
        self.kb = open_keyboard()
        self.stack = []
        self.dirty = True
        self.toast_msg, self.toast_until = None, 0
        self.running = True
        self._next_frame = 0.0
        self.wakeups = []
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        self.lock = threading.RLock()
        signal.signal(signal.SIGTERM, lambda *a: self.quit())
        signal.signal(signal.SIGHUP, lambda *a: self.quit())

    # thread-safe nudge from worker threads
    def wake(self):
        self.dirty = True
        try:
            os.write(self._wake_w, b"!")
        except OSError:
            pass

    def call_soon(self, fn):
        with self.lock:
            self.wakeups.append(fn)
        self.wake()

    TRANSITION = 0.18

    def _begin_transition(self, direction):
        old = getattr(self, "last_frame", None)
        if old is not None and not os.environ.get("WAVE_PNG"):
            self._trans = (old, direction, time.monotonic())

    def push(self, scr):
        if self.stack:
            self._begin_transition(+1)
        if self.stack:
            self.stack[-1].on_hide()
        scr.app = self
        self.stack.append(scr)
        scr.on_show()
        self.dirty = True
        return scr

    def pop(self, scr=None):
        if not self.stack:
            return
        if scr is not None and self.stack[-1] is not scr:
            if scr in self.stack:
                self.stack.remove(scr)
            return
        top = self.stack.pop()
        if self.stack:
            self._begin_transition(-1)
        top.on_hide()
        if self.stack:
            self.stack[-1].on_show()
        else:
            self.running = False
        self.dirty = True

    def replace(self, scr):
        if self.stack:
            self.stack.pop().on_hide()
        return self.push(scr)

    def toast(self, msg, secs=1.8):
        self.toast_msg, self.toast_until = msg, time.time() + secs
        self.dirty = True

    def quit(self):
        self.running = False
        self.wake()

    def render(self):
        img = Image.new("RGB", (W, H), T.BG)
        c = Canvas(img)
        top = self.stack[-1]
        top.draw(c)
        trans = getattr(self, "_trans", None)
        if trans:
            old, direction, t0 = trans
            p = (time.monotonic() - t0) / self.TRANSITION
            if p >= 1:
                self._trans = None
            else:
                e = 1 - (1 - p) ** 3                      # ease-out cubic
                shift = int(28 * (1 - e)) * direction
                new = img
                img = Image.new("RGB", (W, H), T.BG)
                img.paste(old, (-int(18 * e) * direction, 0))
                moved = Image.new("RGB", (W, H), T.BG)
                moved.paste(new, (shift, 0))
                img = Image.blend(img, moved, e)
                c = Canvas(img)
        if self.toast_msg and time.time() < self.toast_until:
            f = T.font("medium", 11)
            tw = min(T.text_w(f, self.toast_msg) + 24, W - 20)
            x0 = (W - tw) // 2
            y0 = H - FOOTER - 30
            c.img.paste(_solid(tw, 22, T.SEL), (x0, y0), T.rrect_mask(tw, 22, 11))
            c.text((W // 2, y0 + 11), T.ellipsize(f, self.toast_msg, tw - 16), "semibold", 11, T.SEL_TEXT, "mm")
        elif self.toast_msg:
            self.toast_msg = None
        self.disp.present(img)
        self.last_frame = img

    def run(self, first):
        self.push(first)
        if not os.environ.get("WAVE_PNG"):            # open with a short slide-in from black
            self._trans = (Image.new("RGB", (W, H), (0, 0, 0)), +1, time.monotonic())
        try:
            while self.running and self.stack:
                with self.lock:
                    fns, self.wakeups = self.wakeups, []
                for fn in fns:
                    fn()
                if not self.stack or not self.running:
                    break
                top = self.stack[-1]
                busy = top.animating or getattr(self, "_trans", None) is not None
                if self.dirty or busy:
                    self.dirty = False
                    self._next_frame = time.monotonic() + 1 / 60
                    self.render()
                timeout = top.tick if top.tick else 30.0
                if top.animating or getattr(self, "_trans", None) is not None:
                    timeout = min(timeout, max(0.0, self._next_frame - time.monotonic()))
                if self.toast_msg:
                    timeout = min(timeout, max(0.05, self.toast_until - time.time()))
                fds = [self.kb, self._wake_r] + list(top.fds())
                try:
                    r, _, _ = select.select(fds, [], [], timeout)
                except InterruptedError:
                    continue
                if not r:
                    self.dirty = True          # tick: clock, animation, toast expiry
                for fd in r:
                    if fd is self.kb:
                        for k in self.kb.read():
                            if self.stack:
                                self.stack[-1].on_key(k)
                                self.dirty = True
                        if getattr(self.kb, "items", None) == [] and os.environ.get("WAVE_PNG"):
                            if self.stack:         # the script may have closed the last screen
                                self.render()
                            self.running = False
                    elif fd == self._wake_r:
                        try:
                            os.read(self._wake_r, 4096)
                        except OSError:
                            pass
                    else:
                        top.on_fd(fd)
        finally:
            for s in reversed(self.stack):
                try:
                    s.on_hide()
                except Exception:
                    pass
            for s in reversed(self.stack):         # terminal sessions: end and collect them
                if hasattr(s, "end_sessions"):
                    try:
                        s.end_sessions()
                    except BaseException:
                        pass
            self.disp.close()


# ---------------------------------------------------------------- widgets
class MenuItem:
    def __init__(self, label, action=None, icon=None, sub=None, right=None, data=None):
        self.label, self.action, self.icon, self.sub, self.right, self.data = label, action, icon, sub, right, data


class Menu(Screen):
    row_h = 30
    hints = (("⏎", "Open"), ("Esc", "Back"))

    def __init__(self, title, items, icon=None, on_back=None, empty="Nothing here yet"):
        super().__init__()
        self.title, self.items, self.icon, self.sel, self.top = title, items, icon, 0, 0
        self.on_back, self.empty = on_back, empty

    def set_items(self, items):
        self.items = items
        self.sel = min(self.sel, max(len(items) - 1, 0))
        self.invalidate()

    def visible_rows(self):
        return (H - HEADER - FOOTER - 6) // self.row_h

    def on_key(self, k):
        n = len(self.items)
        if self.extra_key(k):
            return
        if k.is_("up") and n:
            self.sel = (self.sel - 1) % n
        elif k.is_("down") and n:
            self.sel = (self.sel + 1) % n
        elif k.is_("pgup", "left") and n:
            self.sel = max(0, self.sel - self.visible_rows())
        elif k.is_("pgdn", "right") and n:
            self.sel = min(n - 1, self.sel + self.visible_rows())
        elif k.is_("enter", "space") and n:
            it = self.items[self.sel]
            if it.action:
                it.action()
        elif k.is_("esc", "backspace"):
            if self.on_back:
                self.on_back()
            else:
                self.app.pop()
        elif k.char and n and not k.ctrl:              # jump to the first item starting with the letter
            ch = k.char.lower()
            for i in list(range(self.sel + 1, n)) + list(range(0, self.sel + 1)):
                if self.items[i].label.lower().startswith(ch):
                    self.sel = i
                    break

    def extra_key(self, k):
        """Return True when the key was handled."""
        return False

    # -- motion: the highlight glides to the selected row and the list scrolls by
    # pixels. Exponential smoothing is time based, so the motion keeps its speed
    # even when a frame takes longer on the device.

    GLIDE = 0.20           # seconds for the highlight / scroll glide

    def _tween(self, name, target, now):
        """Fixed-duration ease-out-cubic tween. Unlike exponential smoothing it spreads the
        motion evenly over the frames, so one slow frame never turns it into a jump."""
        tw = self.__dict__.setdefault("_tw", {})
        st = tw.get(name)
        if st is None:
            tw[name] = (target, target, now)
            return float(target), False
        fr, to, t0 = st
        if target != to:                                   # retarget from where we are now
            p = min(1.0, (now - t0) / self.GLIDE)
            fr = fr + (to - fr) * (1 - (1 - p) ** 3)
            to, t0 = target, now - 1 / 60                  # first frame already moves
            tw[name] = (fr, to, t0)
        p = min(1.0, (now - t0) / self.GLIDE)
        return fr + (to - fr) * (1 - (1 - p) ** 3), p < 1.0

    def _draw_row(self, c, i, y, on):
        """One row at screen y; `on` = black ink for the white selection pill."""
        it = self.items[i]
        tx = 16
        if it.icon:                                   # icon on a rounded-square tile
            ty = y + (self.row_h - 3 - 22) // 2
            c.tile((14, ty, 36, ty + 22), 6, (20, 20, 22), (44, 44, 48))   # the same on the pill
            c.icon(it.icon, 17, ty + 3, 16, color=T.ACCENT)
            tx = 44
        right_w = 0
        if it.right:
            f = T.font("medium", 10)
            right_w = T.text_w(f, it.right) + 10
            c.text((W - 18, y + (self.row_h - 3) // 2), it.right, "medium", 10,
                   T.SEL_DIM if on else T.FAINT, "rm")
        maxw = W - 24 - tx - right_w
        col = T.SEL_TEXT if on else (206, 206, 212)
        if it.sub:
            c.text((tx, y + 3), T.ellipsize(T.font("semibold", 12), it.label, maxw), "semibold", 12, col)
            c.text((tx, y + 16), T.ellipsize(T.font("regular", 9), it.sub, maxw), "regular", 9,
                   T.SEL_DIM if on else T.DIM)
        else:
            c.text((tx, y + (self.row_h - 3) // 2), T.ellipsize(T.font("semibold", 12), it.label, maxw),
                   "semibold", 12, col, "lm")

    def draw(self, c):
        import math
        c.background()
        rows = self.visible_rows()
        n = len(self.items)
        body_top, body_bot = HEADER + 4, H - FOOTER - 2
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + rows:
            self.top = self.sel - rows + 1
        self.top = max(0, min(self.top, max(0, n - rows)))

        now = time.monotonic()
        if getattr(self, "_items_n", None) != len(self.items):    # different list: no slide
            self._items_n = len(self.items)
            self._tw = {}
        self._scroll, a = self._tween("scroll", self.top * self.row_h, now)
        self._hl, b = self._tween("hl", self.sel * self.row_h, now)
        self.animating = a or b

        if not self.items:
            c.text((W // 2, (H + HEADER - FOOTER) // 2), self.empty, "regular", 12, T.DIM, "mm")
        first = max(0, int(self._scroll // self.row_h))
        last = min(n, int(math.ceil((self._scroll + (body_bot - body_top)) / self.row_h)) + 1)
        for i in range(first, last):                      # every row in light ink
            self._draw_row(c, i, int(round(body_top + i * self.row_h - self._scroll)), False)
        if self.items:
            # the selection: a white pill; the rows under it are drawn again in black ink and
            # shown through the pill's shape, so the inversion follows the pill as it glides
            hy = int(round(body_top + self._hl - self._scroll))
            pw, ph = W - 16, self.row_h - 3
            spot = Image.new("RGB", (W, H), T.SEL)
            sc = Canvas(spot)
            for i in range(first, last):
                y = int(round(body_top + i * self.row_h - self._scroll))
                if y + self.row_h > hy and y < hy + ph:
                    self._draw_row(sc, i, y, True)
            c.img.paste(spot.crop((6, hy, 6 + pw, hy + ph)), (6, hy), T.rrect_mask(pw, ph, 7))

        # clip: rows that slid under the chrome are covered by fresh background, and
        # the list fades out softly at its edges instead of cutting rows in half
        bg = T.background()
        fade = _fade_mask(W - 6, 14)
        c.img.paste(bg.crop((0, body_bot - 14, W - 6, body_bot)), (0, body_bot - 14), fade)
        if self._scroll > 0.5:
            c.img.paste(bg.crop((0, body_top, W - 6, body_top + 10)), (0, body_top),
                        _fade_mask(W - 6, 10, top=True))
        c.img.paste(bg.crop((0, 0, W, body_top)), (0, 0))
        c.img.paste(bg.crop((0, body_bot, W, H)), (0, body_bot))
        c.header(self.title, self.icon)
        if n > rows:                                   # scrollbar follows the pixel scroll
            track = body_bot - body_top - 2
            th = max(12, track * rows // n)
            span = max(1, (n - rows) * self.row_h)
            ty = body_top + int((track - th) * min(1.0, self._scroll / span))
            c.rect((W - 5, body_top, W - 3, body_top + track), 1, fill=(24, 24, 26))
            c.rect((W - 5, ty, W - 3, ty + th), 1, fill=(150, 150, 156))
        c.footer(self.hints)


class TextInput(Screen):
    hints = (("⏎", "OK"), ("Fn+H", "From phone"), ("Esc", "Cancel"))

    def __init__(self, title, prompt, value="", on_done=None, password=False, icon=None, help=None):
        super().__init__()
        self.title, self.prompt, self.value, self.on_done = title, prompt, value, on_done
        self.password, self.icon, self.help = password, icon, help
        self.cur = len(value)
        self.tick = 0.5
        self.phone = None

    def on_hide(self):
        pass

    def _from_phone(self):
        """Long values (API keys, codes) are easier to paste from a phone or computer."""
        from . import phone

        def got(text, enter):
            def go():
                t = text.strip().replace("\r", "").replace("\n", "")
                self.value = self.value[:self.cur] + t + self.value[self.cur:]
                self.cur += len(t)
                if self.app.stack and isinstance(self.app.stack[-1], QRScreen):
                    self.app.pop()
                self.app.toast("Pasted")
                if enter and self.app.stack and self.app.stack[-1] is self:
                    self.on_key(_EnterKey)
            self.app.call_soon(go)
        if not self.phone:
            self.phone = phone.PhoneLink(self.app, on_text=got, title=self.title)
        url = self.phone.start()
        if not url:
            self.app.push(Message("No network", "Connect to Wi-Fi first, then try again.", "wifi"))
            return
        where = "on your computer" if phone.in_emulator() else "with your phone (same Wi-Fi)"
        self.app.push(QRScreen("Paste from phone", url, f"Open {where}, paste, then Send.\n{url}", "phone"))

    def on_key(self, k):
        if k.is_("help", "print"):
            self._from_phone()
        elif k.is_("enter"):
            self.app.pop(self)
            if self.on_done:
                self.on_done(self.value)
        elif k.is_("esc"):
            self.app.pop(self)
        elif k.is_("backspace"):
            if self.cur:
                self.value = self.value[:self.cur - 1] + self.value[self.cur:]
                self.cur -= 1
        elif k.is_("delete"):
            self.value = self.value[:self.cur] + self.value[self.cur + 1:]
        elif k.is_("left"):
            self.cur = max(0, self.cur - 1)
        elif k.is_("right"):
            self.cur = min(len(self.value), self.cur + 1)
        elif k.is_("home"):
            self.cur = 0
        elif k.is_("end"):
            self.cur = len(self.value)
        elif k.ctrl and k.name == "u":
            self.value, self.cur = "", 0
        elif k.char and not k.ctrl:
            self.value = self.value[:self.cur] + k.char + self.value[self.cur:]
            self.cur += 1

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        c.text((12, HEADER + 10), self.prompt, "medium", 12, T.TEXT)
        box = (10, HEADER + 30, W - 10, HEADER + 58)
        c.tile(box, 6, (10, 10, 11), (210, 210, 214))
        f = T.font("mono", 13)
        shown = ("•" * len(self.value)) if self.password else self.value
        cw = T.text_w(f, "M")
        maxc = (W - 40) // cw
        start = max(0, self.cur - maxc + 1)
        vis = shown[start:start + maxc]
        c.d.text((20, HEADER + 37), vis, font=f, fill=T.TEXT)
        if int(time.time() * 2) % 2 == 0:
            cx = 20 + T.text_w(f, shown[start:self.cur])
            c.rect((cx, HEADER + 36, cx + 1, HEADER + 53), 0, fill=T.ACCENT)
        if self.help:
            c.wrap((12, HEADER + 66), self.help, W - 24, "regular", 10, T.DIM, 13, 4)
        c.footer(self.hints)


class _K:
    def __init__(self, name):
        self.name, self.char, self.shift, self.ctrl, self.alt = name, None, False, False, False

    def is_(self, *names):
        return self.name in names


_EnterKey = _K("enter")


class Confirm(Screen):
    def __init__(self, title, message, on_yes, yes="OK", no="Cancel", icon="question", danger=False,
                 on_no=None):
        super().__init__()
        self.title, self.message, self.on_yes, self.yes, self.no = title, message, on_yes, yes, no
        self.icon, self.danger, self.sel = icon, danger, 1 if danger else 0   # risky: Cancel first
        self.on_no = on_no             # the second button's action (Esc still only closes)

    def on_key(self, k):
        if k.is_("left", "right", "tab"):
            self.sel ^= 1
        elif k.is_("enter", "space"):
            self.app.pop(self)
            if self.sel == 0 and self.on_yes:
                self.on_yes()
            elif self.sel == 1 and self.on_no:
                self.on_no()
        elif k.is_("esc", "backspace"):
            self.app.pop(self)
        elif k.char in ("y", "Y"):
            self.app.pop(self); self.on_yes and self.on_yes()
        elif k.char in ("n", "N"):
            self.app.pop(self); self.on_no and self.on_no()

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        c.wrap((14, HEADER + 12), self.message, W - 28, "regular", 12, T.TEXT, 16, 5)
        y = H - 40
        for i, label in enumerate((self.yes, self.no)):
            x0 = W // 2 - 110 + i * 116
            box = (x0, y, x0 + 104, y + 26)
            if i == self.sel:
                if self.danger and i == 0:
                    c.tile(box, 9, (96, 26, 24), T.RED)
                else:
                    c.tile(box, 9, T.SEL, T.SEL)
                c.text(((box[0] + box[2]) // 2, y + 13), label, "semibold", 12,
                       T.SEL_TEXT if not (self.danger and i == 0) else T.TEXT, "mm")
            else:
                c.tile(box, 9, T.PANEL, T.LINE)
                c.text(((box[0] + box[2]) // 2, y + 13), label, "medium", 12, T.DIM, "mm")


class Message(Screen):
    hints = (("⏎", "OK"),)

    def __init__(self, title, message, icon="check", on_close=None, mono=False):
        super().__init__()
        self.title, self.message, self.icon, self.on_close, self.mono = title, message, icon, on_close, mono
        self.scroll = 0

    def on_key(self, k):
        if k.is_("down"):
            self.scroll += 1
        elif k.is_("up"):
            self.scroll = max(0, self.scroll - 1)
        elif k.is_("enter", "esc", "backspace", "space"):
            self.app.pop(self)
            if self.on_close:
                self.on_close()

    def draw(self, c):
        c.background()
        c.img.paste(_solid(W, H, (0, 0, 0)), (0, 0), _alpha(W, H, 150))   # text page: faint wave
        c.header(self.title, self.icon)
        lines = self.message.split("\n")[self.scroll:]
        c.wrap((12, HEADER + 8), "\n".join(lines), W - 24, "mono" if self.mono else "regular",
               10 if self.mono else 12, T.TEXT, 13 if self.mono else 16, 9 if self.mono else 7)
        c.footer(self.hints)


class QRScreen(Screen):
    hints = (("Esc", "Close"),)

    def __init__(self, title, data, caption="", icon="qr"):
        super().__init__()
        self.title, self.data, self.caption, self.icon = title, data, caption, icon
        self.qr = None

    def on_show(self):
        try:
            import qrcode
            q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
            q.add_data(self.data)
            q.make(fit=True)
            self.qr = q.get_matrix()
        except Exception as e:
            self.qr = None
            self.caption = f"QR unavailable: {e}\n\n{self.data}"

    def on_key(self, k):
        if k.is_("esc", "backspace", "enter"):
            self.app.pop(self)

    def draw(self, c):
        c.img.paste(Image.new("RGB", (W, H), T.BG))
        avail = H - 8
        if self.qr:
            n = len(self.qr)
            scale = max(1, (avail - 8) // n)
            size = n * scale + 8
            x0, y0 = 4, (H - size) // 2
            c.rect((x0, y0, x0 + size, y0 + size), 4, fill=(255, 255, 255))
            for r, row in enumerate(self.qr):
                for col, on in enumerate(row):
                    if on:
                        c.d.rectangle([x0 + 4 + col * scale, y0 + 4 + r * scale,
                                       x0 + 4 + col * scale + scale - 1, y0 + 4 + r * scale + scale - 1], fill=(0, 0, 0))
            tx = x0 + size + 10
        else:
            tx = 10
        c.icon(self.icon, tx, 10, 16)
        c.text((tx + 22, 10), self.title, "medium", 13)
        c.wrap((tx, 34), self.caption, W - tx - 8, "regular", 10, T.DIM, 13, 9)
        c.text((W - 8, H - 8), "Esc", "medium", 9, T.FAINT, "rs")


class Busy(Screen):
    """Runs a command and shows its output live; on_done(rc, output) afterwards."""
    hints = (("Esc", "Hide"),)

    def __init__(self, title, cmd, on_done=None, icon="update", env=None, shell=False):
        super().__init__()
        self.title, self.cmd, self.on_done, self.icon = title, cmd, on_done, icon
        self.lines, self.rc, self.started, self.tick = [], None, time.time(), 0.15
        self.env, self.shell = env, shell
        self.proc = None

    def on_show(self):
        if self.proc:
            return
        env = dict(os.environ, **(self.env or {}))
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=env, shell=self.shell, bufsize=0)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        buf = b""
        while True:
            chunk = self.proc.stdout.read(512)
            if not chunk:
                break
            buf += chunk
            *done, buf = buf.replace(b"\r", b"\n").split(b"\n")
            for ln in done:
                s = ln.decode("utf-8", "replace").rstrip()
                if s:
                    self.lines.append(s)
            self.lines = self.lines[-200:]
            if self.app:
                self.app.wake()
        if buf.strip():
            self.lines.append(buf.decode("utf-8", "replace"))
        self.rc = self.proc.wait()
        if self.app:
            self.app.call_soon(self._finish)

    def _finish(self):
        self.tick = None
        self.hints = (("⏎", "Done"),)
        self.invalidate()

    def on_key(self, k):
        if self.rc is not None and k.is_("enter", "esc", "backspace", "space"):
            self.app.pop(self)
            if self.on_done:
                self.on_done(self.rc, "\n".join(self.lines))

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        if self.rc is None:
            t = time.time() - self.started
            for i in range(3):
                a = 0.35 + 0.65 * abs(((t * 2 + i * 0.33) % 2) - 1)
                c.rect((W - 46 + i * 10, HEADER + 9, W - 40 + i * 10, HEADER + 15), 3,
                       fill=T.lerp(T.PANEL2, T.ACCENT, a))
            status, col = f"Working… {int(t)}s", T.ACCENT
        elif self.rc == 0:
            status, col = "Done", T.GREEN
        else:
            status, col = f"Failed (exit {self.rc})", T.RED
        c.text((12, HEADER + 6), status, "medium", 12, col)
        f = T.font("mono", 9)
        y = HEADER + 24
        shown = self.lines[-9:]
        for ln in shown:
            c.d.text((12, y), T.ellipsize(f, ln, W - 24), font=f, fill=T.DIM)
            y += 11
        c.footer(self.hints)


def run_app(first, name="WAVE"):
    app = App(name)
    app.run(first)
    return app
