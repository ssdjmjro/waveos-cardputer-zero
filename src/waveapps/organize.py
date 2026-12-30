"""WAVE Toolbox: tidy a folder into sub-folders, with a preview first and an undo after.

Only loose files are moved. Folders, hidden files, links and unfinished downloads stay where
they are, and nothing is ever overwritten: a second "photo.jpg" becomes "photo copy.jpg".
"""
import json, os, time

from wavekit import theme as T, ui
from waveapps import files

LOG = os.path.expanduser("~/.local/state/waveos/organize-undo.jsonl")
GROUPS = {
    "Pictures": "png jpg jpeg gif bmp webp ico tif tiff heic svg raw dng xcf psd",
    "Videos": "mp4 mkv avi mov webm m4v mpg mpeg 3gp",
    "Music": "mp3 wav ogg flac m4a aac opus mid midi wma",
    "Documents": "pdf doc docx odt rtf txt md rst xls xlsx ods csv ppt pptx odp epub tex",
    "Code": "py sh bash c h cpp hpp cc js ts mjs rs go lua rb pl php java kt swift html css json yaml yml toml ini "
            "conf cfg xml ino sql",
    "Archives": "zip tar gz tgz xz bz2 7z zst rar",
    "Disk images": "img iso",
    "Apps": "deb appimage apk exe msi flatpak bin uf2",
}
KIND = {e: g for g, exts in GROUPS.items() for e in exts.split()}
ICONS = {"Pictures": "image", "Videos": "video", "Music": "music", "Documents": "doc", "Code": "code",
         "Archives": "archive", "Disk images": "drive", "Apps": "apps"}
UNFINISHED = (".part", ".crdownload", ".download", ".tmp", ".partial", ".wave-tmp", ".swp")
MODES = (("type", "By kind", "Pictures, Music, Documents, Code…", "grid"),
         ("month", "By month", "2026-11, 2026-12… (last changed)", "clock"),
         ("ext", "By file ending", "jpg, pdf, zip…", "file"))


def ending(name):
    """photo.JPG -> jpg, disk.img.xz -> img (what it is, not how it is packed)"""
    parts = name.lower().strip(".").split(".")
    if len(parts) > 2 and parts[-1] in ("xz", "gz", "bz2", "zst") and parts[-2] in ("img", "iso"):
        return parts[-2]
    return parts[-1] if len(parts) > 1 else ""


def plan(folder, mode):
    """{sub-folder: [file names]}; nothing is touched."""
    out = {}
    with os.scandir(folder) as it:
        for e in it:
            if e.name.startswith(".") or e.is_symlink() or not e.is_file(follow_symlinks=False) \
                    or e.name.lower().endswith(UNFINISHED):
                continue
            if mode == "month":
                group = time.strftime("%Y-%m", time.localtime(e.stat().st_mtime))
            elif mode == "ext":
                group = ending(e.name) or "no ending"
            else:
                group = KIND.get(ending(e.name), "Other")
            out.setdefault(group, []).append(e.name)
    for names in out.values():
        names.sort(key=str.casefold)
    return dict(sorted(out.items()))


def sort_folder(folder, groups, progress=lambda s: None):
    """Moves the files, noting every step first so that it can be undone. -> files moved"""
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    moved = 0
    with open(LOG, "w") as log:
        def note(**kw):
            log.write(json.dumps(kw) + "\n")
            log.flush()
        note(folder=folder, when=time.time())
        for group, names in groups.items():
            sub = os.path.join(folder, group)
            while os.path.lexists(sub) and not os.path.isdir(sub):     # a file has that name
                sub += " files"
            if not os.path.isdir(sub):
                note(made=sub)
                os.mkdir(sub)
            for name in names:
                src = os.path.join(folder, name)
                if not os.path.lexists(src):
                    continue
                progress(f"{group}: {name}")
                dest = files.unique_dest(sub, name)
                note(old=src, new=dest)
                os.rename(src, dest)
                moved += 1
    return moved


def last():
    """The last tidy-up: {"folder", "when", "moves", "made"}, or None."""
    try:
        with open(LOG) as f:
            rows = [json.loads(ln) for ln in f if ln.endswith("\n")]
        return dict(rows[0], moves=[(r["old"], r["new"]) for r in rows if "new" in r],
                    made=[r["made"] for r in rows if "made" in r])
    except (OSError, ValueError, IndexError, KeyError):
        return None


def undo():
    """Puts everything back. -> (files put back, files left because something is in the way)"""
    rec = last()
    back = left = 0
    for old, new in reversed(rec["moves"] if rec else []):
        if not os.path.lexists(new):
            continue                                    # moved or deleted since, or never moved
        if os.path.lexists(old):
            left += 1
            continue
        os.rename(new, old)
        back += 1
    for d in rec["made"] if rec else []:
        try:
            os.rmdir(d)                                 # only if it is empty again
        except OSError:
            pass
    if not left and os.path.exists(LOG):
        os.remove(LOG)
    return back, left


def refuse(folder):
    real = os.path.realpath(folder)
    home = os.path.realpath(os.path.expanduser("~"))
    if not (real + "/").startswith((home + "/", "/media/", "/mnt/", "/run/media/")):
        return "Only your own folders and USB drives: programs need theirs as they are"
    if (real[len(home):] if real.startswith(home) else "").startswith("/."):
        return "That is a settings folder: programs need it as it is"
    if os.path.exists(os.path.join(real, ".git")):
        return "That is a code project: moving its files would break it"
    if not os.access(real, os.W_OK):
        return "You can't change that folder"
    return None


class Preview(ui.Menu):
    hints = (("⏎", "Open"), ("Esc", "Back"))

    def __init__(self, folder, mode, groups, done):
        n = sum(len(v) for v in groups.values())
        super().__init__("Preview", [], icon="grid")
        self.folder, self.groups, self.done, self.n = folder, groups, done, n
        items = [ui.MenuItem(f"Sort {n} file{'s' if n != 1 else ''} now", self.go, "check",
                             sub=files.pretty(folder) + " · can be undone")]
        for g, names in groups.items():
            items.append(ui.MenuItem(g, (lambda g=g, names=names: self.show(g, names)),
                                     ICONS.get(g, "folder"), sub=", ".join(names[:6]), right=str(len(names))))
        self.items = items

    def show(self, g, names):
        self.app.push(ui.Message(f"Goes into {g}", "\n".join(names), "folder", mono=True))

    def go(self):
        count = []

        def end(err):
            self.app.pop(self)
            self.app.toast(files.why(err) if err else f"Sorted {count[0]} files. Undo is in Organize", 3)
            self.done()
        self.app.push(files.Work("Sorting", lambda p: count.append(sort_folder(self.folder, self.groups, p)), end,
                                 "grid"))


class HowMenu(ui.Menu):
    def __init__(self, folder):
        super().__init__(files.title_for(folder), [ui.MenuItem(label, (lambda m=m: self.preview(m)), icon, sub=sub)
                                                   for m, label, sub, icon in MODES], icon="grid")
        self.folder = folder

    def preview(self, mode):
        try:
            groups = plan(self.folder, mode)
        except OSError as e:
            self.app.toast(files.why(e))
            return
        if not groups:
            self.app.toast("No loose files here: already tidy", 2.5)
            return
        self.app.push(Preview(self.folder, mode, groups, lambda: self.app.pop(self)))


def organize(app, folder):
    reason = refuse(folder)
    if reason:
        app.push(ui.Message("Not this folder", reason, "info"))
    else:
        app.push(HowMenu(folder))


class Organize(ui.Menu):
    """Pick a folder to tidy, or undo the last time."""

    def __init__(self):
        super().__init__("Organize a folder", [], icon="grid")

    def on_show(self):
        items = []
        rec = last()
        if rec and rec["moves"]:
            items.append(ui.MenuItem("Undo the last sort", self.undo, "back",
                                     sub=f"{len(rec['moves'])} files in {files.pretty(rec['folder'])}"))
        home = os.path.expanduser("~")
        spots = [os.path.join(home, s) for s in ("Downloads", "Documents", "Pictures")] + [home] + files.mounts()
        for p in spots:
            if os.path.isdir(p):
                name = "Home" if p == home else os.path.basename(p)
                items.append(ui.MenuItem(name, (lambda p=p: organize(self.app, p)),
                                         "home" if p == home else "usb" if p in spots[4:] else "folder",
                                         sub=files.pretty(p)))
        items.append(ui.MenuItem("Another folder…", lambda: files.pick_folder(
            self.app, lambda p: organize(self.app, p)), "folderopen"))
        self.set_items(items)

    def undo(self):
        res = []

        def end(err):
            back, left = res[0] if res else (0, 0)
            self.app.toast(files.why(err) if err else f"Put back {back} files" + (
                f"; {left} left, their old name is taken" if left else ""), 3)
        self.app.push(files.Work("Putting back", lambda p: res.append(undo()), end, "back"))
