#!/usr/bin/env python3
"""Checks for Toolbox that need no device: python3 tests/test_toolbox.py"""
import os, sys, tempfile
TMP = tempfile.mkdtemp(prefix="toolbox-test-")
os.environ["HOME"] = TMP
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from waveapps import editor, organize, toolbox        # noqa: E402
from wavekit import usb                               # noqa: E402

# editor: an unedited file comes back byte for byte
for raw in (b"", b"a", b"a\n", b"\n", b"\n\n", b"a\r\nb\r\n", b"a\r\nb", b"a\r\nb\n", b"\tx:\n\t\ty\n", b"caf\xe9 \xff\n",
            "naïve → ✓\n".encode(), b"a\n\n\n", b"\r\n"):
    assert editor.join(*editor.split(raw)) == raw, raw
    for ln in editor.split(raw)[0]:
        for prose in (True, False):
            assert sum(len(t) for t, _ in editor.paint(ln, prose)) == len(ln)
for ln in ('key = "v" # note', "[section]", "url: http://x/y", "\tif x; then", "# all", "a=1;b", "'open"):
    assert sum(len(t) for t, _ in editor.paint(ln, False)) == len(ln), ln


class App:
    msg, stack = "", []
    def toast(self, m, *a): self.msg = m
    def push(self, s): self.pushed = s
    def pop(self, *a): pass


def ed(path):
    e = editor.TextEditor(path, open(path, "rb").read())
    e.app = App()
    return e


f = os.path.join(TMP, "run.sh")
open(f, "wb").write(b"one\r\ntwo\r\n"); os.chmod(f, 0o750)
link = os.path.join(TMP, "link"); os.symlink(f, link)
e = ed(link)
e.insert("X"); e.newline(); assert e.save()
assert open(f, "rb").read() == b"X\r\none\r\ntwo\r\n" and os.path.islink(link) and os.stat(f).st_mode & 0o777 == 0o750
for keys in (2, 3):                                  # cut the last two lines, then all three; paste them back
    e.cy = 3 - keys
    for _ in range(keys): e.cut_line(); e.follow()
    e.paste(); e.follow()
    assert e.lines == ["X", "one", "two"], e.lines
open(f, "ab").write(b"other\n"); e.insert("y")
assert not e.save() and "Changed" in e.app.pushed.title and b"other" in open(f, "rb").read()
m = os.path.join(TMP, "Makefile"); open(m, "wb").write(b"a:\n\tb\n")
e = ed(m); e.cy, e.cx = 1, 2; e.newline(); e.insert("c"); assert e.lines == ["a:", "\tb", "\tc"], e.lines
e.cx = 1; e.backspace(); assert e.lines[2] == "c"
for _ in range(9): e.undo_once()
assert e.lines == ["a:", "\tb"]

# organize: sorts, never overwrites, and undo restores everything
d = os.path.join(TMP, "mess"); os.mkdir(d); os.mkdir(d + "/Pictures"); os.mkdir(d + "/keepdir")
for n in ("a.JPG", "b.pdf", "Other", "x.img.xz", "song.mp3", ".hidden", "half.part", "noext", "Pictures/a.JPG"):
    open(f"{d}/{n}", "w").write(n)
os.symlink("b.pdf", d + "/ln")
tree = lambda: {os.path.relpath(os.path.join(r, x), d): (os.path.islink(os.path.join(r, x)) or open(os.path.join(r, x)).read())
                for r, _, fs in os.walk(d) for x in fs}
before, dirs = tree(), sorted(os.listdir(d))
g = organize.plan(d, "type")
assert g == {"Disk images": ["x.img.xz"], "Documents": ["b.pdf"], "Music": ["song.mp3"], "Other": ["noext", "Other"],
             "Pictures": ["a.JPG"]}, g
assert organize.sort_folder(d, g) == 6
after = tree()
assert after["Pictures/a copy.JPG"] == "a.JPG" and after["Pictures/a.JPG"] == "Pictures/a.JPG"
assert sorted(map(str, after.values())) == sorted(map(str, before.values()))
assert organize.undo() == (6, 0) and tree() == before and sorted(os.listdir(d)) == dirs, tree()
assert organize.last() is None and organize.undo() == (0, 0)
for bad in ("/", "/etc", "/home", TMP + "/.config", os.path.dirname(TMP)):
    assert organize.refuse(bad), bad
assert not organize.refuse(d) and not organize.refuse(TMP)

# drives: only a whole USB disk with no system folder on it is ever offered
def node(**k): return dict({"type": "disk", "tran": "usb", "size": 8 << 30, "path": "/dev/sdx", "mountpoints": [None],
                            "ro": False, "maj:min": "8:0"}, **k)
def kid(*m, **k): return dict({"type": "part", "path": "/dev/sdx1", "size": 1, "fstype": "vfat", "label": "A",
                               "mountpoints": list(m), "maj:min": "8:1"}, **k)
good = [node(), node(children=[kid()]), node(children=[kid("/media/pi/A")]), node(children=[kid("/mnt/x", "/media/y")])]
bad = [node(tran="nvme"), node(tran=None), node(tran="mmc"), node(type="part"), node(ro=True), node(size=0),
       node(mountpoints=["/"]), node(children=[kid("/")]), node(children=[kid("/boot/firmware")]),
       node(children=[kid("[SWAP]")]), node(children=[kid("/media/pi/A", "/home")]), node(children=[kid("/mediaX")]),
       node(children=[kid(children=[kid("/var")])])]
assert len(usb.disks(good)) == 4 and usb.disks(bad) == []

# commands: every one parses, and typed text cannot break out of its quotes
import re, shlex, subprocess
for t, c, _ in toolbox.COMMANDS:
    done = "".join(a if b is None else shlex.quote("it's; $(reboot) &") for a, b in toolbox.blanks(c))
    assert subprocess.run(["bash", "-n", "-c", done]).returncode == 0, c
    assert "{file" not in done
assert '{printf "%.1f C\\n", $1/1000}' in "".join(a for a, b in toolbox.blanks([c for t, c, _ in toolbox.COMMANDS if "hot" in t][0]))
import shutil; shutil.rmtree(TMP)
print("toolbox: all checks passed")
