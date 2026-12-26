"""Framebuffer output for the CardputerZero LCD (320x170), 16 or 32 bits per pixel.

Picks the panel the same way APPLaunch does: /dev/fb_lcd, then an ST7789 entry in
/proc/fb, then /dev/fb0. WAVE_FB overrides it; WAVE_PNG=path renders to a PNG instead
(development on a PC).
"""
import fcntl, mmap, os, struct, time

from PIL import Image, ImageChops

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
W, H = 320, 170


def find_fb():
    p = os.environ.get("WAVE_FB")
    if p:
        return p
    if os.path.exists("/dev/fb_lcd"):
        return "/dev/fb_lcd"
    try:
        with open("/proc/fb") as f:
            for line in f:
                num, name = line.split(None, 1)
                if "st7789" in name.lower():
                    return f"/dev/fb{num}"
    except OSError:
        pass
    return "/dev/fb0"


_opaque_cache = {}


def _opaque(w, h):
    m = _opaque_cache.get((w, h))
    if m is None:
        m = _opaque_cache[(w, h)] = Image.new("L", (w, h), 255)
    return m


# RGB565, little endian: low byte = GGGBBBBB (green bits 2-4, blue bits 3-7), high byte =
# RRRRRGGG (red bits 3-7, green bits 5-7). Built from per-channel lookup tables in Pillow's
# C code: within a fraction of a millisecond of numpy per frame, and apps start ~0.3 s
# sooner (~10 MB smaller) without importing numpy.
_HI_RED = [v & 0xF8 for v in range(256)]
_HI_GREEN = [v >> 5 for v in range(256)]
_LO_GREEN = [((v >> 2) & 0x07) << 5 for v in range(256)]
_LO_BLUE = [v >> 3 for v in range(256)]


def _lut(band, table):
    # Image.point() rounds all 256 table entries in Python on every call (a few ms per frame
    # on the device for four tables); the C call underneath takes the int table as it is
    try:
        return band._new(band.im.point(table, None))
    except Exception:
        return band.point(table)


def rgb565(img, red_high=True):
    """Pillow RGB image -> RGB565 little-endian bytes (BGR565 when red_high is False)."""
    r, g, b = img.split()
    if not red_high:
        r, b = b, r
    hi = ImageChops.add(_lut(r, _HI_RED), _lut(g, _HI_GREEN))     # bits never overlap: add == or
    lo = ImageChops.add(_lut(g, _LO_GREEN), _lut(b, _LO_BLUE))
    return Image.merge("LA", (lo, hi)).tobytes()


class Framebuffer:
    def __init__(self, path=None):
        self.path = path or find_fb()
        self.fd = os.open(self.path, os.O_RDWR)
        v = fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, bytes(160))
        self.xres, self.yres, _, _, _, _, self.bpp = struct.unpack_from("7I", v)
        self.red_off = struct.unpack_from("I", v, 32)[0]
        f = fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, bytes(80))
        self.stride = struct.unpack_from("I", f, 48)[0] or self.xres * self.bpp // 8
        self.size = self.stride * self.yres
        self.mem = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self.w, self.h = min(self.xres, W), min(self.yres, H)
        self.rb = self.w * (2 if self.bpp == 16 else 4)       # bytes of one row we draw
        self._last, self._full_at = None, 0.0

    def _convert(self, img, y0, y1):
        part = img if (y0, y1) == (0, img.height) and img.width == self.w else img.crop((0, y0, self.w, y1))
        if part.mode != "RGB":
            part = part.convert("RGB")
        if self.bpp == 16:
            return rgb565(part, red_high=self.red_off != 0)
        r, g, b = part.split()
        x = _opaque(part.width, part.height)
        # XRGB8888 little endian = B G R X in memory (red_off 16), else R G B X
        bands = (b, g, r, x) if self.red_off == 16 else (r, g, b, x)
        return Image.merge("RGBA", bands).tobytes()

    def present(self, img, y0=0, y1=None):
        y1 = self.h if y1 is None else min(y1, self.h)
        if y1 <= y0:
            return
        if img.mode != "RGB":
            img = img.convert("RGB")
        # only convert and write the band of rows that changed since the last frame: the
        # pixel format conversion and the panel writes (SPI on the device) are the expensive
        # part. The changed band is found in C (difference + bbox), so a keystroke that
        # touches one text row costs a few rows of work instead of the whole screen.
        now = time.monotonic()
        last = self._last
        if now - self._full_at > 2.0:            # repaint everything now and then,
            last = None                          # in case something else drew on the panel
        if last is not None:
            if (y0, y1) == (0, self.h) and img.size == last.size:
                box = ImageChops.difference(img, last).getbbox()       # no copies for a whole frame
            else:
                box = ImageChops.difference(img.crop((0, y0, self.w, y1)), last.crop((0, y0, self.w, y1))).getbbox()
            if box is None:
                return
            y0, y1 = y0 + box[1], y0 + box[3]
            last.paste(img.crop((0, y0, self.w, y1)), (0, y0))
        elif y0 == 0 and y1 == self.h:
            self._last = img.crop((0, 0, self.w, self.h))   # a copy: callers reuse their image
            self._full_at = now
        else:
            self._last = None
        data = memoryview(self._convert(img, y0, y1))
        rb = self.rb
        if rb == self.stride:
            self.mem[y0 * self.stride:y1 * self.stride] = data
        else:
            for i in range(y1 - y0):
                o = (y0 + i) * self.stride
                self.mem[o:o + rb] = data[i * rb:(i + 1) * rb]
        # the panel's fbdev (DRM mipi-dbi on the device, virtio-gpu in the emulator) batches
        # mmap writes with deferred I/O and pushes them only every 50 ms; fsync pushes this
        # frame now, so animations run at full rate
        try:
            os.fsync(self.fd)
        except OSError:
            pass

    def close(self):
        try:
            self.mem.close(); os.close(self.fd)
        except Exception:
            pass


class PngDisplay:
    """Development stand-in: every present() writes the frame to a PNG."""
    def __init__(self, path):
        self.path, self.w, self.h, self.n = path, W, H, 0

    def present(self, img, y0=0, y1=None):
        self.n += 1
        img.save(self.path)

    def close(self):
        pass


def open_display():
    p = os.environ.get("WAVE_PNG")
    return PngDisplay(p) if p else Framebuffer()
