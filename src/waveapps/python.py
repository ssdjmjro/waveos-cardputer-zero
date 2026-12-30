"""WAVE Python IDE: write Python on the device and run it.

Scripts live in ~/Python. The editor highlights Python, numbers the lines, keeps the
indentation (and indents after a colon), and has undo, find and go-to-line. Run (Ctrl+R or F5)
saves and runs the script in a terminal, input() included; when it fails, the editor jumps
to the line the error points at. Also a Python shell (the interactive REPL) and pip.
"""
import builtins, functools, keyword, os, re, shutil, time

from wavekit import theme as T, ui
from wavekit.term import Session, TermScreen

HOME = os.path.expanduser("~/Python")
W, H = ui.W, ui.H

EXAMPLES = {
    "hello.py": 'name = input("What is your name? ")\nprint(f"Hello, {name}! Welcome to WAVE.")\n',
    "fizzbuzz.py": '''for n in range(1, 31):
    if n % 15 == 0:
        print("FizzBuzz")
    elif n % 3 == 0:
        print("Fizz")
    elif n % 5 == 0:
        print("Buzz")
    else:
        print(n)
''',
    "guess.py": '''import random

secret = random.randint(1, 100)
tries = 0
print("I picked a number from 1 to 100.")
while True:
    guess = input("Your guess: ")
    if not guess.isdigit():
        print("Type a number.")
        continue
    tries += 1
    if int(guess) < secret:
        print("Higher")
    elif int(guess) > secret:
        print("Lower")
    else:
        print(f"Yes! {secret} in {tries} tries.")
        break
''',
    "system.py": '''import os, platform, shutil

print("Python", platform.python_version(), "on", platform.machine())
total, used, free = shutil.disk_usage("/")
print(f"Disk: {free / 1e9:.1f} GB free of {total / 1e9:.1f} GB")
with open("/proc/meminfo") as f:
    info = dict(line.split(":", 1) for line in f)
print("Memory free:", info["MemAvailable"].strip())
print("Load:", os.getloadavg())
''',
}

# ---------------------------------------------------------------- highlighting
C_TEXT = (222, 222, 228)
C_KW = (198, 146, 255)
C_STR = (152, 224, 140)
C_COM = (112, 112, 120)
C_NUM = (255, 170, 90)
C_BUILTIN = (110, 190, 255)
C_DEF = (255, 214, 110)
C_CONST = (255, 128, 150)
C_OP = (160, 160, 170)
BUILTINS = set(dir(builtins))
CONSTS = {"True", "False", "None", "self", "cls"}
TOKEN = re.compile(r"""
    (?P<com>\#.*)
  | (?P<tri>[rRbBfFuU]{0,2}(?:\"\"\"|'''))
  | (?P<str>[rRbBfFuU]{0,2}(?:"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?))
  | (?P<num>(?<![\w.])(?:0[xXoObB][\da-fA-F_]+|\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?[jJ]?|\.\d+))
  | (?P<name>[A-Za-z_]\w*)
  | (?P<ws>\s+)
  | (?P<op>.)
""", re.VERBOSE)


@functools.lru_cache(4096)
def highlight(line, state):
    """-> (segments [(text, colour)], state after the line). state: an open triple quote or ''."""
    out, i = [], 0
    if state:
        j = line.find(state)
        if j < 0:
            return ((line, C_STR),), state
        out.append((line[:j + 3], C_STR))
        i, state = j + 3, ""
    prev = ""
    while i < len(line):
        m = TOKEN.match(line, i)
        kind, text = m.lastgroup, m.group()
        if kind == "tri":
            q = text[-3:]
            j = line.find(q, m.end())
            if j < 0:
                out.append((line[i:], C_STR))
                return tuple(out), q
            text = line[i:j + 3]
            out.append((text, C_STR))
        elif kind == "name":
            if prev in ("def", "class"):
                col = C_DEF
            elif keyword.iskeyword(text) and text not in CONSTS:
                col = C_KW
            elif text in CONSTS:
                col = C_CONST
            elif text in BUILTINS:
                col = C_BUILTIN
            else:
                col = C_TEXT
            out.append((text, col))
        else:
            out.append((text, {"com": C_COM, "str": C_STR, "num": C_NUM, "op": C_OP}.get(kind, C_TEXT)))
        if kind != "ws":
            prev = text
        i += len(text)
    return tuple(out), state


# ---------------------------------------------------------------- the editor
class Editor(ui.Screen):
    hints = (("^S", "Save"), ("^R", "Run"), ("^Z", "Undo"), ("Esc", "Menu"))
    tick = 0.5
    multiline = True                    # highlighting depends on the lines above (open strings)
    highlight = staticmethod(highlight)

    def __init__(self, path, on_close=None):
        super().__init__()
        self.path, self.on_close = path, on_close
        self.icon = "python"
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        except OSError as e:
            text = f"# can't open this file: {e.strerror}\n"
        self.lines = text.replace("\r\n", "\n").replace("\t", "    ").split("\n")
        if len(self.lines) > 1 and self.lines[-1] == "":
            self.lines.pop()                       # the file's final newline comes back on save
        self.cy = self.cx = self.top = self.left = 0
        self.saved = list(self.lines)
        self.undo, self.last_edit = [], None
        self.find_text, self.jump_to = "", None
        self.font = T.font("mono", 10)
        self.cw = max(1, T.text_w(self.font, "M"))
        self.lh = 12

    @property
    def title(self):
        return ("● " if self.modified() else "") + os.path.basename(self.path)

    def modified(self):
        return self.lines != self.saved

    # -- geometry
    def rows(self):
        return (H - ui.HEADER - ui.FOOTER - 4) // self.lh

    def gutter(self):
        return (len(str(len(self.lines))) + 1) * self.cw + 4

    def cols(self):
        return (W - self.gutter() - 6) // self.cw

    def follow(self):
        self.cy = max(0, min(self.cy, len(self.lines) - 1))
        self.cx = max(0, min(self.cx, len(self.lines[self.cy])))
        r, c = self.rows(), self.cols()
        if self.cy < self.top:
            self.top = self.cy
        elif self.cy >= self.top + r:
            self.top = self.cy - r + 1
        if self.cx < self.left:
            self.left = max(0, self.cx - 8)
        elif self.cx >= self.left + c:
            self.left = self.cx - c + 8

    # -- editing
    def snapshot(self, kind):
        """Undo point before an edit; typing in a run of the same kind is one step."""
        if kind == "type" and self.last_edit == "type":
            return
        self.undo.append((list(self.lines), self.cy, self.cx))
        self.undo = self.undo[-200:]
        self.last_edit = kind

    def insert(self, text):
        self.snapshot("type" if text.strip() else "space")
        ln = self.lines[self.cy]
        self.lines[self.cy] = ln[:self.cx] + text + ln[self.cx:]
        self.cx += len(text)

    def newline(self):
        self.snapshot("enter")
        ln = self.lines[self.cy]
        head, tail = ln[:self.cx], ln[self.cx:]
        indent = len(head) - len(head.lstrip(" "))
        stripped = head.split("#", 1)[0].rstrip()
        if stripped.endswith((":", "(", "[", "{")):
            indent += 4
        elif stripped.split()[:1] and stripped.split()[0] in ("return", "pass", "break", "continue", "raise"):
            indent = max(0, indent - 4)
        self.lines[self.cy] = head.rstrip() if head.strip() else ""     # no trailing spaces
        self.lines.insert(self.cy + 1, " " * indent + tail.lstrip(" "))
        self.cy += 1
        self.cx = indent

    def backspace(self):
        ln = self.lines[self.cy]
        if self.cx > 0:
            self.snapshot("delete")
            before = ln[:self.cx]
            n = 1
            if before.strip() == "" and self.cx % 4 == 0:   # in the indentation: one level
                n = 4
            elif before.strip() == "":
                n = self.cx % 4
            self.lines[self.cy] = ln[:self.cx - n] + ln[self.cx:]
            self.cx -= n
        elif self.cy > 0:
            self.snapshot("join")
            prev = self.lines[self.cy - 1]
            self.lines[self.cy - 1] = prev + ln
            del self.lines[self.cy]
            self.cy -= 1
            self.cx = len(prev)

    def delete(self):
        ln = self.lines[self.cy]
        if self.cx < len(ln):
            self.snapshot("delete")
            self.lines[self.cy] = ln[:self.cx] + ln[self.cx + 1:]
        elif self.cy + 1 < len(self.lines):
            self.snapshot("join")
            self.lines[self.cy] = ln + self.lines.pop(self.cy + 1)

    def dedent(self):
        ln = self.lines[self.cy]
        n = min(4, len(ln) - len(ln.lstrip(" ")))
        if n:
            self.snapshot("indent")
            self.lines[self.cy] = ln[n:]
            self.cx = max(0, self.cx - n)

    def toggle_comment(self):
        self.snapshot("comment")
        ln = self.lines[self.cy]
        s = ln.lstrip(" ")
        pad = len(ln) - len(s)
        if s.startswith("# "):
            self.lines[self.cy] = ln[:pad] + s[2:]
            self.cx = max(pad, self.cx - 2)
        elif s.startswith("#"):
            self.lines[self.cy] = ln[:pad] + s[1:]
            self.cx = max(pad, self.cx - 1)
        else:
            self.lines[self.cy] = ln[:pad] + "# " + s
            self.cx += 2

    def undo_once(self):
        if not self.undo:
            self.app.toast("Nothing to undo")
            return
        self.lines, self.cy, self.cx = self.undo.pop()
        self.last_edit = None

    # -- file
    def save(self, quiet=False):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".wave-tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(self.lines) + "\n")
            if os.path.exists(self.path):
                shutil.copymode(self.path, tmp)
            os.replace(tmp, self.path)
        except OSError as e:
            self.app.toast(f"Not saved: {e.strerror}", 3)
            return False
        self.saved = list(self.lines)
        if not quiet:
            self.app.toast("Saved")
        return True

    def run(self):
        if not self.save(quiet=True):
            return
        path, folder = self.path, os.path.dirname(self.path)

        # the output stays on screen when the script ends: a closing line, then any key returns
        wrapper = ('python3 -u "$0"; rc=$?; printf "\\n\\033[2m── exited %d · press any key ──\\033[0m" $rc; '
                   'read -rsn1 _')

        def make(cols, rows):
            return Session(["bash", "-c", wrapper, path], cols, rows, cwd=folder, title=os.path.basename(path))

        def ended(scr, s):
            try:                                   # a traceback: remember the line it points at
                text = "".join(s.screen.display)          # rows are padded: wrapped paths rejoin
                rc = re.findall(r"exited (\d+)", text)
                hits = re.findall(r'File "([^"]+)", line (\d+)', text)
                mine = [int(n) for f, n in hits if os.path.abspath(f) == os.path.abspath(path)]
                self.jump_to = mine[-1] if mine and rc and rc[-1] != "0" else None
            except Exception:
                self.jump_to = None
            scr.app.pop(scr)
        self.app.push(TermScreen("Run " + os.path.basename(path), make, icon="play", allow_tabs=False,
                                 prefs_key="python", on_all_closed=ended))

    def on_show(self):
        if self.jump_to:
            self.cy, self.cx = self.jump_to - 1, 0
            ln = self.lines[min(self.cy, len(self.lines) - 1)] if self.lines else ""
            self.cx = len(ln) - len(ln.lstrip(" "))
            self.app.toast(f"The error is on line {self.jump_to}", 2.5)
            self.jump_to = None
            self.follow()

    def find(self, again=False):
        def go(text):
            if not text:
                return
            self.find_text = text
            n = len(self.lines)
            start_line, start_col = self.cy, self.cx + (1 if again else 0)
            for k in range(n + 1):
                i = (start_line + k) % n
                j = self.lines[i].lower().find(text.lower(), start_col if k == 0 else 0)
                if j >= 0:
                    self.cy, self.cx = i, j
                    self.follow()
                    return
            self.app.toast(f'"{text}" not found')
        if again and self.find_text:
            go(self.find_text)
        else:
            self.app.push(ui.TextInput("Find", "Text to find", self.find_text, go, icon="search"))

    def goto(self):
        def go(v):
            if v.strip().isdigit():
                self.cy, self.cx = int(v) - 1, 0
                self.follow()
        self.app.push(ui.TextInput("Go to line", f"Line (1-{len(self.lines)})", "", go, icon="list"))

    def close(self, save=None):
        if save:
            if not self.save(quiet=True):
                return
        self.app.pop(self)
        if self.on_close:
            self.on_close()

    def menu(self):
        items = []

        def add(label, fn, icon, key=""):
            items.append(ui.MenuItem(label, lambda: (self.app.pop(), fn()), icon, right=key))
        add("Run", self.run, "play", "^R")
        add("Save", self.save, "check", "^S")
        add("Find", self.find, "search", "^F")
        add("Find next", lambda: self.find(again=True), "search", "^N")
        add("Go to line", self.goto, "list", "^G")
        add("Undo", self.undo_once, "back", "^Z")
        add("Comment line", self.toggle_comment, "edit", "^/")
        add("Delete line", self.delete_line, "trash", "^K")
        add("Duplicate line", self.duplicate_line, "copy", "^D")
        if self.modified():
            add("Save and close", lambda: self.close(save=True), "check")
            add("Close without saving", lambda: self.close(save=False), "cross")
        else:
            add("Close", lambda: self.close(), "cross")
        self.app.push(ui.Menu(os.path.basename(self.path), items, icon="python"))

    def delete_line(self):
        self.snapshot("line")
        if len(self.lines) > 1:
            del self.lines[self.cy]
        else:
            self.lines = [""]
        self.cx = 0

    def duplicate_line(self):
        self.snapshot("line")
        self.lines.insert(self.cy + 1, self.lines[self.cy])
        self.cy += 1

    # -- keys
    def on_key(self, k):
        self.blink = time.monotonic()
        r = self.rows()
        if k.ctrl and k.name in ("s", "r", "z", "f", "n", "g", "k", "d", "/", "q"):
            {"s": self.save, "r": self.run, "z": self.undo_once, "f": self.find,
             "n": lambda: self.find(again=True), "g": self.goto, "k": self.delete_line,
             "d": self.duplicate_line, "/": self.toggle_comment, "q": self.menu}[k.name]()
        elif k.is_("f5"):
            self.run()
        elif k.is_("esc"):
            self.menu()
        elif k.is_("up"):
            self.cy -= 1
            self.last_edit = None
        elif k.is_("down"):
            self.cy += 1
            self.last_edit = None
        elif k.is_("left"):
            if self.cx == 0 and self.cy > 0:
                self.cy -= 1
                self.cx = len(self.lines[self.cy])
            else:
                self.cx -= 1
            self.last_edit = None
        elif k.is_("right"):
            if self.cx >= len(self.lines[self.cy]) and self.cy + 1 < len(self.lines):
                self.cy += 1
                self.cx = 0
            else:
                self.cx += 1
            self.last_edit = None
        elif k.is_("home"):
            ln = self.lines[self.cy]
            ind = len(ln) - len(ln.lstrip(" "))
            self.cx = 0 if self.cx == ind else ind              # smart home
        elif k.is_("end"):
            self.cx = len(self.lines[self.cy])
        elif k.is_("pgup"):
            self.cy -= r - 1
            self.top = max(0, self.top - (r - 1))
        elif k.is_("pgdn"):
            self.cy += r - 1
            self.top = min(max(0, len(self.lines) - r), self.top + r - 1)
        elif k.is_("enter"):
            self.newline()
        elif k.is_("backspace"):
            self.backspace()
        elif k.is_("delete"):
            self.delete()
        elif k.is_("tab"):
            if k.shift:
                self.dedent()
            else:
                self.insert(" " * (4 - self.cx % 4))
        elif k.char and not k.ctrl and not k.alt:
            self.insert(k.char)
        self.follow()

    # -- drawing
    def draw(self, c):
        c.background()
        c.img.paste((0, 0, 0), (0, 0, W, H), ui._alpha(W, H, 205))       # code page: a faint wave
        r, gw = self.rows(), self.gutter()
        cols = self.cols()
        c.header(T.ellipsize(T.font("semibold", 13), self.title, 196), self.icon,
                 f"{self.cy + 1}:{self.cx + 1}")
        y0 = ui.HEADER + 2
        state = ""
        if self.multiline:
            for i in range(min(self.top, len(self.lines))):          # string state above the view
                state = self.highlight(self.lines[i], state)[1]
        d = c.d
        for row in range(r):
            i = self.top + row
            if i >= len(self.lines):
                break
            y = y0 + row * self.lh
            if i == self.cy:
                c.img.paste((22, 24, 28), (0, y - 1, W, y + self.lh - 1))
            num = str(i + 1).rjust(len(str(len(self.lines))))
            d.text((4, y), num, font=self.font, fill=T.ACCENT if i == self.cy else (78, 78, 84))
            segs, state = self.highlight(self.lines[i], state)
            col = 0
            for text, colour in segs:
                end = col + len(text)
                if end > self.left and col < self.left + cols:
                    a, b = max(col, self.left), min(end, self.left + cols)
                    part = text[a - col:b - col]
                    if part.strip():
                        d.text((gw + (a - self.left) * self.cw, y), part, font=self.font, fill=colour)
                col = end
                if col >= self.left + cols:
                    break
            if self.left and self.lines[i][:self.left].strip():
                d.text((gw - self.cw, y), "‹", font=self.font, fill=(90, 90, 96))
        c.rect((gw - 3, y0, gw - 3, y0 + r * self.lh - 2), 0, fill=(36, 36, 40))
        # cursor: a bar in the app's colour, solid while typing, blinking when idle
        if self.top <= self.cy < self.top + r:
            since = time.monotonic() - getattr(self, "blink", 0)
            if since < 0.6 or int(since * 2) % 2 == 0:
                x = gw + (self.cx - self.left) * self.cw
                y = y0 + (self.cy - self.top) * self.lh
                c.rect((x, y - 1, x + 1, y + self.lh - 2), 0, fill=T.ACCENT)
        if len(self.lines) > r:
            track = r * self.lh
            th = max(10, track * r // len(self.lines))
            ty = y0 + (track - th) * self.top // max(1, len(self.lines) - r)
            c.rect((W - 3, ty, W - 2, ty + th), 1, fill=(120, 120, 126))
        c.footer(self.hints)


# ---------------------------------------------------------------- home
def scripts():
    out = []
    try:
        for name in os.listdir(HOME):
            p = os.path.join(HOME, name)
            if name.endswith(".py") and os.path.isfile(p):
                out.append((os.path.getmtime(p), p))
    except OSError:
        pass
    return [p for _, p in sorted(out, reverse=True)]


def describe(path):
    try:
        with open(path, "rb") as f:
            n = f.read().count(b"\n")
        t = time.localtime(os.path.getmtime(path))
        now = time.localtime()
        when = time.strftime("%H:%M" if t[:3] == now[:3] else "%b %-d", t)
        return f"edited {when} · {n} line{'s' if n != 1 else ''}"
    except OSError:
        return ""


def first_run():
    if os.path.isdir(HOME):
        return
    try:
        os.makedirs(HOME)
        for name, code in EXAMPLES.items():
            with open(os.path.join(HOME, name), "w") as f:
                f.write(code)
    except OSError:
        pass


class Home(ui.Menu):
    hints = (("⏎", "Edit"), ("Tab", "Run"), ("D", "Delete"), ("Esc", "Quit"))

    def __init__(self):
        super().__init__("Python IDE", [], icon="python")

    def on_show(self):
        first_run()
        keep = self.items[self.sel].label if self.items else None
        items = [ui.MenuItem("New script", self.new, "plus", sub="in ~/Python"),
                 ui.MenuItem("Python shell", self.shell, "terminal", sub=f"Python {python_version()}, interactive")]
        for p in scripts():
            items.append(ui.MenuItem(os.path.basename(p), (lambda p=p: self.edit(p)), "code",
                                     sub=describe(p), data={"path": p}))
        items.append(ui.MenuItem("Install a package", self.pip, "download", sub="pip install, for your user"))
        self.set_items(items)
        for i, it in enumerate(items):
            if it.label == keep:
                self.sel = i

    def current_script(self):
        it = self.items[self.sel] if self.items else None
        return it.data["path"] if it and it.data else None

    def extra_key(self, k):
        p = self.current_script()
        if k.is_("tab", "f5") and p:
            ed = Editor(p)
            ed.app = self.app
            ed.run()
            return True
        if k.char in ("d", "D") and p and not k.ctrl:
            self.app.push(ui.Confirm("Delete", f'Delete "{os.path.basename(p)}"? This can\'t be undone.',
                                     lambda: self.remove(p), yes="Delete", icon="trash", danger=True))
            return True
        return False

    def remove(self, p):
        try:
            os.remove(p)
        except OSError as e:
            self.app.toast(e.strerror)
        self.on_show()

    def edit(self, p):
        self.app.push(Editor(p))

    def new(self):
        def done(v):
            v = re.sub(r"[^\w.\-]+", "_", v.strip()).strip("._")
            if not v:
                return
            if not v.endswith(".py"):
                v += ".py"
            p = os.path.join(HOME, v)
            if not os.path.exists(p):
                try:
                    os.makedirs(HOME, exist_ok=True)
                    with open(p, "w") as f:
                        f.write("")
                except OSError as e:
                    self.app.toast(e.strerror)
                    return
            self.app.push(Editor(p))
        self.app.push(ui.TextInput("New script", "Name (e.g. game.py)", "", done, icon="plus"))

    def shell(self):
        self.app.push(TermScreen("Python shell", lambda c, r: Session(["python3", "-q"], c, r, cwd=HOME,
                                 title="python"), icon="python", allow_tabs=True, prefs_key="python",
                                 on_all_closed=lambda scr, s: scr.app.pop(scr)))

    def pip(self):
        def go(name):
            name = name.strip()
            if not name or not re.fullmatch(r"[A-Za-z0-9._\-\[\],=<>!~ ]+", name):
                return
            pkgs = " ".join(name.split())
            have_pip = os.system("python3 -m pip --version >/dev/null 2>&1") == 0
            cmd = ("" if have_pip else
                   "echo 'pip is not installed yet: installing it (your password is needed)'; "
                   "sudo apt-get install -y python3-pip && ") + \
                f"python3 -m pip install --user --break-system-packages {pkgs}"
            self.app.push(TermScreen("pip install", lambda c, r: Session(["bash", "-c", cmd], c, r, cwd=HOME,
                                     title="pip"), icon="download", allow_tabs=False, prefs_key="python",
                                     on_all_closed=lambda scr, s: None))
        self.app.push(ui.TextInput("Install a package", "Package name (e.g. requests)", "", go, icon="download"))


def python_version():
    import platform
    return platform.python_version()


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1].endswith(".py"):
        ui.run_app(Editor(os.path.abspath(sys.argv[1])), "Python IDE")
    else:
        ui.run_app(Home(), "Python IDE")
