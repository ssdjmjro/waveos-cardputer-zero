#!/usr/bin/env python3
"""verify_image.py IMAGE.img.xz DISK.qcow2 QEMU_IMG TMPDIR

Checks that a streamed firmware image holds exactly what QEMU sees on the build disk
(fw/build_fw.sh runs it before it names the image; TMPDIR holds one 1 GiB window at a time).
The .img.xz is decompressed once, and each 1 GiB window of it is compared with the same
window that `qemu-img dd` reads through QEMU's own block layer (qcow2 driver plus backing
chain). That is the path every emulator boot test used, and it shares no code with
fw/qcow2_stream.py's map-and-pread copy."""
import hashlib, json, os, subprocess, sys, threading, time

img, disk, qimg, tmp = sys.argv[1:5]
MIB, WIN = 1 << 20, int(os.environ.get("WIN_MIB", 1024))   # window size (MiB)
size = json.loads(subprocess.check_output([qimg, "info", "--output=json", disk]))["virtual-size"]
assert size % MIB == 0, size
blocks = size // MIB


def qemu_window(i, n_mib, out):
    path = os.path.join(tmp, f"win{i}.raw")
    subprocess.check_call([qimg, "dd", "-f", "qcow2", "-O", "raw", f"bs={MIB}",
                           f"skip={i * WIN}", f"count={i * WIN + n_mib}", f"if={disk}", f"of={path}"])
    # (qemu-img dd counts count= from the start of the input, skipped blocks included)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(8 * MIB):
            h.update(b)
    got = os.path.getsize(path)
    os.unlink(path)
    out[i] = (h.hexdigest(), got)


xz = subprocess.Popen(["xz", "-dc", "-T0", img], stdout=subprocess.PIPE)
t0, i, done, bad, total = time.monotonic(), 0, 0, 0, 0
while done < blocks:
    n_mib = min(WIN, blocks - done)
    res = {}
    th = threading.Thread(target=qemu_window, args=(i, n_mib, res))   # QEMU side in parallel
    th.start()
    h, n = hashlib.sha256(), 0
    while n < n_mib * MIB:
        b = xz.stdout.read(min(8 * MIB, n_mib * MIB - n))
        if not b:
            break
        h.update(b)
        n += len(b)
    th.join()
    qh, qn = res[i]
    ok = (h.hexdigest() == qh and n == qn == n_mib * MIB)
    bad += not ok
    total += n
    print(f"window {i:2d}: {done:5d}-{done + n_mib:5d} MiB  {'same' if ok else 'DIFFERENT'}"
          f"  (image {n} bytes, qemu {qn} bytes)", flush=True)
    if n < n_mib * MIB:
        break
    done += n_mib
    i += 1
extra = xz.stdout.read(1)
if extra:                       # the image is longer than the disk: stop xz instead of waiting
    xz.kill()                   # for it (it would block on the full pipe for good)
xz.stdout.close()
rc = xz.wait()
print(f"image: {total} bytes, disk: {size} bytes, trailing data: {'yes' if extra else 'no'}, xz exit {rc}, "
      f"{time.monotonic() - t0:.0f} s")
if bad or extra or rc or total != size:
    sys.exit("IMAGE DOES NOT MATCH THE BUILD DISK")
print("IMAGE MATCHES THE BUILD DISK")
