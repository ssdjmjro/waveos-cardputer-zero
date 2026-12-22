#!/usr/bin/env python3
"""Write the raw disk of a qcow2 (with its backing chain) to stdout, so it can be piped into
xz without a full-size raw file on disk. Uses `qemu-img map` for the layout; data clusters
must be uncompressed (true for images QEMU wrote)."""
import json, os, subprocess, sys

img = sys.argv[1]
QIMG = os.environ.get("QEMU_IMG") or "qemu-img"      # build_fw.sh passes the emulator's own
info = json.loads(subprocess.check_output([QIMG, "info", "--backing-chain", "--output=json", img]))
files = [i["filename"] for i in info]                  # depth 0 = top, 1 = its backing, ...
fds = [os.open(f, os.O_RDONLY) for f in files]
mp = json.loads(subprocess.check_output([QIMG, "map", "--output=json", img]))
out = sys.stdout.buffer
ZERO = bytes(4 << 20)
pos = 0
for e in mp:
    assert e["start"] == pos, (e, pos)
    n = e["length"]
    if e.get("compressed"):
        sys.exit("compressed clusters are not supported")
    if e["data"] and not e["zero"]:
        if "offset" not in e:              # never stream zeros in place of data
            sys.exit(f"no file offset for the data at {pos} (depth {e['depth']}): cannot stream this disk")
        fd, off, left = fds[e["depth"]], e["offset"], n
        while left:
            chunk = os.pread(fd, min(left, 4 << 20), off)
            if not chunk:
                sys.exit(f"short read in {files[e['depth']]} at {off}")
            out.write(chunk)
            off += len(chunk); left -= len(chunk)
    else:
        left = n
        while left:
            k = min(left, len(ZERO)); out.write(ZERO[:k]); left -= k
    pos += n
out.flush()
size = info[0]["virtual-size"]
if pos != size:
    sys.exit(f"map covered {pos} of {size} bytes")
