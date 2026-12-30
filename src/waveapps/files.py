"""WAVE Files: browse the card and USB drives, view text and pictures, and copy, move,
rename and delete files.

Places (Home, USB drives and SD cards, the whole system) open folder lists. In a list:
Enter opens, Esc goes back up, Space marks several items, Tab opens the action menu, "/"
filters by name, and single letters are shortcuts ("?" lists them): M moves to a folder
picked from a list, D puts in the trash, U takes the last step back.
"""
import grp, json, os, pwd, shutil, stat, threading, time

from PIL import Image

from wavekit import theme as T, ui
from wavekit.term import Session, TermScreen
from waveapps import fileops as ops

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
    if isinstance(e, ops.Stopped):
        return "Stopped"
    if isinstance(e, PermissionError):
        return "Permission denied"
    if isinstance(e, FileExistsError):
        return "Something with that name is already there"
    if isinstance(e, FileNotFoundError):
        return "It is gone (moved or deleted)"
    if getattr(e, "errno", None) == 28 and "eeds" in (e.strerror or ""):
        return e.strerror                       # says how much is missing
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


class Transfer(Work):
    """Work on many bytes: a bar, and Esc stops it. fn gets a Meter."""
    hints = (("Esc", "Stop"),)
    tick = 0.2

    def __init__(self, title, fn, done, icon="files"):
        self.meter = ops.Meter()
        super().__init__(title, lambda _: fn(self.meter), done, icon)

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.meter.stop = True

    def draw(self, c):
        m = self.meter
        self.status = "Stopping…" if m.stop else m.name
        super().draw(c)
        if m.total:
            part, t = min(1.0, m.done / m.total), time.time() - self.started
            c.rect((30, H // 2 + 28, W - 30, H // 2 + 34), 3, fill=T.PANEL2)
            if part > 0.02:
                c.rect((30, H // 2 + 28, 30 + int((W - 60) * part), H // 2 + 34), 3, fill=T.ACCENT)
            c.text((30, H // 2 + 38), f"{human(m.done)} of {human(m.total)}", "regular", 10, T.DIM)
            if t > 3 and part > 0.01:
                left = t * (1 - part) / part
                c.text((W - 30, H // 2 + 38), f"{int(left // 60)} min left" if left >= 90 else f"{int(left)} s left",
                       "regular", 10, T.DIM, "ra")
        c.footer(self.hints)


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
    from waveapps.editor import open_editor
    open_editor(app, path, after)


def edit_in_terminal(app, path, after=None):
    """nano, for files too big for WAVE's own editor."""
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


KEYS = (("Move to a folder", "M"), ("Copy to a folder", "O"), ("Undo", "U"), ("Mark one", "Space"),
        ("Mark from there up to here", "L"), ("Mark all, or clear", "A"), ("Put in the trash", "D"),
        ("Rename (all marked ones)", "R"), ("Filter this folder", "/"), ("Find in here and below", "F"),
        ("Go to a path", "G"), ("Copy, cut, paste", "C  X  V"), ("Zip", "Z"), ("New folder", "N"), ("Info", "I"),
        ("Hidden files", "H"), ("Sort", "S"), ("Terminal here", "T"))


class Keys(ui.Menu):
    row_h = 21
    hints = (("Esc", "Back"),)

    def __init__(self):
        super().__init__("Keys in Files", [ui.MenuItem(what, None, right=k) for what, k in KEYS], icon="keyboard")


class Found(ui.Menu):
    """Files and folders with q in their name, in this folder and below."""
    row_h = 30
    MOST = 200

    def __init__(self, top, q):
        super().__init__(f"“{q}”", [], icon="search", empty="Looking…")
        self.path, self.q, self.gone, self.started = top, q.casefold(), False, False

    def on_show(self):
        if not self.started:
            self.started = True
            threading.Thread(target=self.look, daemon=True).start()

    def look(self):
        hits, shown = [], time.monotonic()
        for at, dirs, names in os.walk(self.path, onerror=lambda e: None):
            if self.gone:
                return
            if not PREF.get("hidden"):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                names = [n for n in names if not n.startswith(".")]
            if at in ("/proc", "/sys"):
                dirs[:] = []
                continue
            hits += [(os.path.join(at, n), n in dirs) for n in dirs + names if self.q in n.casefold()]
            if time.monotonic() - shown > 0.5 and hits:
                shown = time.monotonic()
                self.app.call_soon(lambda h=hits[:self.MOST]: self.show(h))
            if len(hits) >= self.MOST:
                break
        self.app.call_soon(lambda: self.show(hits[:self.MOST], True))

    def show(self, hits, end=False):
        self.empty = "Nothing found" if end else "Looking…"
        self.set_items([ui.MenuItem(os.path.basename(p), (lambda p=p: self.app.push(Folder(os.path.dirname(p), focus=p))),
                                    kind_of(os.path.basename(p), d)[0], sub=title_for(os.path.dirname(p), 250))
                        for p, d in hits])

    def extra_key(self, k):
        if k.is_("esc", "backspace"):
            self.gone = True
        return False


class Trash(ui.Menu):
    hints = (("⏎", "Put back"), ("D", "Delete for good"), ("E", "Empty all"), ("Esc", "Back"))

    def __init__(self):
        super().__init__("Trash", [], icon="trash", empty="The trash is empty")

    def on_show(self):
        self.set_items([ui.MenuItem(os.path.basename(was), (lambda d=dst, w=was: self.back(d, w)),
                                    kind_of(was, os.path.isdir(dst))[0], data=dst,
                                    sub=f"from {title_for(os.path.dirname(was), 180)}  ·  {when.replace('T', ' ')[:16]}")
                        for dst, was, when in ops.trashed(mounts())])

    def back(self, dst, was):
        try:
            ops.restore(dst, was)
            self.app.toast(f"Back in {title_for(os.path.dirname(was), 150)}", 2.5)
        except OSError as e:
            self.app.toast(why(e), 3)
        self.on_show()

    def purge(self, which, what):
        def go():
            def done(err):
                self.app.toast(why(err) if err else "Deleted")
            self.app.push(Work("Deleting", lambda p: [ops.purge(d) for d in which], done, "trash"))
        self.app.push(ui.Confirm("Delete for good", f"Delete {what}? This can't be undone.", go, yes="Delete",
                                 icon="trash", danger=True))

    def extra_key(self, k):
        if not self.items or k.ctrl:
            return False
        if k.char in ("d", "D") or k.is_("delete"):
            it = self.items[self.sel]
            self.purge([it.data], f'"{it.label}"')
        elif k.char in ("e", "E"):
            self.purge([it.data for it in self.items], f"all {len(self.items)} items in the trash")
        else:
            return False
        return True


def draw_filter(c, q, n):
    """What is being searched for, in place of the key hints."""
    y = H - ui.FOOTER
    c.img.paste((10, 10, 11), (0, y, W, H))
    c.icon("search", 6, y + 2, 10, color=T.DIM)
    c.text((20, y + 1), q or "type to filter", "medium", 10, T.TEXT if q else T.FAINT)
    if q:
        cx = 20 + T.text_w(T.font("medium", 10), q) + 1
        if int(time.time() * 2) % 2 == 0:
            c.rect((cx, y + 2, cx + 1, y + 12), 0, fill=T.ACCENT)
    c.text((W - 7, y + 1), f"{n} match{'es' if n != 1 else ''}  ·  Esc", "medium", 9, T.DIM, "ra")


# ---------------------------------------------------------------- the folder list
class Folder(ui.Menu):
    row_h = 25
    hints = (("⏎", "Open"), ("M", "Move"), ("Spc", "Mark"), ("U", "Undo"), ("Tab", "Menu"), ("?", "Keys"))

    def __init__(self, path, focus=None):
        super().__init__(title_for(path), [], icon="folder", empty="Empty folder")
        self.path = path
        self.query = None                 # None: not filtering; "" or text: filtering
        self.marked, self.last_mark = set(), None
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
        elif ops.stem(e["name"]):
            self.app.push(ui.Confirm("Unpack", f'Unpack "{e["name"]}" into a new folder here?',
                                     lambda: self.unpack(e), yes="Unpack", icon="archive"))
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
                self.last_mark = cur["path"]
                self.sel = min(self.sel + 1, len(self.items) - 1)
            return True
        if k.shift and k.is_("up", "down") and self.items:      # like Shift+arrows on a computer
            self.marked.add(self.current()["path"])
            self.sel = max(0, min(self.sel + (1 if k.name == "down" else -1), len(self.items) - 1))
            self.marked.add(self.current()["path"])
            self.last_mark = self.current()["path"]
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
               "h": self.toggle_hidden, "s": self.cycle_sort, "t": self.terminal,
               "m": lambda: self.send_to("cut"), "o": lambda: self.send_to("copy"), "u": self.undo,
               "a": self.mark_all, "l": self.mark_to_here, "f": self.find_below, "g": self.go_to,
               "z": self.zip, "?": lambda: self.app.push(Keys())}.get(k.char.lower())
        if act:
            act()
            return True
        return False

    def actions(self):
        from waveapps import drives, organize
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
            if not cur["dir"] and drives.IMAGE.search(cur["name"]):
                add("Flash to a USB drive", lambda: drives.Flash(self.app, image=cur["path"]).next(), "bolt")
            if not cur["dir"] and cur["name"].endswith((".sh", ".py")):
                add("Run in Terminal", lambda: self.run_script(cur["path"]), "play")
            if ops.stem(cur["name"]) and not cur["dir"]:
                add("Unpack here", lambda: self.unpack(cur), "archive")
            if cur["name"].lower().endswith(".deb"):
                add("Install this app", lambda: self.install(cur["path"]), "download")
        if cur:
            add("Move to…", lambda: self.send_to("cut"), "send", "M")
            add("Copy to…", lambda: self.send_to("copy"), "copy", "O")
        last = ops.last_undo()
        if last:
            add({"move": "Undo the move", "copy": "Undo the copy", "trash": "Undo the delete",
                 "rename": "Undo the rename"}.get(last["op"], "Undo"), self.undo, "back", "U")
        if cur:
            add("Copy", self.copy, "copy", "C")
            add("Cut", self.cut, "cut", "X")
        if CLIP["paths"]:
            n = len(CLIP["paths"])
            add(f"Paste {n} item{'s' if n > 1 else ''} here", self.paste, "paste", "V")
        if cur:
            add(f"Rename {marked} together" if marked > 1 else "Rename", self.rename, "edit", "R")
            add("Move to trash", self.delete, "trash", "D")
            add("Zip", self.zip, "archive", "Z")
            add("Delete for good", self.delete_forever, "trash")
        add("Mark all" if not marked else "Clear marks", self.mark_all, "check", "A")
        add("Find in here and below", self.find_below, "search", "F")
        add("Go to a path", self.go_to, "right", "G")
        pinned = self.path in PREF.get("pins", [])
        add("Unpin this folder" if pinned else "Pin this folder to the start", self.pin, "star")
        add("New folder", self.new_folder, "plus", "N")
        add("New text file", self.new_file, "doc")
        if cur and not marked:
            add("Info", lambda: info(self.app, cur["path"]), "info", "I")
        add("Organize this folder", lambda: organize.organize(self.app, self.path), "grid")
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
        self.transfer(srcs, op, dest)

    def transfer(self, srcs, op, dest):
        """Copy or move into dest; one step for U to take back."""
        for s in srcs:
            if dest == s or dest.startswith(s.rstrip("/") + "/"):
                self.app.toast("Can't put a folder inside itself")
                return
        if op == "cut":
            srcs = [s for s in srcs if os.path.dirname(s.rstrip("/")) != dest]
            if not srcs:
                self.app.toast("Already in that folder")
                return
        pairs = []

        def work(m):
            try:
                ops.weigh(srcs, dest, m, op == "cut")
                for s in srcs:
                    m.name = os.path.basename(s.rstrip("/"))
                    target = unique_dest(dest, m.name)
                    (ops.copy if op == "copy" else ops.move)(s, target, m)
                    pairs.append((s, target))
            finally:
                ops.note("copy" if op == "copy" else "move", pairs)

        def done(err):
            moved = {a for a, _ in pairs}
            if op == "cut":
                CLIP["paths"] = [p for p in CLIP["paths"] if p not in moved]
                self.marked -= moved
            else:
                self.marked.clear()
            self.reload(focus=pairs[-1][1] if pairs and dest == self.path else None)
            verb, n = "Copied" if op == "copy" else "Moved", len(pairs)
            said = f"{verb} {n if n != 1 else os.path.basename(pairs[0][1])} to {os.path.basename(dest) or '/'} · U undoes"
            if err:
                self.app.toast(why(err) + (f" ({n} of {len(srcs)} done)" if n else ""), 3)
            else:
                self.app.toast(said, 2.5)
        self.app.push(Transfer("Copying" if op == "copy" else "Moving", work, done, "paste"))

    def send_to(self, op):
        """Pick the folder from a list; you stay where you are."""
        srcs = [e["path"] for e in self.targets()]
        if not srcs:
            return

        def chosen(dest):
            PREF["dests"] = [dest] + [d for d in PREF.get("dests", []) if d != dest][:3]
            save_prefs(PREF)
            self.transfer(srcs, op, dest)
        n = len(srcs)
        what = f"{n} items" if n > 1 else os.path.basename(srcs[0])
        self.app.push(PickPlaces(chosen, True, verb="Copy here" if op == "copy" else "Move here", near=self.path,
                                 title=("Copy " if op == "copy" else "Move ") + what, skip=srcs))

    def undo(self):
        last = ops.last_undo()
        if not last:
            self.app.toast("Nothing to undo")
            return
        res = []

        def done(err):
            self.reload()
            if err or not res[0]:
                self.app.toast(why(err) if err else "Nothing to undo", 3)
                return
            op, back, left = res[0]
            self.app.toast({"copy": f"{back} cop{'y' if back == 1 else 'ies'} put in the trash"}.get(
                op, f"Put back {back} item{'s' if back != 1 else ''}") + (f", {left} could not be" if left else ""), 2.5)
        self.app.push(Transfer("Undoing", lambda m: res.append(ops.undo(m)), done, "back"))

    def delete(self):
        """Into the trash: no question, because U or the trash brings it back."""
        t = self.targets()
        if not t:
            return
        if any(ops.in_trash(e["path"]) for e in t):
            self.delete_forever()
            return
        pairs = []

        def work(progress):
            try:
                for e in t:
                    progress(e["name"])
                    pairs.append((e["path"], ops.trash(e["path"])))
            finally:
                ops.note("trash", pairs)

        def done(err):
            self.marked.clear()
            gone = {a for a, _ in pairs}
            CLIP["paths"] = [p for p in CLIP["paths"] if p not in gone]
            self.reload()
            n = len(pairs)
            if err:
                self.app.toast(f"Not in the trash: {why(err)}", 3)
            else:
                self.app.toast(f"{t[0]['name'] if n == 1 else f'{n} items'} in the trash · U undoes", 2.5)
        self.app.push(Work("To the trash", work, done, "trash"))

    def delete_forever(self):
        t = self.targets()
        if not t:
            return
        what = f'"{t[0]["name"]}"' if len(t) == 1 else f"these {len(t)} items"
        inside = " and everything in it" if len(t) == 1 and t[0]["dir"] else ""

        def go():
            def work(progress):
                for e in t:
                    progress(f"Deleting {e['name']}")
                    ops.remove(e["path"])

            def done(err):
                gone = {e["path"] for e in t}
                CLIP["paths"] = [p for p in CLIP["paths"] if p not in gone]
                self.marked.clear()
                self.reload()
                self.app.toast(why(err) if err else "Deleted", 3 if err else 1.8)
            self.app.push(Work("Deleting", work, done, "trash"))
        self.app.push(ui.Confirm("Delete for good", f"Delete {what}{inside}? This can't be undone.", go,
                                 yes="Delete", icon="trash", danger=True))

    def mark_all(self):
        shown = {it.data["path"] for it in self.items}
        self.marked = set() if self.marked else shown
        self.invalidate()

    def mark_to_here(self):
        """Everything from the last mark to the highlighted item, like Shift+click."""
        at = [i for i, it in enumerate(self.items) if it.data["path"] == self.last_mark]
        if not at:
            self.app.toast("Mark the first one with Space, then go to the last and press L", 3)
            return
        a, b = sorted((at[0], self.sel))
        self.marked |= {it.data["path"] for it in self.items[a:b + 1]}
        self.invalidate()

    def find_below(self):
        self.app.push(ui.TextInput("Find", f"Part of the name, in {title_for(self.path, 150)}", "",
                                   lambda q: q.strip() and self.app.push(Found(self.path, q.strip())), icon="search"))

    def go_to(self):
        def go(v):
            p = os.path.abspath(os.path.expanduser(v.strip()))
            if os.path.isdir(p):
                self.app.push(Folder(p))
            elif os.path.exists(p):
                self.app.push(Folder(os.path.dirname(p), focus=p))
            else:
                self.app.toast("No such folder or file")
        self.app.push(ui.TextInput("Go to", "Path, like ~/Music or /etc", pretty(self.path), go, icon="right",
                                   help="Ctrl+U clears the line"))

    def pin(self):
        pins = PREF.get("pins", [])
        on = self.path not in pins
        PREF["pins"] = pins + [self.path] if on else [p for p in pins if p != self.path]
        save_prefs(PREF)
        self.app.toast("On the Files start page" if on else "Unpinned")

    def _make(self, title, dest, work):
        def done(err):
            if not err:
                ops.note("copy", [("", dest)])
                self.marked.clear()
            self.reload(focus=dest)
            self.app.toast(why(err) if err else f"Made {os.path.basename(dest)}", 3)
        self.app.push(Transfer(title, work, done, "archive"))

    def unpack(self, e):
        dest = unique_dest(self.path, ops.stem(e["name"]))
        self._make("Unpacking", dest, lambda m: ops.unpack(e["path"], dest, m))

    def zip(self):
        t = [e["path"] for e in self.targets()]
        if t:
            name = os.path.basename(t[0] if len(t) == 1 else self.path) or "files"
            dest = unique_dest(self.path, name + ".zip")
            self._make("Zipping", dest, lambda m: ops.pack(t, dest, m))

    def install(self, path):
        import shlex
        from waveapps.toolbox import run_command
        run_command(self.app, "sudo apt install " + shlex.quote(path))

    def rename_many(self):
        t = self.targets()

        def done(v):
            v = v.strip()
            if not v:
                return
            if "/" in v:
                self.app.toast("A name can't contain /")
                return
            if "#" not in v:
                v += " #"
            pairs = []
            for i, e in enumerate(t):
                base = e["name"].strip(".")
                ext = "." + e["name"].rsplit(".", 1)[1] if "." in base and not e["dir"] else ""
                pairs.append((e["path"], os.path.join(self.path, v.replace("#", str(i + 1).zfill(len(str(len(t))))) + ext)))
            if any(os.path.lexists(b) for _, b in pairs):
                self.app.toast("Some of those names are taken: try another", 3)
                return
            did, err = [], None
            try:
                for a, b in pairs:
                    os.rename(a, b)
                    did.append((a, b))
            except OSError as e:
                err = e
            ops.note("rename", did)
            self.marked.clear()
            self.reload(focus=did[0][1] if did else None)
            self.app.toast(why(err) if err else f"Renamed {len(did)} · U undoes", 2.5)
        self.app.push(ui.TextInput(f"Rename {len(t)} together", "New name, # is the number", "", done, icon="edit",
                                   help='"holiday #" makes holiday 1.jpg, holiday 2.jpg…'))

    def rename(self):
        if len(self.marked) > 1:
            self.rename_many()
            return
        cur = (self.targets() or [None])[0]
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
            ops.note("rename", [(cur["path"], new)])
            self.marked.clear()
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
        if self.query is not None:
            draw_filter(c, self.query, len(self.items))
            self.tick = 0.5
        elif self.marked:
            c.img.paste((10, 10, 11), (0, y, W, H))
            n = len(self.marked)
            c.text((7, y + 1), f"{n} marked  ·  M move  O copy  L up to here  D trash  ·  Esc", "medium", 10, T.ACCENT)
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
        for p in PREF.get("pins", []):
            if os.path.isdir(p) and p not in [it.data["path"] for it in items]:
                items.insert(0, ui.MenuItem(os.path.basename(p) or p, (lambda p=p: self.app.push(Folder(p))), "star",
                                            sub=pretty(p), data={"path": p}))
        for mp in mounts():
            place(os.path.basename(mp) or mp, mp, "usb")
        if any(n.startswith("sd") for n in os.listdir("/sys/block")):
            from waveapps import drives
            items.append(ui.MenuItem("USB drives", lambda: self.app.push(drives.Drives()), "usb",
                                     sub="Open, eject, format, flash"))
        place("System", "/", "drive")
        n = len(ops.trashed(mounts()))
        if n:
            items.append(ui.MenuItem("Trash", lambda: self.app.push(Trash()), "trash", sub=f"{n} item{'s' if n > 1 else ''}"))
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


# ---------------------------------------------------------------- picking a file or folder
class Picker(Folder):
    """A folder list that hands one file, or this folder, to another app's screen."""

    def __init__(self, path, choose, folders=False, fits=None, verb="Use this folder", skip=()):
        super().__init__(path)
        self.choose, self.folders, self.fits, self.verb, self.skip = choose, folders, fits, verb, set(skip)
        self.hints = (("⏎", "Open or choose"), ("N", "New folder"), ("/", "Find"), ("Esc", "Up")) if folders else \
            (("⏎", "Choose"), ("/", "Find"), ("Esc", "Up"))

    def rebuild(self, focus=None, keep=False):
        self.entries = [e for e in self.entries if e["dir"] or
                        (not self.folders and (not self.fits or self.fits(e["name"])))]
        self.entries = [e for e in self.entries if e["path"] not in self.skip]
        super().rebuild(focus, keep)
        if self.folders and self.query is None and not self.error:      # Enter, Enter: opened and chosen
            on = bool(focus) and any(it.data["path"] == focus for it in self.items)
            self.items.insert(0, ui.MenuItem(self.verb, lambda: self.pick(self.path), "check", right="⏎",
                                             data={"path": "", "color": T.GREEN, "dir": True, "name": ""}))
            self.sel = min(self.sel + 1, len(self.items) - 1) if on else 0
        elif not self.items and not self.error and self.query is None:
            self.empty = "Nothing to pick in here"

    def open(self, e):
        if e["dir"]:
            if os.access(e["path"], os.R_OK | os.X_OK):
                self.app.push(Picker(e["path"], self.choose, self.folders, self.fits, self.verb, self.skip))
            else:
                self.app.toast("Permission denied")
        else:
            self.pick(e["path"])

    def pick(self, path):
        app = self.app
        while isinstance(app.stack[-1], (Picker, PickPlaces)):
            app.pop()
        self.choose(path)

    def extra_key(self, k):
        if self.query is None:
            if k.is_("tab"):
                if self.folders:
                    self.pick(self.path)
                return True
            if k.is_("space", "delete") or (k.shift and k.is_("up", "down")):
                return True
            if self.folders and k.char in ("n", "N") and not k.ctrl:
                self.new_folder()
                return True
            if k.char and not k.ctrl and k.char not in "/hHsS":      # no copy, cut, delete… here
                return True
        return super().extra_key(k)


class PickPlaces(Places):
    """Where to start looking."""

    def __init__(self, choose, folders=False, fits=None, verb="Use this folder", near=None, title=None, skip=()):
        super().__init__()
        self.title = T.ellipsize(T.font("semibold", 13), title or ("Pick a folder" if folders else "Pick a file"), 190)
        self.choose, self.folders, self.fits, self.verb, self.near, self.skip = choose, folders, fits, verb, near, skip
        self.hints = (("⏎", "Open"), ("Esc", "Cancel"))

    def on_show(self):
        super().on_show()
        spots = [it for it in self.items if it.data]
        if self.near:                                   # moving: where you last put things, and nearby
            near = [(d, "clock", "Last used · " + pretty(d)) for d in PREF.get("dests", [])]
            if self.near != "/":
                near.append((os.path.dirname(self.near), "up", "One folder up"))
            try:
                near += [(p, "folder", "In this folder") for p in sorted(
                    (e.path for e in os.scandir(self.near) if e.is_dir() and not e.name.startswith(".")), key=str.casefold)]
            except OSError:
                pass
            seen, rows = {self.near, *self.skip}, []
            for p, icon, sub in near + [(it.data["path"], it.icon, it.sub) for it in spots]:
                if p not in seen and os.path.isdir(p):
                    seen.add(p)
                    rows.append(ui.MenuItem("Home" if p == os.path.expanduser("~") else os.path.basename(p) or "System",
                                            None, icon, sub=sub, data={"path": p}))
            spots = rows
        for it in spots:
            it.action = lambda p=it.data["path"]: self.app.push(
                Picker(p, self.choose, self.folders, self.fits, self.verb, self.skip))
        self.set_items(spots)


def pick_file(app, choose, fits=None):
    """choose(path) with one file; fits(name) limits what is listed."""
    app.push(PickPlaces(choose, False, fits))


def pick_folder(app, choose):
    app.push(PickPlaces(choose, True))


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
