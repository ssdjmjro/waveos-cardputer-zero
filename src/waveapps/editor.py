"""WAVE text editor: any text file, edited with the same keys as the Python IDE.

A file comes back exactly as it was apart from the edits: tabs, Windows line ends, a missing
last newline and odd bytes are kept. Files that belong to the system are read and saved
through sudo. If the app is closed with unsaved changes (Esc held), they are offered again
the next time the file is opened.
"""
import base64, functools, hashlib, os, re, shutil

from wavekit import root, theme as T, ui
from waveapps import python as py

LIMIT = 1 << 20
KEEP = os.path.expanduser("~/.cache/waveos/unsaved")
C_HEAD = (255, 214, 110)
CLIP = []                               # cut or copied lines, shared by every open file
PART = [False]                          # True: CLIP is a selected piece of text, not whole lines
LINE = re.compile(r"""(?P<com>(?:^|(?<=\s))(?:\#|//|;).*) | (?P<str>"[^"]*"|'[^']*')
                      | (?P<sec>^\s*\[[^\]]*\]\s*$) | (?P<key>^\s*[\w.-]+(?=\s*[=:](?!//)))
                      | (?P<num>\b\d+(?:\.\d+)?\b)""", re.X)
COLOR = {"com": py.C_COM, "str": py.C_STR, "sec": C_HEAD, "key": py.C_BUILTIN, "num": py.C_NUM}
PROSE = (".md", ".txt", ".rst", ".log", ".csv", ".nfo", ".srt")
UNSEEN = re.compile("[\x00-\x08\x0b-\x1f\x7f\udc80-\udcff]")


@functools.lru_cache(2048)
def paint(line, prose):
    shown = UNSEEN.sub("·", line.replace("\t", "→"))        # one cell each: the cursor stays right
    if prose:
        return ((shown, C_HEAD if line.startswith("#") else py.C_TEXT),)
    out, i = [], 0
    for m in LINE.finditer(line):
        if m.start() > i:
            out.append((shown[i:m.start()], py.C_TEXT))
        out.append((shown[m.start():m.end()], COLOR[m.lastgroup]))
        i = m.end()
    out.append((shown[i:], py.C_TEXT))
    return tuple(out)


def split(raw):
    """bytes -> (lines, line end, True when the last line is ended; None for an empty file)"""
    text = raw.decode("utf-8", "surrogateescape")
    eol = "\r\n" if "\r\n" in text and text.count("\n") == text.count("\r\n") else "\n"
    lines = text.split(eol)
    ended = len(lines) > 1 and lines[-1] == ""
    if ended:
        lines.pop()
    return lines, eol, ended if raw else None


def join(lines, eol, ended):
    if ended is None:                   # it was empty: still is, or gets a proper last line
        ended = lines != [""]
    return (eol.join(lines) + (eol if ended else "")).encode("utf-8", "surrogateescape")


class TextEditor(py.Editor):
    hints = (("^S", "Save"), ("^T", "Select"), ("^F", "Find"), ("^Z", "Undo"), ("Esc", "Menu"))
    multiline = False

    def __init__(self, path, raw=b"", on_close=None):
        ui.Screen.__init__(self)
        self.path, self.on_close, self.icon = path, on_close, "edit"
        self.lines, self.eol, self.ended = split(raw)
        self.cy = self.cx = self.top = self.left = 0
        self.saved = list(self.lines)
        self.undo, self.last_edit = [], None
        self.find_text, self.jump_to = "", None
        self.font = T.font("mono", 10)
        self.cw = max(1, T.text_w(self.font, "M"))
        self.lh = 12
        self.prose = path.lower().endswith(PROSE) or "." not in os.path.basename(path).strip(".")
        self.tabs = any(ln.startswith("\t") for ln in self.lines) or os.path.basename(path).lower() == "makefile"
        self.stamp = self._stamp()
        self.script = path.endswith((".sh", ".py")) or self.lines[0].startswith("#!")
        self.closing = self.cut_end = self.selecting = False
        self.anchor = None                              # where the selection started

    def highlight(self, line, state):
        return paint(line, self.prose), ""

    # -- editing: plain text, so no Python indentation rules
    def snapshot(self, kind):
        super().snapshot(kind)
        self.undo = self.undo[-max(10, 200000 // max(1, len(self.lines))):]

    def newline(self):
        self.snapshot("enter")
        ln = self.lines[self.cy]
        pad = re.match(r"[ \t]*", ln[:self.cx]).group()
        self.lines[self.cy:self.cy + 1] = [ln[:self.cx], pad + ln[self.cx:]]
        self.cy += 1
        self.cx = len(pad)

    def backspace(self):
        ln = self.lines[self.cy]
        if self.cx and "\t" in ln[:self.cx]:
            self.snapshot("delete")
            self.lines[self.cy] = ln[:self.cx - 1] + ln[self.cx:]
            self.cx -= 1
        else:
            super().backspace()

    # -- selecting: Ctrl+T then the arrows, or Shift+arrows
    def span(self):
        """((line, col), (line, col)) of the selection in order, or None"""
        if self.anchor is None or self.anchor == (self.cy, self.cx):
            return None
        return tuple(sorted((self.anchor, (self.cy, self.cx))))

    def unselect(self):
        self.anchor, self.selecting = None, False

    def select(self):
        if self.selecting:
            self.unselect()
        else:
            self.anchor, self.selecting = (self.cy, self.cx), True
            self.app.toast("Selecting: move, then ^C copy, ^X cut, Del", 2.5)

    def select_all(self):
        self.anchor, self.selecting = (0, 0), True
        self.cy, self.cx = len(self.lines) - 1, len(self.lines[-1])

    def take(self):
        (a, i), (b, j) = self.span()
        rows = self.lines[a:b + 1]
        rows[-1] = rows[-1][:j]
        rows[0] = rows[0][i:]
        CLIP[:], PART[0] = rows, True

    def drop(self):
        (a, i), (b, j) = self.span()
        self.snapshot("drop")
        self.lines[a:b + 1] = [self.lines[a][:i] + self.lines[b][j:]]
        self.cy, self.cx = a, i
        self.unselect()

    def word(self, step):
        """To the next or previous word, or line when there is none."""
        ln = self.lines[self.cy]
        if step > 0:
            m = re.compile(r"\w*\W+(?=\w)").match(ln, self.cx)
            if m:
                self.cx = m.end()
            elif self.cx < len(ln):
                self.cx = len(ln)
            elif self.cy + 1 < len(self.lines):
                self.cy, self.cx = self.cy + 1, 0
        else:
            starts = [m.start() for m in re.finditer(r"\w+", ln[:self.cx])]
            if starts:
                self.cx = starts[-1]
            elif self.cx:
                self.cx = 0
            elif self.cy:
                self.cy -= 1
                self.cx = len(self.lines[self.cy])

    def copy_line(self):
        if self.span():
            self.take()
            self.unselect()
            self.app.toast("Copied: Ctrl+V pastes it")
            return
        CLIP[:], PART[0] = [self.lines[self.cy]], False
        self.app.toast("Line copied: Ctrl+V pastes it")

    def cut_line(self):
        if self.span():
            self.take()
            self.drop()
            return
        PART[0] = PART[0] and self.last_edit == "cut"
        if self.last_edit != "cut":                     # cutting on and on gathers the lines
            CLIP.clear()
        CLIP.append(self.lines[self.cy])
        self.delete_line()
        self.last_edit, self.cut_end = "cut", self.cy >= len(self.lines)

    def paste(self):
        if not CLIP:
            self.app.toast("Nothing to paste: Ctrl+C or Ctrl+K takes a line")
            return
        if self.span():
            self.drop()
        if PART[0]:
            self.snapshot("paste")
            ln, rows = self.lines[self.cy], list(CLIP)
            end = len(rows[-1]) + (self.cx if len(rows) == 1 else 0)
            rows[0] = ln[:self.cx] + rows[0]
            rows[-1] += ln[self.cx:]
            self.lines[self.cy:self.cy + 1] = rows
            self.cy, self.cx = self.cy + len(rows) - 1, end
            return
        at = self.cy
        if self.last_edit == "cut" and self.cut_end:    # the last lines go back below, not above
            at = len(self.lines)
        self.snapshot("paste")
        if self.lines == [""]:
            self.lines = []
        self.lines[at:at] = CLIP
        self.cy = at + len(CLIP)

    def replace_all(self):
        def second(old, new):
            n = sum(ln.count(old) for ln in self.lines)
            if n:
                self.snapshot("replace")
                self.lines = [ln.replace(old, new) for ln in self.lines]
                self.follow()
            self.app.toast(f"Replaced {n}" if n else f'"{old}" not found')
        self.app.push(ui.TextInput("Replace all", "Find (capitals matter)", self.find_text, lambda old: old and self.app.push(
            ui.TextInput("Replace all", f'Replace "{old}" with', "", lambda new: second(old, new), icon="edit")),
            icon="search"))

    # -- the file
    def _stamp(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def save(self, quiet=False, then=None, force=False):
        """Saves now, or after a question or password; then() runs once it is saved."""
        if self._stamp() != self.stamp and not force:
            self.app.push(ui.Confirm("Changed elsewhere", "Another program changed this file after you opened it. "
                                     "Save your version over it?", lambda: self.save(quiet, then, True), yes="Save mine",
                                     icon="edit", danger=True))
            return False
        data, lines = join(self.lines, self.eol, self.ended), list(self.lines)

        def saved():
            self.saved, self.stamp = lines, self._stamp()
            forget(self.path)
            if not quiet:
                self.app.toast("Saved")
            if then:
                then()
        try:
            write(self.path, data)
        except PermissionError:
            tmp = keep(self.path, data)

            def done(ok, out):
                if ok:
                    saved()
                else:
                    self.app.toast("Not saved: " + (out.splitlines() or ["no permission"])[-1], 3)
            root.run(self.app, ["cp", "--no-preserve=mode,ownership", tmp, os.path.realpath(self.path)], done,
                     why="System file. Your password, to save it:")
            return False
        except OSError as e:
            self.app.toast(f"Not saved: {e.strerror}", 3)
            return False
        saved()
        return True

    def close(self, save=None):
        def go():
            self.closing = True
            forget(self.path)
            self.app.pop(self)
            if self.on_close:
                self.on_close()
        if save:
            self.save(quiet=True, then=go)
        else:
            go()

    def on_hide(self):
        if not self.closing and self.modified():        # Esc held, or a menu on top: keep the edits
            try:
                keep(self.path, join(self.lines, self.eol, self.ended))
            except OSError:
                pass

    def run(self):
        if not self.script:
            self.app.toast("Only .sh and .py files run")
            return
        from waveapps.toolbox import run_command
        import shlex
        name = shlex.quote(os.path.basename(self.path))
        prog = "python3 -u" if self.path.endswith(".py") else "bash"
        if not self.path.endswith((".py", ".sh")):
            prog = self.lines[0][2:].strip() or "bash"
        self.save(quiet=True, then=lambda: run_command(self.app, f"{prog} {name}", cwd=os.path.dirname(self.path)))

    def menu(self):
        items = []

        def add(label, fn, icon, key=""):
            items.append(ui.MenuItem(label, lambda: (self.app.pop(), fn()), icon, right=key))
        if self.modified():
            add("Save and close", lambda: self.close(save=True), "check")
            add("Save", self.save, "check", "^S")
            add("Close without saving", lambda: self.close(save=False), "cross")
        else:
            add("Close", self.close, "cross")
        if self.script:
            add("Run", self.run, "play", "^R")
        add("Find", self.find, "search", "^F")
        add("Find next", lambda: self.find(again=True), "search", "^N")
        add("Replace all", self.replace_all, "edit")
        add("Go to line", self.goto, "list", "^G")
        add("Undo", self.undo_once, "back", "^Z")
        some = bool(self.span())
        add("Select text", self.select, "input", "^T")
        add("Select all", self.select_all, "input", "^A")
        add("Cut" if some else "Cut line", self.cut_line, "cut", "^X")
        add("Copy" if some else "Copy line", self.copy_line, "copy", "^C")
        add("Paste", self.paste, "paste", "^V")
        add("Duplicate line", self.duplicate_line, "copy", "^D")
        self.app.push(ui.Menu(T.ellipsize(T.font("semibold", 13), os.path.basename(self.path), 190), items, icon="edit"))

    def on_key(self, k):
        moves = k.is_("up", "down", "left", "right", "home", "end", "pgup", "pgdn")
        if moves:
            if k.shift and self.anchor is None:
                self.anchor = (self.cy, self.cx)
            elif not k.shift and not self.selecting:
                self.anchor = None
        elif self.span() and k.is_("esc"):
            self.unselect()
            return
        elif self.span() and not k.ctrl and not k.alt and (k.char or k.is_("backspace", "delete", "enter")):
            self.drop()                                 # typing replaces what is selected
            if k.is_("backspace", "delete"):
                self.follow()
                return
        elif k.is_("esc", "backspace", "delete", "enter", "tab") or (k.char and not k.ctrl) or \
                (k.ctrl and k.name in ("z", "d", "/")):
            self.unselect()
        if k.ctrl and moves:
            if k.is_("left", "right"):
                self.word(1 if k.is_("right") else -1)
            elif k.is_("home"):
                self.cy = self.cx = 0
            elif k.is_("end"):
                self.cy, self.cx = len(self.lines) - 1, len(self.lines[-1])
            self.last_edit = None
            self.follow()
        elif k.ctrl and k.name in ("k", "x", "c", "v", "t", "a"):
            {"k": self.cut_line, "x": self.cut_line, "c": self.copy_line, "v": self.paste, "t": self.select,
             "a": self.select_all}[k.name]()
            self.follow()
        elif k.is_("tab") and not k.shift and self.tabs:
            self.insert("\t")
            self.follow()
        else:
            super().on_key(k)

    def draw(self, c):
        super().draw(c)
        if not self.span():
            return
        (a, i), (b, j) = self.span()
        gw, cols = self.gutter(), self.cols()
        for y in range(max(a, self.top), min(b + 1, self.top + self.rows())):
            x0 = max(0, (i if y == a else 0) - self.left)
            x1 = min(cols, (j if y == b else len(self.lines[y]) + 1) - self.left)
            if x1 > x0:
                w, top = (x1 - x0) * self.cw, ui.HEADER + 2 + (y - self.top) * self.lh - 1
                c.img.paste(T.ACCENT, (gw + x0 * self.cw, top), ui._alpha(w, self.lh, 95))


def write(path, data):
    """Replace a file's contents. Your own files are swapped in whole, so a flat battery in the
    middle leaves the old version; a link keeps pointing where it did."""
    path = os.path.realpath(path)
    folder = os.path.dirname(path)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        st = None
    if st and not os.access(path, os.W_OK):
        raise PermissionError(13, "Permission denied")
    if os.access(folder, os.W_OK) and (not st or (st.st_uid == os.getuid() and st.st_nlink == 1)):
        tmp = path + ".wave-tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if st:
                try:
                    shutil.copymode(path, tmp)
                except OSError:                         # a USB drive's file system has no modes
                    pass
            os.replace(tmp, path)
        except OSError:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
    else:
        with open(path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())


def _kept(path):
    return os.path.join(KEEP, hashlib.sha1(os.path.realpath(path).encode("utf-8", "surrogateescape")).hexdigest()[:20])


def keep(path, data):
    os.makedirs(KEEP, mode=0o700, exist_ok=True)
    p = _kept(path)
    with open(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
    return p


def forget(path):
    try:
        os.remove(_kept(path))
    except OSError:
        pass


def open_editor(app, path, on_close=None):
    """Open a text file (or a new one) in the editor; explains itself when it cannot."""
    from waveapps import files
    path = os.path.abspath(path)
    if path.startswith("/etc/sudoers"):
        app.toast("One typo there locks you out: use sudo visudo", 3.5)
        return

    def start(raw):
        if b"\0" in raw:
            app.toast("That is not a text file", 2.5)
            return
        from waveapps import toolbox
        toolbox.remember(path)

        def show(data=None):
            ed = TextEditor(path, raw, on_close)
            if data is not None:
                ed.lines = split(data)[0]
            app.push(ed)
        try:
            with open(_kept(path), "rb") as f:
                left = f.read()
        except OSError:
            left = None
        if left is None or left == raw:
            show()
        else:
            app.push(ui.Confirm("Unsaved changes", "This file was closed before your last changes were saved. "
                                "Bring them back?", lambda: show(left), yes="Bring back", no="Drop them", icon="edit",
                                on_no=lambda: (forget(path), show())))
    try:
        if os.path.exists(path) and not os.path.isfile(path):
            app.toast("That is not a file")
            return
        if os.path.exists(path) and os.path.getsize(path) > LIMIT:
            files.edit_in_terminal(app, path, on_close)          # big logs: nano copes better
            return
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        raw = b""
    except PermissionError:
        def got(ok, out):
            if ok:
                start(base64.b64decode(out))
            else:
                app.toast("Can't read that file", 2.5)
        root.run(app, ["base64", "-w0", "--", path], got, why="System file. Your password, to open it:")
        return
    except OSError as e:
        app.toast(files.why(e), 3)
        return
    start(raw)
