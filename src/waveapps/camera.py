"""WAVE Camera: a fast live viewfinder and a real camera for the CardputerZero.

Photo: up to the sensor's full resolution (8 MP on the IMX219), self-timer, burst, 4:3 / 16:9 /
1:1. Video: H.264 MP4 with sound. Time-lapse: frames at an interval, turned into an MP4 at the
end. QR: reads QR codes and barcodes, joins Wi-Fi from a Wi-Fi QR code. Manual exposure,
ISO, shutter, white balance and looks (vivid, mono, noir, soft), digital zoom, grid,
histogram. Photos: a gallery with zoom, info, delete, video playback, and sending photos and
videos to your phone over Wi-Fi.

Viewfinder keys: Enter/Space shoot · ◀ ▶ mode · ▲ ▼ zoom · Tab settings · P photos · H help.
On the device the arrows are Fn+Z/C/F/X; in the viewfinder plain z/c/f/x work too.
"""
import fcntl, glob, html, io, json, math, mmap, os, queue, re, shutil, struct, subprocess, threading, time, wave
import urllib.parse
from datetime import datetime

os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")      # libcamera talks a lot on stderr

from PIL import Image, ImageDraw, ImageOps

from wavekit import ui, sysinfo
from wavekit import theme as T
from wavekit.display import W, H

HOME = os.path.expanduser("~")
PHOTOS = os.path.join(HOME, "Pictures", "Camera")
VIDEOS = os.path.join(HOME, "Videos", "Camera")
CACHE = os.path.join(HOME, ".cache", "waveos", "camera")
PREFS_FILE = os.path.join(HOME, ".config", "waveos", "camera.json")

MODES = ("lapse", "photo", "video", "qr")
MODE_NAME = {"lapse": "TIME-LAPSE", "photo": "PHOTO", "video": "VIDEO", "qr": "QR CODE"}
ASPECTS = {"4:3": (4, 3), "16:9": (16, 9), "1:1": (1, 1)}
PHOTO_RES = {"max": 1.0, "medium": 0.5, "small": 0.32}         # of the sensor's width
VIDEO_SIZES = {"1080p": (1920, 1080), "720p": (1280, 720), "480p": (848, 480)}
VIDEO_BITRATE = {"1080p": 10_000_000, "720p": 6_000_000, "480p": 3_000_000}
EV_STEPS = [x / 2 for x in range(-6, 7)]
ISO_STEPS = [0, 100, 200, 400, 800, 1600]
SHUTTER_STEPS = [0, 1 / 2000, 1 / 1000, 1 / 500, 1 / 250, 1 / 125, 1 / 60, 1 / 30, 1 / 15, 1 / 8, 1 / 4,
                 1 / 2, 1, 2, 4]
WB = {"auto": "Auto", "daylight": "Daylight", "cloudy": "Cloudy", "tungsten": "Tungsten",
      "fluorescent": "Fluorescent", "indoor": "Indoor"}
LOOKS = {"natural": (1.0, 1.0, 1.0), "vivid": (1.45, 1.12, 1.25), "mono": (0.0, 1.05, 1.0),
         "noir": (0.0, 1.55, 1.3), "soft": (0.85, 0.88, 0.5)}     # saturation, contrast, sharpness
DEFAULTS = {"mode": "photo", "aspect": "4:3", "res": "max", "quality": 92, "vres": "720p", "mic": True,
            "click": True, "timer": 0, "burst": 1, "ev": 0.0, "wb": "auto", "iso": 0, "shutter": 0,
            "look": "natural", "grid": True, "hist": False, "info": False, "rotate": 0, "mirror": False,
            "interval": 5, "lapse_video": True}
PHOTO_EXT = (".jpg", ".jpeg", ".png")
VIDEO_EXT = (".mp4", ".mkv", ".mov")
VF_KEYS = {"f": "up", "x": "down", "z": "left", "c": "right"}   # the Fn arrows without Fn


# ---------------------------------------------------------------- the timing log
class Perf:
    """Where the time goes, for slow-start and lag reports: ~/.cache/waveos/camera/perf.txt.
    The start-up steps (seconds since the process started), then every 2 s the camera and
    screen frame rates, the longest gap between screen updates, draw time, this app's memory,
    free memory, swap-ins and CPU use. Overwritten each run; costs well under 1 % CPU."""

    def __init__(self):
        self.lines, self.steps = [], []
        self.t_start = time.monotonic() - self._age()
        self.cam_n = self.shown_n = 0
        self.max_gap = self.draw_max = self.draw_sum = 0.0
        self.draws = 0
        self.last_shown = None
        self.t_win = time.monotonic()
        self.vm0 = self._vmstat()
        self.cpu0 = self._cpu()
        self.done_steps = set()

    @staticmethod
    def _age():
        try:
            with open("/proc/self/stat") as f:
                start = int(f.read().rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK")
            with open("/proc/uptime") as f:
                return max(0.0, float(f.read().split()[0]) - start)
        except (OSError, ValueError, IndexError):
            return 0.0

    @staticmethod
    def _vmstat():
        out = {}
        try:
            with open("/proc/vmstat") as f:
                for line in f:
                    k, v = line.split()
                    if k in ("pswpin", "pswpout", "pgmajfault"):
                        out[k] = int(v)
        except (OSError, ValueError):
            pass
        return out

    @staticmethod
    def _cpu():
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
            with open("/proc/self/stat") as f:
                me = f.read().rsplit(")", 1)[1].split()
            return sum(v), v[3] + v[4], int(me[11]) + int(me[12])     # total, idle+iowait, this app
        except (OSError, ValueError, IndexError):
            return 0, 0, 0

    @staticmethod
    def _mem():
        m = {}
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":")
                    if k in ("MemAvailable", "SwapTotal", "SwapFree", "CmaFree"):
                        m[k] = int(v.split()[0]) // 1024
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith(("VmRSS", "VmSwap")):
                        m[line.split(":")[0]] = int(line.split()[1]) // 1024
        except (OSError, ValueError):
            pass
        return m

    def step(self, name, once=True):
        if once and name in self.done_steps:
            return
        self.done_steps.add(name)
        self.steps.append(f"{time.monotonic() - self.t_start:7.2f} s  {name}")
        self.write()

    def frame(self):                 # a camera frame arrived (worker thread)
        self.cam_n += 1

    def shown(self, draw_s):         # a frame went to the screen (UI thread)
        now = time.monotonic()
        if self.last_shown is not None:
            self.max_gap = max(self.max_gap, now - self.last_shown)
        self.last_shown = now
        self.shown_n += 1
        self.draws += 1
        self.draw_sum += draw_s
        self.draw_max = max(self.draw_max, draw_s)
        if now - self.t_win >= 2.0:
            self.window(now)

    def window(self, now):
        dt = now - self.t_win
        vm, cpu, m = self._vmstat(), self._cpu(), self._mem()
        sw = (vm.get("pswpin", 0) - self.vm0.get("pswpin", 0)) / dt
        mf = (vm.get("pgmajfault", 0) - self.vm0.get("pgmajfault", 0)) / dt
        tot = cpu[0] - self.cpu0[0] or 1
        busy = 100 * (1 - (cpu[1] - self.cpu0[1]) / tot)
        mine = 100 * (cpu[2] - self.cpu0[2]) / (tot / (os.cpu_count() or 1))
        self.lines.append(
            f"{now - self.t_start:7.1f} s  camera {self.cam_n / dt:4.1f} fps  screen {self.shown_n / dt:4.1f} fps  "
            f"worst gap {self.max_gap * 1000:4.0f} ms  draw {1000 * self.draw_sum / max(1, self.draws):3.0f}/"
            f"{1000 * self.draw_max:3.0f} ms  app {m.get('VmRSS', 0)} MB (+{m.get('VmSwap', 0)} swapped)  "
            f"free {m.get('MemAvailable', 0)} MB  swap used {m.get('SwapTotal', 0) - m.get('SwapFree', 0)} MB  "
            f"swap-ins {sw:4.0f}/s  disk faults {mf:4.0f}/s  CPU all {busy:3.0f} %  app {mine:3.0f} % of a core")
        self.lines = self.lines[-150:]
        self.cam_n = self.shown_n = self.draws = 0
        self.max_gap = self.draw_max = self.draw_sum = 0.0
        self.t_win, self.vm0, self.cpu0 = now, vm, cpu
        self.write()

    def write(self):
        try:
            os.makedirs(CACHE, exist_ok=True)
            with open(os.path.join(CACHE, "perf.txt.tmp"), "w") as f:
                f.write(f"WAVE Camera timing, {datetime.now():%Y-%m-%d %H:%M:%S}\n\nstart-up:\n")
                f.write("\n".join(self.steps) + "\n\nevery 2 s:\n" + "\n".join(self.lines) + "\n")
                f.write("\ntop processes (CPU %, memory MB) at the last write:\n" + self._top() + "\n")
            os.replace(os.path.join(CACHE, "perf.txt.tmp"), os.path.join(CACHE, "perf.txt"))
        except OSError:
            pass

    def _top(self):
        if time.monotonic() - getattr(self, "_top_t", 0) < 10:
            return getattr(self, "_top_s", "")
        self._top_t = time.monotonic()
        try:
            self._top_s = subprocess.run(["ps", "-eo", "pcpu,rss,comm", "--sort=-pcpu"], capture_output=True,
                                         text=True, timeout=3).stdout.splitlines()[:12]
            self._top_s = "\n".join(f"{ln.split()[0]:>6} {int(ln.split()[1]) // 1024:5}  {ln.split(None, 2)[2]}"
                                    if i else ln for i, ln in enumerate(self._top_s))
        except Exception:
            self._top_s = ""
        return self._top_s


PERF = Perf()
PERF.step("Python and the app's code loaded")


# ---------------------------------------------------------------- small helpers
def load_prefs():
    p = dict(DEFAULTS)
    try:
        with open(PREFS_FILE) as f:
            saved = json.load(f)
        for k, v in saved.items():
            if k in DEFAULTS and type(v) is type(DEFAULTS[k]) or (k in DEFAULTS and isinstance(DEFAULTS[k], float)
                                                                    and isinstance(v, (int, float))):
                p[k] = v
    except (OSError, ValueError, AttributeError):
        pass
    if p["mode"] not in MODES:
        p["mode"] = "photo"
    return p


def save_prefs(p):
    try:
        os.makedirs(os.path.dirname(PREFS_FILE), exist_ok=True)
        tmp = PREFS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(p, f, indent=1)
        os.replace(tmp, PREFS_FILE)
    except OSError:
        pass


def fit_size(size, box):
    w, h = size
    bw, bh = box
    s = min(bw / w, bh / h)
    return max(1, int(round(w * s))), max(1, int(round(h * s)))


def preview_size(aspect, width):
    a, b = aspect
    if a >= b:
        return width, (width * b // a) // 2 * 2
    return (width * a // b) // 2 * 2, width


def crop_rect(rect, zoom, aspect):
    """The part of `rect` (x, y, w, h) seen at `zoom` with the frame shape `aspect`."""
    x, y, w, h = rect
    ar = aspect[0] / aspect[1]
    tw, th = (w, w / ar) if ar > w / h else (h * ar, h)
    tw, th = tw / zoom, th / zoom
    cx, cy = x + w / 2, y + h / 2
    return int(cx - tw / 2), int(cy - th / 2), int(tw), int(th)


def soft_crop(img, zoom, aspect):
    """crop_rect on an image (cameras without a hardware crop)."""
    x, y, w, h = crop_rect((0, 0, img.width, img.height), zoom, aspect)
    if (x, y, w, h) == (0, 0, img.width, img.height):
        return img
    return img.crop((x, y, x + w, y + h))


def fmt_ev(v):
    return "±0" if not v else f"{v:+.1f}".replace(".0", "")


def fmt_shutter(s):
    if not s:
        return "Auto"
    return f"1/{round(1 / s)}" if s < 1 else f"{s:g} s"


def fmt_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def fmt_time(s):
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def stamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def unique(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    for i in range(2, 1000):
        p = f"{base}_{i}{ext}"
        if not os.path.exists(p):
            return p
    return path


def free_bytes(path):
    try:
        os.makedirs(path, exist_ok=True)
        return shutil.disk_usage(path).free
    except OSError:
        return 0


# EXIF orientation that shows an image the way the preview shows it. The sensor image is
# first mirrored (if asked) and then turned clockwise by `rotate`; the table is worked out
# once by trying every EXIF value on a tiny asymmetric image.
_ORIENT = {}


def _probe():
    im = Image.new("L", (3, 2))
    im.putdata([1, 2, 3, 4, 5, 6])
    return im


def exif_orientation(rotate, mirror):
    if not _ORIENT:
        for code in range(1, 9):
            im = _probe()
            im.getexif()[0x0112] = code
            out = ImageOps.exif_transpose(im)
            _ORIENT[code] = (tuple(out.getdata()), out.size)
    t = orient(_probe(), rotate, mirror)
    want = (tuple(t.getdata()), t.size)
    for code in range(1, 9):
        if _ORIENT[code] == want:
            return code
    return 1


def orient(img, rotate, mirror):
    if mirror:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    if rotate == 90:
        img = img.transpose(Image.ROTATE_270)          # PIL turns counter-clockwise
    elif rotate == 180:
        img = img.transpose(Image.ROTATE_180)
    elif rotate == 270:
        img = img.transpose(Image.ROTATE_90)
    return img


def exif_bytes(md, orientation, size, when):
    from PIL.TiffImagePlugin import IFDRational
    ex = Image.Exif()
    ex[0x010F] = "M5Stack"
    ex[0x0110] = "CardputerZero"
    ex[0x0131] = "WAVE Camera"
    ex[0x0132] = when.strftime("%Y:%m:%d %H:%M:%S")
    if orientation != 1:
        ex[0x0112] = orientation
    sub = ex.get_ifd(0x8769)
    et = md.get("ExposureTime")
    if et:
        sub[0x829A] = IFDRational(1, max(1, round(1e6 / et))) if et < 1e6 else IFDRational(round(et / 1e5), 10)
    gain = (md.get("AnalogueGain") or 0) * (md.get("DigitalGain") or 1)
    if gain:
        sub[0x8827] = int(round(gain * 100))
    sub[0x9003] = sub[0x9004] = when.strftime("%Y:%m:%d %H:%M:%S")
    sub[0xA002], sub[0xA003] = size
    return ex.tobytes()


def with_exif(jpeg, exif):
    if jpeg[:2] != b"\xff\xd8" or not exif.startswith(b"Exif\x00\x00") or len(exif) > 65000:
        return jpeg
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]


def encode_jpeg(shot, quality):
    """A captured frame -> JPEG bytes. shot = ("yuv", Y, U, V) | ("rgb", array, colorspace)
    | ("pil", image), numpy arrays from the camera buffer."""
    kind = shot[0]
    if kind == "ycc":
        # straight from the camera's Y, U and V planes: numpy (1.4 s to load) only when it is
        # already in memory (after video); otherwise PIL's libjpeg from a YCbCr image, no RGB step
        import sys as _sys
        if "numpy" in _sys.modules:
            try:
                import numpy as np
                import simplejpeg
                y, u, v = (np.frombuffer(p.tobytes(), np.uint8).reshape(p.height, p.width) for p in shot[1:4])
                return simplejpeg.encode_jpeg_yuv_planes(y, u, v, quality=quality)
            except Exception:
                pass
        y, u, v = shot[1:4]
        # colour planes doubled by repetition: libjpeg's 4:2:0 averages each 2x2 block, which gives
        # the camera's own values back (no smoothing needed; ~4x faster than bilinear)
        img = Image.merge("YCbCr", (y, u.resize(y.size, Image.NEAREST), v.resize(y.size, Image.NEAREST)))
        b = io.BytesIO()
        img.save(b, "JPEG", quality=quality, subsampling=2)
        return b.getvalue()
    try:
        import simplejpeg
    except ImportError:
        simplejpeg = None
    if kind == "yuv" and simplejpeg:
        import numpy as np
        y, u, v = (np.ascontiguousarray(p) for p in shot[1:4])
        return simplejpeg.encode_jpeg_yuv_planes(y, u, v, quality=quality)
    if kind == "rgb" and simplejpeg:
        import numpy as np
        return simplejpeg.encode_jpeg(np.ascontiguousarray(shot[1]), quality=quality, colorspace=shot[2],
                                      colorsubsampling="420")
    img = shot_image(shot)
    b = io.BytesIO()
    img.save(b, "JPEG", quality=quality, subsampling=2)
    return b.getvalue()


def shot_image(shot):
    kind = shot[0]
    if kind == "pil":
        return shot[1].convert("RGB")
    if kind == "ycc":
        y, u, v = shot[1:4]
        return Image.merge("YCbCr", (y, u.resize(y.size, Image.BILINEAR), v.resize(y.size, Image.BILINEAR))).convert("RGB")
    if kind == "rgb":
        arr, cs = shot[1], shot[2]
        h, w = arr.shape[:2]
        raw = {"RGB": "RGB", "BGR": "BGR", "RGBX": "RGBX", "BGRX": "BGRX"}[cs.upper()]
        return Image.frombuffer("RGB", (w, h), arr.tobytes(), "raw", raw, 0, 1)
    y, u, v = shot[1:4]
    h, w = y.shape
    Y = Image.frombuffer("L", (w, h), y.tobytes(), "raw", "L", 0, 1)
    U = Image.frombuffer("L", (w // 2, h // 2), u.tobytes(), "raw", "L", 0, 1).resize((w, h))
    V = Image.frombuffer("L", (w // 2, h // 2), v.tobytes(), "raw", "L", 0, 1).resize((w, h))
    return Image.merge("YCbCr", (Y, U, V)).convert("RGB")


# ---------------------------------------------------------------- sounds
_SOUNDS = {}


def _make_sound(name):
    """Small sounds made here (no audio files needed): a two-part shutter, beeps."""
    import random
    rate = 22050
    rnd = random.Random(7)
    if name == "shutter":
        n = int(rate * 0.16)
        data = []
        for i in range(n):
            t = i / rate
            a = math.exp(-t * 90) + 0.8 * (math.exp(-(t - 0.07) * 110) if t > 0.07 else 0)
            data.append(int(max(-1, min(1, rnd.uniform(-1, 1) * a * 0.55)) * 30000))
    else:
        freq, dur = {"beep": (1760, 0.05), "go": (2350, 0.09), "rec": (1320, 0.12), "stop": (880, 0.14),
                     "found": (2093, 0.07)}[name]
        n = int(rate * dur)
        data = [int(math.sin(2 * math.pi * freq * i / rate) * min(1, (n - i) / (n * 0.3)) * min(1, i / 60) * 15000)
                for i in range(n)]
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{name}.wav")
    with wave.open(p, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(data)}h", *data))
    return p


def play(name):
    try:
        p = _SOUNDS.get(name)
        if not p or not os.path.exists(p):
            p = _SOUNDS[name] = _make_sound(name)
        player = shutil.which("paplay") or shutil.which("aplay")
        if player:
            args = [player, p] if player.endswith("paplay") else [player, "-q", p]
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             start_new_session=True)
    except Exception:
        pass


# ---------------------------------------------------------------- media files
class Item:
    __slots__ = ("path", "name", "kind", "mtime", "size")

    def __init__(self, path, kind, st):
        self.path, self.name, self.kind = path, os.path.basename(path), kind
        self.mtime, self.size = st.st_mtime, st.st_size


def list_media():
    items = []
    for d, kind, exts in ((PHOTOS, "photo", PHOTO_EXT), (VIDEOS, "video", VIDEO_EXT)):
        try:
            for e in os.scandir(d):
                if e.is_file() and e.name.lower().endswith(exts) and not e.name.startswith("."):
                    items.append(Item(e.path, kind, e.stat()))
        except OSError:
            pass
    items.sort(key=lambda it: it.mtime, reverse=True)
    return items


def thumb_path(item):
    return os.path.join(CACHE, "thumbs", item.kind + "-" + item.name + ".jpg")


def make_thumb(item, size=(150, 112)):
    """A cached thumbnail, cropped to fill `size` (4:3)."""
    tp = thumb_path(item)
    try:
        if os.path.getmtime(tp) >= item.mtime:
            return Image.open(tp).convert("RGB")
    except OSError:
        pass
    if item.kind == "photo":
        im = Image.open(item.path)
        im.draft("RGB", (size[0] * 2, size[1] * 2))            # JPEG: decode at 1/2..1/8 scale, fast
        im = ImageOps.exif_transpose(im).convert("RGB")
    else:
        im = video_frame(item.path)
        if im is None:
            return None
    th = ImageOps.fit(im, size, Image.BILINEAR)
    try:
        os.makedirs(os.path.dirname(tp), exist_ok=True)
        th.save(tp, "JPEG", quality=85)
    except OSError:
        pass
    return th


def video_frame(path, at=0.0):
    try:
        import av
        with av.open(path) as c:
            s = c.streams.video[0]
            for fr in c.decode(s):
                if fr.time is None or fr.time >= at:
                    return fr.to_image()
    except Exception:
        return None
    return None


def video_info(path):
    """-> (seconds, (w, h), has_audio) or None."""
    try:
        import av
        with av.open(path) as c:
            v = c.streams.video[0]
            dur = (c.duration / 1e6) if c.duration else float((v.duration or 0) * v.time_base)
            return dur, (v.codec_context.width, v.codec_context.height), bool(c.streams.audio)
    except Exception:
        return None


def save_thumb_from(img, item_kind, name):
    try:
        tp = os.path.join(CACHE, "thumbs", item_kind + "-" + name + ".jpg")
        os.makedirs(os.path.dirname(tp), exist_ok=True)
        ImageOps.fit(img, (150, 112), Image.BILINEAR).save(tp, "JPEG", quality=85)
    except OSError:
        pass


# ---------------------------------------------------------------- camera drivers
class NoCamera(Exception):
    pass


def _rawmode(fmt):
    # picamera2 names: RGB888 is stored B,G,R; BGR888 R,G,B; XRGB8888 B,G,R,X; XBGR8888 R,G,B,X
    return {"RGB888": "BGR", "BGR888": "RGB", "XRGB8888": "BGRX", "XBGR8888": "RGBX"}.get(fmt)


def _colorspace(fmt):
    return {"RGB888": "BGR", "BGR888": "RGB", "XRGB8888": "BGRX", "XBGR8888": "RGBX"}.get(fmt)


_LIMITED = [max(0, min(255, round((v - 16) * 255 / 219))) for v in range(256)]
_LIMITED_C = [max(0, min(255, round((v - 128) * 255 / 224 + 128))) for v in range(256)]


class PicamDriver:
    """The camera through picamera2 / libcamera: the CSI camera (an IMX219 on the
    CardputerZero) or a USB webcam. Every call happens on the Camera worker thread."""

    def __init__(self):
        self.cam = None
        self.started = False
        self.stream = "main"
        self.limited = False
        self.job = None
        self.encoder = None
        self.crop_max = None
        self.rpi = False
        self.opts = None

    # -- setup
    def open(self):
        import logging
        logging.getLogger("picamera2").setLevel(logging.ERROR)
        PERF.step("camera thread: importing picamera2")
        from picamera2 import Picamera2
        PERF.step("picamera2 imported")
        infos = Picamera2.global_camera_info()
        PERF.step("camera found")
        if not infos:
            raise NoCamera()
        self.no_dma = not glob.glob("/dev/dma_heap/*")
        if not self.no_dma:
            cam = Picamera2(0)
        else:        # no DMA heap (an emulator, some kernels): libcamera's own buffers
            from picamera2.allocators import Allocator, LibcameraAllocator
            import picamera2.picamera2 as pm
            pm.DmaAllocator = Allocator              # close() would make a DMA allocator again
            cam = Picamera2(0, allocator=Allocator())
            cam.allocator = LibcameraAllocator(cam.camera)
        self.cam = cam
        PERF.step("camera opened (Picamera2)")
        props = cam.camera_properties
        self.model = props.get("Model") or infos[0].get("Model") or "Camera"
        self.sensor = tuple(cam.sensor_resolution)
        self.rpi = "ColorFilterArrangement" in props        # Raspberry Pi pipeline: raw, ISP, flips
        self.hw_transform = self.rpi
        self.hw_zoom = "ScalerCrop" in cam.camera_controls
        # M5's camera app shows the sensor's own read-out, which is upright on the CardputerZero;
        # libcamera turns the IMX219's image by its mounting rotation (180), so turn it back
        mount = props.get("Rotation", 0) or 0
        self.base_rotation = 180 if str(self.model).lower().startswith("imx219") else (mount if self.rpi else 0)
        self.wide = self._wide_mode() if self.rpi else {}
        self.fmt = None              # the preview format that works (cameras other than the Pi's)

    def _wide_mode(self):
        """The sensor mode for the preview: 2x2 binned (half the sensor's width and height, the
        whole field of view; 1640x1232 on the IMX219), light and fast, the same view as a photo.
        Read from the sensor's list of modes, without picamera2's sensor_modes: that sets the
        camera up once per mode with four buffers each, and the IMX219's 8 MP mode alone then
        needs ~64 MB, all of the CardputerZero's camera memory (slow, then "Cannot allocate
        memory")."""
        import libcamera
        sw, sh = self.sensor
        try:
            f = self._lc_camera().generate_configuration([libcamera.StreamRole.Raw]).at(0).formats
            modes = [(str(p), (z.width, z.height)) for p in f.pixel_formats for z in f.sizes(p)]
        except Exception:
            return {}
        best = None
        for name, size in modes:
            m = re.match(r"S[RGB]{4}(\d+)", name)
            if not m or abs(size[0] - sw // 2) > 16 or abs(size[1] - sh // 2) > 16:
                continue
            depth = int(m.group(1))
            score = (depth == 10, "CSI2P" in name, depth)
            if best is None or score > best[0]:
                best = (score, size, depth)
        return {"output_size": best[1], "bit_depth": best[2]} if best else {}

    def _transform(self, opts):
        import libcamera
        if not self.hw_transform:
            return libcamera.Transform()
        return libcamera.Transform(hflip=int(opts["hflip"]), vflip=int(opts["vflip"]))

    def _ctrl_info(self):
        return self.cam.camera_controls          # name -> (min, max, default)

    def _lc_camera(self):
        return self.cam.camera                   # the libcamera Camera under picamera2

    def _controls(self, opts, kind):
        have = self._ctrl_info()
        c = {}

        def put(name, val):
            if name not in have:
                return
            lo, hi, _ = have[name]
            if (isinstance(val, (int, float)) and not isinstance(val, bool) and isinstance(lo, (int, float))
                    and isinstance(hi, (int, float)) and hi > lo and val):
                val = max(lo, min(hi, val))
            c[name] = val
        put("ExposureValue", float(opts["ev"]))
        sat, con, sharp = LOOKS.get(opts["look"], LOOKS["natural"])
        put("Saturation", sat); put("Contrast", con); put("Sharpness", sharp)
        if "AwbMode" in have:
            from libcamera import controls as lc
            e = lc.AwbModeEnum
            c["AwbMode"] = {"auto": e.Auto, "daylight": e.Daylight, "cloudy": e.Cloudy, "tungsten": e.Tungsten,
                            "fluorescent": e.Fluorescent, "indoor": e.Indoor}.get(opts["wb"], e.Auto)
            if "AwbEnable" in have:
                c["AwbEnable"] = True
        put("AnalogueGain", opts["iso"] / 100 if opts["iso"] else 0.0)    # 0 = automatic
        shutter = opts["shutter"] if kind != "video" else 0
        put("ExposureTime", int(shutter * 1e6) if shutter else 0)
        if "FrameDurationLimits" in have:
            if kind == "video":
                c["FrameDurationLimits"] = (33333, 33333)
            elif shutter > 1 / 12:
                c["FrameDurationLimits"] = (100, int(shutter * 1e6) + 30000)
            elif kind == "still":
                c["FrameDurationLimits"] = (33333, 125000)       # photos: up to 1/8 s in the dark
            else:
                # the live picture at 20-30 fps whatever the light (auto exposure would
                # otherwise stretch each frame to 1/8 s or longer indoors: a crawling preview)
                c["FrameDurationLimits"] = (33333, 50000)
        if self.crop_max and "ScalerCrop" in have:
            c["ScalerCrop"] = crop_rect(self.crop_max, opts["zoom"], opts["aspect"])
        return c

    def configure(self, kind, opts):
        """kind: photo (a light preview for photos and time-lapse), qr (a larger preview to read
        codes from) or video (the recording stream plus a small preview stream)."""
        cam = self.cam
        self._idle()
        if self.started:
            cam.stop()
            self.started = False
        self.opts = dict(opts)
        tr = self._transform(opts)
        ctrl = self._controls(opts, kind)
        self.limited = False
        if self.rpi:
            # the camera memory (CMA, 64 MB on the CardputerZero) is shared with the display:
            # few buffers, and fewer again if it runs short
            if kind == "video":
                vw, vh = VIDEO_SIZES[opts["vres"]]
                self.stream, self.limited = "lores", True            # Rec.709 video range

                lo = opts.get("view") or (320, 180)

                def make(n):
                    return cam.create_video_configuration(
                        main={"size": (vw, vh), "format": "YUV420"}, lores={"size": lo, "format": "YUV420"},
                        display="lores", encode="main", sensor=self.wide if vh <= 720 else {},
                        transform=tr, controls=ctrl, buffer_count=n)
                counts = (4, 3)
            else:
                # QR codes read better from a larger picture; otherwise the view's own size (no
                # resizing of every frame)
                size = preview_size(opts["aspect"], 640) if kind == "qr" else (opts.get("view") or (320, 240))
                self.stream = "main"

                def make(n):
                    return cam.create_preview_configuration(main={"size": size}, sensor=self.wide,
                                                            transform=tr, controls=ctrl, buffer_count=n)
                counts = (3, 2)
            for n in counts:
                cfg = make(n)
                try:
                    cam.align_configuration(cfg)             # sizes the ISP can output
                    cam.configure(cfg)
                    info = cam.camera_controls.get("ScalerCrop")
                    self.crop_max = tuple(info[1]) if info else None
                    cam.start()
                    break
                except Exception as e:
                    if n == counts[-1] or not out_of_memory(e):
                        raise
            self.config, self.kind, self.started = cfg, kind, True
            self.set_zoom(opts)
            return
        else:
            # a USB webcam (or a test camera): its own shape, cut in software; video records
            # from the same stream. Formats differ by camera: use the first one that streams.
            shape = opts["aspect"] if self.hw_zoom else self.sensor
            size = (640, 480) if kind == "video" else preview_size(shape, 640 if kind == "qr" else 320)
            self.stream = "main"
            for fmt in ([self.fmt] if self.fmt else ["BGR888", "XBGR8888", "YUYV", "MJPEG"]):
                make = cam.create_video_configuration if kind == "video" else cam.create_preview_configuration
                cfg = make(main={"size": size, "format": fmt}, transform=tr, controls=ctrl, buffer_count=4)
                try:
                    cam.configure(cfg)
                    cam.start()
                    if not self.fmt:
                        cam.capture_request(wait=4).release()        # a frame really arrives
                except Exception:
                    try:
                        cam.stop()
                    except Exception:
                        pass
                    if self.fmt or fmt == "MJPEG":
                        raise
                    continue
                self.fmt = cam.camera_config["main"]["format"]
                break
            self.started = True
            self.config, self.kind = cfg, kind
            info = cam.camera_controls.get("ScalerCrop")
            self.crop_max = tuple(info[1]) if info else None
            self.set_zoom(opts)
            return
        cam.configure(cfg)
        self.config = cfg
        self.kind = kind
        info = cam.camera_controls.get("ScalerCrop")
        self.crop_max = tuple(info[1]) if info else None
        cam.start()
        self.started = True
        self.set_zoom(opts)

    def stop(self):
        self._idle()
        if self.started:
            self.cam.stop()
            self.started = False

    def set_zoom(self, opts):
        if self.crop_max and "ScalerCrop" in self.cam.camera_controls:
            self.cam.set_controls({"ScalerCrop": crop_rect(self.crop_max, opts["zoom"], opts["aspect"])})

    def set_controls(self, opts, kind):
        self.opts = dict(opts)
        c = self._controls(opts, kind)
        if not (opts["shutter"] or 0) > 1 / 12:
            c.pop("FrameDurationLimits", None)
        self.cam.set_controls(c)

    # -- frames
    def _idle(self, timeout=1.5):
        """Finish (or cancel) the frame request in flight, before stopping or switching."""
        if self.job is None:
            return
        try:
            req = self.job.get_result(timeout=timeout)
            req.release()
        except Exception:
            try:
                self.cam.cancel_all_and_flush()
            except Exception:
                pass
        self.job = None

    def next_frame(self, timeout, want):
        """-> (PIL image or None, metadata) for the next frame, or None while waiting."""
        if not self.started:
            time.sleep(min(timeout, 0.05))
            return None
        if self.job is None:
            self.job = self.cam.capture_request(wait=False)
        try:
            req = self.job.get_result(timeout=timeout)
        except TimeoutError:
            return None
        except Exception:
            self.job = None
            raise
        self.job = None
        try:
            md = req.get_metadata()
            img = self._image(req, self.stream) if want else None
        finally:
            req.release()
        return img, md

    def _image(self, req, name):
        cfg = req.config[name]
        fmt, (w, h), stride = cfg["format"], cfg["size"], cfg["stride"]
        buf = req.make_buffer(name)
        raw = _rawmode(fmt)
        if raw:
            return Image.frombuffer("RGB", (w, h), buf, "raw", raw, stride, 1)
        if fmt in ("YUV420", "YVU420"):
            cs, ch = stride // 2, h // 2
            o = stride * h
            y = Image.frombuffer("L", (w, h), buf[:o], "raw", "L", stride, 1)
            u = Image.frombuffer("L", (w // 2, ch), buf[o:o + cs * ch], "raw", "L", cs, 1)
            v = Image.frombuffer("L", (w // 2, ch), buf[o + cs * ch:o + 2 * cs * ch], "raw", "L", cs, 1)
            if fmt == "YVU420":
                u, v = v, u
            if self.limited:
                y, u, v = y.point(_LIMITED), u.point(_LIMITED_C), v.point(_LIMITED_C)
            return Image.merge("YCbCr", (y, u.resize((w, h), Image.NEAREST),
                                         v.resize((w, h), Image.NEAREST))).convert("RGB")
        if fmt == "MJPEG":
            im = Image.open(io.BytesIO(buf.tobytes()))
            im.draft("RGB", (w // 2, h // 2))
            return im.convert("RGB")
        if fmt == "YUYV":
            a = buf[:stride * h].reshape(h, stride)[:, :w * 2]
            y = Image.frombuffer("L", (w, h), a[:, 0::2].tobytes(), "raw", "L", 0, 1)
            u = Image.frombuffer("L", (w // 2, h), a[:, 1::4].tobytes(), "raw", "L", 0, 1).resize((w, h))
            v = Image.frombuffer("L", (w // 2, h), a[:, 3::4].tobytes(), "raw", "L", 0, 1).resize((w, h))
            return Image.merge("YCbCr", (y, u, v)).convert("RGB")
        raise RuntimeError(f"unsupported preview format {fmt}")

    # -- photos
    def capture_stills(self, n, size, opts, on_shot):
        """Switch to a full-size still mode, capture n frames (each handed to on_shot as it
        arrives, so a burst never holds more than one in memory), then switch back."""
        cam = self.cam
        self._idle()
        prev = self.config
        ctrl = self._controls(opts, "still")        # ScalerCrop included: in sensor pixels, any mode
        # one buffer even for bursts: 8 MP takes ~22 MB of the 64 MB camera memory per buffer set
        still = cam.create_still_configuration(main={"size": size, "format": "YUV420" if self.rpi else self.fmt},
                                               transform=self._transform(opts), controls=ctrl, buffer_count=1)
        wait = 6 + 3 * (opts["shutter"] or 0)
        cam.switch_mode(still)
        try:
            info = cam.camera_controls.get("ScalerCrop")
            for i in range(n):
                req = cam.capture_request(wait=wait)
                try:
                    md = req.get_metadata()
                    shot = self._shot(req)
                finally:
                    req.release()
                on_shot(i, shot, md, hw_crop=bool(info))
        finally:
            cam.switch_mode(prev)
            self.set_zoom(self.opts or opts)

    def _shot(self, req):
        cfg = req.config["main"]
        fmt, (w, h), stride = cfg["format"], cfg["size"], cfg["stride"]
        buf = req.make_buffer("main")
        if fmt in ("YUV420", "YVU420"):
            o, cs = stride * h, stride // 2
            y = buf[:o].reshape(h, stride)[:, :w]
            u = buf[o:o + cs * (h // 2)].reshape(h // 2, cs)[:, :w // 2]
            v = buf[o + cs * (h // 2):o + 2 * cs * (h // 2)].reshape(h // 2, cs)[:, :w // 2]
            if fmt == "YVU420":
                u, v = v, u
            return ("yuv", y, u, v)
        cs = _colorspace(fmt)
        if cs:
            bpp = len(cs)
            return ("rgb", buf[:stride * h].reshape(h, stride)[:, :w * bpp].reshape(h, w, bpp), cs)
        return ("pil", self._image(req, "main"))

    # -- video
    def start_video(self, path, opts, audio):
        from picamera2.outputs import PyavOutput
        if os.path.exists("/dev/video11"):                  # the VideoCore H.264 encoder
            from picamera2.encoders.h264_encoder import H264Encoder as Enc
        elif self.no_dma:
            Enc = _copying_libav_encoder()
        else:
            from picamera2.encoders import LibavH264Encoder as Enc
        enc = Enc(bitrate=VIDEO_BITRATE.get(opts["vres"], 6_000_000))
        enc.audio = bool(audio)
        enc.framerate = 30
        out = PyavOutput(path)
        info = self.cam.camera_ctrl_info
        fake = "FrameDurationLimits" not in info
        if fake:      # picamera2 reads it without checking; cameras without it (USB) record at 30
            import types
            info["FrameDurationLimits"] = (None, types.SimpleNamespace(min=33333, max=33333, default=33333))
        try:
            self.cam.start_encoder(enc, out)
        finally:
            if fake:
                info.pop("FrameDurationLimits", None)
        self.encoder = enc

    def stop_video(self):
        if self.encoder is not None:
            try:
                self.cam.stop_encoder()
            finally:
                self.encoder = None

    def close(self):
        try:
            self.stop_video()
        except Exception:
            pass
        try:
            self._idle(0.5)
            if self.started:
                self.cam.stop()
        except Exception:
            pass
        try:
            self.cam.close()
        except Exception:
            pass


# ---------------------------------------------------------------- libcamera without picamera2
_DMA_HEAP_IOCTL_ALLOC = 0xC0184800          # _IOWR('H', 0, struct dma_heap_allocation_data)
_DMA_BUF_IOCTL_SYNC = 0x40086200            # _IOW('b', 0, struct dma_buf_sync)
_DMA_BUF_SYNC_READ, _DMA_BUF_SYNC_END = 1, 1 << 2
_DMA_HEAPS = ("/dev/dma_heap/vidbuf_cached", "/dev/dma_heap/linux,cma")
_CM = None                                   # libcamera's CameraManager, shared with picamera2


def _camera_manager():
    """One CameraManager for the whole app: picamera2 (video) asks libcamera for the same one,
    and making a new one costs a second of start-up."""
    global _CM
    if _CM is None:
        import sys as _sys
        warm = _sys.modules.get("waveapps.camwarm")
        if warm is not None:
            _CM = warm.manager()                      # started by wave-app at launch
        if _CM is None:
            import libcamera
            _CM = libcamera.CameraManager.singleton()
    return _CM


def _lc_value(v):
    """libcamera's Rectangle/Size -> plain tuples. Older libcamera builds (the CardputerZero's)
    have no to_tuple(): read the fields."""
    if isinstance(v, (list, tuple)):
        return [_lc_value(x) for x in v] if v and not isinstance(v[0], (int, float, bool, str)) else v
    if hasattr(v, "to_tuple"):
        try:
            return v.to_tuple()
        except Exception:
            pass
    if hasattr(v, "width") and hasattr(v, "height"):
        if hasattr(v, "x") and hasattr(v, "y"):
            return (v.x, v.y, v.width, v.height)
        return (v.width, v.height)
    return v


class _Buffers:
    """Frame buffers for one configuration, the way picamera2 makes them on the CardputerZero:
    from the DMA heap (camera memory), each mapped once. Without a DMA heap (an emulator, some
    kernels) libcamera allocates them."""

    def __init__(self, camera, cfg):
        import libcamera
        self.maps, self.fds, self.alloc, self.by_stream = {}, [], None, {}
        heap = None
        for name in _DMA_HEAPS:
            try:
                heap = os.open(name, os.O_RDWR | os.O_CLOEXEC)
                break
            except OSError:
                continue
        try:
            if heap is None:
                self.alloc = libcamera.FrameBufferAllocator(camera)
            for sc in cfg:
                stream = sc.stream
                if heap is None:
                    if self.alloc.allocate(stream) < 0:
                        raise OSError(12, "Cannot allocate memory (camera buffers)")
                    fbs = list(self.alloc.buffers(stream))
                else:
                    fbs = []
                    for _ in range(sc.buffer_count):
                        data = bytearray(struct.pack("QIIQ", sc.frame_size, 0, os.O_RDWR | os.O_CLOEXEC, 0))
                        try:
                            fcntl.ioctl(heap, _DMA_HEAP_IOCTL_ALLOC, data)
                        except OSError as e:
                            raise OSError(e.errno or 12, f"Cannot allocate memory (camera buffers: {e})")
                        fd = struct.unpack("QIIQ", data)[1]
                        self.fds.append(fd)
                        plane = libcamera.FrameBuffer.Plane()
                        plane.fd, plane.offset, plane.length = fd, 0, sc.frame_size
                        fbs.append(libcamera.FrameBuffer([plane]))
                for fb in fbs:
                    planes = fb.planes
                    fd = planes[0].fd
                    size = max(pl.offset + pl.length for pl in planes)
                    self.maps[self.key(fb)] = (fd, mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ),
                                               planes[0].offset)
                self.by_stream[stream] = fbs
        except BaseException:
            self.close()
            raise
        finally:
            if heap is not None:
                os.close(heap)

    @staticmethod
    def key(fb):
        pl = fb.planes[0]
        return pl.fd, pl.offset

    def read(self, fb, nbytes):
        """The frame's bytes (a copy: the buffer goes back to the camera right after)."""
        fd, mm, off = self.maps[self.key(fb)]
        sync = struct.pack("Q", _DMA_BUF_SYNC_READ)
        try:
            fcntl.ioctl(fd, _DMA_BUF_IOCTL_SYNC, sync)            # caches in step with the ISP
        except OSError:
            sync = None
        try:
            return mm[off:off + nbytes]
        finally:
            if sync is not None:
                try:
                    fcntl.ioctl(fd, _DMA_BUF_IOCTL_SYNC, struct.pack("Q", _DMA_BUF_SYNC_READ | _DMA_BUF_SYNC_END))
                except OSError:
                    pass

    def close(self):
        for fd, mm, _ in self.maps.values():
            try:
                mm.close()
            except Exception:
                pass
        self.maps = {}
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds, self.by_stream, self.alloc = [], {}, None


class LibcamDriver(PicamDriver):
    """The camera through libcamera's own Python module, without picamera2 or numpy: the same
    calls picamera2 makes, minus ~4 s of loading at every start and its per-frame work. Photos,
    time-lapse and QR codes. Video needs picamera2's encoders: Camera hands the camera over to
    PicamDriver for it (see Camera._configure)."""

    direct = True

    def __init__(self):
        super().__init__()
        self.camera = None
        self.bufs = None
        self.reqs = []
        self.pending = {}
        self.md = {}
        self.info = {}
        self.ids = {}
        self.fmt_size = None
        self.raw_modes = []

    # -- setup
    def open(self):
        PERF.step("camera thread: importing libcamera")
        import libcamera
        PERF.step("libcamera imported")
        self.lc = libcamera
        cm = _camera_manager()
        if not cm.cameras:
            raise NoCamera()
        PERF.step("camera found")
        cam = cm.cameras[0]
        cam.acquire()
        self.camera = cam
        PERF.step("camera opened (libcamera)")
        self.no_dma = not any(os.path.exists(h) for h in _DMA_HEAPS)
        props = {k.name: _lc_value(v) for k, v in cam.properties.items()}
        self.model = props.get("Model") or "Camera"
        self.rpi = "ColorFilterArrangement" in props
        self.hw_transform = self.rpi
        self._read_controls()
        self.hw_zoom = "ScalerCrop" in self.info
        try:
            f = cam.generate_configuration([libcamera.StreamRole.Raw]).at(0).formats
            self.raw_modes = [(str(p), (z.width, z.height)) for p in f.pixel_formats for z in f.sizes(p)]
        except Exception:
            self.raw_modes = []
        sizes = [m[1] for m in self.raw_modes if re.match(r"S[RGB]{4}\d+", m[0])]
        if props.get("PixelArraySize"):
            self.sensor = tuple(props["PixelArraySize"])
        elif sizes:
            self.sensor = max(sizes, key=lambda z: z[0] * z[1])
        else:
            vf = cam.generate_configuration([libcamera.StreamRole.Viewfinder]).at(0)
            self.sensor = (vf.size.width, vf.size.height)
        if self.rpi and sizes:
            self.sensor = max(sizes, key=lambda z: z[0] * z[1])          # what picamera2 reports
        mount = props.get("Rotation", 0) or 0
        self.base_rotation = 180 if str(self.model).lower().startswith("imx219") else (mount if self.rpi else 0)
        self.wide = self._wide_mode() if self.rpi else {}
        self.fmt = None

    def _read_controls(self):
        self.info, self.ids = {}, {}
        for cid, ci in self.camera.controls.items():
            self.info[cid.name] = (_lc_value(ci.min), _lc_value(ci.max), _lc_value(ci.default))
            self.ids[cid.name] = cid

    def _ctrl_info(self):
        return self.info

    def _lc_camera(self):
        return self.camera

    def _lc_controls(self, c):
        """{name: value} -> {ControlId: libcamera value}, with the auto/manual modes newer
        libcamera wants beside a fixed exposure or gain (what picamera2 adds)."""
        L = self.lc
        out = {}
        for name, v in c.items():
            cid = self.ids.get(name)
            if cid is None:
                continue
            if cid.type == L.ControlType.Rectangle:
                v = L.Rectangle(*v)
            elif cid.type == L.ControlType.Size:
                v = L.Size(*v)
            out[cid] = v
        for name, mode in (("ExposureTime", "ExposureTimeMode"), ("AnalogueGain", "AnalogueGainMode")):
            if name in c and mode in self.ids:
                out[self.ids[mode]] = 0 if not c[name] else 1
        return out

    def _orientation(self, opts):
        O = self.lc.Orientation
        if not self.hw_transform:
            return O.Rotate0
        return {(False, False): O.Rotate0, (True, False): O.Rotate0Mirror,
                (False, True): O.Rotate180Mirror, (True, True): O.Rotate180}[(bool(opts["hflip"]), bool(opts["vflip"]))]

    def _sensor_mode(self, size):
        """The sensor mode for an output size, scored the way libcamera and picamera2 do."""
        best = None
        for name, msize in self.raw_modes:
            m = re.match(r"S[RGB]{4}(\d+)", name)
            if not m:
                continue
            depth = int(m.group(1))

            def sf(want, got):
                d = want - got
                return -d / 4 if d < 0 else d * 2
            score = sf(size[0], msize[0]) + sf(size[1], msize[1])
            score += 1500 * sf(size[0] / size[1], msize[0] / msize[1]) + 500 * abs(10 - depth)
            if best is None or score < best[0]:
                best = (score, msize, depth)
        return {"output_size": best[1], "bit_depth": best[2]} if best else {}

    def _setup(self, role, size, fmt, count, sensor, opts, ctrl):
        """Configure one stream, allocate its buffers and start it."""
        L = self.lc
        cam = self.camera
        cfg = cam.generate_configuration([role])
        sc = cfg.at(0)
        if size:
            w, h = size
            if self.rpi and fmt == "XBGR8888":
                w -= w % 32                              # the ISP writes rows in 64-byte steps
            elif self.rpi and fmt in ("YUV420", "YVU420"):
                w -= w % 128
            sc.size = L.Size(max(64, w), h - h % 2)
        if fmt:
            sc.pixel_format = L.PixelFormat(fmt)
        sc.buffer_count = count
        if self.rpi:
            cs = L.ColorSpace.Sycc()
            if fmt and not fmt.startswith(("YUV", "YVU")):
                cs.ycbcrEncoding = L.ColorSpace.YcbcrEncoding.Null
                cs.range = L.ColorSpace.Range.Full
            sc.color_space = cs
            cfg.orientation = self._orientation(opts)
            if sensor:
                sensor_cfg = L.SensorConfiguration()
                sensor_cfg.bit_depth = sensor["bit_depth"]
                sensor_cfg.output_size = L.Size(*sensor["output_size"])
                cfg.sensor_config = sensor_cfg
        if cfg.validate() == L.CameraConfiguration.Status.Invalid:
            raise RuntimeError(f"camera configuration not possible: {fmt} {size}")
        ret = cam.configure(cfg)
        if ret:
            raise OSError(-ret, os.strerror(-ret) if ret < 0 else f"configure failed ({ret})")
        sc = cfg.at(0)
        self.stream = sc.stream
        self.fmt_size = (str(sc.pixel_format), (sc.size.width, sc.size.height), sc.stride, sc.frame_size)
        self._read_controls()                            # ScalerCrop's range depends on the mode
        sc_info = self.info.get("ScalerCrop")
        self.crop_max = tuple(sc_info[1]) if sc_info else None
        if self.crop_max and "ScalerCrop" in ctrl:
            ctrl = dict(ctrl, ScalerCrop=crop_rect(self.crop_max, opts["zoom"], opts["aspect"]))
        self.bufs = _Buffers(cam, cfg)
        try:
            self.reqs = []
            for fb in self.bufs.by_stream[self.stream]:
                req = cam.create_request(0)
                req.add_buffer(self.stream, fb)
                self.reqs.append(req)
            cam.start(self._lc_controls(ctrl))
            self.started = True
            for req in self.reqs:
                cam.queue_request(req)
        except BaseException:
            self._teardown()
            raise

    def _teardown(self):
        if self.started:
            try:
                self.camera.stop()
            except Exception:
                pass
            self.started = False
        try:
            _camera_manager().get_ready_requests()       # the cancelled requests
        except Exception:
            pass
        self.reqs = []
        if self.bufs:
            self.bufs.close()
            self.bufs = None

    def configure(self, kind, opts):
        self._teardown()
        self.opts = dict(opts)
        ctrl = self._controls(opts, kind)
        self.limited = False
        L = self.lc
        if self.rpi:
            size = preview_size(opts["aspect"], 640) if kind == "qr" else (opts.get("view") or (320, 240))
            for n in (3, 2):
                try:
                    self._setup(L.StreamRole.Viewfinder, size, "XBGR8888", n, self.wide, opts, ctrl)
                    break
                except Exception as e:
                    self._teardown()
                    if n == 2 or not out_of_memory(e):
                        raise
        else:
            shape = opts["aspect"] if self.hw_zoom else self.sensor
            size = preview_size(shape, 640 if kind == "qr" else 320)
            last = None
            for fmt in ([self.fmt] if self.fmt else ["BGR888", "XBGR8888", "YUYV", "MJPEG"]):
                try:
                    self._setup(L.StreamRole.Viewfinder, size, fmt, 4, None, opts, ctrl)
                    if not self.fmt and self.next_frame(4, True) is None:
                        raise RuntimeError("no frames")
                    self.fmt = fmt
                    break
                except Exception as e:
                    last = e
                    self._teardown()
            else:
                raise last
        self.kind = kind
        self.config = kind

    def stop(self):
        self._teardown()

    def set_zoom(self, opts):
        if self.crop_max and "ScalerCrop" in self.info:
            self.pending.update(self._lc_controls({"ScalerCrop": crop_rect(self.crop_max, opts["zoom"], opts["aspect"])}))

    def set_controls(self, opts, kind):
        self.opts = dict(opts)
        c = self._controls(opts, kind)
        if not (opts["shutter"] or 0) > 1 / 12:
            c.pop("FrameDurationLimits", None)
        self.pending.update(self._lc_controls(c))

    # -- frames
    def _requeue(self, req):
        req.reuse()
        for cid, v in self.pending.items():
            req.set_control(cid, v)
        self.pending = {}
        self.camera.queue_request(req)

    def _wait(self, timeout):
        """The newest finished frame's request (older ones go straight back), or None."""
        import select as _select
        cm = _camera_manager()
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left < 0 or not _select.select([cm.event_fd], [], [], max(0.0, left))[0]:
                return None
            done = [r for r in cm.get_ready_requests()]
            if not self.started:
                return None
            good = [r for r in done if r.status == self.lc.Request.Status.Complete]
            keep = good[-1] if good else None
            for r in done:
                if r is not keep:
                    try:
                        self._requeue(r)              # an older frame, or a cancelled one
                    except Exception:
                        pass
            if keep is not None:
                return keep

    def _metadata(self, req):
        return {k.name: _lc_value(v) for k, v in req.metadata.items()}

    def next_frame(self, timeout, want):
        if not self.started:
            time.sleep(min(timeout, 0.05))
            return None
        req = self._wait(timeout)
        if req is None:
            return None
        try:
            img = None
            if want:
                self.md = self._metadata(req)
                img = self._frame(req)
        finally:
            self._requeue(req)
        return img, self.md

    def _frame(self, req):
        fmt, (w, h), stride, size = self.fmt_size
        fb = req.buffers[self.stream]
        buf = self.bufs.read(fb, size)
        raw = _rawmode(fmt)
        if raw:
            return Image.frombuffer("RGB", (w, h), buf, "raw", raw, stride, 1)
        if fmt in ("YUV420", "YVU420"):
            y, u, v = self._planes(buf, w, h, stride, fmt)
            return Image.merge("YCbCr", (y, u.resize((w, h), Image.NEAREST),
                                         v.resize((w, h), Image.NEAREST))).convert("RGB")
        if fmt == "MJPEG":
            im = Image.open(io.BytesIO(buf))
            im.draft("RGB", (w // 2, h // 2))
            return im.convert("RGB")
        if fmt == "YUYV":
            return self._yuyv(buf, w, h, stride)
        raise RuntimeError(f"unsupported camera format {fmt}")

    @staticmethod
    def _planes(buf, w, h, stride, fmt):
        cs, ch = stride // 2, h // 2
        o = stride * h
        y = Image.frombuffer("L", (w, h), buf[:o], "raw", "L", stride, 1)
        u = Image.frombuffer("L", (w // 2, ch), buf[o:o + cs * ch], "raw", "L", cs, 1)
        v = Image.frombuffer("L", (w // 2, ch), buf[o + cs * ch:o + 2 * cs * ch], "raw", "L", cs, 1)
        return (y, v, u) if fmt == "YVU420" else (y, u, v)

    @staticmethod
    def _yuyv(buf, w, h, stride):
        rows = b"".join(buf[r * stride:r * stride + w * 2] for r in range(h))
        y = Image.frombuffer("L", (w, h), rows[0::2], "raw", "L", 0, 1)
        u = Image.frombuffer("L", (w // 2, h), rows[1::4], "raw", "L", 0, 1).resize((w, h))
        v = Image.frombuffer("L", (w // 2, h), rows[3::4], "raw", "L", 0, 1).resize((w, h))
        return Image.merge("YCbCr", (y, u, v)).convert("RGB")

    # -- photos
    def capture_stills(self, n, size, opts, on_shot):
        """Switch to a full-size still mode, capture n frames (each handed to on_shot as it
        arrives), then back to the preview."""
        L = self.lc
        prev_kind, prev_opts = self.kind, dict(self.opts or opts)
        self._teardown()
        ctrl = self._controls(opts, "still")
        fmt = "YUV420" if self.rpi else (self.fmt or "BGR888")
        wait = 6 + 3 * (opts["shutter"] or 0)
        try:
            self._setup(L.StreamRole.StillCapture, size, fmt, 1, self._sensor_mode(size) if self.rpi else None,
                        opts, ctrl)
            for i in range(n):
                req = self._wait(wait)
                if req is None:
                    raise TimeoutError("the camera sent no picture")
                try:
                    md = self._metadata(req)
                    shot = self._shot_from(req)
                finally:
                    if i < n - 1:
                        self._requeue(req)
                on_shot(i, shot, md, hw_crop="ScalerCrop" in self.info)
        finally:
            self._teardown()
            self.configure(prev_kind, prev_opts)

    def _shot_from(self, req):
        fmt, (w, h), stride, size = self.fmt_size
        buf = self.bufs.read(req.buffers[self.stream], size)
        if fmt in ("YUV420", "YVU420"):
            y, u, v = self._planes(buf, w, h, stride, fmt)
            return ("ycc", y, u, v)                     # a JPEG straight from the planes
        return ("pil", self._frame_from(buf, fmt, w, h, stride))

    def _frame_from(self, buf, fmt, w, h, stride):
        raw = _rawmode(fmt)
        if raw:
            return Image.frombuffer("RGB", (w, h), buf, "raw", raw, stride, 1)
        if fmt == "YUYV":
            return self._yuyv(buf, w, h, stride)
        im = Image.open(io.BytesIO(buf))
        return im.convert("RGB")

    # -- video: picamera2's (Camera swaps drivers before recording)
    def start_video(self, path, opts, audio):
        raise RuntimeError("video needs picamera2")

    def stop_video(self):
        pass

    def close(self):
        self._teardown()
        if self.camera is not None:
            try:
                self.camera.release()
            except Exception:
                pass
            self.camera = None


def out_of_memory(e):
    return isinstance(e, MemoryError) or getattr(e, "errno", None) == 12 or "allocate memory" in str(e).lower() \
        or "out of memory" in str(e).lower()


def unpremultiply(im):
    """An RGBA layer painted onto transparent black (PIL blends the colour bands toward black
    where it is see-through) -> straight alpha, so pasting it gives the same pixels as
    painting straight onto the picture."""
    import numpy as np
    a = np.asarray(im).astype(np.uint16)
    al = a[..., 3:4]
    rgb = np.where(al > 0, np.minimum(255, a[..., :3] * 255 // np.maximum(al, 1)), 0)
    return Image.fromarray(np.concatenate([rgb, al], axis=2).astype(np.uint8), "RGBA")


def camera_memory():
    """(free MB, total MB) of the contiguous memory camera frames come from, or None."""
    try:
        v = {}
        for ln in open("/proc/meminfo"):
            k, _, rest = ln.partition(":")
            if k in ("CmaTotal", "CmaFree"):
                v[k] = int(rest.split()[0]) // 1024
        return v["CmaFree"], v["CmaTotal"]
    except (OSError, KeyError, ValueError):
        return None


def _copying_libav_encoder():
    """picamera2's software H.264 encoder hands PyAV a view of the mapped buffer, which the
    plain (non-DMA) allocator unmaps right after: give PyAV a copy instead."""
    import av
    from picamera2.encoders import LibavH264Encoder
    from picamera2.request import MappedArray

    class CopyingLibavH264Encoder(LibavH264Encoder):
        def _encode(self, stream, request):
            ts = self._timestamp(request)
            with MappedArray(request, stream) as m:
                arr = m.array.copy()
            frame = av.VideoFrame.from_numpy_buffer(arr, format=self._av_input_format, width=self.width)
            frame.pts = ts
            if self._key_frames_requested > self._key_frames_generated:
                self._key_frames_generated += 1
                frame.pict_type = "I"
            for packet in self._stream.encode(frame):
                self._lasttimestamp = (time.monotonic_ns(), packet.pts)
                self.outputframe(bytes(packet), packet.is_keyframe, timestamp=packet.pts, packet=packet)
    return CopyingLibavH264Encoder


class FakeDriver:
    """A made-up scene instead of a camera (WAVE_CAMERA_FAKE=1): for trying the app on a PC
    or in the emulator."""

    def __init__(self):
        self.started = False
        self.rec = None
        self.t0 = time.monotonic()

    def open(self):
        self.model, self.sensor = "Test scene", (3280, 2464)
        self.hw_transform, self.hw_zoom, self.rpi = False, True, False      # it crops the scene itself
        self.limited = False
        scene = Image.new("RGB", (960, 720))
        d = ImageDraw.Draw(scene)
        for y in range(720):                                   # sky to ground
            t = y / 720
            d.line([(0, y), (960, y)], fill=(int(30 + 90 * t), int(60 + 70 * t), int(120 - 40 * t)))
        try:
            art = Image.open(os.path.join(T.SHARE, "wallpapers", "mono.png")).convert("L").resize((960, 450))
            scene.paste((255, 255, 255), (0, 135), art)                # the wave as light lines on the sky
        except OSError:
            pass
        cols = [(115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170),
                (214, 126, 44), (80, 91, 166), (193, 90, 99), (94, 60, 108), (157, 188, 64), (224, 163, 46)]
        for i, c in enumerate(cols):                           # a colour chart
            x, y = 600 + (i % 4) * 72, 420 + (i // 4) * 72
            d.rounded_rectangle([x, y, x + 62, y + 62], 8, fill=c)
        d.ellipse([90, 80, 250, 240], fill=(255, 226, 150))
        try:                                   # a Wi-Fi QR code on a card, to try the QR mode
            import qrcode
            q = qrcode.QRCode(border=2, box_size=5)
            q.add_data("WIFI:T:WPA;S:WAVE test;P:wave1234;;")
            qi = q.make_image().convert("RGB")
            scene.paste(qi, (330, 250))
        except Exception:
            pass
        self.scene = scene
        self.font = T.font("semibold", 40)

    def configure(self, kind, opts):
        self.kind, self.opts = kind, dict(opts)
        self.size = preview_size(opts["aspect"], 640 if kind == "qr" else 320) if kind != "video" else (320, 180)
        self.started = True

    def set_zoom(self, opts):
        self.opts = dict(opts)

    def set_controls(self, opts, kind):
        self.opts = dict(opts)

    def stop(self):
        self.started = False

    def _render(self, size):
        t = time.monotonic() - self.t0
        dx, dy = math.sin(t * 0.7) * 30, math.cos(t * 0.5) * 18
        box = (60 + dx, 45 + dy, 900 + dx, 675 + dy)
        im = self.scene.crop(tuple(int(v) for v in box))
        d = ImageDraw.Draw(im)
        d.text((40, 560), time.strftime("%H:%M:%S"), font=self.font, fill=(255, 255, 255))
        o = self.opts
        if o.get("look") in ("mono", "noir"):
            im = ImageOps.grayscale(im).convert("RGB")
        if o.get("ev"):
            from PIL import ImageEnhance
            im = ImageEnhance.Brightness(im).enhance(2 ** (o["ev"] / 2))
        im = soft_crop(im, o.get("zoom", 1.0), o.get("aspect", (4, 3)))
        return im.resize(size, Image.BILINEAR)

    def next_frame(self, timeout, want):
        time.sleep(1 / 24)
        md = {"ExposureTime": 8333, "AnalogueGain": 1.8, "DigitalGain": 1.0, "ColourTemperature": 5200, "Lux": 400}
        img = self._render(self.size) if want or self.rec else None
        if self.rec and img is not None:
            self._rec_frame(img)
        return img, md

    def capture_stills(self, n, size, opts, on_shot):
        time.sleep(0.4)
        self.opts = dict(opts)
        for i in range(n):
            on_shot(i, ("pil", self._render(size)), {"ExposureTime": 8333, "AnalogueGain": 1.8}, hw_crop=True)

    def start_video(self, path, opts, audio):
        import av
        c = av.open(path, "w")
        s = c.add_stream("mpeg4", rate=24)
        s.width, s.height, s.pix_fmt = 320, 180, "yuv420p"
        self.rec = (c, s)

    def _rec_frame(self, img):
        import av
        c, s = self.rec
        fr = av.VideoFrame.from_image(img.resize((320, 180)))
        for p in s.encode(fr):
            c.mux(p)

    def stop_video(self):
        if self.rec:
            c, s = self.rec
            self.rec = None
            for p in s.encode():
                c.mux(p)
            c.close()

    def close(self):
        self.stop_video()


# ---------------------------------------------------------------- the camera worker
class Camera:
    """Owns the camera on one worker thread. The UI asks for things through post(); results
    come back through app.call_soon, and new preview frames wake the app."""

    def __init__(self, app, prefs):
        self.app, self.prefs = app, prefs
        self.kind = None
        self.zoom = 1.0
        self.view = (W, H)
        self.frame = None          # (PIL image sized for the view, metadata, frame number)
        self.seq = self.shown = 0
        self.md = {}
        self.state = "starting"    # starting | live | error
        self.error = ""
        self.busy = None
        self.model = ""
        self.sensor = (0, 0)
        self.hw_zoom = False
        self.rpi = True
        self.recording = None      # {"path", "t0", "audio"}
        self.qr_sink = None
        self.fps = 0.0
        self._q = queue.Queue()
        self._paused = False
        self._quit = False
        if os.environ.get("WAVE_CAMERA_FAKE"):
            self.drv = FakeDriver()
        elif prefs.get("mode") == "video" or os.environ.get("WAVE_CAMERA_PICAMERA2"):
            self.drv = PicamDriver()             # video records through picamera2's encoders
        else:
            self.drv = LibcamDriver()            # photos, time-lapse, QR: libcamera directly
        self._thread = threading.Thread(target=self._run, name="camera", daemon=True)
        self._thread.start()

    # -- options as the driver sees them
    def opts(self, kind=None):
        p = self.prefs
        kind = kind or self.kind
        r = self.rot()
        hw = getattr(self.drv, "hw_transform", False)
        return {"ev": p["ev"], "look": p["look"], "wb": p["wb"], "iso": p["iso"], "shutter": p["shutter"],
                "zoom": self.zoom, "vres": p["vres"], "view": self.stream_view(),
                "aspect": (16, 9) if kind == "video" else ASPECTS.get(p["aspect"], (4, 3)),
                # flips the ISP does for free: 180 degrees = both, mirror = one more horizontal
                "hflip": hw and ((r in (180, 270)) ^ p["mirror"]), "vflip": hw and r in (180, 270)}

    def stream_view(self):
        """The preview stream's size: the view's, before a software quarter turn."""
        vw, vh = self.view
        return (vh, vw) if self.residual()[0] in (90, 270) else (vw, vh)

    def rot(self):
        """Rotation to apply: the camera's mounting (the CardputerZero's camera sits upside
        down) plus the Rotate setting."""
        return (self.prefs["rotate"] + getattr(self.drv, "base_rotation", 0)) % 360

    def residual(self):
        """(rotate, mirror) still to do in software after the ISP's flips."""
        r, m = self.rot(), self.prefs["mirror"]
        if getattr(self.drv, "hw_transform", False):
            return (90 if r in (90, 270) else 0), False
        return r, m

    # -- requests from the UI thread
    def post(self, fn, *args, done=None):
        self._q.put((fn, args, done))

    def set_kind(self, kind):
        self.post(self._configure, kind)

    def update(self, reconfigure=False):
        self.post(self._configure if reconfigure else self._controls, self.kind)

    def set_zoom(self, z):
        self.zoom = z
        self.post(self._zoom)

    def pause(self):
        self.post(self._pause, True)

    def resume(self):
        self.post(self._pause, False)

    def close(self):
        self._quit = True
        self._q.put(None)
        # a photo still being saved finishes first (the worker ends right after it; otherwise
        # at once): leaving the app never loses a picture that was taken
        self._thread.join(timeout=15)

    # -- worker side
    def _use_picamera2(self, why):
        """Hand the camera from the direct driver to picamera2 (video, or the direct way failed)."""
        PERF.step(f"switching to picamera2 ({why})", once=False)
        old = self.drv
        try:
            old.close()
        except Exception:
            pass
        self.drv = PicamDriver()
        self.drv.open()
        self._adopt()
        PERF.step("picamera2 ready", once=False)

    def _adopt(self):
        self.model, self.sensor = self.drv.model, self.drv.sensor
        self.hw_zoom = self.drv.hw_zoom
        self.rpi = self.drv.rpi

    def _run(self):
        try:
            try:
                self.drv.open()
            except NoCamera:
                raise
            except Exception as e:
                if not getattr(self.drv, "direct", False):
                    raise
                self._note_fallback(e)
                self._use_picamera2("libcamera: " + (str(e) or type(e).__name__)[:80])
            self._adopt()
        except Exception as e:
            self._fail(e)
            return
        n, t_fps = 0, time.monotonic()
        errors = 0
        while not self._quit:
            if not self._drain(block=self._paused or self.kind is None):
                break
            if self._paused or self.kind is None or self.state != "live":
                continue
            # prepare the next frame while the screen shows this one (one ahead, never more):
            # waiting for the screen first dropped every frame that came in meanwhile (half)
            want = self.frame is None or self.shown >= self.seq - 1 or self.qr_sink is not None
            try:
                got = self.drv.next_frame(0.25, want)
                errors = 0
            except Exception as e:
                errors += 1
                if errors >= 8:
                    self._fail(e)
                    return
                time.sleep(0.1)
                continue
            if got is None:
                continue
            img, md = got
            self.md = md
            PERF.frame()
            if img is not None:
                PERF.step("first frame from the camera")
            n += 1
            now = time.monotonic()
            if now - t_fps >= 1.0:
                self.fps, n, t_fps = n / (now - t_fps), 0, now
            if img is not None:
                self._publish(img, md)
        try:
            self.drv.close()
        except Exception:
            pass

    def _drain(self, block):
        while True:
            try:
                item = self._q.get(timeout=0.1) if block else self._q.get_nowait()
            except queue.Empty:
                return True
            if item is None:
                return False
            fn, args, done = item
            try:
                res = fn(*args)
            except Exception as e:
                res = e
            if done:
                self.app.call_soon(lambda done=done, res=res: done(res))
            self.app.wake()
            block = False

    def _fail(self, e):
        self.state = "error"
        if isinstance(e, NoCamera):
            self.error = "nocam"
        elif isinstance(e, ImportError):
            self.error = "The camera library (picamera2) is missing."
        elif out_of_memory(e):
            mem = camera_memory()
            have = f" ({mem[0]} MB of {mem[1]} MB free)" if mem else ""
            self.error = (f"Not enough camera memory{have}. Close other apps that use the camera, "
                          "or restart the device, then open Camera again.")
        else:
            msg = str(e) or e.__class__.__name__
            self.error = ("The camera is busy: another app is using it. Close it and open Camera again."
                          if "busy" in msg.lower() or "acquire" in msg.lower() else msg)
        try:                                          # the details, for a bug report
            import traceback
            os.makedirs(CACHE, exist_ok=True)
            with open(os.path.join(CACHE, "last-error.txt"), "w") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  camera memory (free, total MB): {camera_memory()}\n")
                traceback.print_exception(type(e), e, e.__traceback__, file=f)
        except Exception:
            pass
        self.app.wake()

    def _configure(self, kind):
        if self.state == "error":
            return
        self.kind = kind
        self.state = "starting"
        self.frame = None
        self.app.wake()
        try:
            if kind == "video" and getattr(self.drv, "direct", False):
                self._use_picamera2("video")
            PERF.step(f"configuring ({kind})", once=False)
            try:
                self.drv.configure(kind, self.opts(kind))
            except Exception as e:
                if not getattr(self.drv, "direct", False) or out_of_memory(e):
                    raise
                self._note_fallback(e)
                self._use_picamera2("libcamera: " + (str(e) or type(e).__name__)[:80])
                self.drv.configure(kind, self.opts(kind))
            PERF.step(f"camera running ({kind})", once=False)
        except Exception as e:
            self._fail(e)
            raise
        self.state = "live"

    def _note_fallback(self, e):
        """The direct way failed on this camera: keep the details (picamera2 takes over)."""
        try:
            import traceback
            os.makedirs(CACHE, exist_ok=True)
            with open(os.path.join(CACHE, "direct-error.txt"), "w") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  libcamera directly failed, using picamera2\n")
                traceback.print_exception(type(e), e, e.__traceback__, file=f)
        except Exception:
            pass

    def _controls(self, kind):
        if self.state == "live":
            self.drv.set_controls(self.opts(kind), kind)

    def _zoom(self):
        if self.state == "live":
            self.drv.set_zoom(self.opts())

    def _pause(self, on):
        """Stop the sensor while another screen is in front (saves power and CPU)."""
        if on == self._paused or self.state == "error":
            return
        self._paused = on
        if on and self.recording is None:
            try:
                self.drv.stop()
            except Exception:
                pass
        elif not on and self.kind and not getattr(self.drv, "started", False):
            self._configure(self.kind)

    def _publish(self, img, md):
        r, m = self.residual()
        img = orient(img, r, m)
        if not self.hw_zoom:
            img = soft_crop(img, self.zoom, self.opts()["aspect"])
        sink = self.qr_sink
        if sink:
            sink(img)
        vw, vh = self.view
        close = abs(img.width - vw) <= 8 and abs(img.height - vh) <= 8 and img.width <= W and img.height <= H
        fit = img if close else img.resize(fit_size(img.size, self.view), Image.BILINEAR)
        self.seq += 1
        self.frame = (fit, md, self.seq)
        self.app.wake()

    # -- photos (worker)
    def photo_size(self, res=None, native=False):
        """Pixels of a photo at size `res` in the chosen shape (native: the sensor's shape,
        for cameras that are cropped in software afterwards)."""
        sw, sh = self.sensor
        s = PHOTO_RES.get(res or self.prefs["res"], 1.0)
        a, b = (sw, sh) if native else ASPECTS.get(self.prefs["aspect"], (4, 3))
        if abs(a / b - sw / sh) < 0.01:                  # the sensor's own shape: its exact size
            return int(sw * s) // 2 * 2, int(sh * s) // 2 * 2
        w = sw * s
        hh = w * b / a
        if hh > sh * s:
            hh = sh * s
            w = hh * a / b
        return int(w) // 2 * 2, int(hh) // 2 * 2

    def take(self, count, folder, prefix, res=None, quality=None):
        """Capture `count` photos into `folder` -> list of paths (worker)."""
        os.makedirs(folder, exist_ok=True)
        if free_bytes(folder) < 30 * 1024 * 1024:
            raise OSError("Storage is full: free some space (Files) and try again.")
        size = self.photo_size(res)
        quality = quality or self.prefs["quality"]
        r, m = self.residual()
        orientation = exif_orientation(r, m)
        paths = []

        def on_shot(i, shot, md, hw_crop):
            when = datetime.now()
            if not hw_crop:                              # no ISP crop: cut it from the full frame
                img = soft_crop(shot_image(shot), self.zoom, ASPECTS.get(self.prefs["aspect"], (4, 3)))
                shot = ("pil", img)
            jpeg = encode_jpeg(shot, quality)
            if shot[0] in ("pil", "ycc"):
                w, h = shot[1].size
            elif shot[0] == "rgb":
                h, w = shot[1].shape[:2]
            else:
                h, w = shot[1].shape
            data = with_exif(jpeg, exif_bytes(md, orientation, (w, h), when))
            name = f"{prefix}_{when.strftime('%Y%m%d_%H%M%S')}" + (f"_{i + 1}" if count > 1 else "") + ".jpg"
            path = unique(os.path.join(folder, name))
            tmp = os.path.join(folder, "." + os.path.basename(path) + ".part")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            paths.append(path)
            self.app.wake()
        self.busy = "Hold still…" if (self.prefs["shutter"] or 0) >= 1 / 8 else None
        res = res or self.prefs["res"]
        try:
            for attempt in (res, "medium"):
                size = self.photo_size(attempt, native=not self.hw_zoom)
                try:
                    self.drv.capture_stills(count, size, self.opts("photo"), on_shot)
                    break
                except Exception:
                    try:                                  # the preview again, whatever happened
                        self.drv.configure(self.kind, self.opts())
                    except Exception as e:
                        self._fail(e)
                        raise
                    # 8 MP needs ~25 MB of camera memory: when that is short, try 2 MP once
                    if paths or attempt == "medium" or res in ("medium", "small"):
                        raise
        finally:
            self.busy = None
        return paths

    # -- video (worker)
    def start_video(self, path, audio):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if free_bytes(os.path.dirname(path)) < 100 * 1024 * 1024:
            raise OSError("Storage is full: free some space (Files) and try again.")
        ok_audio = audio and audio_available()
        try:
            self.drv.start_video(path, self.opts("video"), ok_audio)
        except Exception:
            if not ok_audio:
                raise
            ok_audio = False
            self.drv.start_video(path, self.opts("video"), False)
        self.recording = {"path": path, "t0": time.monotonic(), "audio": ok_audio}
        return ok_audio

    def stop_video(self):
        rec, self.recording = self.recording, None
        self.drv.stop_video()
        return rec


_AUDIO = None


def audio_available():
    """Is there a microphone PipeWire/Pulse can record from? (checked once)"""
    global _AUDIO
    if _AUDIO is None:
        _AUDIO = False
        try:
            out = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True,
                                 timeout=4).stdout
            _AUDIO = any(ln.split("\t")[1:2] and ".monitor" not in ln and "null" not in ln.lower()
                         for ln in out.splitlines())
        except Exception:
            _AUDIO = False
    return _AUDIO


# ---------------------------------------------------------------- QR codes
def qr_reader():
    """The barcode library: zxing-cpp (Debian python3-zxing-cpp) or pyzbar; None if missing."""
    try:
        import zxingcpp

        def read(img):
            out = []
            for r in zxingcpp.read_barcodes(img):
                p = r.position
                pts = [(p.top_left.x, p.top_left.y), (p.top_right.x, p.top_right.y),
                       (p.bottom_right.x, p.bottom_right.y), (p.bottom_left.x, p.bottom_left.y)]
                out.append((r.text, str(r.format).split(".")[-1], pts))
            return out
        return read
    except ImportError:
        pass
    try:
        from pyzbar import pyzbar

        def read(img):
            out = []
            for r in pyzbar.decode(img.convert("L")):
                x, y, w, h = r.rect
                out.append((r.data.decode("utf-8", "replace"), r.type,
                            [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]))
            return out
        return read
    except ImportError:
        return None


def parse_wifi(text):
    """WIFI:T:WPA;S:name;P:secret;H:false;;  -> {"ssid", "password", "type", "hidden"} or None.
    Backslash escapes ; , : and \\ inside values."""
    if text[:5].upper() != "WIFI:":
        return None
    fields, cur, esc = {}, "", False
    for ch in text[5:] + ";":
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ";":
            if ":" in cur:
                k, v = cur.split(":", 1)
                fields.setdefault(k.strip().upper(), v)
            cur = ""
        else:
            cur += ch
    if not fields.get("S"):
        return None
    return {"ssid": fields["S"], "password": fields.get("P", ""), "type": fields.get("T", "WPA").upper() or "WPA",
            "hidden": fields.get("H", "").lower() == "true"}


class QRWorker:
    """Reads codes from preview frames on its own thread (the preview never waits for it)."""

    def __init__(self, app, reader, on_found):
        self.app, self.reader, self.on_found = app, reader, on_found
        self.img = None
        self.ev = threading.Event()
        self.quit = False
        self.last = (None, 0.0)
        self.boxes = []          # (points, frame size, time) of the latest code, for the overlay
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self, img):
        self.img = img
        self.ev.set()

    def _run(self):
        while not self.quit:
            self.ev.wait(1.0)
            self.ev.clear()
            img, self.img = self.img, None
            if img is None or self.quit:
                continue
            try:
                found = self.reader(img)
            except Exception:
                found = []
            if found:
                text, fmt, pts = found[0]
                self.boxes = [(pts, img.size, time.monotonic())]
                if text and (text != self.last[0] or time.monotonic() - self.last[1] > 4):
                    self.last = (text, time.monotonic())
                    self.app.call_soon(lambda t=text, f=fmt: self.on_found(t, f))
                self.app.wake()
            time.sleep(0.15)

    def stop(self):
        self.quit = True
        self.ev.set()


# ---------------------------------------------------------------- phone sharing
SHARE_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WAVE · Camera</title>
<style>*{{box-sizing:border-box}}body{{margin:0;background:#000;color:#f5f5f7;
font:15px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:16px}}
h1{{font-size:20px;margin:0 0 2px;font-weight:600}}.sub{{color:#8e8e93;font-size:13px;margin-bottom:16px}}
.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}}
a.c{{display:block;border-radius:12px;overflow:hidden;background:#111;border:1px solid #232326;
color:#d1d1d6;text-decoration:none;font-size:12px}}a.c img{{width:100%;aspect-ratio:4/3;object-fit:cover;display:block}}
a.c span{{display:block;padding:6px 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.v{{position:relative}}.v:after{{content:"▶";position:absolute;left:8px;top:8px;background:#000a;
border-radius:8px;padding:2px 8px}}</style></head><body>
<h1>Camera</h1><div class="sub">CardputerZero · WAVE OS · tap a photo, then save it</div>
<div class="g">{cells}</div></body></html>"""


class CameraShare:
    """Photos and videos for your phone: a page on this device's Wi-Fi address with a random
    token, through the same phone-link server as Terminal's paste (stops after 15 min idle)."""

    def __init__(self, app):
        self.app = app
        from wavekit import phone                  # its web server loads only when sharing
        self.link = phone.PhoneLink(app, on_text=lambda *a: None, title="Camera", get_hook=self._get)

    def url(self, item=None):
        u = self.link.start()
        if u and item is not None:
            u += "/f/" + urllib.parse.quote(item.kind[0] + "/" + item.name)
        return u

    def _resolve(self, ref):
        ref = urllib.parse.unquote(ref)
        if "/" not in ref:
            return None
        kind, name = ref.split("/", 1)
        d = {"p": PHOTOS, "v": VIDEOS}.get(kind)
        if not d or name != os.path.basename(name) or name.startswith("."):
            return None
        p = os.path.join(d, name)
        return p if os.path.isfile(p) else None

    def _get(self, h, parts):
        if not parts or parts == [""]:
            cells = []
            for it in list_media()[:300]:
                ref = urllib.parse.quote(it.kind[0] + "/" + it.name)
                cls = "c v" if it.kind == "video" else "c"
                cells.append(f'<a class="{cls}" href="f/{ref}"><img loading="lazy" src="t/{ref}">'
                             f'<span>{html.escape(it.name)} · {fmt_bytes(it.size)}</span></a>')
            body = SHARE_PAGE.format(cells="".join(cells) or "<p>No photos yet.</p>").encode()
            h.send_response(200)
            h.send_header("Content-Type", "text/html; charset=utf-8")
            h.send_header("Content-Length", str(len(body)))
            h.send_header("Cache-Control", "no-store")
            h.end_headers()
            h.wfile.write(body)
            return True
        if len(parts) >= 3 and parts[0] in ("f", "t"):
            p = self._resolve("/".join(parts[1:]))
            if not p:
                return False
            if parts[0] == "t":
                kind = "photo" if parts[1] == "p" else "video"
                th = make_thumb(Item(p, kind, os.stat(p)))
                if th is None:
                    return False
                b = io.BytesIO()
                th.save(b, "JPEG", quality=80)
                data = b.getvalue()
                h.send_response(200)
                h.send_header("Content-Type", "image/jpeg")
                h.send_header("Content-Length", str(len(data)))
                h.end_headers()
                h.wfile.write(data)
                return True
            send_file(h, p)
            return True
        return False


def send_file(h, path):
    """A file with HTTP Range support (phones' video players ask for byte ranges)."""
    size = os.path.getsize(path)
    ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4",
             ".mov": "video/quicktime", ".mkv": "video/x-matroska"}.get(os.path.splitext(path)[1].lower(),
                                                                       "application/octet-stream")
    start, end = 0, size - 1
    rng = h.headers.get("Range", "")
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        else:
            start = max(0, size - int(m.group(2)))
        end = min(end, size - 1)
        if start > end:
            h.send_response(416)
            h.send_header("Content-Range", f"bytes */{size}")
            h.end_headers()
            return
        h.send_response(206)
        h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    else:
        h.send_response(200)
    h.send_header("Content-Type", ctype)
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Length", str(end - start + 1))
    h.send_header("Content-Disposition", f'inline; filename="{os.path.basename(path)}"')
    h.end_headers()
    with open(path, "rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(65536, left))
            if not chunk:
                break
            h.wfile.write(chunk)
            left -= len(chunk)


def share_screen(app, share, item=None):
    from wavekit import phone
    url = share.url(item)
    if not url:
        app.push(ui.Message("No network", "Connect to Wi-Fi first (Settings > Wi-Fi), then try again.", "wifi"))
        return
    what = f"“{item.name}”" if item else "your photos and videos"
    if phone.in_emulator():
        cap = f"Open this on your computer to get {what}:\n{url}"
    else:
        cap = f"Scan with your phone (same Wi-Fi) to get {what}; tap and hold to save.\n{url}"
    app.push(ui.QRScreen("Send to phone", url, cap, "phone"))


# ---------------------------------------------------------------- settings
def _onoff(v):
    return "On" if v else "Off"


SETTINGS = [
    # key, label, values, format, modes
    ("timer", "Self-timer", [0, 3, 10], lambda v: f"{v} s" if v else "Off", ("photo",)),
    ("burst", "Burst", [1, 3, 5, 10], lambda v: f"{v} photos" if v > 1 else "Off", ("photo",)),
    ("aspect", "Shape", ["4:3", "16:9", "1:1"], str, ("photo", "lapse")),
    ("res", "Photo size", ["max", "medium", "small"], None, ("photo",)),
    ("vres", "Video size", ["1080p", "720p", "480p"], str, ("video",)),
    ("mic", "Sound", [True, False], _onoff, ("video",)),
    ("interval", "Every", [1, 2, 5, 10, 30, 60], lambda v: f"{v} s", ("lapse",)),
    ("lapse_video", "Make a video", [True, False], lambda v: "Yes" if v else "No, keep photos", ("lapse",)),
    ("ev", "Exposure", EV_STEPS, fmt_ev, ("photo", "video", "lapse")),
    ("iso", "ISO", ISO_STEPS, lambda v: str(v) if v else "Auto", ("photo", "video", "lapse")),
    ("shutter", "Shutter", SHUTTER_STEPS, fmt_shutter, ("photo", "lapse")),
    ("wb", "White balance", list(WB), WB.get, ("photo", "video", "lapse")),
    ("look", "Look", list(LOOKS), str.capitalize, ("photo", "video", "lapse")),
    ("grid", "Grid", [True, False], _onoff, ("photo", "video", "lapse")),
    ("hist", "Histogram", [False, True], _onoff, ("photo", "video", "lapse")),
    ("info", "Exposure readout", [False, True], _onoff, ("photo", "video", "lapse")),
    ("click", "Camera sounds", [True, False], _onoff, MODES),
    ("rotate", "Rotate", [0, 90, 180, 270], lambda v: f"{v}°", MODES),
    ("mirror", "Mirror", [False, True], _onoff, MODES),
]
RECONFIGURE = {"aspect", "vres", "rotate", "mirror", "shutter"}     # need the camera set up again


class QuickSettings(ui.Screen):
    """Settings over the live picture: ▲▼ choose, ◀▶ change; changes apply at once."""

    def __init__(self, vf):
        super().__init__()
        self.vf = vf
        self.rows = [s for s in SETTINGS if vf.mode in s[4]]
        self.sel, self.top = 0, 0

    def fmt(self, s, v):
        if s[0] == "res":
            w, h = self.vf.cam.photo_size(v) if self.vf.cam.sensor[0] else (0, 0)
            mp = w * h / 1e6
            return f"{mp:.0f} MP" if mp >= 1.5 else f"{mp:.1f} MP"
        return s[3](v)

    def on_key(self, k):
        k = self.vf.nav(k)
        n = len(self.rows)
        if k.is_("up"):
            self.sel = (self.sel - 1) % n
        elif k.is_("down"):
            self.sel = (self.sel + 1) % n
        elif k.is_("left", "right", "enter", "space"):
            s = self.rows[self.sel]
            vals = s[2]
            cur = self.vf.prefs[s[0]]
            i = vals.index(cur) if cur in vals else 0
            i = (i + (-1 if k.is_("left") else 1)) % len(vals)
            self.vf.change(s[0], vals[i])
        elif k.is_("esc", "backspace", "tab") or (k.char and k.char.lower() == "q"):
            self.app.pop(self)
            return
        vis = 7
        self.top = max(0, min(self.top, self.sel, n - vis))
        if self.sel >= self.top + vis:
            self.top = self.sel - vis + 1

    def draw(self, c):
        self.vf.draw(c, overlay=True)
        x0, y0, x1 = W - 168, 4, W - 4
        rh, vis = 19, 7
        y1 = y0 + 24 + rh * vis + 4
        img = c.img
        img.paste(ui._solid(x1 - x0, y1 - y0, (8, 8, 9)), (x0, y0), _round_alpha(x1 - x0, y1 - y0, 10, 225))
        c.text((x0 + 10, y0 + 6), "Settings", "semibold", 11, T.TEXT)
        c.text((x1 - 10, y0 + 7), MODE_NAME[self.vf.mode].title(), "medium", 9, T.DIM, "ra")
        for i in range(self.top, min(len(self.rows), self.top + vis)):
            s = self.rows[i]
            y = y0 + 24 + (i - self.top) * rh
            val = self.fmt(s, self.vf.prefs[s[0]])
            if i == self.sel:
                img.paste(ui._solid(x1 - x0 - 8, rh - 2, T.SEL), (x0 + 4, y), T.rrect_mask(x1 - x0 - 8, rh - 2, 6))
                c.text((x0 + 10, y + 3), s[1], "medium", 10, T.SEL_TEXT)
                c.text((x1 - 12, y + 3), f"‹ {val} ›", "semibold", 10, T.SEL_TEXT, "ra")
            else:
                c.text((x0 + 10, y + 3), s[1], "regular", 10, T.DIM)
                c.text((x1 - 12, y + 3), val, "medium", 10, T.TEXT, "ra")
        if len(self.rows) > vis:                                   # scroll position
            th = max(10, (rh * vis) * vis // len(self.rows))
            ty = y0 + 24 + (rh * vis - th) * self.top // max(1, len(self.rows) - vis)
            img.paste(ui._solid(2, th, T.FAINT), (x1 - 3, ty))
        c.footer((("▲▼", "Choose"), ("◀▶", "Change"), ("Tab", "Close")))


@__import__("functools").lru_cache(32)
def _round_alpha(w, h, r, a):
    m = T.rrect_mask(w, h, r).point(lambda v: v * a // 255)
    return m


# ---------------------------------------------------------------- the viewfinder
class Viewfinder(ui.Screen):
    def __init__(self):
        super().__init__()
        self.prefs = load_prefs()
        self.mode = self.prefs["mode"]
        self.cam = None
        self.share = None
        self.countdown = None          # (end time, total seconds)
        self.lapse = None              # {"dir", "n", "next", "t0", "video"}
        self.flash_t = 0.0
        self.last_thumb = None         # (PIL thumb, time shown)
        self.hint_until = time.monotonic() + 6
        self.mode_anim = (self.mode, self.mode, 0.0)   # from, to, t0
        self.zoom_shown = 0.0
        self.qr = None                 # QRWorker
        self.qr_result = None          # (text, format, time)
        self.making = None             # progress text while the time-lapse video is made
        self.saving = 0                # captures in flight
        self._layers = {}              # cached bar layers: name -> (key, RGBA image, box)
        self._free = {}                # folder -> (time, free bytes)
        self._dirty_prefs = False

    # -- life cycle
    def on_show(self):
        if self.cam is None:
            PERF.step("viewfinder opened")
            import atexit
            atexit.register(self.shutdown)              # also when the app is closed from outside
            self.cam = Camera(self.app, self.prefs)
            self._set_view()
            self.cam.set_kind(self.kind())
            self._load_last_thumb()
            if self.mode == "qr":
                self._qr_start()
        else:
            self.cam.resume()

    def on_hide(self):
        if self not in self.app.stack:
            self.shutdown()
            return
        # on_hide runs before the new screen is on the stack: look at it on the next turn
        self.app.call_soon(self._after_hide)

    def _after_hide(self):
        top = self.app.stack[-1] if self.app.stack else None
        if top is self or isinstance(top, QuickSettings) or not self.cam:
            return
        if self.cam.recording is None and self.lapse is None and not self.saving:
            self.cam.pause()

    def shutdown(self):
        if self.cam and self.cam.recording:
            self.cam.post(self.cam.stop_video)
        lp, self.lapse = self.lapse, None
        if lp and lp["video"] and os.path.isdir(lp["dir"]):
            # closing in the middle of a time-lapse: keep its frames where Photos and Files see them
            try:
                shutil.move(lp["dir"], unique(os.path.join(PHOTOS, "TimeLapse_" + lp["stamp"])))
            except OSError:
                pass
        if self.qr:
            self.qr.stop()
        if self.cam:
            self.cam.close()
            self.cam = None
        if self.share:
            self.share.link.stop()
        self._save_prefs()

    def _save_prefs(self):
        p = dict(self.prefs)
        p["mode"] = self.mode
        save_prefs(p)

    def kind(self):
        return {"photo": "photo", "lapse": "photo", "video": "video", "qr": "qr"}[self.mode]

    def _set_view(self):
        if self.cam:
            a = (16, 9) if self.mode == "video" else ASPECTS.get(self.prefs["aspect"], (4, 3))
            if self.cam.residual()[0] in (90, 270):
                a = (a[1], a[0])
            self.cam.view = fit_size(a, (W, H))

    @property
    def tick(self):
        now = time.monotonic()
        if self.countdown:
            return 0.05
        if self.cam is None or self.cam.state != "live":
            # the spinner while the camera starts: every redraw holds Python's lock, which the
            # camera's start-up (same process) is waiting for
            return 0.12
        if self.cam.recording or self.lapse or self.making or self.saving:
            return 0.25
        if now < self.hint_until or now - self.zoom_shown < 1.5 or self.qr_result:
            return 0.5
        return None

    @property
    def animating(self):
        now = time.monotonic()
        return now - self.flash_t < 0.25 or now - self.mode_anim[2] < 0.25 or (
            self.last_thumb is not None and now - self.last_thumb[1] < 0.4)

    # -- keys
    def nav(self, k):
        """Plain f/x/z/c as arrows (the viewfinder never types text)."""
        if k.char and not k.ctrl and not k.alt and k.char in VF_KEYS:
            return ui._K(VF_KEYS[k.char]) if hasattr(ui, "_K") else k
        return k

    def on_key(self, k):
        k = self.nav(k)
        busy = self.cam is None or self.cam.recording is not None or self.lapse is not None
        ch = (k.char or "").lower() if not k.ctrl else ""
        if k.is_("esc", "backspace"):
            if self.countdown:
                self.countdown = None
                return
            if self.cam and self.cam.recording:
                self.stop_video()
                return
            if self.lapse:
                self.stop_lapse()
                return
            if self.qr_result:
                self.qr_result = None
                return
            self.app.pop(self)
            return
        if k.is_("enter", "space"):
            if self.mode == "qr":
                self.qr_action()
            else:
                self.shutter()
            return
        if k.is_("left", "right") and not busy and not self.countdown:
            i = MODES.index(self.mode) + (-1 if k.is_("left") else 1)
            if 0 <= i < len(MODES):
                self.set_mode(MODES[i])
            return
        if k.is_("up", "down", "pgup", "pgdn") or ch in ("+", "=", "-"):
            up = k.is_("up", "pgup") or ch in ("+", "=")
            self.change_zoom(up)
            return
        if k.is_("tab"):
            self.app.push(QuickSettings(self))
            return
        if ch in "1234" and ch and not busy:
            self.set_mode(MODES[int(ch) - 1])
            return
        if ch == "p" and not busy:
            self.open_gallery()
        elif ch == "h" or k.is_("help"):
            self.hint_until = time.monotonic() + 8 if time.monotonic() > self.hint_until else 0
        elif ch == "t" and self.mode == "photo":
            self.change("timer", {0: 3, 3: 10, 10: 0}[self.prefs["timer"]], quiet=False)
        elif ch == "b" and self.mode == "photo":
            self.change("burst", {1: 3, 3: 5, 5: 10, 10: 1}[self.prefs["burst"]], quiet=False)
        elif ch == "g":
            self.change("grid", not self.prefs["grid"], quiet=False)
        elif ch == "i":
            self.change("info", not self.prefs["info"], quiet=False)
        elif ch == "l":
            looks = list(LOOKS)
            self.change("look", looks[(looks.index(self.prefs["look"]) + 1) % len(looks)], quiet=False)
        elif ch == "w":
            wbs = list(WB)
            self.change("wb", wbs[(wbs.index(self.prefs["wb"]) + 1) % len(wbs)], quiet=False)
        elif ch == "e":
            i = EV_STEPS.index(self.prefs["ev"]) if self.prefs["ev"] in EV_STEPS else 6
            self.change("ev", EV_STEPS[(i + 1) % len(EV_STEPS)] if not k.shift else EV_STEPS[max(0, i - 1)],
                        quiet=False)
        elif ch == "0":
            self.change_zoom(None)

    def change(self, key, val, quiet=True):
        self.prefs[key] = val
        self._save_prefs()
        if not self.cam:
            return
        if key in ("aspect", "rotate", "mirror", "vres"):
            self._set_view()
        if key in RECONFIGURE:
            self.cam.update(reconfigure=True)
        elif key in ("ev", "iso", "wb", "look"):
            self.cam.update()
        if not quiet:
            label = next((s for s in SETTINGS if s[0] == key), None)
            if label:
                f = label[3] or str
                self.app.toast(f"{label[1]}: {f(val) if key != 'res' else val}")

    def set_mode(self, mode):
        if mode == self.mode:
            return
        old_kind = self.kind()
        self.mode_anim = (self.mode, mode, time.monotonic())
        self.mode = mode
        self.qr_result = None
        self._set_view()
        if self.kind() != old_kind:
            self.cam.set_kind(self.kind())
        if mode == "qr":
            self._qr_start()
        elif self.qr:
            self.qr.stop()
            self.qr = None
            self.cam.qr_sink = None
        self._save_prefs()

    def change_zoom(self, up):
        if not self.cam:
            return
        steps = [1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0]
        z = self.cam.zoom
        if up is None:
            z = 1.0
        elif up:
            z = next((s for s in steps if s > z + 1e-6), steps[-1])
        else:
            z = next((s for s in reversed(steps) if s < z - 1e-6), steps[0])
        self.cam.set_zoom(z)
        self.zoom_shown = time.monotonic()

    # -- shooting
    def shutter(self):
        cam = self.cam
        if not cam or cam.state != "live":
            return
        if self.mode == "video":
            if cam.recording:
                self.stop_video()
            else:
                self.start_video()
            return
        if self.mode == "lapse":
            if self.lapse:
                self.stop_lapse()
            else:
                self.start_lapse()
            return
        if self.countdown:                       # a second press shoots now
            self.countdown = None
            self._fire()
            return
        if self.prefs["timer"]:
            self.countdown = (time.monotonic() + self.prefs["timer"], self.prefs["timer"])
            self._last_beep = None
            return
        self._fire()

    def _fire(self):
        n = self.prefs["burst"] if self.mode == "photo" else 1
        if self.prefs["click"]:
            play("shutter")
        self.flash_t = time.monotonic()
        self.saving += 1
        self.cam.post(self.cam.take, n, PHOTOS, "IMG", done=self._taken)

    def _taken(self, res):
        self.saving = max(0, self.saving - 1)
        if isinstance(res, Exception):
            self.app.push(ui.Message("Photo not saved", str(res) or res.__class__.__name__, "cross"))
            return
        if res:
            self._thumb_of(res[-1])
            self.app.toast(f"Saved {len(res)} photos" if len(res) > 1 else "Saved")

    def _thumb_of(self, path):
        def work():
            try:
                th = make_thumb(Item(path, "photo", os.stat(path)))
                if th:
                    self.last_thumb = (th.resize((48, 36), Image.BILINEAR), time.monotonic())
                    self.app.wake()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _load_last_thumb(self):
        def work():
            items = list_media()
            if items:
                try:
                    th = make_thumb(items[0])
                    if th:
                        self.last_thumb = (th.resize((48, 36), Image.BILINEAR), 0.0)
                        self.app.wake()
                except Exception:
                    pass
        threading.Thread(target=work, daemon=True).start()

    # -- video
    def start_video(self):
        path = unique(os.path.join(VIDEOS, f"VID_{stamp()}.mp4"))
        if self.prefs["click"]:
            play("rec")

        def done(res):
            if isinstance(res, Exception):
                if self.cam:
                    self.cam.recording = None
                self.app.push(ui.Message("Can't record", str(res) or res.__class__.__name__, "cross"))
                return
            if self.prefs["mic"] and not res:
                self.app.toast("Recording without sound (no microphone)")
            if self.cam and self.cam.frame:
                save_thumb_from(self.cam.frame[0], "video", os.path.basename(path))
        self.cam.post(self.cam.start_video, path, self.prefs["mic"], done=done)
        self.cam.recording = {"path": path, "t0": time.monotonic(), "audio": False}   # shown at once

    def stop_video(self):
        if self.prefs["click"]:
            play("stop")

        def done(res):
            if isinstance(res, Exception):
                self.app.push(ui.Message("Video", f"The recording may be incomplete: {res}", "cross"))
                return
            if res:
                p = res["path"]
                self.app.toast(f"Saved {fmt_time(time.monotonic() - res['t0'])} video")
                try:
                    th = make_thumb(Item(p, "video", os.stat(p)))
                    if th:
                        self.last_thumb = (th.resize((48, 36), Image.BILINEAR), time.monotonic())
                except OSError:
                    pass
        self.cam.post(self.cam.stop_video, done=done)

    # -- time-lapse
    def start_lapse(self):
        st = stamp()
        video = self.prefs["lapse_video"]
        d = os.path.join(CACHE, "lapse-" + st) if video else os.path.join(PHOTOS, "TimeLapse_" + st)
        self.lapse = {"dir": d, "n": 0, "next": time.monotonic(), "t0": time.monotonic(), "video": video,
                      "stamp": st, "pending": False}
        if self.prefs["click"]:
            play("rec")

    def _lapse_tick(self):
        lp = self.lapse
        if not lp or lp["pending"] or time.monotonic() < lp["next"]:
            return
        lp["pending"] = True
        lp["next"] = time.monotonic() + max(1, self.prefs["interval"])
        self.flash_t = time.monotonic()

        def done(res):
            if self.lapse is not lp:
                return
            lp["pending"] = False
            if isinstance(res, Exception):
                self.lapse = None
                self.app.push(ui.Message("Time-lapse stopped", str(res), "cross"))
                return
            lp["n"] += len(res)
        self.cam.post(self.cam.take, 1, lp["dir"], f"frame_{lp['n'] + 1:05d}", "medium", 88, done=done)

    def stop_lapse(self):
        lp, self.lapse = self.lapse, None
        if not lp:
            return
        if self.prefs["click"]:
            play("stop")
        if not lp["video"]:
            self.app.toast(f"{lp['n']} photos in Pictures/Camera/TimeLapse_{lp['stamp']}")
            return
        if lp["n"] < 2:
            shutil.rmtree(lp["dir"], ignore_errors=True)
            self.app.toast("Too few frames for a video")
            return
        threading.Thread(target=self._make_lapse_video, args=(lp,), daemon=True).start()

    def _make_lapse_video(self, lp):
        frames = sorted(f for f in os.listdir(lp["dir"]) if f.endswith(".jpg"))
        out = unique(os.path.join(VIDEOS, f"LAPSE_{lp['stamp']}.mp4"))
        os.makedirs(VIDEOS, exist_ok=True)
        listfile = os.path.join(lp["dir"], "frames.txt")
        with open(listfile, "w") as f:
            for fr in frames:
                f.write(f"file '{fr}'\nduration {1 / 24:.5f}\n")
        self.making = "Making the video…"
        self.app.wake()
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-f", "concat",
               "-safe", "0", "-i", listfile, "-vf", "scale=1280:-2,format=yuv420p", "-r", "24",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-movflags", "+faststart", out]
        ok = False
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=lp["dir"])
            for ln in p.stdout:
                if ln.startswith("frame="):
                    try:
                        n = int(ln.split("=")[1])
                        self.making = f"Making the video… {min(99, n * 100 // max(1, len(frames)))}%"
                        self.app.wake()
                    except ValueError:
                        pass
            ok = p.wait() == 0 and os.path.exists(out) and os.path.getsize(out) > 0
        except OSError:
            ok = False
        if ok:
            shutil.rmtree(lp["dir"], ignore_errors=True)
            msg = f"Time-lapse saved: {len(frames)} frames, {len(frames) / 24:.1f} s"
            try:
                th = make_thumb(Item(out, "video", os.stat(out)))
                if th:
                    self.last_thumb = (th.resize((48, 36), Image.BILINEAR), time.monotonic())
            except OSError:
                pass
        else:            # keep the frames where Photos and Files can see them
            dest = unique(os.path.join(PHOTOS, "TimeLapse_" + lp["stamp"]))
            try:
                shutil.move(lp["dir"], dest)
            except OSError:
                dest = lp["dir"]
            msg = f"Couldn't make the video; the {len(frames)} frames are in {dest.replace(HOME, '~')}"
        self.making = None
        self.app.call_soon(lambda: self.app.toast(msg, 3.5))

    # -- QR
    def _qr_start(self):
        reader = qr_reader()
        self.qr_missing = reader is None
        if reader is None or not self.cam:
            return
        if self.qr:
            self.qr.stop()
        self.qr = QRWorker(self.app, reader, self._qr_found)
        self.cam.qr_sink = self.qr.feed

    def _qr_found(self, text, fmt):
        self.qr_result = (text, fmt, time.monotonic())
        if self.prefs["click"]:
            play("found")

    def qr_action(self):
        if getattr(self, "qr_missing", False):
            self.install_qr()
            return
        if not self.qr_result:
            return
        text, fmt, _ = self.qr_result
        items = []
        wifi = parse_wifi(text)
        if wifi:
            items.append(ui.MenuItem(f"Join “{wifi['ssid']}”", lambda: self.join_wifi(wifi), "wifi",
                                     sub="Connect this device to that Wi-Fi"))
        items.append(ui.MenuItem("Show the text", lambda: self.app.push(
            ui.Message(fmt, text, "qr", mono=len(text) > 60)), "doc", sub=text[:60]))
        items.append(ui.MenuItem("Save to Documents", lambda: self.save_code(text), "download",
                                 sub="Adds it to ~/Documents/QR codes.txt"))
        items.append(ui.MenuItem("Send to phone", lambda: self.code_to_phone(text), "phone",
                                 sub="Open it on your phone"))
        self.app.push(ui.Menu("QR code", items, icon="qr"))

    def join_wifi(self, wifi):
        self.app.pop()
        args = ["wave-wifi", "connect", wifi["ssid"]] + (["--hidden"] if wifi["hidden"] else [])
        env = {"WAVE_WIFI_PASSWORD": wifi["password"]} if wifi["type"] != "NOPASS" else {}
        if not shutil.which("wave-wifi"):
            args = ["nmcli", "--wait", "30", "dev", "wifi", "connect", wifi["ssid"]] + (
                ["password", wifi["password"]] if wifi["password"] else [])
        self.app.push(ui.Busy(f"Wi-Fi: {wifi['ssid']}", args, icon="wifi", env=env))

    def save_code(self, text):
        self.app.pop()
        d = os.path.join(HOME, "Documents")
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "QR codes.txt"), "a") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M}  {text}\n")
            self.app.toast("Saved to Documents/QR codes.txt")
        except OSError as e:
            self.app.toast(f"Not saved: {e}")

    def code_to_phone(self, text):
        self.app.pop()
        if re.match(r"https?://\S+$", text.strip()):
            self.app.push(ui.QRScreen("Open on your phone", text.strip(), text.strip()))
            return
        from wavekit import phone
        link = phone.PhoneLink(self.app, on_text=lambda *a: None, share=lambda: text, title="QR code")
        url = link.start()
        if not url:
            self.app.push(ui.Message("No network", "Connect to Wi-Fi first, then try again.", "wifi"))
            return
        self.app.push(ui.QRScreen("Send to phone", url, f"Scan, then the text is under “From the device”.\n{url}",
                                  "phone"))

    def install_qr(self):
        from wavekit.term import Session, TermScreen
        cmd = ("echo 'Installing the QR code reader (python3-zxing-cpp, about 2 MB)';"
               "echo 'Your password is needed.'; sudo apt-get install -y python3-zxing-cpp && "
               "echo && echo 'Done: press Esc to go back to the camera.'")

        def closed(scr, s):
            import importlib
            importlib.invalidate_caches()
            self._qr_start()
        self.app.push(TermScreen("Install QR reader", lambda c, r: Session(["bash", "-c", cmd + "; read -rsn1 _"],
                                 c, r, cwd=HOME, title="apt"), icon="download", allow_tabs=False,
                                 on_all_closed=lambda scr, s: (scr.app.pop(scr), closed(scr, s))))

    # -- gallery
    def open_gallery(self):
        if not self.share:
            self.share = CameraShare(self.app)
        self.app.push(Gallery(self.share))

    # -- drawing
    def draw(self, c, overlay=False):
        t_draw = time.monotonic()
        try:
            self._draw(c, overlay)
        finally:
            fr = self.cam.frame if self.cam else None
            if fr is not None and not overlay and fr[2] != getattr(self, "_perf_seq", None):
                self._perf_seq = fr[2]
                PERF.step("first frame on screen")
                PERF.shown(time.monotonic() - t_draw)

    def _draw(self, c, overlay=False):
        img = c.img
        img.paste((0, 0, 0), (0, 0, W, H))
        cam = self.cam
        now = time.monotonic()
        if self.countdown and now >= self.countdown[0]:
            self.countdown = None
            self._fire()
        if self.lapse:
            self._lapse_tick()
        if cam is None:
            return
        if cam.state == "error":
            self._draw_error(c)
            return
        vw, vh = cam.view
        vx, vy = (W - vw) // 2, (H - vh) // 2
        fr = cam.frame
        if fr is not None:
            fimg = fr[0]
            if abs(fimg.width - vw) <= 8 and abs(fimg.height - vh) <= 8 and fimg.width <= W and fimg.height <= H:
                vw, vh = fimg.size                       # the stream's own size: centred, as is
                vx, vy = (W - vw) // 2, (H - vh) // 2
            else:
                fimg = fimg.resize((vw, vh), Image.BILINEAR)
            img.paste(fimg, (vx, vy))
            cam.shown = fr[2]
        else:
            self._draw_starting(c, vx, vy, vw, vh)
        if self.prefs["grid"] and self.mode != "qr" and fr is not None:
            for i in (1, 2):
                img.paste(ui._solid(1, vh, (255, 255, 255)), (vx + vw * i // 3, vy), ui._alpha(1, vh, 60))
                img.paste(ui._solid(vw, 1, (255, 255, 255)), (vx, vy + vh * i // 3), ui._alpha(vw, 1, 60))
        if self.mode == "qr" and fr is not None:
            self._draw_qr(c, vx, vy, vw, vh)
        # flash after a capture
        ft = now - self.flash_t
        if ft < 0.25:
            a = int(200 * (1 - ft / 0.25))
            img.paste(ui._solid(vw, vh, (255, 255, 255)), (vx, vy), ui._alpha(vw, vh, a))
        self._draw_top(c, now)
        if self.prefs["hist"] and fr is not None and self.mode != "qr":
            self._draw_hist(c, fr[0])
        if self.prefs["info"] and self.mode != "qr":
            self._draw_info(c)
        self._draw_bottom(c, now)
        if now - self.zoom_shown < 1.5 or (cam.zoom != 1.0 and not overlay):
            self._draw_zoom(c, now)
        if self.last_thumb and not overlay and self.mode != "qr":
            self._draw_thumb(c, now)
        if self.countdown:
            left = self.countdown[0] - now
            sec = int(math.ceil(left))
            if getattr(self, "_last_beep", None) != sec:
                self._last_beep = sec
                if self.prefs["click"]:
                    play("beep")
            frac = left - math.floor(left)
            r = 28
            c.img.paste(ui._solid(2 * r, 2 * r, (0, 0, 0)), (W // 2 - r, H // 2 - r), _round_alpha(2 * r, 2 * r, r, 140))
            c.d.arc([W // 2 - r + 2, H // 2 - r + 2, W // 2 + r - 2, H // 2 + r - 2], -90, -90 + 360 * frac,
                    fill=T.ACCENT, width=3)
            c.text((W // 2, H // 2 + 1), str(sec), "semibold", 26, T.TEXT, "mm")
        if now < self.hint_until and not overlay:
            self._draw_hints(c)

    def _draw_starting(self, c, vx, vy, vw, vh):
        t = time.monotonic()
        c.icon("camera", W // 2 - 14, H // 2 - 30, 28, color=T.ACCENT)
        c.text((W // 2, H // 2 + 10), "Starting the camera…", "medium", 12, T.TEXT, "mm")
        for i in range(5):
            a = 0.25 + 0.75 * max(0.0, 1 - abs(((t * 1.6) % 1.6) * 5 - i - 1) / 2.0)
            x = W // 2 - 24 + i * 12
            c.rect((x - 3, H // 2 + 24, x + 3, H // 2 + 30), 3, fill=T.lerp(T.PANEL2, T.ACCENT, min(1.0, a)))

    def _draw_error(self, c):
        c.icon("camera", W // 2 - 16, 22, 32, color=T.DIM)
        err = self.cam.error
        if err == "nocam":
            c.text((W // 2, 70), "No camera found", "semibold", 14, T.TEXT, "mm")
            msg = ("Check that the camera's ribbon cable sits firmly in its socket, then open Camera again. "
                   "A USB webcam works too.")
        else:
            c.text((W // 2, 70), "The camera didn't start", "semibold", 14, T.TEXT, "mm")
            msg = err
        c.wrap((22, 86), msg, W - 44, "regular", 10, T.DIM, 13, 4)
        c.footer((("P", "Photos"), ("Esc", "Quit")))

    def _layer(self, c, name, key, paint):
        """Paste a cached see-through layer, painted again only when `key` changes: the bars'
        text is the slow part of a frame, and it rarely changes while the picture does."""
        hit = self._layers.get(name)
        if hit is None or hit[0] != key:
            im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            paint(ui.Canvas(im))
            box = im.getchannel("A").getbbox()
            hit = (key, unpremultiply(im.crop(box)) if box else None, box)
            self._layers[name] = hit
        if hit[1] is not None:
            c.img.paste(hit[1], hit[2][:2], hit[1])

    def _draw_top(self, c, now):
        cam = self.cam
        rec = int(now - cam.recording["t0"]) if cam.recording else None
        lp = self.lapse
        lkey = (lp["n"], int(now - lp["t0"]), int(max(0, lp["next"] - now))) if lp else None
        blink = (now % 1.0) < 0.6 if (rec is not None or lp) else None
        left = self._shots_left() if self.mode != "qr" and cam.state == "live" else None
        key = (self.mode, tuple(sorted(self.prefs.items())), cam.rpi, cam.sensor, cam.state, cam.busy,
               bool(self.saving), self.making, rec, lkey, blink, left, time.strftime("%H:%M"), sysinfo.battery())
        self._layer(c, "top", key, lambda lc: self._paint_top(lc, now))

    def _paint_top(self, c, now):
        img = c.img
        img.paste(ui._solid(W, 18, (0, 0, 0)), (0, 0), ui._fade_mask(W, 18, True))
        cam = self.cam
        x = 6
        chips = []
        if self.mode == "photo":
            w, h = cam.photo_size() if cam.sensor[0] else (0, 0)
            mp = w * h / 1e6
            chips.append(f"{mp:.0f} MP" if mp >= 1.5 else f"{mp:.1f} MP")
            if self.prefs["aspect"] != "4:3":
                chips.append(self.prefs["aspect"])
            if self.prefs["timer"]:
                chips.append(f"⏱ {self.prefs['timer']}s")
            if self.prefs["burst"] > 1:
                chips.append(f"×{self.prefs['burst']}")
        elif self.mode == "video":
            chips.append(self.prefs["vres"] if cam.rpi else "480p")
            if not self.prefs["mic"]:
                chips.append("no sound")
        elif self.mode == "lapse":
            chips.append(f"every {self.prefs['interval']} s")
        if self.mode != "qr":
            if self.prefs["ev"]:
                chips.append("EV " + fmt_ev(self.prefs["ev"]))
            if self.prefs["iso"]:
                chips.append(f"ISO {self.prefs['iso']}")
            if self.prefs["shutter"] and self.mode != "video":
                chips.append(fmt_shutter(self.prefs["shutter"]))
            if self.prefs["wb"] != "auto":
                chips.append(WB[self.prefs["wb"]])
            if self.prefs["look"] != "natural":
                chips.append(self.prefs["look"].capitalize())
        f = T.font("medium", 9)
        for ch in chips:
            tw = T.text_w(f, ch) + 8
            if x + tw > W - 120:
                break
            img.paste(ui._solid(tw, 13, (0, 0, 0)), (x, 3), _round_alpha(tw, 13, 6, 150))
            c.text((x + 4, 4), ch, "medium", 9, T.TEXT)
            x += tw + 3
        right = ui.draw_status(img, W - 5, 4, small=True) - 8
        # what is happening, top centre
        pill, col = None, T.TEXT
        if cam.recording:
            el = now - cam.recording["t0"]
            pill, col = f"● {fmt_time(el)}", T.RED
        elif self.lapse:
            lp = self.lapse
            nxt = max(0, lp["next"] - now)
            pill = f"● {lp['n']} · {fmt_time(now - lp['t0'])}" + (f" · {nxt:.0f}s" if nxt >= 1 else "")
            col = T.RED
        elif self.making:
            pill = self.making
        elif cam.busy:
            pill = cam.busy
        elif self.saving:
            pill = "Saving…"
        elif self.mode != "qr" and cam.state == "live":
            left = self._shots_left()
            if left is not None:
                right_txt = left
                tw = T.text_w(f, right_txt)
                c.text((right - tw, 4), right_txt, "medium", 9, T.DIM)
        if pill:
            fw = T.font("semibold", 10)
            tw = T.text_w(fw, pill) + 16
            px = (W - tw) // 2
            img.paste(ui._solid(tw, 15, (0, 0, 0)), (px, 3), _round_alpha(tw, 15, 7, 185))
            if pill.startswith("●"):
                blink = (now % 1.0) < 0.6
                c.text((px + 8, 4), "●", "semibold", 10, col if blink else T.FAINT)
                c.text((px + 8 + T.text_w(fw, "● "), 4), pill[2:], "semibold", 10, T.TEXT)
            else:
                c.text((W // 2, 10), pill, "semibold", 10, T.TEXT, "mm")

    def _shots_left(self):
        d = PHOTOS if self.mode != "video" else VIDEOS
        hit = self._free.get(d)
        if hit is None or time.monotonic() - hit[0] > 3:            # a disk query: not every frame
            hit = self._free[d] = (time.monotonic(), free_bytes(d))
        free = hit[1]
        if self.mode == "video":
            bps = VIDEO_BITRATE.get(self.prefs["vres"], 6_000_000) / 8 + 16000
            secs = free / bps
            return f"{int(secs // 3600)} h {int(secs // 60 % 60)} m" if secs >= 3600 else f"{int(secs // 60)} min"
        w, h = self.cam.photo_size()
        per = max(1, w * h * 0.42)
        n = int(free / per)
        return f"{n:,}".replace(",", " ") if n < 100000 else "99 999+"

    def _draw_bottom(self, c, now):
        if now - self.mode_anim[2] < 0.25:                   # the carousel is moving: draw it live
            self._paint_bottom(c, now)
            return
        key = (self.mode, bool(self.cam.recording or self.lapse), T.ACCENT)
        self._layer(c, "bottom", key, lambda lc: self._paint_bottom(lc, now))

    def _paint_bottom(self, c, now):
        img = c.img
        img.paste(ui._solid(W, 20, (0, 0, 0)), (0, H - 20), ui._fade_mask(W, 20))
        f = T.font("semibold", 10)
        frm, to, t0 = self.mode_anim
        p = min(1.0, (now - t0) / 0.22)
        e = 1 - (1 - p) ** 3
        gap = 14

        def centres(center_mode):
            xs, x = {}, 0.0
            widths = {m: T.text_w(f, MODE_NAME[m]) for m in MODES}
            for m in MODES:
                xs[m] = x + widths[m] / 2
                x += widths[m] + gap
            off = W / 2 - xs[center_mode]
            return {m: xs[m] + off for m in MODES}
        a, b = centres(frm), centres(to)
        busy = self.cam.recording or self.lapse
        for m in MODES:
            x = a[m] + (b[m] - a[m]) * e
            on = m == self.mode
            if busy and not on:
                continue
            col = T.ACCENT if on else T.DIM
            c.text((int(x), H - 9), MODE_NAME[m], "semibold" if on else "medium", 10, col, "mm")
        # the shutter hint under the current mode
        dot = T.RED if (self.mode in ("video", "lapse")) else T.TEXT
        if self.cam.recording or self.lapse:
            dot = T.RED
        img.paste(ui._solid(4, 4, dot), (W // 2 - 2, H - 3), T.rrect_mask(4, 4, 2))

    def _draw_zoom(self, c, now):
        z = self.cam.zoom
        txt = f"{z:.2g}×" if z < 10 else f"{z:.0f}×"
        f = T.font("semibold", 10)
        tw = T.text_w(f, txt) + 14
        x, y = (W - tw) // 2, H - 38
        c.img.paste(ui._solid(tw, 15, (0, 0, 0)), (x, y), _round_alpha(tw, 15, 7, 170))
        c.text((W // 2, y + 7), txt, "semibold", 10, T.ACCENT if z != 1 else T.TEXT, "mm")
        if now - self.zoom_shown < 1.5:                       # a short bar while it changes
            bw = 90
            bx = (W - bw) // 2
            c.img.paste(ui._solid(bw, 2, T.FAINT), (bx, y + 18))
            frac = (math.log(z) / math.log(4.0)) if z > 1 else 0
            c.img.paste(ui._solid(max(2, int(bw * frac)), 2, T.ACCENT), (bx, y + 18))

    def _draw_hist(self, c, fimg):
        hw, hh = 64, 26
        x, y = W - hw - 6, 20
        hist = fimg.convert("L").histogram()
        bins = [sum(hist[i:i + 4]) for i in range(0, 256, 4)]
        top = max(bins) or 1
        c.img.paste(ui._solid(hw, hh, (0, 0, 0)), (x, y), _round_alpha(hw, hh, 4, 150))
        for i, v in enumerate(bins):
            bh = int((hh - 4) * (v / top) ** 0.6)
            if bh:
                c.img.paste(ui._solid(1, bh, (220, 220, 226)), (x + i, y + hh - 2 - bh))

    def _draw_info(self, c):
        md = self.cam.md or {}
        parts = []
        et = md.get("ExposureTime")
        if et:
            parts.append(fmt_shutter(et / 1e6) if et < 1e6 else f"{et / 1e6:.1f} s")
        g = (md.get("AnalogueGain") or 0) * (md.get("DigitalGain") or 1)
        if g:
            parts.append(f"ISO {int(round(g * 100))}")
        ct = md.get("ColourTemperature")
        if ct:
            parts.append(f"{int(ct)} K")
        if self.cam.fps:
            parts.append(f"{self.cam.fps:.0f} fps")
        if not parts:
            return
        txt = "  ".join(parts)
        f = T.font("medium", 9)
        tw = T.text_w(f, txt) + 10
        c.img.paste(ui._solid(tw, 13, (0, 0, 0)), (5, H - 36), _round_alpha(tw, 13, 6, 150))
        c.text((10, H - 35), txt, "medium", 9, T.TEXT)

    def _draw_thumb(self, c, now):
        th, t0 = self.last_thumb
        p = 1.0 if t0 == 0 else min(1.0, (now - t0) / 0.35)
        e = 1 - (1 - p) ** 3
        tw, thh = th.size
        x = W - tw - 6 + int((1 - e) * 30)
        y = H - thh - 22
        c.img.paste(ui._solid(tw + 2, thh + 2, (255, 255, 255)), (x - 1, y - 1), T.rrect_mask(tw + 2, thh + 2, 5))
        c.img.paste(th, (x, y), T.rrect_mask(tw, thh, 4))

    def _draw_qr(self, c, vx, vy, vw, vh):
        if getattr(self, "qr_missing", False):
            self._card(c, "QR reader not installed", "Press Enter to install it (about 2 MB, needs your password).",
                       "download")
            return
        # corner brackets in the middle of the view
        s = int(min(vw, vh) * 0.62)
        x0, y0 = vx + (vw - s) // 2, vy + (vh - s) // 2
        L = 14
        col = T.ACCENT
        for (cx, cy, dx, dy) in ((x0, y0, 1, 1), (x0 + s, y0, -1, 1), (x0, y0 + s, 1, -1), (x0 + s, y0 + s, -1, -1)):
            c.d.line([(cx, cy), (cx + dx * L, cy)], fill=col, width=2)
            c.d.line([(cx, cy), (cx, cy + dy * L)], fill=col, width=2)
        q = self.qr
        if q and q.boxes:
            pts, (fw, fh), t = q.boxes[-1]
            if time.monotonic() - t < 1.2:
                sx, sy = vw / fw, vh / fh
                poly = [(vx + px * sx, vy + py * sy) for px, py in pts]
                c.d.line(poly + [poly[0]], fill=T.GREEN, width=2)
        if self.qr_result:
            text, fmt, _ = self.qr_result
            wifi = parse_wifi(text)
            if wifi:
                title, body, icon = "Wi-Fi network", f"“{wifi['ssid']}” · Enter to join", "wifi"
            elif re.match(r"https?://", text):
                title, body, icon = "Link", text, "qr"
            else:
                title, body, icon = fmt.replace("QRCode", "QR code"), text, "qr"
            self._card(c, title, body, icon, "⏎ Options")
        else:
            c.text((W // 2, vy + vh - 30), "Point at a QR code or barcode", "medium", 10, T.TEXT, "mm")

    def _card(self, c, title, body, icon, action=""):
        x0, y0, x1, y1 = 14, H - 66, W - 14, H - 24
        c.img.paste(ui._solid(x1 - x0, y1 - y0, (10, 10, 11)), (x0, y0), _round_alpha(x1 - x0, y1 - y0, 10, 225))
        c.icon(icon, x0 + 10, y0 + 12, 18, color=T.ACCENT)
        c.text((x0 + 36, y0 + 7), title, "semibold", 11, T.TEXT)
        f = T.font("regular", 10)
        c.text((x0 + 36, y0 + 23), T.ellipsize(f, body.replace("\n", " "), x1 - x0 - 50 - (60 if action else 0)),
               "regular", 10, T.DIM)
        if action:
            c.text((x1 - 10, y0 + 8), action, "medium", 9, T.DIM, "ra")

    def _draw_hints(self, c):
        rows = [("⏎", "Shoot" if self.mode != "qr" else "Open the code"), ("◀ ▶", "Mode"), ("▲ ▼", "Zoom"),
                ("Tab", "Settings"), ("P", "Photos"), ("T B L W E", "Timer · burst · look · WB · EV")]
        if self.mode == "video":
            rows[0] = ("⏎", "Start / stop recording")
        elif self.mode == "lapse":
            rows[0] = ("⏎", "Start / stop the time-lapse")
        bw, bh = 200, 14 * len(rows) + 12
        x0, y0 = (W - bw) // 2, (H - bh) // 2 - 4
        c.img.paste(ui._solid(bw, bh, (0, 0, 0)), (x0, y0), _round_alpha(bw, bh, 10, 190))
        for i, (k, label) in enumerate(rows):
            y = y0 + 7 + i * 14
            c.text((x0 + 62, y), k, "semibold", 9, T.TEXT, "ra")
            c.text((x0 + 72, y), label, "regular", 9, T.DIM)


# ---------------------------------------------------------------- gallery
class Gallery(ui.Screen):
    COLS, ROWS = 4, 2
    CW, CH, GAP = 74, 56, 5

    def __init__(self, share):
        super().__init__()
        self.share = share
        self.items = list_media()
        self.sel, self.top = 0, 0
        self.thumbs = {}
        self.loading = set()
        self._q = queue.Queue()
        threading.Thread(target=self._loader, daemon=True).start()
        self.closed = False

    def on_show(self):
        if getattr(self, "_shown_once", False):
            names = {it.path for it in self.items}
            self.items = list_media()
            if {it.path for it in self.items} != names:
                self.sel = min(self.sel, max(0, len(self.items) - 1))
        self._shown_once = True

    def on_hide(self):
        if self.app and self not in self.app.stack:
            self.closed = True
            self._q.put(None)

    def _loader(self):
        while True:
            it = self._q.get()
            if it is None:
                return
            try:
                th = make_thumb(it)
                if th:
                    self.thumbs[it.path] = th.resize((self.CW, self.CH), Image.BILINEAR)
            except Exception:
                self.thumbs[it.path] = None
            if self.app:
                self.app.wake()

    def on_key(self, k):
        n = len(self.items)
        ch = (k.char or "").lower()
        if k.is_("esc", "backspace"):
            self.app.pop(self)
            return
        if not n:
            return
        if k.is_("left"):
            self.sel = max(0, self.sel - 1)
        elif k.is_("right"):
            self.sel = min(n - 1, self.sel + 1)
        elif k.is_("up"):
            self.sel = max(0, self.sel - self.COLS)
        elif k.is_("down"):
            self.sel = min(n - 1, self.sel + self.COLS)
        elif k.is_("pgup"):
            self.sel = max(0, self.sel - self.COLS * self.ROWS)
        elif k.is_("pgdn"):
            self.sel = min(n - 1, self.sel + self.COLS * self.ROWS)
        elif k.is_("enter", "space"):
            self.app.push(Viewer(self, self.sel))
        elif ch == "s":
            share_screen(self.app, self.share, None if k.shift else self.items[self.sel])
        elif ch == "a":
            share_screen(self.app, self.share, None)
        elif ch == "d" or k.is_("delete"):
            self.ask_delete(self.sel)
        row = self.sel // self.COLS
        if row < self.top:
            self.top = row
        elif row >= self.top + self.ROWS:
            self.top = row - self.ROWS + 1

    def ask_delete(self, i, after=None):
        it = self.items[i]

        def yes():
            try:
                os.remove(it.path)
            except OSError as e:
                self.app.toast(f"Not deleted: {e.strerror}")
                return
            try:
                os.remove(thumb_path(it))
            except OSError:
                pass
            self.items.pop(i)
            self.sel = min(self.sel, max(0, len(self.items) - 1))
            self.app.toast("Deleted")
            if after:
                after()
        what = "video" if it.kind == "video" else "photo"
        self.app.push(ui.Confirm(f"Delete {what}?", f"{it.name}\n{fmt_bytes(it.size)}. This can't be undone.",
                                 yes, yes="Delete", icon="trash", danger=True))

    def draw(self, c):
        c.img.paste((0, 0, 0), (0, 0, W, H))
        n = len(self.items)
        total = sum(it.size for it in self.items)
        c.header("Photos", "image", right=f"{n} · {fmt_bytes(total)}" if n else "")
        if not n:
            c.icon("camera", W // 2 - 14, 52, 28, color=T.FAINT)
            c.text((W // 2, 96), "No photos or videos yet", "medium", 12, T.TEXT, "mm")
            c.text((W // 2, 114), "Esc goes back to the camera", "regular", 10, T.DIM, "mm")
            c.footer((("Esc", "Camera"),))
            return
        x0 = (W - (self.COLS * self.CW + (self.COLS - 1) * self.GAP)) // 2
        y0 = ui.HEADER + 6
        for r in range(self.ROWS + 1):
            for col in range(self.COLS):
                i = (self.top + r) * self.COLS + col
                if i >= n:
                    break
                x = x0 + col * (self.CW + self.GAP)
                y = y0 + r * (self.CH + self.GAP)
                if y > H - ui.FOOTER - 4:
                    break
                it = self.items[i]
                th = self.thumbs.get(it.path, False)
                if th is False and it.path not in self.loading:
                    self.loading.add(it.path)
                    self._q.put(it)
                if i == self.sel:
                    c.img.paste(ui._solid(self.CW + 4, self.CH + 4, T.SEL), (x - 2, y - 2),
                                T.rrect_mask(self.CW + 4, self.CH + 4, 7))
                if th:
                    c.img.paste(th, (x, y), T.rrect_mask(self.CW, self.CH, 5))
                else:
                    c.img.paste(ui._solid(self.CW, self.CH, T.PANEL2), (x, y), T.rrect_mask(self.CW, self.CH, 5))
                    c.icon("video" if it.kind == "video" else "image", x + self.CW // 2 - 8, y + self.CH // 2 - 8, 16,
                           color=T.FAINT)
                if it.kind == "video":
                    c.img.paste(ui._solid(18, 12, (0, 0, 0)), (x + 3, y + 3), _round_alpha(18, 12, 5, 170))
                    c.icon("play", x + 7, y + 4, 10, color=T.TEXT)
        it = self.items[self.sel]
        when = datetime.fromtimestamp(it.mtime).strftime("%d %b %H:%M")
        c.footer((("⏎", "Open"), ("S", "To phone"), ("D", "Delete"), ("Esc", when)))


class Viewer(ui.Screen):
    ZOOMS = (1, 2, 4, 8)

    def __init__(self, gallery, index):
        super().__init__()
        self.g, self.i = gallery, index
        self.img = None            # fitted to the screen
        self.big = None            # decoded larger, for zoom
        self.big_scale = 0
        self.zoom = 1
        self.cx, self.cy = 0.5, 0.5
        self.info = False
        self.meta = None
        self._load()

    @property
    def item(self):
        return self.g.items[self.i]

    def _load(self):
        self.img = self.big = None
        self.zoom, self.cx, self.cy, self.meta = 1, 0.5, 0.5, None
        it = self.item
        token = self._token = object()

        def work():
            try:
                if it.kind == "photo":
                    im = Image.open(it.path)
                    exif = im.getexif()
                    im.draft("RGB", (W * 2, H * 2))
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    meta = {"exif": exif, "size": Image.open(it.path).size}
                else:
                    im = video_frame(it.path) or Image.new("RGB", (320, 180))
                    meta = {"video": video_info(it.path)}
                fit = im.resize(fit_size(im.size, (W, H)), Image.BILINEAR)
                if token is self._token:
                    self.img, self.meta = fit, meta
            except Exception as e:
                if token is self._token:
                    self.img, self.meta = None, {"error": str(e)}
            if self.app:
                self.app.wake()
        threading.Thread(target=work, daemon=True).start()

    def _load_big(self):
        it = self.item
        if it.kind != "photo":
            return
        need = self.zoom
        if self.big is not None and self.big_scale >= need:
            return
        token = self._token

        def work():
            try:
                im = Image.open(it.path)
                im.draft("RGB", (W * need, H * need))
                im = ImageOps.exif_transpose(im).convert("RGB")
                if token is self._token:
                    self.big, self.big_scale = im, need
            except Exception:
                pass
            if self.app:
                self.app.wake()
        threading.Thread(target=work, daemon=True).start()

    def on_key(self, k):
        ch = (k.char or "").lower()
        n = len(self.g.items)
        if k.is_("esc", "backspace"):
            if self.zoom > 1:
                self.zoom = 1
            else:
                self.app.pop(self)
            return
        it = self.item
        if it.kind == "video" and k.is_("enter", "space"):
            self.app.push(Player(it))
            return
        if k.is_("enter", "space") or ch in ("+", "="):
            zs = self.ZOOMS
            self.zoom = zs[(zs.index(self.zoom) + 1) % len(zs)] if not ch == "+" else min(8, self.zoom * 2)
            if self.zoom > 1:
                self._load_big()
            return
        if ch == "-":
            self.zoom = max(1, self.zoom // 2)
            return
        if self.zoom > 1 and k.is_("left", "right", "up", "down"):
            step = 0.25 / self.zoom
            if k.is_("left"):
                self.cx -= step
            elif k.is_("right"):
                self.cx += step
            elif k.is_("up"):
                self.cy -= step
            else:
                self.cy += step
            return
        if k.is_("left", "pgup") and self.i > 0:
            self.i -= 1
            self._load()
        elif k.is_("right", "pgdn") and self.i < n - 1:
            self.i += 1
            self._load()
        elif ch == "i" or k.is_("up", "down"):
            self.info = not self.info
        elif ch == "d" or k.is_("delete"):
            def after():
                if not self.g.items:
                    self.app.pop(self)
                    return
                self.i = min(self.i, len(self.g.items) - 1)
                self._load()
            self.g.ask_delete(self.i, after)
        elif ch == "s":
            share_screen(self.app, self.g.share, it)
        self.g.sel = self.i

    def draw(self, c):
        img = c.img
        img.paste((0, 0, 0), (0, 0, W, H))
        it = self.item
        if self.img is None:
            if self.meta and "error" in self.meta:
                c.text((W // 2, H // 2), "Can't open this file", "medium", 12, T.DIM, "mm")
            else:
                c.text((W // 2, H // 2), "Loading…", "medium", 11, T.DIM, "mm")
            return
        if self.zoom > 1 and self.big is not None:
            bw, bh = self.big.size
            # the view: a W x H window of the image scaled so that zoom 1 = fit
            fit = min(W / bw, H / bh)
            s = fit * self.zoom
            vw, vh = W / s, H / s
            self.cx = min(max(self.cx, vw / bw / 2), 1 - vw / bw / 2) if vw < bw else 0.5
            self.cy = min(max(self.cy, vh / bh / 2), 1 - vh / bh / 2) if vh < bh else 0.5
            x0, y0 = self.cx * bw - vw / 2, self.cy * bh - vh / 2
            box = (int(max(0, x0)), int(max(0, y0)), int(min(bw, x0 + vw)), int(min(bh, y0 + vh)))
            part = self.big.crop(box)
            out = part.resize((max(1, int(part.width * s)), max(1, int(part.height * s))), Image.BILINEAR)
            img.paste(out, ((W - out.width) // 2, (H - out.height) // 2))
            # a small map of where we are
            mw, mh = fit_size((bw, bh), (48, 30))
            mx, my = W - mw - 6, 6
            img.paste(ui._solid(mw + 2, mh + 2, (0, 0, 0)), (mx - 1, my - 1), ui._alpha(mw + 2, mh + 2, 160))
            img.paste(ui._solid(mw, mh, T.FAINT), (mx, my), ui._alpha(mw, mh, 90))
            rx0, ry0 = mx + int(box[0] / bw * mw), my + int(box[1] / bh * mh)
            rx1, ry1 = mx + int(box[2] / bw * mw), my + int(box[3] / bh * mh)
            c.d.rectangle([rx0, ry0, max(rx0 + 2, rx1 - 1), max(ry0 + 2, ry1 - 1)], outline=T.TEXT)
            c.text((8, H - 16), f"{self.zoom}×", "semibold", 10, T.TEXT)
        else:
            if self.zoom > 1:
                c.text((8, H - 16), f"{self.zoom}× loading…", "medium", 9, T.DIM)
            fx, fy = (W - self.img.width) // 2, (H - self.img.height) // 2
            img.paste(self.img, (fx, fy))
        if it.kind == "video" and self.zoom == 1:
            r = 18
            img.paste(ui._solid(2 * r, 2 * r, (0, 0, 0)), (W // 2 - r, H // 2 - r), _round_alpha(2 * r, 2 * r, r, 150))
            c.icon("play", W // 2 - 8, H // 2 - 9, 18, color=T.TEXT)
            vi = (self.meta or {}).get("video")
            if vi:
                c.text((W // 2, H // 2 + 28), fmt_time(vi[0]), "semibold", 10, T.TEXT, "mm")
        if self.info:
            self._draw_info(c)
        else:
            img.paste(ui._solid(W, 16, (0, 0, 0)), (0, 0), ui._fade_mask(W, 16, True))
            c.text((6, 3), f"{self.i + 1}/{len(self.g.items)}", "medium", 9, T.DIM)
            if self.zoom == 1:
                c.text((W - 6, 3), "⏎ " + ("Play" if it.kind == "video" else "Zoom") + "   I Info   S Phone   D Delete",
                       "medium", 9, T.DIM, "ra")

    def _draw_info(self, c):
        it = self.item
        rows = [("Name", it.name), ("Taken", datetime.fromtimestamp(it.mtime).strftime("%a %d %b %Y, %H:%M")),
                ("File", fmt_bytes(it.size))]
        m = self.meta or {}
        if "size" in m:
            w, h = m["size"]
            rows.append(("Size", f"{w} × {h} · {w * h / 1e6:.1f} MP"))
            ex = m.get("exif")
            if ex:
                sub = ex.get_ifd(0x8769)
                et = sub.get(0x829A)
                iso = sub.get(0x8827)
                parts = []
                if et:
                    v = float(et)
                    parts.append(fmt_shutter(v) if v < 1 else f"{v:g} s")
                if iso:
                    parts.append(f"ISO {iso}")
                if parts:
                    rows.append(("Exposure", " · ".join(parts)))
                if ex.get(0x0110):
                    rows.append(("Camera", f"{ex.get(0x010F, '')} {ex.get(0x0110)}".strip()))
        elif m.get("video"):
            dur, (w, h), aud = m["video"]
            rows.append(("Video", f"{w} × {h} · {fmt_time(dur)}" + (" · sound" if aud else " · no sound")))
        bh = 14 * len(rows) + 14
        x0, y0 = 10, H - bh - 8
        c.img.paste(ui._solid(W - 20, bh, (0, 0, 0)), (x0, y0), _round_alpha(W - 20, bh, 10, 200))
        f = T.font("regular", 10)
        for i, (k, v) in enumerate(rows):
            y = y0 + 7 + i * 14
            c.text((x0 + 64, y), k, "medium", 9, T.DIM, "ra")
            c.text((x0 + 72, y), T.ellipsize(f, v, W - 20 - 82), "regular", 10, T.TEXT)


class Player(ui.Screen):
    """Video playback: decoded with PyAV on a thread, paced by the timestamps (frames that come
    too late are dropped); the sound plays through ffplay when it is installed."""

    def __init__(self, item):
        super().__init__()
        self.item = item
        self.frame = None
        self.pos, self.dur = 0.0, 0.0
        self.paused = False
        self.ended = False
        self.error = None
        self._cmd = queue.Queue()
        self._stop = False
        self.audio = None
        self.shown_until = time.monotonic() + 2.5
        self.tick = 0.25

    def on_show(self):
        if not hasattr(self, "_t"):
            self._t = threading.Thread(target=self._run, daemon=True)
            self._t.start()

    def on_hide(self):
        if self.app and self not in self.app.stack:
            self._stop = True
            self._cmd.put(None)
            self._audio_stop()

    def _audio_start(self, at):
        self._audio_stop()
        ff = shutil.which("ffplay")
        if not ff or not getattr(self, "has_audio", False):
            return
        try:
            self.audio = subprocess.Popen([ff, "-nodisp", "-vn", "-autoexit", "-loglevel", "quiet", "-ss", f"{at:.2f}",
                                           self.item.path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self.audio = None

    def _audio_stop(self):
        a, self.audio = self.audio, None
        if a and a.poll() is None:
            try:
                a.kill()
            except OSError:
                pass

    def _run(self):
        try:
            import av
        except ImportError:
            self.error = "Video playback needs PyAV (python3-av)."
            self.app.wake()
            return
        try:
            c = av.open(self.item.path)
            vs = c.streams.video[0]
            vs.thread_type = "AUTO"
            self.has_audio = bool(c.streams.audio)
            self.dur = (c.duration / 1e6) if c.duration else 0.0
            vw, vh = vs.codec_context.width, vs.codec_context.height
            fw, fh = fit_size((vw, vh), (W, H))
        except Exception as e:
            self.error = f"Can't open this video: {e}"
            self.app.wake()
            return
        t0 = time.monotonic()
        base = 0.0
        self._audio_start(0.0)
        frames = c.decode(vs)
        while not self._stop:
            try:
                cmd = self._cmd.get_nowait()
            except queue.Empty:
                cmd = ()
            if cmd is None:
                break
            if cmd:
                what, arg = cmd
                if what == "pause":
                    self.paused = not self.paused
                    if self.paused:
                        self._audio_stop()
                    else:
                        base, t0 = self.pos, time.monotonic()
                        self._audio_start(self.pos)
                elif what == "seek":
                    target = max(0.0, min(self.dur - 0.5 if self.dur else 1e9, self.pos + arg))
                    try:
                        c.seek(int(target / vs.time_base), stream=vs, backward=True, any_frame=False)
                        frames = c.decode(vs)
                        self.ended = False
                    except Exception:
                        pass
                    base, t0 = target, time.monotonic()
                    self._seek_skip = target
                    if not self.paused:
                        self._audio_start(target)
                continue
            if self.paused or self.ended:
                time.sleep(0.05)
                continue
            try:
                fr = next(frames)
            except StopIteration:
                self.ended = True
                self.app.wake()
                continue
            except Exception:
                self.ended = True
                continue
            t = float(fr.time or 0.0)
            skip = getattr(self, "_seek_skip", None)
            if skip is not None:
                if t < skip - 0.05:
                    continue
                self._seek_skip = None
                base, t0 = t, time.monotonic()
            due = t0 + (t - base)
            now = time.monotonic()
            if now > due + 0.08:                 # late: drop it without converting
                self.pos = t
                continue
            if due > now:
                time.sleep(due - now)
            try:
                self.frame = fr.to_image(width=fw, height=fh)
            except TypeError:
                self.frame = fr.to_image().resize((fw, fh))
            self.pos = t
            self.app.wake()
        try:
            c.close()
        except Exception:
            pass
        self._audio_stop()

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.pop(self)
            return
        self.shown_until = time.monotonic() + 2.5
        if k.is_("enter", "space"):
            if self.ended:
                self.ended = False
                self._cmd.put(("seek", -1e9))
            else:
                self._cmd.put(("pause", None))
        elif k.is_("left"):
            self._cmd.put(("seek", -5.0))
        elif k.is_("right"):
            self._cmd.put(("seek", 5.0))
        elif k.is_("up"):
            self._cmd.put(("seek", 30.0))
        elif k.is_("down"):
            self._cmd.put(("seek", -30.0))

    def draw(self, c):
        img = c.img
        img.paste((0, 0, 0), (0, 0, W, H))
        if self.error:
            c.wrap((20, 60), self.error, W - 40, "regular", 11, T.DIM, 15, 4)
            return
        if self.frame is not None:
            img.paste(self.frame, ((W - self.frame.width) // 2, (H - self.frame.height) // 2))
        if time.monotonic() < self.shown_until or self.paused or self.ended:
            img.paste(ui._solid(W, 26, (0, 0, 0)), (0, H - 26), ui._fade_mask(W, 26))
            bx, bw = 46, W - 92
            frac = (self.pos / self.dur) if self.dur else 0
            img.paste(ui._solid(bw, 3, T.FAINT), (bx, H - 12), T.rrect_mask(bw, 3, 1))
            img.paste(ui._solid(max(3, int(bw * frac)), 3, T.ACCENT), (bx, H - 12), T.rrect_mask(max(3, int(bw * frac)), 3, 1))
            c.text((8, H - 16), fmt_time(self.pos), "medium", 9, T.TEXT)
            c.text((W - 8, H - 16), fmt_time(self.dur), "medium", 9, T.DIM, "ra")
            if self.paused or self.ended:
                r = 16
                img.paste(ui._solid(2 * r, 2 * r, (0, 0, 0)), (W // 2 - r, H // 2 - r), _round_alpha(2 * r, 2 * r, r, 150))
                c.icon("play", W // 2 - 7, H // 2 - 8, 16, color=T.TEXT)


def main():
    ui.run_app(Viewfinder(), "Camera")


if __name__ == "__main__":
    main()
