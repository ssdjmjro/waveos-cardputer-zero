#!/usr/bin/env python3
"""Files: moving, trash, undo, zip, and selecting in the editor. .venv/bin/python tests/test_files.py"""
import io, os, shutil, sys, tarfile, tempfile, zipfile
TMP, FAR = tempfile.mkdtemp(prefix="files-test-"), tempfile.mkdtemp(prefix="files-test-", dir="/dev/shm")
os.environ["HOME"] = TMP
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from waveapps import editor, fileops as ops, files      # noqa: E402
from wavekit.keys import Key                            # noqa: E402
J = os.path.join


def tree(d):
    return {os.path.relpath(J(r, x), d): os.readlink(J(r, x)) if os.path.islink(J(r, x)) else open(J(r, x), "rb").read()
            for r, _, fs in os.walk(d) for x in fs}


def raises(kind, fn, *a):
    try:
        fn(*a)
    except kind as e:
        return e
    raise AssertionError(f"{fn.__name__} should have failed")


class App:
    """Runs pushed work at once; keeps the other screens."""
    def __init__(self): self.stack, self.msg = [], ""
    def toast(self, m, *a): self.msg = m
    def wake(self): pass
    def pop(self, s=None): self.stack.pop() if s is None else s in self.stack and self.stack.remove(s)
    def push(self, s):
        s.app = self
        if isinstance(s, files.Work):
            err = None
            try: s.fn(s.progress)
            except Exception as e: err = e
            s.done(err)
        else:
            self.stack.append(s); s.on_show()


def key(name, **k): return Key(0, name, name if len(name) == 1 else " " if name == "space" else None, **k)


assert os.stat(TMP).st_dev != os.stat(FAR).st_dev, "needs two file systems"
src = J(TMP, "src"); os.makedirs(J(src, "d/e"))
for n in ("a.txt", "b.txt", "c.txt", "d/e/deep", "d/.dot"): open(J(src, n), "w").write(n)
os.symlink("a.txt", J(src, "d/ln")); os.chmod(J(src, "a.txt"), 0o750)
whole = tree(src)

# across drives: complete, then the original goes; a stop leaves the original and no half copy
m = ops.Meter(); ops.weigh([J(src, "d")], FAR, m, True); assert m.total > 0
m.stop = True; raises(ops.Stopped, ops.move, J(src, "d"), J(FAR, "d"), m)
assert not os.path.exists(J(FAR, "d")) and tree(src) == whole
raises(FileExistsError, ops.copy, J(src, "a.txt"), J(src, "b.txt"), ops.Meter())
raises(FileExistsError, ops.move, J(src, "a.txt"), J(src, "b.txt"), ops.Meter()); assert tree(src) == whole
os.mkfifo(J(src, "pipe")); raises(OSError, ops.copy, src, J(FAR, "x"), ops.Meter()); os.remove(J(src, "pipe"))
assert os.listdir(FAR) == []

# through the screens: mark a range, M, pick a folder, Enter, Enter; then U
app = App(); f = files.Folder(src); app.push(f)
assert [i.label for i in f.items] == ["d", "a.txt", "b.txt", "c.txt"]
f.sel = 1; f.on_key(key("space")); f.sel = 3; f.on_key(key("l")); assert len(f.marked) == 3
f.on_key(key("m")); p = app.stack[-1]
assert isinstance(p, files.PickPlaces) and "d" in [i.label for i in p.items] and p.items[0].label
p.sel = [i.label for i in p.items].index("d"); p.on_key(key("enter"))
assert app.stack[-1].items[0].label == "Move here"; app.stack[-1].on_key(key("enter"))
assert app.stack == [f] and sorted(os.listdir(J(src, "d"))) == [".dot", "a.txt", "b.txt", "c.txt", "e", "ln"], app.msg
assert not f.marked and [i.label for i in f.items] == ["d"]
f.on_key(key("u")); assert tree(src) == whole, app.msg
f.sel = 0; f.transfer([J(src, "d")], "cut", FAR); assert "d/e/deep" in tree(FAR) and not os.path.exists(J(src, "d"))
f.undo(); assert tree(src) == whole and os.listdir(FAR) == []
f.transfer([J(src, "d")], "cut", J(src, "d/e")); assert "inside itself" in app.msg and tree(src) == whole
f.transfer([J(src, "a.txt")], "copy", src); assert open(J(src, "a copy.txt")).read() == "a.txt"
f.undo(); assert tree(src) == whole
f.reload(); f.on_key(key("m")); assert app.stack[-1].items[0].icon == "clock"; app.pop()       # last used first

for d, _, _ in ops.trashed(): ops.purge(d)              # the copy that was undone

# trash: no question, undo and put back; on another drive it stays on that drive
f.sel = 0; f.on_key(key("d")); assert not os.path.exists(J(src, "d")) and len(ops.trashed()) == 1
f.on_key(key("u")); assert tree(src) == whole and ops.trashed() == []
f.sel = 1; f.on_key(key("d")); open(J(src, "a.txt"), "w").write("new"); f.undo()
assert "could not" in app.msg and open(J(src, "a.txt")).read() == "new" and len(ops.trashed()) == 1     # both kept
os.remove(J(src, "a.txt")); d, was, _ = ops.trashed()[0]; ops.restore(d, was); assert tree(src) == whole
odd = J(src, "100% ü\udcff.txt"); open(odd, "w").close(); d = ops.trash(odd); assert ops.trashed()[0][1] == odd; ops.purge(d)
assert ops.trashed() == []
assert ops._trash_for(J(FAR))[0].startswith("/dev/shm/.Trash-")
for n in "ab": f.marked.add(J(src, n + ".txt"))
f.reload(); f.rename(); app.stack.pop().on_done("trip #")
assert {"trip 1.txt", "trip 2.txt"} <= set(os.listdir(src)); f.undo(); assert tree(src) == whole

# archives: round trip, and nothing can escape the folder
z = J(TMP, "z.zip"); ops.pack([J(src, "d"), J(src, "a.txt")], z, ops.Meter()); ops.unpack(z, J(TMP, "out"), ops.Meter())
got = tree(J(TMP, "out")); assert got["d/e/deep"] == b"d/e/deep" and got["a.txt"] == b"a.txt" and "d/.dot" in got
with zipfile.ZipFile(J(TMP, "bad.zip"), "w") as q: q.writestr("../../evil", "x")
ops.unpack(J(TMP, "bad.zip"), J(TMP, "o2"), ops.Meter()); assert os.path.isfile(J(TMP, "o2/evil"))
with tarfile.open(J(TMP, "bad.tar"), "w") as q: q.addfile(tarfile.TarInfo("../evil"), io.BytesIO())
assert "Unsafe" in raises(OSError, ops.unpack, J(TMP, "bad.tar"), J(TMP, "o3"), ops.Meter()).strerror
open(J(TMP, "junk.tgz"), "w").write("junk"); raises(OSError, ops.unpack, J(TMP, "junk.tgz"), J(TMP, "o3"), ops.Meter())
assert not os.path.exists(J(TMP, "o3")) and not os.path.exists(J(TMP, "evil"))
assert ops.stem("a.b.tar.gz") == "a.b" and ops.stem("x.img.xz") is None and ops.stem(".zip") is None

# editor: select, copy, cut, paste, type over, words, undo
e = editor.TextEditor(J(TMP, "n.txt"), b"one two\nthree four\nfive\n"); e.app = App()
def press(*ks):
    for k in ks:
        *mods, n = k.split("+"); e.on_key(key(n, **{x: True for x in mods}))
press("ctrl+right", "ctrl+t", "down", "ctrl+c"); assert editor.CLIP == ["two", "thre"], editor.CLIP
press("end", "ctrl+v"); assert e.lines == ["one two", "three fourtwo", "thre", "five"], e.lines
press("ctrl+z"); assert e.lines == ["one two", "three four", "five"]
press("ctrl+home", "shift+right", "shift+right", "shift+right", "X"); assert e.lines[0] == "X two" and not e.span()
press("ctrl+a", "ctrl+x"); assert e.lines == [""]; press("ctrl+v"); assert e.lines == ["X two", "three four", "five"]
press("ctrl+home", "shift+down", "backspace"); assert e.lines == ["three four", "five"]
press("ctrl+t", "right", "esc"); assert not e.span() and not e.app.stack
press("ctrl+k", "ctrl+v"); assert e.lines == ["three four", "five"], e.lines
shutil.rmtree(TMP); shutil.rmtree(FAR); shutil.rmtree(f"/dev/shm/.Trash-{os.getuid()}", ignore_errors=False) if os.path.isdir(f"/dev/shm/.Trash-{os.getuid()}") and not os.listdir(f"/dev/shm/.Trash-{os.getuid()}") else None
print("files: all checks passed")
