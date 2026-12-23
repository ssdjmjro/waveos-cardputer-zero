"""WAVE Files: browse the card and USB drives, view text and pictures, and copy, move,
rename and delete files.

Places (Home, USB drives and SD cards, the whole system) open folder lists. In a list:
Enter opens, Esc goes back up, Space marks several items, Tab opens the action menu, "/"
filters by name, and single letters are shortcuts (C copy, X cut, V paste, R rename,
D delete, N new folder, I info, H hidden files, S sort, T terminal here).
"""
import grp, json, os, pwd, shutil, stat, threading, time

from PIL import Image

from wavekit import theme as T, ui
from wavekit.term import Session, TermScreen

PREFS = os.path.expanduser("~/.config/waveos/files.json")
W, H = ui.W, ui.H

FOLDER = ("folder", (255, 201, 77))
KINDS = {}
for _exts, _kind in (
    ("png jpg jpeg gif bmp webp ico tif tiff", ("image", (244, 114, 182))),
    ("txt md log csv json yaml yml toml ini conf cfg xml html htm css rst nfo srt env list",
     ("doc", (214, 214, 222))),
    ("py sh bash c h cpp hpp cc js ts mjs rs go lua rb pl php java kt swift mk cmake service desktop",
     ("code", (98, 226, 140))),
    ("mp3 wav ogg flac m4a aac opus", ("music", (56, 189, 248))),
    ("mp4 mkv avi mov webm m4v", ("video", (160, 142, 255))),
    ("zip tar gz tgz xz bz2 7z zst deb rar img iso", ("archive", (255, 156, 72))),
):
    for _e in _exts.split():
        KINDS[_e] = _kind
OTHER = ("file", (150, 150, 158))
TEXT_NAMES = {"makefile", "dockerfile", "readme", "license", "copying", "authors", ".bashrc", ".profile",
              ".bash_profile", ".gitignore", ".zshrc", "config", "hosts", "fstab", "crontab"}

CLIP = {"op": None, "paths": []}          # copy / cut clipboard, shared by every folder


def load_prefs():
    try:
        with open(PREFS) as f:
            p = json.load(f)
        return p if isinstance(p, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(p):
    try:
        os.makedirs(os.path.dirname(PREFS), exist_ok=True)
        with open(PREFS, "w") as f:
            json.dump(p, f)
    except OSError:
        pass


PREF = load_prefs()


def kind_of(name, is_dir):
    if is_dir:
        return FOLDER
    ext = name.rsplit(".", 1)[-1].lower() if "." in name.strip(".") else ""
    if ext in KINDS:
        return KINDS[ext]
    if name.lower() in TEXT_NAMES:
        return KINDS["txt"]
    return OTHER


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" or n >= 100 else f"{n:.1f} {unit}"
        n /= 1024.0


def when(ts):
    t, now = time.localtime(ts), time.localtime()
    if t[:3] == now[:3]:
        return time.strftime("%H:%M", t)
    if t.tm_year == now.tm_year:
        return time.strftime("%b %-d", t)
    return time.strftime("%Y", t)


def pretty(path):
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + "/"):
        return "~" + path[len(home):]
    return path


def title_for(path, width=196):
    """The folder's path, cut from the left so its end (where you are) stays readable."""
    s = pretty(path)
    f = T.font("semibold", 13)
    if T.text_w(f, s) <= width:
        return s
    parts = s.split("/")
    while len(parts) > 1:
        parts.pop(0)
        cand = "…/" + "/".join(parts)
        if T.text_w(f, cand) <= width:
            return cand
    return T.ellipsize(f, s, width)


def unique_dest(folder, name):
    """name, or "name copy", "name copy 2"... if that is taken (the extension kept)."""
    dest = os.path.join(folder, name)
    if not os.path.lexists(dest):
        return dest
    stem, ext = name, ""
    if "." in name.strip(".") and not os.path.isdir(dest):
        stem, ext = name.rsplit(".", 1)
        ext = "." + ext
    for i in range(1, 1000):
        cand = os.path.join(folder, f"{stem} copy{'' if i == 1 else ' ' + str(i)}{ext}")
        if not os.path.lexists(cand):
            return cand
    raise OSError("too many copies")


def tree_size(path, limit=200000):
    """(bytes, files) under path; stops counting after `limit` entries."""
    total, files, seen = 0, 0, 0
    for root, dirs, names in os.walk(path, onerror=lambda e: None):
        for n in names:
            try:
                total += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass
            files += 1
        seen += len(names) + len(dirs)
        if seen > limit:
            break
    return total, files


def why(e):
    if isinstance(e, PermissionError):
        return "Permission denied"
    if isinstance(e, FileExistsError):
        return "Something with that name is already there"
    if isinstance(e, FileNotFoundError):
        return "It is gone (moved or deleted)"
    if getattr(e, "errno", None) == 28:
        return "The disk is full"
    if getattr(e, "errno", None) == 30:
        return "That drive is read-only"
    return getattr(e, "strerror", None) or str(e)


def mounts():
    """Removable drives and extra cards: mount points under /media, /mnt and /run/media."""
    out = []
    try:
        for line in open("/proc/mounts"):
            parts = line.split()
            if len(parts) < 3:
                continue
            mp = parts[1].replace("\\040", " ")
            if mp.startswith(("/media/", "/mnt/", "/run/media/")) and os.path.isdir(mp):
                out.append(mp)
    except OSError:
        pass
    return sorted(set(out))


def space(path):
    try:
        u = shutil.disk_usage(path)
        return f"{human(u.free)} free of {human(u.total)}", u.used / u.total if u.total else 0
    except OSError:
        return "", 0


def shell_argv():
    sh = os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell or "/bin/bash"
    return [sh, "-l"]


def editor():
    for e in (os.environ.get("EDITOR"), "nano", "vim.tiny", "vi"):
        if e and shutil.which(e):
            return e
    return None


# ---------------------------------------------------------------- work in the background
class Work(ui.Screen):
    """Runs fn(progress) on a thread (copying, moving, deleting) and shows what it is doing;
    then calls done(error or None) on the app thread."""
    tick = 0.12

    def __init__(self, title, fn, done, icon="files"):
        super().__init__()
        self.title, self.fn, self.done, self.icon = title, fn, done, icon
        self.status, self.started, self.thread = "", time.time(), None

    def on_show(self):
        if self.thread:
            return
        def run():
            err = None
            try:
                self.fn(self.progress)
            except Exception as e:          # report it; the app keeps running
                err = e
            self.app.call_soon(lambda: self.finish(err))
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def progress(self, text):
        self.status = text
        if self.app:
            self.app.wake()

    def finish(self, err):
        self.app.pop(self)
        self.done(err)

    def on_key(self, k):
        pass                                 # it finishes on its own; nothing to cancel half-way

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        t = time.time() - self.started
        for i in range(3):
            a = 0.35 + 0.65 * abs(((t * 2 + i * 0.33) % 2) - 1)
            c.rect((W // 2 - 16 + i * 12, H // 2 - 12, W // 2 - 10 + i * 12, H // 2 - 6), 3,
                   fill=T.lerp(T.PANEL2, T.ACCENT, a))
        f = T.font("regular", 11)
        c.text((W // 2, H // 2 + 10), T.ellipsize(f, self.status or "Working…", W - 30), "regular", 11,
               T.DIM, "mm")


# ---------------------------------------------------------------- viewers
class TextView(ui.Screen):
    hints = (("↑↓", "Scroll"), ("E", "Edit"), ("Esc", "Back"))
    LIMIT = 512 * 1024

    def __init__(self, path):
        super().__init__()
        self.path, self.title, self.icon = path, os.path.basename(path), "doc"
        self.font = T.font("mono", 10)
        self.line_h, self.top = 12, 0
        self.lines = self._load()

    def _load(self):
        try:
            with open(self.path, "rb") as f:
                raw = f.read(self.LIMIT)
                more = bool(f.read(1))
        except OSError as e:
            return [why(e)]
        text = raw.decode("utf-8", "replace").replace("\t", "    ").replace("\r\n", "\n")
        cw = max(1, T.text_w(self.font, "M"))
        cols = (W - 16) // cw
        out = []
        for ln in text.split("\n"):
            while len(ln) > cols:
                out.append(ln[:cols])
                ln = ln[cols:]
            out.append(ln)
        if more:
            out += ["", f"(only the first {human(self.LIMIT)} are shown)"]
        return out

    def rows(self):
        return (H - ui.HEADER - ui.FOOTER - 6) // self.line_h

    def on_key(self, k):
        n, r = len(self.lines), self.rows()
        if k.is_("down"):
            self.top += 1
        elif k.is_("up"):
            self.top -= 1
        elif k.is_("right", "pgdn", "space"):
            self.top += r - 1
        elif k.is_("left", "pgup"):
            self.top -= r - 1
        elif k.is_("home"):
            self.top = 0
        elif k.is_("end"):
            self.top = n
        elif k.char in ("e", "E"):
            edit_file(self.app, self.path, after=self.reload)
        elif k.is_("esc", "backspace", "enter"):
            self.app.pop(self)
        self.top = max(0, min(self.top, max(0, n - r)))

    def reload(self):
        self.lines = self._load()
        self.invalidate()

    def draw(self, c):
        c.background()
        c.img.paste((0, 0, 0), (0, 0, W, H), ui._alpha(W, H, 170))
        n, r = len(self.lines), self.rows()
        c.header(self.title, self.icon, f"{min(n, self.top + r)}/{n}" if n > r else "")
        y = ui.HEADER + 4
        for ln in self.lines[self.top:self.top + r]:
            c.d.text((8, y), ln, font=self.font, fill=(222, 222, 228))
            y += self.line_h
        if n > r:
            track = r * self.line_h
            th = max(10, track * r // n)
            ty = ui.HEADER + 4 + (track - th) * self.top // max(1, n - r)
            c.rect((W - 4, ty, W - 2, ty + th), 1, fill=(150, 150, 156))
        c.footer(self.hints)


class ImageView(ui.Screen):
    """A picture fitted to the screen. Enter zooms (fit, 2x, 4x); the arrows move around a
    zoomed picture, or go to the previous / next picture in the folder."""
    hints = ()

    def __init__(self, paths, index):
        super().__init__()
        self.paths, self.index = paths, index
        self.icon = "image"
        self.zoom, self.cx, self.cy = 0, 0.5, 0.5
        self._load()

    def _load(self):
        self.path = self.paths[self.index]
        self.title = os.path.basename(self.path)
        self.zoom, self.cx, self.cy = 0, 0.5, 0.5
        self.err, self.src = None, None
        try:
            im = Image.open(self.path)
            self.size = im.size
            im.draft("RGB", (W * 4, H * 4))          # big JPEGs decode at a fraction of the size
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
            self.src = Image.alpha_composite(bg, im).convert("RGB")
        except Exception as e:
            self.err = "Can't open this picture" if not isinstance(e, OSError) else why(e)

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.pop(self)
            return
        if k.is_("enter", "space") and self.src:
            self.zoom = (self.zoom + 1) % 3
            return
        step = 0.12 / (1 << self.zoom) if self.zoom else 0
        if self.zoom and k.is_("left", "right", "up", "down"):
            dx = {"left": -step, "right": step}.get(k.name, 0)
            dy = {"up": -step, "down": step}.get(k.name, 0)
            self.cx, self.cy = min(1, max(0, self.cx + dx)), min(1, max(0, self.cy + dy))
        elif k.is_("right", "down") and len(self.paths) > 1:
            self.index = (self.index + 1) % len(self.paths)
            self._load()
        elif k.is_("left", "up") and len(self.paths) > 1:
            self.index = (self.index - 1) % len(self.paths)
            self._load()

    def draw(self, c):
        c.img.paste((0, 0, 0), (0, 0, W, H))
        if self.src:
            sw, sh = self.src.size
            fit = min(W / sw, H / sh)
            scale = fit * (1 << self.zoom)
            vw, vh = min(sw, W / scale), min(sh, H / scale)          # visible part, in source px
            x0 = (sw - vw) * self.cx
            y0 = (sh - vh) * self.cy
            part = self.src.crop((int(x0), int(y0), int(x0 + vw), int(y0 + vh)))
            ow, oh = max(1, int(part.width * scale)), max(1, int(part.height * scale))
            part = part.resize((ow, oh), Image.LANCZOS if scale < 1 else Image.BILINEAR)
            c.img.paste(part, ((W - ow) // 2, (H - oh) // 2))
        else:
            c.text((W // 2, H // 2), self.err or "", "regular", 12, T.DIM, "mm")
        right = f"{self.index + 1}/{len(self.paths)}" if len(self.paths) > 1 else ""
        if self.src:
            right = (f"{1 << self.zoom}×  " if self.zoom else "") + f"{self.size[0]}×{self.size[1]}" + \
                    (f"  {right}" if right else "")
        c.header(self.title, self.icon, right)


def edit_file(app, path, after=None):
    ed = editor()
    if not ed:
        app.toast("No text editor installed")
        return

    def closed(scr, s):
        app.pop(scr)
        if after:
            after()
    app.push(TermScreen(os.path.basename(path), lambda cols, rows: Session([ed, path], cols, rows,
                        cwd=os.path.dirname(path), title=ed), icon="edit", allow_tabs=False,
                        prefs_key="files", on_all_closed=closed))


def is_text(path):
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start > len(head) - 4          # cut in the middle of a character at the end


# ---------------------------------------------------------------- the folder list
class Folder(ui.Menu):
    row_h = 25
    hints = (("⏎", "Open"), ("Tab", "Menu"), ("Spc", "Mark"), ("/", "Find"), ("Esc", "Up"))

    def __init__(self, path, focus=None):
        super().__init__(title_for(path), [], icon="folder", empty="Empty folder")
        self.path = path
        self.query = None                 # None: not filtering; "" or text: filtering
        self.marked = set()
        self.focus = focus
        self.entries, self.error = [], None

    # -- contents
    def on_show(self):
        self.reload()

    def reload(self, focus=None):
        focus = focus or self.focus or (self.items[self.sel].data["path"] if self.items else None)
        self.focus = None
        hidden, order = PREF.get("hidden", False), PREF.get("sort", "name")
        entries, self.error = [], None
        try:
            with os.scandir(self.path) as it:
                for d in it:
                    if not hidden and d.name.startswith("."):
                        continue
                    try:
                        is_dir = d.is_dir()
                        st = d.stat(follow_symlinks=True) if not d.is_symlink() or os.path.exists(d.path) \
                            else d.stat(follow_symlinks=False)
                    except OSError:
                        is_dir, st = False, None
                    entries.append({"name": d.name, "path": d.path, "dir": is_dir,
                                    "size": st.st_size if st else 0, "mtime": st.st_mtime if st else 0,
                                    "link": d.is_symlink()})
        except OSError as e:
            self.error = why(e)
        if order == "date":
            entries.sort(key=lambda e: (not e["dir"], -e["mtime"]))
        elif order == "size":
            entries.sort(key=lambda e: (not e["dir"], -e["size"] if not e["dir"] else 0, e["name"].casefold()))
        else:
            entries.sort(key=lambda e: (not e["dir"], e["name"].casefold()))
        self.entries = entries
        self.marked &= {e["path"] for e in entries}
        self.rebuild(focus, keep=True)

    def rebuild(self, focus=None, keep=False):
        q = (self.query or "").casefold()
        shown = [e for e in self.entries if q in e["name"].casefold()]
        items = []
        for e in shown:
            glyph, color = kind_of(e["name"], e["dir"])
            if e["dir"]:
                right = "›"
            else:
                right = human(e["size"]) if PREF.get("sort") != "date" else when(e["mtime"])
            items.append(ui.MenuItem(e["name"], (lambda e=e: self.open(e)), glyph, right=right,
                                     data=dict(e, color=color)))
        old = self.sel
        self.items = items
        self.empty = self.error or ("No match" if q else "Empty folder")
        self.sel = old if keep else 0                   # a deleted item: its neighbour takes its place
        if focus:
            for i, it in enumerate(items):
                if it.data["path"] == focus:
                    self.sel = i
                    break
        self.sel = min(self.sel, max(0, len(items) - 1))
        self.invalidate()

    def current(self):
        return self.items[self.sel].data if self.items else None

    def targets(self):
        """The marked items, or the highlighted one."""
        if self.marked:
            return [e for e in self.entries if e["path"] in self.marked]
        cur = self.current()
        return [cur] if cur else []

    # -- opening
    def open(self, e):
        if e["dir"]:
            if not os.access(e["path"], os.R_OK | os.X_OK):
                self.app.toast("Permission denied")
                return
            self.app.push(Folder(e["path"]))
            return
        glyph, _ = kind_of(e["name"], False)
        if glyph == "image":
            pics = [x["path"] for x in self.entries if not x["dir"] and kind_of(x["name"], False)[0] == "image"]
            self.app.push(ImageView(pics, pics.index(e["path"]) if e["path"] in pics else 0))
        elif glyph in ("doc", "code") or (glyph == "file" and is_text(e["path"])):
            self.app.push(TextView(e["path"]))
        else:
            info(self.app, e["path"])

    # -- keys
    def extra_key(self, k):
        if self.query is not None:                      # filtering: keys type into the filter
            if k.is_("esc"):
                self.query = None
                self.rebuild(self.current()["path"] if self.current() else None)
                return True
            if k.is_("backspace"):
                if self.query:
                    self.query = self.query[:-1]
                else:
                    self.query = None
                self.rebuild()
                return True
            if k.char and not k.ctrl:
                self.query += k.char
                self.rebuild()
                return True
            return False                                # arrows and Enter work on the matches
        if k.is_("space"):
            cur = self.current()
            if cur:
                self.marked ^= {cur["path"]}
                self.sel = min(self.sel + 1, len(self.items) - 1)
            return True
        if k.is_("esc", "backspace"):
            if self.marked:
                self.marked.clear()
                self.invalidate()
            else:
                self.app.pop(self)
            return True
        if k.is_("tab"):
            self.actions()
            return True
        if k.is_("delete"):
            self.delete()
            return True
        if k.char == "/":
            self.query = ""
            self.rebuild()
            return True
        if k.ctrl or not k.char:
            return False
        act = {"c": self.copy, "x": self.cut, "v": self.paste, "r": self.rename, "d": self.delete,
               "n": self.new_folder, "i": lambda: self.current() and info(self.app, self.current()["path"]),
               "h": self.toggle_hidden, "s": self.cycle_sort, "t": self.terminal}.get(k.char.lower())
        if act:
            act()
            return True
        return False

    def actions(self):
        cur, marked = self.current(), len(self.marked)
        what = f"{marked} marked" if marked else (cur["name"] if cur else os.path.basename(self.path) or "/")
        items = []

        def add(label, fn, icon, key=""):
            items.append(ui.MenuItem(label, lambda: (self.app.pop(), fn()), icon, right=key))
        if cur and not marked:
            add("Open", lambda: self.open(cur), "folderopen" if cur["dir"] else "eye", "⏎")
            if not cur["dir"] and (kind_of(cur["name"], False)[0] in ("doc", "code") or is_text(cur["path"])):
                add("Edit", lambda: edit_file(self.app, cur["path"], after=self.reload), "edit")
            if not cur["dir"] and cur["name"].endswith(".py"):
                add("Open in Python IDE", lambda: self.python_ide(cur["path"]), "python")
            if not cur["dir"] and cur["name"].endswith((".sh", ".py")):
                add("Run in Terminal", lambda: self.run_script(cur["path"]), "play")
        if cur:
            add("Copy", self.copy, "copy", "C")
            add("Cut", self.cut, "cut", "X")
        if CLIP["paths"]:
            n = len(CLIP["paths"])
            add(f"Paste {n} item{'s' if n > 1 else ''} here", self.paste, "paste", "V")
        if cur and not marked:
            add("Rename", self.rename, "edit", "R")
        if cur:
            add("Delete", self.delete, "trash", "D")
        add("New folder", self.new_folder, "plus", "N")
        add("New text file", self.new_file, "doc")
        if cur and not marked:
            add("Info", lambda: info(self.app, cur["path"]), "info", "I")
        add("Terminal here", self.terminal, "terminal", "T")
        add("Hidden files: " + ("shown" if PREF.get("hidden") else "hidden"), self.toggle_hidden, "eye", "H")
        add("Sort: " + {"name": "by name", "date": "newest first", "size": "largest first"}[PREF.get("sort", "name")],
            self.cycle_sort, "sort", "S")
        self.app.push(ui.Menu(T.ellipsize(T.font("semibold", 13), what, 190), items, icon="list"))

    # -- operations
    def copy(self):
        self._clip("copy")

    def cut(self):
        self._clip("cut")

    def _clip(self, op):
        t = self.targets()
        if not t:
            return
        CLIP["op"], CLIP["paths"] = op, [e["path"] for e in t]
        self.marked.clear()
        n = len(t)
        self.app.toast(f"{'Copied' if op == 'copy' else 'Cut'} {n if n > 1 else t[0]['name']}"
                       f"{' items' if n > 1 else ''}: V pastes")
        self.invalidate()

    def paste(self):
        srcs, op, dest = list(CLIP["paths"]), CLIP["op"], self.path
        if not srcs:
            self.app.toast("Nothing to paste: copy (C) or cut (X) first")
            return
        for s in srcs:
            if dest == s or dest.startswith(s.rstrip("/") + "/"):
                self.app.toast("Can't put a folder inside itself")
                return
        last = []

        def work(progress):
            for i, s in enumerate(srcs):
                name = os.path.basename(s.rstrip("/")) or s
                progress(f"{'Copying' if op == 'copy' else 'Moving'} {name}"
                         f"{f' ({i + 1}/{len(srcs)})' if len(srcs) > 1 else ''}")
                if op == "cut" and os.path.dirname(s.rstrip("/")) == dest:
                    last.append(s)                       # already here
                    continue
                target = unique_dest(dest, name)
                if op == "copy":
                    if os.path.isdir(s) and not os.path.islink(s):
                        shutil.copytree(s, target, symlinks=True)
                    else:
                        shutil.copy2(s, target, follow_symlinks=False)
                else:
                    shutil.move(s, target)
                last.append(target)

        def done(err):
            if op == "cut" and not err:
                CLIP["op"], CLIP["paths"] = None, []
            self.reload(focus=last[-1] if last else None)
            if err:
                self.app.toast(why(err), 3)
            else:
                self.app.toast(f"{'Copied' if op == 'copy' else 'Moved'} {len(last)} item{'s' if len(last) != 1 else ''}")
        self.app.push(Work("Copying" if op == "copy" else "Moving", work, done, "paste"))

    def delete(self):
        t = self.targets()
        if not t:
            return
        what = f'"{t[0]["name"]}"' if len(t) == 1 else f"these {len(t)} items"
        inside = " and everything in it" if len(t) == 1 and t[0]["dir"] else ""

        def go():
            def work(progress):
                for e in t:
                    progress(f"Deleting {e['name']}")
                    if e["dir"] and not e["link"]:
                        shutil.rmtree(e["path"])
                    else:
                        os.remove(e["path"])

            def done(err):
                gone = {e["path"] for e in t}
                CLIP["paths"] = [p for p in CLIP["paths"] if p not in gone]
                self.marked.clear()
                self.reload()
                self.app.toast(why(err) if err else "Deleted", 3 if err else 1.8)
            self.app.push(Work("Deleting", work, done, "trash"))
        self.app.push(ui.Confirm("Delete", f"Delete {what}{inside}? This can't be undone.", go,
                                 yes="Delete", icon="trash", danger=True))

    def rename(self):
        cur = self.current()
        if not cur:
            return

        def done(v):
            v = v.strip()
            if not v or v == cur["name"]:
                return
            if "/" in v or v in (".", ".."):
                self.app.toast("A name can't contain /")
                return
            new = os.path.join(self.path, v)
            if os.path.lexists(new):
                self.app.toast("Something with that name is already there")
                return
            try:
                os.rename(cur["path"], new)
            except OSError as e:
                self.app.toast(why(e))
                return
            CLIP["paths"] = [new if p == cur["path"] else p for p in CLIP["paths"]]
            self.reload(focus=new)
        self.app.push(ui.TextInput("Rename", "New name", cur["name"], done, icon="edit"))

    def _create(self, title, make):
        def done(v):
            v = v.strip()
            if not v:
                return
            if "/" in v or v in (".", ".."):
                self.app.toast("A name can't contain /")
                return
            p = os.path.join(self.path, v)
            try:
                make(p)
            except OSError as e:
                self.app.toast(why(e))
                return
            self.reload(focus=p)
        self.app.push(ui.TextInput(title, "Name", "", done, icon="plus"))

    def new_folder(self):
        self._create("New folder", os.mkdir)

    def new_file(self):
        def make(p):
            with open(p, "x"):
                pass
        self._create("New text file", make)

    def toggle_hidden(self):
        PREF["hidden"] = not PREF.get("hidden", False)
        save_prefs(PREF)
        self.reload()
        self.app.toast("Hidden files " + ("shown" if PREF["hidden"] else "hidden"))

    def cycle_sort(self):
        order = ["name", "date", "size"]
        PREF["sort"] = order[(order.index(PREF.get("sort", "name")) + 1) % 3]
        save_prefs(PREF)
        self.reload()
        self.app.toast({"name": "Sorted by name", "date": "Newest first", "size": "Largest first"}[PREF["sort"]])

    def terminal(self):
        path = self.path
        self.app.push(TermScreen("Terminal", lambda c, r: Session(shell_argv(), c, r, cwd=path, title="shell"),
                                 icon="terminal", allow_tabs=True, prefs_key="files",
                                 on_all_closed=lambda scr, s: (scr.app.pop(scr), self.reload())))

    def python_ide(self, path):
        from waveapps.python import Editor
        self.app.push(Editor(path, on_close=self.reload))

    def run_script(self, path):
        argv = ["python3", path] if path.endswith(".py") else ["bash", path]
        self.app.push(TermScreen(os.path.basename(path), lambda c, r: Session(argv, c, r, cwd=os.path.dirname(path),
                                 title=os.path.basename(path)), icon="play", allow_tabs=False, prefs_key="files",
                                 on_all_closed=lambda scr, s: None))

    # -- drawing
    def _draw_row(self, c, i, y, on):
        it = self.items[i]
        e = it.data
        color = e["color"]
        ty = y + (self.row_h - 3 - 20) // 2
        c.tile((12, ty, 32, ty + 20), 6, (20, 20, 22), (44, 44, 48))      # the same on the pill
        c.icon(it.icon, 15, ty + 3, 14, color=color)
        cut = CLIP["op"] == "cut" and e["path"] in CLIP["paths"]
        mark = e["path"] in self.marked
        x = 40
        if mark:                                           # marked: a check dot before the name
            c.rect((x, y + 8, x + 8, y + 16), 4, fill=T.SEL_TEXT if on else color)
            x += 13
        f = T.font("medium", 10)
        right_w = T.text_w(f, it.right) + 10 if it.right else 0
        if it.right:
            c.text((W - 18, y + (self.row_h - 3) // 2), it.right, "medium", 10, T.SEL_DIM if on else T.FAINT, "rm")
        col = T.SEL_TEXT if on else ((120, 120, 126) if cut else (206, 206, 212))
        name = it.label + (" →" if e.get("link") else "")
        c.text((x, y + (self.row_h - 3) // 2), T.ellipsize(T.font("semibold", 12), name, W - 26 - x - right_w),
               "semibold", 12, col, "lm")

    def draw(self, c):
        super().draw(c)
        y = H - ui.FOOTER
        if self.query is not None:                         # the filter replaces the key hints
            c.img.paste((10, 10, 11), (0, y, W, H))
            c.icon("search", 6, y + 2, 10, color=T.DIM)
            q = self.query
            c.text((20, y + 1), q or "type to filter", "medium", 10, T.TEXT if q else T.FAINT)
            if q:
                cx = 20 + T.text_w(T.font("medium", 10), q) + 1
                if int(time.time() * 2) % 2 == 0:
                    c.rect((cx, y + 2, cx + 1, y + 12), 0, fill=T.ACCENT)
            n = len(self.items)
            c.text((W - 7, y + 1), f"{n} match{'es' if n != 1 else ''}  ·  Esc", "medium", 9, T.DIM, "ra")
            self.tick = 0.5
        elif self.marked:
            c.img.paste((10, 10, 11), (0, y, W, H))
            n = len(self.marked)
            c.text((7, y + 1), f"{n} marked  ·  C copy  X cut  D delete  ·  Esc clears", "medium", 10, T.ACCENT)
            self.tick = None
        else:
            self.tick = None


# ---------------------------------------------------------------- places
class Places(ui.Menu):
    row_h = 30
    hints = (("⏎", "Open"), ("Esc", "Quit"))

    def __init__(self):
        super().__init__("Files", [], icon="files")

    def on_show(self):
        home = os.path.expanduser("~")
        items = []

        def place(label, path, icon):
            free, _ = space(path)
            items.append(ui.MenuItem(label, lambda: self.app.push(Folder(path)), icon, sub=free or path,
                                     data={"path": path}))
        place("Home", home, "home")
        for sub in ("Downloads", "Documents", "Pictures"):
            p = os.path.join(home, sub)
            if os.path.isdir(p):
                items.append(ui.MenuItem(sub, (lambda p=p: self.app.push(Folder(p))), "folder", sub=pretty(p),
                                         data={"path": p}))
        for mp in mounts():
            place(os.path.basename(mp) or mp, mp, "usb")
        place("System", "/", "drive")
        if CLIP["paths"]:
            n = len(CLIP["paths"])
            items.append(ui.MenuItem(f"Clipboard: {n} item{'s' if n > 1 else ''}", self.show_clip, "paste",
                                     sub=("to copy" if CLIP["op"] == "copy" else "to move") + " · open a folder, press V"))
        keep = self.items[self.sel].label if self.items else None
        self.set_items(items)
        for i, it in enumerate(items):
            if it.label == keep:
                self.sel = i

    def show_clip(self):
        names = "\n".join(pretty(p) for p in CLIP["paths"][:12])
        more = len(CLIP["paths"]) - 12
        self.app.push(ui.Message("Clipboard", names + (f"\n… and {more} more" if more > 0 else ""), "paste"))


class Info(ui.Screen):
    hints = (("⏎", "OK"),)

    def __init__(self, title, icon, rows):
        super().__init__()
        self.title, self.icon, self.rows = title, icon, rows      # [(label, value)]

    def on_key(self, k):
        if k.is_("enter", "esc", "backspace", "space"):
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.img.paste((0, 0, 0), (0, 0, W, H), ui._alpha(W, H, 150))
        c.header(T.ellipsize(T.font("semibold", 13), self.title, 200), self.icon)
        y = ui.HEADER + 8
        f = T.font("regular", 11)
        for label, value in self.rows:
            c.text((12, y), label, "medium", 10, T.DIM)
            c.text((78, y - 1), T.ellipsize(f, value, W - 90), "regular", 11, T.TEXT)
            y += 17
        c.footer(self.hints)


def info(app, path):
    try:
        st = os.lstat(path)
    except OSError as e:
        app.toast(why(e))
        return
    link = stat.S_ISLNK(st.st_mode)
    is_dir = stat.S_ISDIR(st.st_mode) or (link and os.path.isdir(path))
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        owner = str(st.st_uid)
    try:
        group = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        group = str(st.st_gid)
    glyph, _ = kind_of(os.path.basename(path), is_dir)
    kind = {"folder": "Folder", "image": "Picture", "doc": "Text", "code": "Code", "music": "Audio",
            "video": "Video", "archive": "Archive", "file": "File"}[glyph]
    rows = [("Kind", kind + (" (a link)" if link else ""))]
    if link:
        try:
            rows.append(("Points to", os.readlink(path)))
        except OSError:
            pass
    rows.append(("Size", "counting…" if is_dir else f"{human(st.st_size)}  ({st.st_size:,} bytes)"))
    rows += [("Modified", time.strftime("%Y-%m-%d  %H:%M", time.localtime(st.st_mtime))),
             ("Access", f"{stat.filemode(st.st_mode)}   {owner} : {group}"),
             ("Where", pretty(os.path.dirname(path)) or "/")]
    scr = Info(os.path.basename(path) or path, glyph, rows)
    app.push(scr)
    if is_dir:
        size_at = [r[0] for r in rows].index("Size")

        def count():
            total, files = tree_size(path)
            value = f"{human(total)} in {files:,} file{'s' if files != 1 else ''}"

            def show():
                scr.rows[size_at] = ("Size", value)
                scr.invalidate()
            app.call_soon(show)
        threading.Thread(target=count, daemon=True).start()


def main():
    import sys
    start = sys.argv[1] if len(sys.argv) > 1 else None
    if start and os.path.isdir(start):
        ui.run_app(Folder(os.path.abspath(start)), "Files")
    else:
        ui.run_app(Places(), "Files")
