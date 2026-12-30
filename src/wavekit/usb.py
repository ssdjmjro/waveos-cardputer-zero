"""USB drives: which ones are plugged in, and which disks may be erased.

Used by the Toolbox app and, as root, by wave-disk, which checks everything again itself.
Only whole USB disks that hold no part of the running system are ever offered or written.
"""
import json, os, subprocess

COLS = "NAME,PATH,TYPE,TRAN,SIZE,VENDOR,MODEL,LABEL,FSTYPE,MOUNTPOINTS,MAJ:MIN,RO"
USER_MOUNTS = ("/media/", "/mnt/", "/run/media/")


def _lsblk():
    out = subprocess.run(["lsblk", "-J", "-b", "-o", COLS], capture_output=True, text=True, timeout=20)
    if out.returncode:
        raise OSError(out.stderr.strip() or "lsblk failed")
    return json.loads(out.stdout).get("blockdevices", [])


def _below(node):
    yield node
    for ch in node.get("children") or []:
        yield from _below(ch)


def _mounts(node):
    return [m for m in node.get("mountpoints") or [] if m]


def why_not(disk):
    """The reason this disk must not be erased, or None when it may be."""
    if disk.get("type") != "disk":
        return "That is not a whole drive"
    if disk.get("tran") != "usb":
        return "That is not a USB drive"
    for n in _below(disk):
        for m in _mounts(n):
            if not (m + "/").startswith(USER_MOUNTS):
                return f"The system is using that drive ({m})"
    if disk.get("ro"):
        return "That drive is write-protected"
    if not int(disk.get("size") or 0):
        return "There is no card in that reader"
    return None


def disks(nodes=None):
    """The USB drives that may be used, as plain dicts."""
    out = []
    for d in _lsblk() if nodes is None else nodes:
        if why_not(d):
            continue
        name = " ".join(((d.get("vendor") or "").strip() + " " + (d.get("model") or "").strip()).split())
        parts = [{"path": n["path"], "label": n.get("label") or "", "fs": n.get("fstype") or "",
                  "size": int(n.get("size") or 0), "mounts": _mounts(n), "dev": n.get("maj:min")}
                 for n in _below(d) if n is not d or n.get("fstype")]
        out.append({"path": d["path"], "name": name or "USB drive", "size": int(d["size"]), "parts": parts,
                    "devs": [n.get("maj:min") for n in _below(d)]})
    return out


def find(path):
    """(drive, None), or (None, reason) when path is not a drive that may be erased."""
    for d in _lsblk():
        if d.get("path") == path:
            reason = why_not(d)
            return (None, reason) if reason else (disks([d])[0], None)
    return None, "That drive is gone"


def find_part(path):
    """The file system at path on a usable USB drive, or None."""
    for d in disks():
        for p in d["parts"]:
            if p["path"] == path:
                return p
    return None


def holds(drive, path):
    """True when the file at path is stored on this drive."""
    try:
        dev = os.stat(path).st_dev
    except OSError:
        return False
    return f"{os.major(dev)}:{os.minor(dev)}" in drive["devs"]


def signature():
    """Changes when a drive is plugged in, removed, mounted or unmounted (cheap to ask)."""
    try:
        names = tuple(sorted(n for n in os.listdir("/sys/block") if n.startswith("sd")))
        sizes = []
        for n in names:
            with open(f"/sys/block/{n}/size") as f:
                sizes.append(f.read())
        with open("/proc/mounts") as f:
            mounted = tuple(ln for ln in f if ln.startswith("/dev/sd"))
        return names, tuple(sizes), mounted
    except OSError:
        return ()
