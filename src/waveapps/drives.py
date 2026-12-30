"""WAVE Toolbox: USB drives. Open, eject, format, and write disk images to them.

The work that needs root is done by /usr/lib/waveos/wave-disk, which only accepts whole USB
drives that hold no part of the running system.
"""
import json, os, re, threading, time

from wavekit import root, theme as T, ui, usb
from waveapps import files

W, H = ui.W, ui.H
HELPER = os.path.join(os.environ.get("WAVE_LIB", "/usr/lib/waveos"), "wave-disk")
IMAGE = re.compile(r"\.(img|iso)(\.(xz|gz|bz2|zst))?$", re.I)
FORMATS = (("fat32", "FAT32", "Works everywhere. Files up to 4 GB"),
           ("exfat", "exFAT", "Windows, Mac, Linux. Files of any size"),
           ("ext4", "ext4", "Linux only"))


class Job(ui.Screen):
    """Runs wave-disk and shows how far it is. done(answer) gets its last line when it worked."""
    tick = 0.25

    def __init__(self, title, args, done, icon="usb", stoppable=False):
        super().__init__()
        self.title, self.args, self.done, self.icon, self.stoppable = title, args, done, icon, stoppable
        self.hints = (("Esc", "Stop"),) if stoppable else ()
        self.stage, self.part, self.bytes = "Starting", None, 0
        self.since, self.first, self.ask, self.proc = time.monotonic(), 0.0, None, None

    def on_show(self):
        if self.proc:
            return
        self.proc = root.popen([HELPER, *self.args])
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        last = {}
        for line in self.proc.stdout:
            try:
                last = json.loads(line)
            except ValueError:
                continue
            if "stage" in last:
                self.app.call_soon(lambda m=last: self._progress(m))
        self.proc.wait()
        if "ok" not in last and "error" not in last:
            last = {"error": "The disk tool stopped before it was done"}
        self.app.call_soon(lambda: self._end(last))

    def _progress(self, m):
        if m["stage"] != self.stage:
            self.since, self.first = time.monotonic(), m.get("part") or 0.0
        self.stage, self.part, self.bytes = m["stage"], m.get("part"), m.get("bytes", 0)

    def _end(self, m):
        if self.ask in self.app.stack:
            self.app.pop(self.ask)
        self.app.pop(self)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if "error" in m:
            self.app.push(ui.Message("That didn't work", m["error"], "cross"))
        else:
            self.done(m)

    def stop(self):
        self.stage = "Stopping"
        try:
            self.proc.stdin.write(b"stop\n")
            self.proc.stdin.flush()
        except OSError:
            pass

    def on_key(self, k):
        if self.stoppable and k.is_("esc", "backspace"):
            self.ask = ui.Confirm("Stop?", "The drive won't be usable until you flash or format it again.", self.stop,
                                  yes="Stop", no="Keep going", icon="usb", danger=True)
            self.app.push(self.ask)

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        c.text((W // 2, 46), self.stage + ("" if self.part is not None else "…"), "medium", 13, T.DIM, "mm")
        x0, x1, y = 24, W - 24, 104
        c.rect((x0, y, x1, y + 8), 4, fill=T.PANEL2)
        if self.part is not None:
            c.text((W // 2, 76), f"{int(self.part * 100)}%", "bold", 28, T.TEXT, "mm")
            if self.part > 0.015:
                c.rect((x0, y, x0 + int((x1 - x0) * min(1, self.part)), y + 8), 4, fill=T.ACCENT)
            t, gone = time.monotonic() - self.since, self.part - self.first
            if self.bytes and t > 1:
                c.text((x0, y + 15), f"{files.human(self.bytes)}  ·  {files.human(self.bytes / t)}/s", "regular", 10, T.DIM)
            if t > 4 and gone > 0.005:
                left = t * (1 - self.part) / gone
                c.text((x1, y + 15), f"{int(left // 60)} min left" if left >= 90 else f"{int(left)} s left", "regular", 10,
                       T.DIM, "ra")
        else:
            p = (time.monotonic() - self.since) % 1.6 / 1.6
            a = x0 + int((x1 - x0 - 50) * (1 - abs(2 * p - 1)))
            c.rect((a, y, a + 50, y + 8), 4, fill=T.ACCENT)
        if self.stoppable:
            c.text((W // 2, H - ui.FOOTER - 8), "Keep the drive plugged in and the battery charged", "regular", 9, T.FAINT, "mm")
        c.footer(self.hints)


def as_root(app, title, args, done, **kw):
    """Settle sudo's password, then run wave-disk."""
    root.run(app, ["true"], lambda ok, out: app.push(Job(title, args, done, **kw)) if ok else
             app.push(ui.Message("That didn't work", out or "sudo refused", "cross")),
             why="Your password, to use the drive:")


def volumes(d):
    """The file systems on a drive. (An ISO shows up on the whole drive and again on its parts.)"""
    fs = [p for p in d["parts"] if p["fs"] and p["fs"] != "swap"]
    whole = [p for p in fs if p["path"] == d["path"]]
    return whole or fs


def contents(d):
    v = volumes(d)
    return ", ".join(p["label"] or p["fs"] for p in v) if v else "empty"


# -- the drives --------------------------------------------------------------------------------
class Drives(ui.Menu):
    """The USB drives plugged in now; keeps up as they come and go."""
    tick = 1.0

    def __init__(self, title="USB drives", choose=None):
        super().__init__(title, [], icon="usb", empty="Plug in a USB drive")
        self.choose, self.sig = choose, None

    def on_show(self):
        self.reload()

    def reload(self):
        self.sig = usb.signature()
        try:
            found = usb.disks()
            self.empty = "Plug in a USB drive"
        except Exception as e:                  # lsblk missing, too slow or changed
            found, self.empty = [], f"Can't list drives: {e}"
        self.set_items([ui.MenuItem(d["name"], (lambda d=d: self.open(d)), "usb",
                                    sub=f"{files.human(d['size'])} · {contents(d)}"
                                        + (" · open" if any(p["mounts"] for p in d["parts"]) else ""),
                                    right="›", data=d) for d in found])

    def open(self, d):
        if self.choose:
            self.choose(d)
        else:
            self.app.push(DriveMenu(d))

    def draw(self, c):
        if usb.signature() != self.sig:
            self.reload()
        super().draw(c)


class DriveMenu(ui.Menu):
    def __init__(self, d):
        super().__init__(T.ellipsize(T.font("semibold", 13), d["name"], 190), [], icon="usb")
        self.d = d

    def on_show(self):
        d, _ = usb.find(self.d["path"])
        if not d:                               # unplugged while something was open on top
            self.app.call_soon(lambda: self.app.pop(self))
            return
        self.d = d
        items = []
        for p in volumes(d):
            name = p["label"] or f"{p['fs']} volume"
            items.append(ui.MenuItem(f"Open {name}", (lambda p=p: open_volume(self.app, p)), "folderopen",
                                     sub=f"{files.human(p['size'])} · {p['fs']}" + (f" · {p['mounts'][0]}" if p["mounts"] else "")))
        items += [ui.MenuItem("Eject safely", lambda: eject(self.app, d), "send", sub="Before you unplug it"),
                  ui.MenuItem("Flash an image onto it", lambda: Flash(self.app, drive=d).next(), "bolt",
                              sub="Make a bootable USB from an .img or .iso"),
                  ui.MenuItem("Format (erase all)", lambda: self.app.push(FormatMenu(d)), "trash",
                              sub="Start over with an empty drive")]
        self.set_items(items)


def open_volume(app, p):
    if p["mounts"]:
        app.push(files.Folder(p["mounts"][0]))
    else:
        as_root(app, "Opening", ["mount", p["path"]], lambda m: app.push(files.Folder(m["at"])))


def eject(app, d):
    as_root(app, "Ejecting", ["eject", d["path"]], lambda m: app.push(
        ui.Message("Ejected", f"You can unplug {d['name']} now.", "check")))


class FormatMenu(ui.Menu):
    def __init__(self, d):
        super().__init__("Format as", [ui.MenuItem(name, (lambda fs=fs, name=name: self.name_it(fs, name)), "drive", sub=sub)
                                       for fs, name, sub in FORMATS], icon="trash")
        self.d = d

    def name_it(self, fs, name):
        self.app.push(ui.TextInput("Format", "Name for the drive", "USB", lambda label: self.confirm(fs, name, label),
                                   icon="usb"))

    def confirm(self, fs, name, label):
        d = self.d

        def go():
            as_root(self.app, "Formatting", ["format", d["path"], fs, label], done)

        def done(m):
            self.app.pop(self)
            self.app.toast(f"Formatted as {name}", 2.5)
        self.app.push(ui.Confirm("Erase this drive?", f"{d['name']}, {files.human(d['size'])}, holds: {contents(d)}.\n"
                                 "Everything on it will be gone for good.", go, yes="Erase it", icon="trash", danger=True))


# -- flashing ----------------------------------------------------------------------------------
def find_images():
    """Disk images in your folders and on open drives, newest first."""
    out, seen = [], 0
    for top in [os.path.expanduser("~")] + files.mounts():
        base = top.count("/")
        for at, dirs, names in os.walk(top, onerror=lambda e: None):
            dirs[:] = [] if at.count("/") - base >= 4 else [
                x for x in dirs if not x.startswith(".") and x not in ("node_modules", "__pycache__")]
            seen += len(names)
            for n in names:
                if IMAGE.search(n) and not n.startswith("."):
                    p = os.path.join(at, n)
                    try:
                        st = os.stat(p)
                        out.append((st.st_mtime, p, st.st_size))
                    except OSError:
                        pass
            if seen > 50000:
                break
    return [(p, size) for _, p, size in sorted(out, reverse=True)]


def image_problem(path):
    """A warning for images that will not start a computer when simply written, else None."""
    if path.lower().endswith(".iso"):
        try:
            with open(path, "rb") as f:
                head = f.read(512)
        except OSError as e:
            return files.why(e)
        if head[510:512] != b"\x55\xaa":
            return ("This ISO isn't made for USB drives (Windows ISOs are like this): it would not boot. "
                    "Use Rufus or Ventoy for it. Write it anyway?")
    return None


class Images(ui.Menu):
    def __init__(self, choose, title="Which image?"):
        super().__init__(title, [], icon="bolt")
        self.choose, self.found = choose, None

    def on_show(self):
        self.fill()
        if self.found is None:
            def look():
                res = find_images()

                def show():
                    self.found = res
                    self.fill()
                self.app.call_soon(show)
            threading.Thread(target=look, daemon=True).start()

    def fill(self):
        items = [ui.MenuItem(os.path.basename(p), (lambda p=p: self.choose(p)), "drive",
                             sub=f"{files.human(size)} · {files.pretty(os.path.dirname(p))}") for p, size in self.found or []]
        items.append(ui.MenuItem("Browse…", lambda: files.pick_file(self.app, self.choose, self.fits), "folderopen",
                                 sub="Looking for images…" if self.found is None else
                                 "Pick another .img or .iso" if items else "No .img or .iso found in your folders"))
        self.set_items(items)

    @staticmethod
    def fits(name):
        return bool(IMAGE.search(name)) or name.lower().endswith(".zip")


class Flash:
    """Image, drive, a last look, write, check, eject. Asks only for what it was not given."""

    def __init__(self, app, image=None, drive=None):
        self.app, self.image, self.drive, self.warned = app, image, drive, False
        self.depth = len(app.stack)

    def next(self):
        if not self.image:
            self.app.push(Images(self.got_image))
        elif not self.warned and image_problem(self.image):
            def anyway():
                self.warned = True
                self.next()
            self.app.push(ui.Confirm("This won't boot", image_problem(self.image), anyway, yes="Write anyway",
                                     icon="question", danger=True))
        elif not self.drive:
            self.app.push(Drives("Onto which drive?", self.got_drive))
        else:
            self.confirm()

    def got_image(self, path):
        self.image, self.warned = path, False
        self.next()

    def got_drive(self, d):
        self.drive = d
        self.confirm()
        if self.image:
            self.drive = None                   # Esc goes back to the list: ask again

    def confirm(self):
        d, image = self.drive, self.image
        if usb.holds(d, image):
            self.app.push(ui.Message("Same drive", "The image is stored on that drive. Copy it to Home first, "
                                     "or use another drive.", "info"))
            return
        name = T.ellipsize(T.font("regular", 12), os.path.basename(image), 280)
        self.app.push(ui.Confirm("Erase and write?", f"{name}\nonto {d['name']}, {files.human(d['size'])}, "
                                 f"which holds: {contents(d)}.\nEverything on the drive will be gone.",
                                 lambda: as_root(self.app, "Flashing", ["flash", os.path.abspath(image), d["path"]],
                                                 lambda m: self.finished(d, m), icon="bolt", stoppable=True),
                                 yes="Erase & write", icon="bolt", danger=True))

    def finished(self, d, m):
        while len(self.app.stack) > max(1, self.depth):
            self.app.pop()
        self.app.push(ui.Confirm("Done and checked", f"{files.human(m['bytes'])} written, read back and identical. "
                                 "Eject the drive now?", lambda: eject(self.app, d), yes="Eject", no="Not yet", icon="check"))
