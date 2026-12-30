"""What Files does to files: copy and move with progress and a way to stop, a trash, undo, zip.

Nothing here overwrites: a taken name gets "copy" added. A move to another drive removes the
original only after its copy is complete, and stopping removes just the unfinished copy.
"""
import errno, json, os, shutil, stat, tarfile, time, urllib.parse, zipfile

HOME_TRASH = os.path.expanduser("~/.local/share/Trash")
UNDO = os.path.expanduser("~/.local/state/waveos/files-undo.json")
CHUNK = 1 << 20
TARS = (".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz", ".tbz2")


class Stopped(Exception):
    pass


class Meter:
    """How far a job is, shared with the screen that shows it."""

    def __init__(self):
        self.total = self.done = 0
        self.name, self.stop = "", False

    def step(self, n=0):
        self.done += n
        if self.stop:
            raise Stopped()


def remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _copy(src, dst, m, far):
    m.step()
    st = os.lstat(src)
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(src), dst)
    elif stat.S_ISDIR(st.st_mode):
        os.mkdir(dst)
        for name in os.listdir(src):
            _copy(os.path.join(src, name), os.path.join(dst, name), m, far)
    elif stat.S_ISREG(st.st_mode):
        m.name = os.path.basename(src)
        with open(src, "rb") as a, open(dst, "xb") as b:
            since = 0
            while chunk := a.read(CHUNK):
                b.write(chunk)
                since += len(chunk)
                if far and since >= 8 * CHUNK:       # a USB drive: show its speed, not the memory's
                    b.flush()
                    os.fdatasync(b.fileno())
                    since = 0
                m.step(len(chunk))
            if far:
                b.flush()
                os.fsync(b.fileno())
    else:
        raise OSError(errno.EINVAL, f"{os.path.basename(src)} is not a normal file")
    if not stat.S_ISLNK(st.st_mode):
        try:
            shutil.copystat(src, dst)
        except OSError:                              # USB file systems keep no owners or modes
            pass


def copy(src, dst, m):
    """dst must not exist; a copy that fails or is stopped leaves nothing behind."""
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "exists", dst)
    try:
        _copy(src, dst, m, os.lstat(src).st_dev != os.stat(os.path.dirname(dst)).st_dev)
    except BaseException:
        if os.path.lexists(dst):
            remove(dst)
        raise


def move(src, dst, m):
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "exists", dst)
    m.step()
    try:
        os.rename(src, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        copy(src, dst, m)
        remove(src)


def weigh(paths, dest, m, moving):
    """Adds up the bytes to copy; says so before starting when they do not fit."""
    from waveapps.files import human, tree_size
    dev = os.stat(dest).st_dev
    for p in paths:
        st = os.lstat(p)
        if moving and st.st_dev == dev:
            continue                                 # just changes folder
        m.total += tree_size(p)[0] if stat.S_ISDIR(st.st_mode) else st.st_size
    free = shutil.disk_usage(dest).free
    if m.total > free:
        raise OSError(errno.ENOSPC, f"Needs {human(m.total)}, only {human(free)} free there")


# -- trash (the freedesktop layout, so a desktop's file manager shows the same one) ------------
def _trash_for(path):
    dev = os.lstat(path).st_dev
    os.makedirs(HOME_TRASH, mode=0o700, exist_ok=True)
    if os.stat(HOME_TRASH).st_dev == dev:
        return HOME_TRASH, None
    top = os.path.dirname(os.path.abspath(path))
    while not os.path.ismount(top):
        top = os.path.dirname(top)
    return os.path.join(top, f".Trash-{os.getuid()}"), top


def in_trash(path):
    p = os.path.abspath(path) + "/"
    return p.startswith(HOME_TRASH + "/") or f"/.Trash-{os.getuid()}/" in p


def trash(path):
    """-> where it is now. Raises OSError when that drive can't hold a trash."""
    path = os.path.abspath(path)
    base, top = _trash_for(path)
    for sub in ("files", "info"):
        os.makedirs(os.path.join(base, sub), mode=0o700, exist_ok=True)
    name, n = os.path.basename(path), 1
    while True:
        new = name if n == 1 else f"{n} {name}"
        info, dst = os.path.join(base, "info", new + ".trashinfo"), os.path.join(base, "files", new)
        n += 1
        if os.path.lexists(dst):
            continue
        try:
            f = open(info, "x")
            break
        except FileExistsError:
            continue
    with f:
        f.write("[Trash Info]\nPath=" + urllib.parse.quote(os.path.relpath(path, top) if top else path,
                errors="surrogateescape") + time.strftime("\nDeletionDate=%Y-%m-%dT%H:%M:%S\n"))
    try:
        os.rename(path, dst)
    except OSError:
        os.remove(info)
        raise
    return dst


def _info(dst):
    return os.path.join(os.path.dirname(os.path.dirname(dst)), "info", os.path.basename(dst) + ".trashinfo")


def trashed(mounts=()):
    """[(where it is now, where it was, when)], newest first"""
    out = []
    for base, top in [(HOME_TRASH, "/")] + [(os.path.join(m, f".Trash-{os.getuid()}"), m) for m in mounts]:
        try:
            names = os.listdir(os.path.join(base, "files"))
        except OSError:
            continue
        for n in names:
            dst = os.path.join(base, "files", n)
            was, when = os.path.join(top, n), ""
            try:
                with open(_info(dst)) as f:
                    for ln in f:
                        if ln.startswith("Path="):
                            was = os.path.join(top, urllib.parse.unquote(ln[5:].strip(), errors="surrogateescape"))
                        elif ln.startswith("DeletionDate="):
                            when = ln[13:].strip()
            except OSError:
                pass
            out.append((dst, was, when))
    return sorted(out, key=lambda r: r[2], reverse=True)


def restore(dst, was):
    if os.path.lexists(was):
        raise FileExistsError(errno.EEXIST, "exists", was)
    os.makedirs(os.path.dirname(was), exist_ok=True)
    os.rename(dst, was)
    if os.path.exists(_info(dst)):
        os.remove(_info(dst))


def purge(dst):
    remove(dst)
    if os.path.exists(_info(dst)):
        os.remove(_info(dst))


# -- undo ---------------------------------------------------------------------------------------
def _undos():
    try:
        with open(UNDO) as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def _save_undos(rows):
    try:
        os.makedirs(os.path.dirname(UNDO), exist_ok=True)
        with open(UNDO + ".tmp", "w") as f:
            json.dump(rows[-20:], f)
        os.replace(UNDO + ".tmp", UNDO)
    except OSError:
        pass


def note(op, pairs):
    """op: move, copy or trash; pairs: [(path before, path after)]"""
    if pairs:
        _save_undos(_undos() + [{"op": op, "pairs": pairs}])


def last_undo():
    rows = _undos()
    return rows[-1] if rows else None


def undo(m):
    """Takes back the last step. -> (op, files put back, files that could not be)"""
    rows = _undos()
    if not rows:
        return None
    rec, back, left = rows.pop(), 0, []
    pairs = list(rec["pairs"])
    try:
        while pairs:
            old, new = pairs[-1]
            m.step()
            m.name = os.path.basename(old)
            try:
                if rec["op"] == "copy":
                    trash(new)
                elif rec["op"] == "trash":
                    restore(new, old)
                else:
                    move(new, old, m)
                back += 1
            except OSError:
                left.append((old, new))
            pairs.pop()
    finally:                                         # stopped half-way: the rest can still be undone
        _save_undos(rows + ([dict(rec, pairs=pairs)] if pairs else []))
    return rec["op"], back, len(left)


# -- archives -----------------------------------------------------------------------------------
def stem(name):
    """The name without its archive ending, or None when it is not one that can be unpacked."""
    low = name.lower()
    for e in sorted(TARS + (".zip",), key=len, reverse=True):
        if low.endswith(e) and len(name) > len(e):
            return name[:-len(e)]
    return None


def unpack(path, dest, m):
    """Into the new folder dest. Files can't land outside it, whatever the archive says."""
    os.mkdir(dest)
    try:
        free = shutil.disk_usage(dest).free
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                items = z.infolist()
                m.total = sum(i.file_size for i in items)
                if m.total > free:
                    raise OSError(errno.ENOSPC, "Not enough space to unpack it")
                if any(i.flag_bits & 1 for i in items):
                    raise OSError(errno.EACCES, "It has a password: use unzip in Terminal")
                for i in items:
                    m.name = os.path.basename(i.filename.rstrip("/"))
                    z.extract(i, dest)
                    m.step(i.file_size)
        else:
            with tarfile.open(path) as t:
                for i in t:
                    m.name = os.path.basename(i.name)
                    t.extract(i, dest, filter="data")
                    m.step()
    except BaseException as e:
        shutil.rmtree(dest, ignore_errors=True)
        if isinstance(e, tarfile.FilterError):
            raise OSError(errno.EPERM, "Unsafe archive: it tries to write outside its folder")
        if isinstance(e, (zipfile.BadZipFile, tarfile.TarError, EOFError)) or type(e).__name__ in ("LZMAError", "error"):
            raise OSError(errno.EINVAL, "The archive is damaged")
        raise


def pack(paths, dest, m):
    """paths into the new zip file dest"""
    from waveapps.files import tree_size
    m.total = sum(tree_size(p)[0] if os.path.isdir(p) else os.path.getsize(p) for p in paths)
    try:
        with zipfile.ZipFile(dest, "x", zipfile.ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as z:
            def add(p, name):
                m.name = os.path.basename(p)
                if os.path.isdir(p):
                    if os.path.islink(p):
                        return                       # may lead anywhere, even back up here
                    z.write(p, name + "/")
                    for n in sorted(os.listdir(p)):
                        add(os.path.join(p, n), f"{name}/{n}")
                elif os.path.isfile(p):
                    with open(p, "rb") as a, z.open(zipfile.ZipInfo.from_file(p, name, strict_timestamps=False), "w",
                                                    force_zip64=True) as b:
                        while chunk := a.read(CHUNK):
                            b.write(chunk)
                            m.step(len(chunk))
            for p in paths:
                add(p, os.path.basename(p))
    except FileExistsError:
        raise
    except BaseException:
        if os.path.exists(dest):
            os.remove(dest)
        raise
