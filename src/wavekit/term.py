"""Terminal engine: pty + pyte, drawn with crisp bitmap fonts on the 320x170 LCD.

TermScreen is a ui.Screen holding one or more sessions (tabs). Fn+H (HELP) opens the WAVE
menu: link -> QR, paste from phone, text size, scrollback, tabs, quit.
"""
import base64, errno, fcntl, functools, json, os, pty, re, signal, struct, termios, time

from collections import deque

import pyte
import pyte.charsets
import pyte.modes
import pyte.screens
from PIL import Image, ImageDraw, ImageFont

from . import theme as T
from .display import W, H
from . import ui, sysinfo

BAR_H = 11
PUMP_BUDGET = 0.06     # s of output parsing per frame at most

# size name -> candidate fonts (file, pixel size); first that exists wins
FONT_SPECS = {      # Debian ships Spleen 5x8 only as PCF: FreeType reads that too, crisp and 8 px tall
    "small": [("spleen-5x8.otb", 8), ("spleen-5x8.otf", 8), ("spleen-5x8.pcf.gz", 8), ("spleen-5x8.pcf", 8),
              ("ter-u12n.otb", 12), ("DejaVuSansMono.ttf", 8)],
    "medium": [("ter-u12n.otb", 12), ("spleen-6x12.otb", 12), ("spleen-6x12.otf", 12), ("spleen-6x12.pcf.gz", 12),
               ("DejaVuSansMono.ttf", 10)],
    "large": [("ter-u16n.otb", 16), ("spleen-8x16.otb", 16), ("spleen-8x16.otf", 16), ("spleen-8x16.pcf.gz", 16),
              ("DejaVuSansMono.ttf", 13)],
}
FALLBACK_FONTS = ["DejaVuSansMono.ttf", "DejaVuSans.ttf", "NotoSansCJK-Regular.ttc", "NotoSansSymbols2-Regular.ttf"]

PALETTE = {
    "black": (24, 26, 38), "red": (255, 92, 122), "green": (84, 232, 168), "brown": (255, 196, 92),
    "yellow": (255, 196, 92), "blue": (88, 150, 255), "magenta": (186, 120, 255), "cyan": (64, 232, 255),
    "white": (208, 214, 230),
    "brightblack": (96, 104, 128), "brightred": (255, 140, 160), "brightgreen": (140, 255, 200),
    "brightbrown": (255, 222, 140), "brightyellow": (255, 222, 140), "brightblue": (140, 186, 255),
    "brightmagenta": (214, 170, 255), "brightcyan": (150, 245, 255), "brightwhite": (250, 252, 255),
}
DEFAULT_FG = (232, 232, 235)
DEFAULT_BG = (0, 0, 0)
OSC8_RE = re.compile(rb"\x1b\]8;[^;\x07\x1b]*;([^\x07\x1b]*)(?:\x07|\x1b\\)")
OSC52_RE = re.compile(rb"\x1b\]52;[a-z0-9]*;([A-Za-z0-9+/=\s]*)(?:\x07|\x1b\\)")
URL_RE = re.compile(r"https?://[^\s<>\"'`│]+")


def _hex(c):
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except (ValueError, IndexError):
        return None


def color(c, default, bold=False):
    if c == "default" or not c:
        return default
    if bold and c in PALETTE and not c.startswith("bright"):
        b = "bright" + c
        if b in PALETTE:
            return PALETTE[b]
    if c in PALETTE:
        return PALETTE[c]
    return _hex(c) or default


@functools.lru_cache(None)
def load_term_font(size_name):
    for name, px in FONT_SPECS[size_name]:
        p = T.find_font_file(name)
        if p:
            try:
                return ImageFont.truetype(p, px), name
            except OSError:
                continue
    return ImageFont.load_default(), "default"


@functools.lru_cache(None)
def fallback_fonts(px):
    out = []
    for name in FALLBACK_FONTS:
        p = T.find_font_file(name)
        if p:
            try:
                out.append(ImageFont.truetype(p, px))
            except OSError:
                pass
    return out


class GlyphCache:
    def __init__(self, size_name):
        self.font, self.font_name = load_term_font(size_name)
        asc, desc = self.font.getmetrics()
        self.cw = max(1, int(round(self.font.getlength("M"))))
        self.ch = asc + desc
        if self.font_name.startswith("DejaVu"):
            self.ch += 1
        self.asc = asc
        self.missing = self._sig(self.font, "\uffff")
        self.fallbacks = fallback_fonts(max(7, self.ch - 2))
        self.fb_missing = [self._sig(f, "\uffff") for f in self.fallbacks]
        self.cache = {}

    @staticmethod
    def _sig(f, ch):
        try:
            m = f.getmask(ch)
            return (m.size, bytes(m))
        except Exception:
            return None

    def mask(self, ch, wide=False):
        """'L' mask for one character, cw (or 2*cw) x ch."""
        key = (ch, wide)
        m = self.cache.get(key)
        if m is not None:
            return m
        w = self.cw * (2 if wide else 1)
        m = Image.new("L", (w, self.ch), 0)
        if ch.strip():
            d = ImageDraw.Draw(m)
            if self._sig(self.font, ch) != self.missing:
                d.text((0, 0), ch, font=self.font, fill=255)
            else:
                drawn = False
                for f, miss in zip(self.fallbacks, self.fb_missing):
                    if self._sig(f, ch) != miss:
                        bb = f.getbbox(ch)
                        gw = bb[2] - bb[0]
                        x = (w - gw) // 2 - bb[0]
                        y = (self.ch - (bb[3] - bb[1])) // 2 - bb[1]
                        d.text((x, y), ch, font=f, fill=255)
                        drawn = True
                        break
                if not drawn:
                    d.rectangle([1, 2, w - 2, self.ch - 3], outline=120)
        if len(self.cache) > 3000:
            self.cache.clear()
        self.cache[key] = m
        return m


_LAT1 = pyte.charsets.LAT1_MAP
_Char = pyte.screens.Char
_new_char = tuple.__new__
_PLAIN_RUN = re.compile(r"[\x20-\x7e]+")      # printable ASCII: one cell each, same in every font


class _History:
    def __init__(self, size):
        self.top = deque(maxlen=size)


class WaveTermScreen(pyte.Screen):
    """pyte screen with scrollback, built for speed on the device's CPU.

    pyte's HistoryScreen wraps every attribute access in __getattribute__ for its page
    flipping, which we never use: that alone cost ~2/3 of the parse time. This keeps only
    the scrolled-off rows (history.top, like HistoryScreen) and writes runs of plain ASCII
    text straight into the row instead of one namedtuple _replace per character."""

    def __init__(self, cols, rows, session, history=2000):
        self.history = _History(history)
        super().__init__(cols, rows)
        self.session = session

    def reset(self):
        super().reset()
        self.history.top.clear()

    def erase_in_display(self, how=0, *args, **kwargs):
        super().erase_in_display(how, *args, **kwargs)
        if how == 3:                       # "clear scrollback" (clear, Ctrl+L in some shells)
            self.history.top.clear()

    def index(self):
        top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
        if self.cursor.y == bottom:
            self.history.top.append(self.buffer[top])
        super().index()

    def draw(self, data):
        # the fast path needs: the Latin-1 charset (ASCII maps to itself), replace mode,
        # auto-wrap on; anything else (line-drawing charset, insert mode) goes the slow way
        if (self.charset or self.g0_charset is not _LAT1 or pyte.modes.IRM in self.mode
                or pyte.modes.DECAWM not in self.mode):
            return super().draw(data)
        pos, n = 0, len(data)
        cur, cols, slow = self.cursor, self.columns, super().draw
        while pos < n:
            m = _PLAIN_RUN.match(data, pos)
            if not m:                       # one non-ASCII character (wide, combining, symbol…)
                end = pos + 1
                while end < n and not ("\x20" <= data[end] <= "\x7e"):
                    end += 1
                slow(data[pos:end])
                pos = end
                continue
            end = m.end()
            while pos < end:
                if cur.x >= cols:           # wrap exactly as pyte does
                    self.dirty.add(cur.y)
                    self.carriage_return()
                    self.linefeed()
                take = min(end - pos, cols - cur.x)
                rest = tuple(cur.attrs)[1:]
                x = cur.x
                line = self.buffer[cur.y]
                for i, ch in enumerate(data[pos:pos + take]):
                    line[x + i] = _new_char(_Char, (ch,) + rest)
                cur.x = x + take
                pos += take
            self.dirty.add(cur.y)

    def write_process_input(self, data):
        self.session.write(data.encode())

    def set_title(self, param):
        self.session.title_override = param

    def select_graphic_rendition(self, *attrs, private=False, **kw):
        # "CSI > 4;2 m" (xterm modifyOtherKeys, sent by Node CLIs) arrives here as private SGR
        if private:
            return
        super().select_graphic_rendition(*attrs)


class Session:
    def __init__(self, argv, cols, rows, env=None, cwd=None, title=None, on_exit=None):
        self.argv, self.title, self.on_exit = argv, title or os.path.basename(argv[0]), on_exit
        self.title_override = None
        self.links, self._osc_tail = [], b""
        self.copied = None                  # last text the program put on the clipboard (OSC 52)
        self.started = time.monotonic()
        self.visible = False                # True once the program has drawn something
        self.screen = WaveTermScreen(cols, rows, self)
        self.stream = pyte.ByteStream(self.screen)
        self.cols, self.rows = cols, rows
        self.scroll = 0
        self.exit_code = None
        self.bracketed = False
        e = dict(os.environ)
        e.update({"TERM": "xterm-256color", "COLORTERM": "truecolor", "COLUMNS": str(cols), "LINES": str(rows)})
        loc = e.get("LC_ALL") or e.get("LC_CTYPE") or e.get("LANG") or ""
        if "utf" not in loc.lower():          # the launcher's service may run without a UTF-8 locale;
            e["LANG"] = "C.UTF-8"             # a chosen one (LANG=de_DE.UTF-8…) is kept as it is
            e.pop("LC_ALL", None)
            e.pop("LC_CTYPE", None)
        if env:
            e.update(env)
        pid, fd = pty.fork()
        if pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                if cwd:
                    os.chdir(cwd)
                os.execvpe(argv[0], argv, e)
            except Exception as ex:
                os.write(2, f"\r\ncannot start {argv[0]}: {ex}\r\n".encode())
            os._exit(127)
        self.pid, self.fd = pid, fd
        os.set_blocking(fd, False)
        self.resize(cols, rows)

    def resize(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.screen.resize(rows, cols)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.kill(self.pid, signal.SIGWINCH)
        except OSError:
            pass

    def write(self, data):
        if self.exit_code is not None:
            return
        while data:
            try:
                n = os.write(self.fd, data)
                data = data[n:]
            except BlockingIOError:
                time.sleep(0.005)
            except OSError:
                return

    def paste(self, text):
        data = text.replace("\r\n", "\n").replace("\n", "\r").encode()
        if self.bracketed:
            data = b"\x1b[200~" + data + b"\x1b[201~"
        self.write(data)

    def pump(self):
        """Read pending output; returns False when the child has gone.

        Parsing stops after PUMP_BUDGET seconds even if more is waiting, so a flood of output
        (cat of a big file, a build log) still shows frames and lets Ctrl+C through; the
        rest is read on the next turn of the loop (the pty stays readable)."""
        got = False
        t_end = time.monotonic() + PUMP_BUDGET
        while True:
            if got and time.monotonic() > t_end:
                break
            try:
                data = os.read(self.fd, 16384)
            except BlockingIOError:
                break
            except OSError as e:
                if e.errno == errno.EIO:
                    self._reap()
                    return False
                break
            if not data:
                self._reap()
                return False
            got = True
            if b"\x1b[?2004" in data:
                self.bracketed = data.rfind(b"\x1b[?2004h") > data.rfind(b"\x1b[?2004l")
            if b"\x1b]8;" in data or b"\x1b]52;" in data or self._osc_tail:
                self._scan_links(data)
            try:
                self.stream.feed(data)
            except Exception:           # never let one odd escape sequence kill the terminal
                self.stream = pyte.ByteStream(self.screen)
        if got:
            self.scroll = 0
            if not self.visible:
                buf = self.screen.buffer
                self.visible = any(buf[y][x].data.strip() for y in range(self.screen.lines)
                                   for x in range(self.screen.columns) if x in buf[y])
        return True

    def _reap(self):
        if self.exit_code is None:
            try:
                _, st = os.waitpid(self.pid, 0)
                self.exit_code = os.waitstatus_to_exitcode(st)
            except ChildProcessError:
                self.exit_code = 0
            try:
                os.close(self.fd)
            except OSError:
                pass

    def kill(self):
        if self.exit_code is None:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except OSError:
                pass

    def stop(self, deadline):
        """End the program and collect it before the app exits. It runs in its own session
        (pty), outside the app's process group, so the launcher would otherwise be left
        holding it as a zombie once the app is gone."""
        if self.exit_code is not None:
            return
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except OSError:
            pass
        while True:
            try:
                done, st = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                done, st = self.pid, 0
            if done:
                self.exit_code = os.waitstatus_to_exitcode(st) if st else 0
                break
            if time.monotonic() >= deadline:
                try:
                    os.killpg(self.pid, signal.SIGKILL)
                    os.waitpid(self.pid, 0)
                except OSError:
                    pass
                self.exit_code = -9
                break
            time.sleep(0.02)
        try:
            os.close(self.fd)
        except OSError:
            pass

    @property
    def app_cursor(self):
        return (1 << 5) in self.screen.mode          # DECCKM

    def lines(self):
        """Rows to display, honouring scrollback offset."""
        scr = self.screen
        buf = [scr.buffer[y] for y in range(scr.lines)]
        if not self.scroll:
            return buf
        hist = list(scr.history.top)
        allrows = hist + buf
        end = len(allrows) - self.scroll
        return allrows[max(0, end - scr.lines):end]

    def text_lines(self, with_history=True):
        scr = self.screen
        rows = (list(scr.history.top) if with_history else []) + [scr.buffer[y] for y in range(scr.lines)]
        out = []
        for row in rows:
            out.append("".join(row[x].data for x in range(scr.columns)).rstrip())
        return out

    def _remember_link(self, url):
        if url in self.links:
            self.links.remove(url)
        self.links.append(url)
        del self.links[:-20]

    def _scan_links(self, data):
        """Remember OSC 8 hyperlink targets (programs often show a short text for a long URL)
        and OSC 52 clipboard copies (e.g. Claude Code's "c to copy" sign-in link)."""
        buf = self._osc_tail + data
        self._osc_tail = b""
        for m in OSC8_RE.finditer(buf):
            url = m.group(1).decode("utf-8", "replace")
            if url.startswith(("http://", "https://")):
                self._remember_link(url)
        for m in OSC52_RE.finditer(buf):
            try:
                txt = base64.b64decode(b"".join(m.group(1).split()), validate=False).decode("utf-8", "replace")
            except Exception:
                continue
            if txt and txt != "?":
                self.copied = txt
                for u in URL_RE.findall(txt):
                    self._remember_link(u.rstrip(".,);]"))
        cut = max(buf.rfind(b"\x1b]8;"), buf.rfind(b"\x1b]52;"))
        if cut >= 0 and not (OSC8_RE.match(buf, cut) or OSC52_RE.match(buf, cut)) and len(buf) - cut < 65536:
            self._osc_tail = buf[cut:]          # sequence split across reads

    def find_urls(self):
        """URLs on screen / in history, joining rows the terminal wrapped, plus hyperlink targets."""
        rows = self.text_lines()
        joined, cur = [], ""
        for r in rows:
            cur += r
            if len(r) < self.cols - 1:
                joined.append(cur); cur = ""
        if cur:
            joined.append(cur)
        urls = []
        for ln in joined:
            for m in URL_RE.findall(ln):
                m = m.rstrip(".,);]")
                if m not in urls and not any(l.startswith(m) or m in l for l in self.links):
                    urls.append(m)
        return urls + [l for l in self.links if l not in urls]


KEYMAP_PLAIN = {
    "enter": b"\r", "tab": b"\t", "esc": b"\x1b", "backspace": b"\x7f", "space": b" ",
    "home": b"\x1b[H", "end": b"\x1b[F", "pgup": b"\x1b[5~", "pgdn": b"\x1b[6~", "insert": b"\x1b[2~",
    "delete": b"\x1b[3~", "f1": b"\x1bOP", "f2": b"\x1bOQ", "f3": b"\x1bOR", "f4": b"\x1bOS",
    "f5": b"\x1b[15~", "f6": b"\x1b[17~", "f7": b"\x1b[18~", "f8": b"\x1b[19~", "f9": b"\x1b[20~",
    "f10": b"\x1b[21~", "f11": b"\x1b[23~", "f12": b"\x1b[24~",
}
ARROWS = {"up": "A", "down": "B", "right": "C", "left": "D"}


def key_bytes(k, app_cursor=False):
    if k.name in ARROWS:
        mod = 1 + (1 if k.shift else 0) + (2 if k.alt else 0) + (4 if k.ctrl else 0)
        if mod > 1:
            return f"\x1b[1;{mod}{ARROWS[k.name]}".encode()
        return (b"\x1bO" if app_cursor else b"\x1b[") + ARROWS[k.name].encode()
    if k.name == "tab" and k.shift:
        return b"\x1b[Z"
    if k.name == "backspace" and k.ctrl:
        return b"\x08"
    if k.name == "space" and k.ctrl:
        return b"\x00"
    if k.name in KEYMAP_PLAIN and not (k.char and k.name != "space"):
        b = KEYMAP_PLAIN[k.name]
        return (b"\x1b" + b) if k.alt and k.name in ("enter", "backspace") else b
    if k.char:
        ch = k.char
        if k.ctrl:
            c = ch.lower()
            if "a" <= c <= "z":
                ch = chr(ord(c) - 96)
            elif c in "[{":
                ch = "\x1b"
            elif c in "\\|":
                ch = "\x1c"
            elif c in "]}":
                ch = "\x1d"
            elif c in "^~6":
                ch = "\x1e"
            elif c in "_-/":
                ch = "\x1f"
            elif c == "@" or c == "2":
                ch = "\x00"
        b = ch.encode()
        return b"\x1b" + b if k.alt else b
    return b""


def load_prefs():
    try:
        with open(os.path.expanduser("~/.config/waveos/term.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_prefs(p):
    d = os.path.expanduser("~/.config/waveos")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "term.json"), "w") as f:
        json.dump(p, f)


class TermScreen(ui.Screen):
    """One or more terminal sessions with WAVE chrome.

    make_session(cols, rows) -> Session  creates a new tab.
    on_all_closed(screen) is called when the last session ends (default: ask to restart / quit).
    """

    def __init__(self, title, make_session, icon="terminal", allow_tabs=True, on_all_closed=None,
                 accent=T.CYAN, prefs_key="default", relaunch_code=None, start_hint=""):
        super().__init__()
        self.title, self.icon, self.make_session = title, icon, make_session
        self.relaunch_code, self.start_hint = relaunch_code, start_hint
        self.allow_tabs, self.on_all_closed, self.accent = allow_tabs, on_all_closed, accent
        self.prefs = load_prefs()
        self.prefs_key = prefs_key
        self.size = self.prefs.get(prefs_key + ".size", self.prefs.get("size", "medium"))
        self.show_bar = self.prefs.get("bar", True)
        self.sessions, self.cur = [], 0
        self.img = Image.new("RGB", (W, H), DEFAULT_BG)
        self.full = True
        self.scroll_mode = False
        self.phone = None
        self.ended_view = False
        self._setup_font()

    # -- geometry
    def _setup_font(self):
        self.g = GlyphCache(self.size)
        self._row_cache = {}
        top = BAR_H if self.show_bar else 0
        self.top = top
        self.cols = max(10, W // self.g.cw)
        self.rows = max(3, (H - top) // self.g.ch)
        self.x0 = (W - self.cols * self.g.cw) // 2
        self.y0 = top + (H - top - self.rows * self.g.ch) // 2

    def set_size(self, size):
        self.size = size
        self.prefs[self.prefs_key + ".size"] = size
        save_prefs(self.prefs)
        self._setup_font()
        for s in self.sessions:
            s.resize(self.cols, self.rows)
        self.full = True
        self.invalidate()

    def toggle_bar(self):
        self.show_bar = not self.show_bar
        self.prefs["bar"] = self.show_bar
        save_prefs(self.prefs)
        self.set_size(self.size)

    @property
    def s(self):
        return self.sessions[self.cur] if self.sessions else None

    @property
    def tick(self):
        s = self.s
        if s and not s.visible and s.exit_code is None:
            return 0.1                        # animate the "Starting…" screen
        return None

    def waiting(self):
        s = self.s
        return bool(s and not s.visible and s.exit_code is None and not self.ended_view)

    def new_session(self):
        s = self.make_session(self.cols, self.rows)
        self.sessions.append(s)
        self.cur = len(self.sessions) - 1
        self.full = True
        self.invalidate()
        return s

    def on_show(self):
        if not self.sessions and not self.ended_view:
            self.new_session()
        self.full = True

    def on_hide(self):
        pass

    def close_all(self):
        for s in self.sessions:
            s.kill()

    def end_sessions(self, budget=1.0):
        """The app is quitting (Esc held, or closed): every program gets SIGHUP and up to
        `budget` seconds in all, then SIGKILL."""
        deadline = time.monotonic() + budget
        for s in self.sessions:
            s.stop(deadline)

    # -- io
    def fds(self):
        return [s.fd for s in self.sessions if s.exit_code is None]

    def on_fd(self, fd):
        for i, s in enumerate(list(self.sessions)):
            if s.fd == fd:
                alive = s.pump()
                if not alive:
                    self._session_ended(s)
                elif i == self.cur:
                    self.invalidate()
                return

    def _session_ended(self, s):
        if s in self.sessions and self.relaunch_code is not None and s.exit_code == self.relaunch_code:
            # the program asked to be restarted (e.g. a CLI that restarts itself after choosing how to sign in)
            idx = self.sessions.index(s)
            ns = self.make_session(self.cols, self.rows)
            ns.visible = s.visible
            self.sessions[idx] = ns
            self.full = True
            self.invalidate()
            return
        if s in self.sessions:
            idx = self.sessions.index(s)
            if len(self.sessions) > 1:
                self.sessions.remove(s)
                self.cur = min(self.cur, len(self.sessions) - 1)
                self.full = True
                self.app.toast(f"{s.title} closed")
            else:
                self.ended_view = True
                if self.on_all_closed:
                    self.on_all_closed(self, s)
        self.invalidate()

    def restart(self):
        self.sessions = []
        self.ended_view = False
        self.new_session()

    def on_key(self, k):
        s = self.s
        if k.name == "help" or k.name == "print":
            self.open_menu()
            return
        if self.ended_view:
            if k.is_("enter"):
                self.restart()
            elif k.is_("esc", "backspace"):
                self.app.pop(self)
            return
        if not s:
            return
        if self.waiting() and k.is_("esc") and time.monotonic() - s.started > 1.0:
            s.kill()
            self.app.pop(self)
            return
        if self.scroll_mode:
            hist = len(s.screen.history.top)
            if k.is_("up"):
                s.scroll = min(hist, s.scroll + 1)
            elif k.is_("down"):
                s.scroll = max(0, s.scroll - 1)
            elif k.is_("pgup", "left"):
                s.scroll = min(hist, s.scroll + self.rows - 1)
            elif k.is_("pgdn", "right"):
                s.scroll = max(0, s.scroll - self.rows + 1)
            elif k.is_("home"):
                s.scroll = hist
            else:
                self.scroll_mode = False
                s.scroll = 0
            self.full = True
            return
        if k.shift and k.is_("pgup", "pgdn"):
            self.scroll_mode = True
            self.on_key(k)
            return
        data = key_bytes(k, s.app_cursor)
        if data:
            if s.scroll:
                s.scroll = 0
                self.full = True
            s.write(data)

    # -- WAVE menu
    def open_menu(self):
        s = self.s
        items = []
        urls = s.find_urls() if s else []
        if urls:
            items.append(ui.MenuItem("Show link as QR", lambda: self.show_link(urls), "qr",
                                     sub=urls[-1][:60]))
        if s and s.copied and not URL_RE.fullmatch(s.copied.strip()):
            items.append(ui.MenuItem("Show copied text as QR", lambda: (self.app.pop(), self.app.push(
                ui.QRScreen("Copied text", s.copied[:1500], s.copied[:300]))), "qr", sub=s.copied[:60]))
        items.append(ui.MenuItem("Paste from phone", self.phone_paste, "phone",
                                 sub="Type on your phone or PC, send here"))
        items.append(ui.MenuItem("Scroll back", self.enter_scroll, "list", sub="Up/Down, any other key returns"))
        nxt = {"small": "medium", "medium": "large", "large": "small"}[self.size]
        items.append(ui.MenuItem(f"Text size: {self.size}", lambda: (self.app.pop(), self.set_size(nxt)), "edit",
                                 sub=f"Switch to {nxt}  ({self.cols}x{self.rows} now)"))
        if self.allow_tabs:
            items.append(ui.MenuItem("New tab", lambda: (self.app.pop(), self.new_session()), "plus",
                                     sub=f"{len(self.sessions)} open"))
            if len(self.sessions) > 1:
                items.append(ui.MenuItem("Next tab", self.next_tab, "right",
                                         sub=" · ".join(x.title for x in self.sessions)))
        items.append(ui.MenuItem("Send Ctrl+C", lambda: (self.app.pop(), s and s.write(b"\x03")), "cross"))
        items.append(ui.MenuItem("Status bar: " + ("on" if self.show_bar else "off"),
                                 lambda: (self.app.pop(), self.toggle_bar()), "signal"))
        items.extend(self.extra_menu_items())
        items.append(ui.MenuItem("Quit", self.quit_all, "power"))
        m = ui.Menu(self.title, items, icon="wave")
        m.hints = (("⏎", "Select"), ("Esc", "Back to terminal"))
        self.app.push(m)

    def extra_menu_items(self):
        return []

    def next_tab(self):
        self.app.pop()
        self.cur = (self.cur + 1) % len(self.sessions)
        self.full = True

    def enter_scroll(self):
        self.app.pop()
        self.scroll_mode = True
        if self.s:
            self.s.scroll = min(len(self.s.screen.history.top), self.rows // 2)
        self.full = True

    def show_link(self, urls):
        self.app.pop()
        if len(urls) == 1:
            self.app.push(ui.QRScreen("Open on your phone", urls[0], urls[0]))
            return
        items = [ui.MenuItem(u.split("//", 1)[-1][:40], (lambda u=u: self.app.push(
            ui.QRScreen("Open on your phone", u, u))), "qr") for u in reversed(urls[-8:])]
        self.app.push(ui.Menu("Links on screen", items, icon="qr"))

    def phone_paste(self):
        self.app.pop()
        from . import phone
        if not self.phone:
            self.phone = phone.PhoneLink(self.app, on_text=self._phone_text,
                                         share=lambda: "\n".join(self.s.text_lines(False)) if self.s else "",
                                         links=lambda: self.s.find_urls() if self.s else [])
        url = self.phone.start()
        if not url:
            self.app.push(ui.Message("No network", "Connect to Wi-Fi or Ethernet first, then try again.", "wifi"))
            return
        if phone.in_emulator():
            cap = f"Open this on your computer:\n{url}\n\nPaste or type there, then Send. Links on this screen are listed there too."
        else:
            cap = f"Scan with your phone (same Wi-Fi), paste or type, then Send. Links on this screen are listed there too.\n{url}"
        self.app.push(ui.QRScreen("Paste from phone", url, cap, "phone"))

    def _phone_text(self, text, enter):
        def go():
            s = self.s
            if s:
                s.paste(text)
                if enter:
                    s.write(b"\r")
            # leave the QR screen once text arrives
            if self.app.stack and isinstance(self.app.stack[-1], ui.QRScreen):
                self.app.pop()
            self.app.toast("Pasted from phone")
        self.app.call_soon(go)

    def quit_all(self):
        self.close_all()
        self.app.pop()          # menu
        self.app.pop(self)

    # -- drawing
    def _draw_starting(self, c, s):
        c.background()
        t = time.monotonic() - s.started
        c.icon(self.icon, W // 2 - 14, 34, 28)
        c.text((W // 2, 82), f"Starting {self.title}…", "medium", 14, T.TEXT, "mm")
        for i in range(5):                                   # travelling dots
            a = 0.25 + 0.75 * max(0.0, 1 - abs(((t * 1.6) % 1.6) * 5 - i - 1) / 2.0)
            x = W // 2 - 24 + i * 12
            c.rect((x - 3, 98, x + 3, 104), 3, fill=T.lerp(T.PANEL2, T.ACCENT, min(1.0, a)))
        c.text((W // 2, 120), f"{int(t)} s", "regular", 11, T.DIM, "mm")
        if self.start_hint:
            c.text((W // 2, 138), self.start_hint, "regular", 10, T.FAINT, "mm")
        c.footer((("Esc", "Cancel"), ("Fn+H", "Menu")))
        self.full = True

    def draw(self, c):
        img = self.img
        s = self.s
        if s and self.waiting():
            self._draw_starting(c, s)
            return
        if self.ended_view or not s:
            c.background()
            c.header(self.title, self.icon)
            msg = "Session ended" if self.ended_view else "Starting…"
            code = f" (exit {self.sessions[0].exit_code})" if self.ended_view and self.sessions else ""
            c.text((W // 2, 70), msg + code, "medium", 14, T.TEXT, "mm")
            c.text((W // 2, 92), "Enter to start again  ·  Esc to quit", "regular", 11, T.DIM, "mm")
            c.footer((("⏎", "Restart"), ("Esc", "Quit"), ("Fn+H", "Menu")))
            self.full = True
            return
        if self.full:
            img.paste(DEFAULT_BG, (0, 0, W, H))
        rows = s.lines()
        g = self.g
        scr = s.screen
        dirty = set(range(len(rows))) if (self.full or s.scroll) else set(scr.dirty)
        scr.dirty.clear()
        cur = scr.cursor
        for y in sorted(dirty):
            if y >= len(rows):
                continue
            self._draw_row(img, rows[y], y, scr.columns)
        # cursor
        if not s.scroll and not cur.hidden and 0 <= cur.y < self.rows and 0 <= cur.x < self.cols:
            px, py = self.x0 + cur.x * g.cw, self.y0 + cur.y * g.ch
            ch = rows[cur.y][cur.x]
            box = Image.new("RGB", (g.cw, g.ch), self.accent)
            img.paste(box, (px, py))
            if ch.data.strip():
                img.paste(DEFAULT_BG, (px, py), g.mask(ch.data))
            scr.dirty.add(cur.y)            # repaint the cell normally next frame
        if self.show_bar:
            self._draw_bar(img)
        if s.scroll:
            self._draw_scroll_marker(img, s)
        self.full = False
        c.img.paste(img)

    def _draw_row(self, img, row, y, ncols):
        """One text row. Rows are cached by content: when output scrolls every row is dirty,
        but all of them except the new one were drawn before (one row lower), so they cost a
        single paste. A fresh row fills its background once and then draws only the cells
        that are not plain spaces on the default background."""
        g = self.g
        key = tuple(row[x] for x in range(ncols))
        cache = self._row_cache
        py = self.y0 + y * g.ch
        hit = cache.get(key)
        if hit is not None:
            img.paste(hit, (0, py))
            return
        img.paste(DEFAULT_BG, (0, py, W, py + g.ch))
        x = 0
        while x < ncols:
            ch = row[x]
            if (ch.data == " " and ch.bg == "default" and not ch.reverse and not ch.underscore
                    and not (x + 1 < ncols and row[x + 1].data == "")):
                x += 1
                continue
            x += self._draw_cell(img, row, x, py, ncols)
        if len(cache) >= 160:
            cache.pop(next(iter(cache)))            # oldest first (dicts keep insertion order)
        cache[key] = img.crop((0, py, W, py + g.ch))

    def _draw_cell(self, img, row, x, py, ncols):
        """One cell (or a wide character's two) through the glyph cache -> cells used."""
        g = self.g
        ch = row[x]
        data = ch.data or " "
        fg = color(ch.fg, DEFAULT_FG, ch.bold)
        bg = color(ch.bg, DEFAULT_BG)
        if ch.reverse:
            fg, bg = bg, fg
        wide = x + 1 < ncols and row[x + 1].data == "" and data != " "
        span = 2 if wide else 1
        px = self.x0 + x * g.cw
        img.paste(bg, (px, py, px + g.cw * span, py + g.ch))
        if data.strip():
            img.paste(fg, (px, py, px + g.cw * span, py + g.ch), g.mask(data, wide))
        if ch.underscore:
            img.paste(fg, (px, py + g.ch - 1, px + g.cw * span, py + g.ch))
        return span

    def _draw_row_cells(self, img, row, y, ncols):
        py = self.y0 + y * self.g.ch
        x = 0
        while x < ncols:
            x += self._draw_cell(img, row, x, py, ncols)

    def _draw_bar(self, img):
        # the bar only changes with the minute, the battery or the tabs: drawing it costs
        # several ms on the device, so it is drawn again only then
        key = (time.strftime("%H:%M"), sysinfo.battery(), self.cur,
               tuple(s.title_override or s.title for s in self.sessions))
        if getattr(self, "_bar_key", None) == key:
            img.paste(self._bar_img, (0, 0))
            return
        bar = Image.new("RGB", (W, BAR_H), (10, 10, 11))
        d = ImageDraw.Draw(bar)
        f = T.font("medium", 9)
        right = ui.draw_status(bar, W - 5, 0, small=True) - 10     # tabs stop short of the clock
        tabs = self.sessions
        x = 4
        share = max(44, (right - x) // max(1, len(tabs)) - 12)   # equal room for each tab
        for i, s in enumerate(tabs):
            t = T.ellipsize(f, s.title_override or s.title, share)
            tw = T.text_w(f, t)
            if x + tw + 8 > right:
                break
            if i == self.cur:
                bar.paste(tuple(T.ACCENT), (x, BAR_H - 1, x + tw + 8, BAR_H))
                d.text((x + 4, 0), t, font=f, fill=T.TEXT)
            else:
                d.text((x + 4, 0), t, font=f, fill=T.FAINT)
            x += tw + 12
        self._bar_key, self._bar_img = key, bar
        img.paste(bar, (0, 0))

    def _draw_scroll_marker(self, img, s):
        hist = len(s.screen.history.top)
        f = T.font("medium", 9)
        t = f"▲ {s.scroll}/{hist}"
        tw = T.text_w(f, t) + 10
        box = Image.new("RGB", (tw, 13), (36, 36, 39))
        ImageDraw.Draw(box).text((5, 1), t, font=f, fill=T.ACCENT)
        img.paste(box, (W - tw - 3, H - 16))
