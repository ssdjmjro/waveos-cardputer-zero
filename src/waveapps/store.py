"""WAVE Store: the M5 CardputerZero App Store, in the WAVE look.

It is M5's Store underneath: the same catalogue (M5's registry), the same share codes and the
same install transactions. Browsing reads the catalogue file M5's Store keeps, so the list opens
at once; refreshing, downloading, installing and removing go through M5's own Store program
(its backend mode), so every install is the one M5's Store would make.
"""
import glob, hashlib, json, os, re, subprocess, threading, time

from PIL import Image, ImageDraw

from wavekit import root, ui
from wavekit import theme as T
from wavekit.display import W, H
from wavekit.ui import HEADER, FOOTER

STORE_BIN = "/usr/share/APPLaunch/bin/M5CardputerZero-AppStore"
CACHE = os.path.expanduser("~/.cache/cardputerzero-appstore")
STATE = os.path.expanduser("~/.local/share/cardputerzero-appstore")
THUMBS = os.path.expanduser("~/.cache/waveos/store-icons")
DPKG_STATUS = "/var/lib/dpkg/status"
ENV_C = dict(os.environ, LC_ALL="C", LANG="C")


def backend_bin():
    """M5's Store program. An older WAVE OS diverted it; the original then sits beside it."""
    for p in (STORE_BIN + ".stock", STORE_BIN):
        if os.access(p, os.X_OK):
            return p
    return None


def unescape(s):
    out, i = [], 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def backend(*args, timeout=600):
    """-> (rc, [[fields], ...]) from M5's Store backend (tab-separated lines)"""
    b = backend_bin()
    if not b:
        return 127, [["ERROR", "M5's Store program is missing"]]
    try:
        r = subprocess.run([b, *args], capture_output=True, text=True, timeout=timeout, env=ENV_C)
    except subprocess.TimeoutExpired:
        return 124, [["ERROR", "timed out"]]
    except OSError as e:
        return 126, [["ERROR", str(e)]]
    rows = [[unescape(f) for f in line.split("\t")] for line in r.stdout.splitlines() if line]
    if r.returncode != 0 and not any(x and x[0] == "ERROR" for x in rows) and r.stderr.strip():
        rows.append(["ERROR", r.stderr.strip().splitlines()[-1]])
    return r.returncode, rows


def first_error(rows):
    for r in rows:
        if r and r[0] == "ERROR" and len(r) > 1:
            return r[1]
    return None


# ------------------------------------------------------------------ text
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2500-\u259F\uFE0E\uFE0F\u200D\u20E3]")


def clean(s):
    """Store texts are written for web pages: drop markdown marks and emoji the screen fonts lack"""
    out = []
    for line in s.replace("\r\n", "\n").split("\n"):
        line = _EMOJI.sub("", line)
        line = re.sub(r"^\s*#+\s*", "", line)
        line = re.sub(r"^\s*[-*]\s+", "• ", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)        # [text](link) -> text
        out.append(re.sub(r"[ \t]{2,}", " ", line).strip())
    return "\n".join(out).strip()


# ------------------------------------------------------------------ Debian versions
def _order(c):
    if c == "~":
        return -1
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a, b):
    while a or b:
        na = re.match(r"[^0-9]*", a).group(); nb = re.match(r"[^0-9]*", b).group()
        a, b = a[len(na):], b[len(nb):]
        for i in range(max(len(na), len(nb))):
            ca = _order(na[i]) if i < len(na) else 0
            cb = _order(nb[i]) if i < len(nb) else 0
            if ca != cb:
                return -1 if ca < cb else 1
        da = re.match(r"[0-9]*", a).group(); db = re.match(r"[0-9]*", b).group()
        a, b = a[len(da):], b[len(db):]
        ia, ib = int(da or 0), int(db or 0)
        if ia != ib:
            return -1 if ia < ib else 1
    return 0


def version_cmp(a, b):
    def split(v):
        e, _, rest = v.partition(":") if ":" in v else ("0", "", v)
        u, _, r = rest.rpartition("-") if "-" in rest else (rest, "", "0")
        return int(e or 0) if e.isdigit() else 0, u, r
    ea, ua, ra = split(a); eb, ub, rb = split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


_inst_cache = (None, {})


def installed_packages():
    """{package: version} from dpkg's database, without running dpkg 460 times. Read stanza by
    stanza (a few string searches each, not a test per line: the file is ~4 MB on the desktop
    image) and kept until dpkg changes it."""
    global _inst_cache
    try:
        st = os.stat(DPKG_STATUS)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _inst_cache[0] == key:
        return dict(_inst_cache[1])
    out = {}
    try:
        with open(DPKG_STATUS, errors="replace") as f:
            data = f.read()
    except OSError:
        return {}
    for st_ in data.split("\n\n"):
        st_ = st_.lstrip("\n")
        i = st_.find("Status: ")
        if i < 0:
            continue
        end = st_.find("\n", i)
        if not st_.startswith(" installed", (end if end >= 0 else len(st_)) - 10):
            continue
        if not st_.startswith("Package: "):
            continue
        pkg = st_[9:st_.find("\n")].strip()
        j = st_.find("\nVersion: ")
        if j < 0:
            continue
        k = st_.find("\n", j + 1)
        out[pkg] = st_[j + 10:k if k >= 0 else None].strip()
    _inst_cache = (key, out)
    return dict(out)


# ------------------------------------------------------------------ catalogue
class App:
    __slots__ = ("id", "title", "version", "summary", "description", "author", "categories", "size",
                 "package", "share", "icon", "shots", "count", "updated", "license", "perms", "source",
                 "installed", "state", "registry", "search")

    def __init__(self, a, icons, registry):
        dl = a.get("download") or {}
        au = a.get("author") or {}
        self.id = a.get("uuid") or a.get("share_code") or a.get("title", "")
        self.title = a.get("title") or "?"
        self.version = a.get("version") or ""
        self.summary = clean(a.get("summary") or "")
        self.description = clean(a.get("description") or "")
        self.author = au.get("display_name") or au.get("github") or "" if isinstance(au, dict) else str(au)
        self.categories = [c for c in (a.get("categories") or []) if c != "Recommended"] or ["Other"]
        self.size = dl.get("size") if isinstance(dl.get("size"), int) else 0
        self.package = dl.get("package") or a.get("package") or ""
        self.share = (a.get("share_code") or "").upper()
        self.icon = icons.get(a.get("uuid", "")) or ""
        self.shots = (a.get("assets") or {}).get("screenshots") or a.get("screenshots") or []
        self.count = a.get("install_count") or 0
        self.updated = (a.get("updated_at") or a.get("published_at") or "")[:10]
        self.license = a.get("license") or ""
        self.perms = [k for k, v in (a.get("permissions") or {}).items() if v]
        self.source = a.get("source_repo") or ""
        self.registry = registry
        self.installed, self.state = None, 0          # state: 0 get, 1 installed, 2 update
        self.search = f"{self.title} {self.author} {self.summary} {' '.join(self.categories)} {self.share}".lower()

    def set_installed(self, ver):
        self.installed = ver
        if ver is None:
            self.state = 0
        elif self.version and version_cmp(self.version, ver) > 0:
            self.state = 2
        else:
            self.state = 1


def registry_files():
    """The catalogues M5's Store has downloaded, in its configured order"""
    try:
        with open(os.path.join(STATE, "registries.json")) as f:
            conf = json.load(f)
        urls = [r.get("url", "") for r in conf.get("registries", []) if r.get("enabled", True)]
    except (OSError, ValueError, AttributeError):
        urls = []
    files = [os.path.join(CACHE, "registry-" + hashlib.sha1(u.encode()).hexdigest()[:16] + ".json") for u in urls]
    files = [f for f in files if os.path.exists(f)]
    return files or sorted(glob.glob(os.path.join(CACHE, "registry-*.json")))


FIELDS = [f for f in App.__slots__ if f not in ("installed", "state")]
FAST = os.path.expanduser("~/.cache/waveos/store-catalogue.marshal")


_cat_cache = (None, None, None)          # (key, apps, when): kept by the wave-app helper


def catalogue_key():
    key = []
    for p in registry_files():
        try:
            st = os.stat(p)
        except OSError:
            continue
        key.append((p, st.st_mtime_ns, st.st_size))
    return key


def ready_catalogue():
    """The catalogue if it is already in memory and current (no reading at all), else None"""
    key, apps, when = _cat_cache
    if apps is None or key != catalogue_key():
        return None
    inst = installed_packages()
    for a in apps:
        a.set_installed(inst.get(a.package) if a.package else None)
    return list(apps), when


def load_catalogue():
    """The catalogue: from memory, else a compact copy when M5's file is unchanged (~10x
    faster than its JSON), else the JSON itself"""
    global _cat_cache
    import marshal
    key = catalogue_key()
    if _cat_cache[1] is not None and _cat_cache[0] == key:
        return ready_catalogue()
    apps, when = None, None
    try:
        with open(FAST, "rb") as f:
            data = marshal.load(f)
        if data.get("v") == 1 and data.get("key") == key and data.get("fields") == FIELDS:
            apps, when = [], data["when"]
            for row in data["rows"]:
                a = App.__new__(App)
                for k, v in zip(FIELDS, row):
                    setattr(a, k, v)
                apps.append(a)
    except (OSError, ValueError, EOFError, TypeError, KeyError):
        apps = None
    if apps is None:
        apps, when = _parse_catalogue()
        try:
            os.makedirs(os.path.dirname(FAST), exist_ok=True)
            with open(FAST + ".tmp", "wb") as f:
                marshal.dump({"v": 1, "key": key, "fields": FIELDS, "when": when,
                              "rows": [tuple(getattr(a, k) for k in FIELDS) for a in apps]}, f)
            os.replace(FAST + ".tmp", FAST)
        except (OSError, ValueError):
            pass
    _cat_cache = (key, apps, when)
    inst = installed_packages()
    for a in apps:
        a.set_installed(inst.get(a.package) if a.package else None)
    return list(apps), when


LIST_PX, DETAIL_PX = 25, 44


def helper_preload():
    """For the wave-app helper (one thread, nothing started): the catalogue, the installed
    list and every icon already made, in memory, so the Store's first frame is the full list"""
    try:
        apps, _ = load_catalogue()
    except Exception:
        return
    load_cached_thumbs(apps)


def load_cached_thumbs(apps=None):
    apps = apps if apps is not None else (_cat_cache[1] or [])
    for a in apps:
        if not a.icon:
            continue
        key = (a.icon, LIST_PX)
        if _thumbs.get(key) is not None:
            continue
        try:
            im = Image.open(_thumb_path(a.icon, LIST_PX))
            im.load()
            _thumbs[key] = im.convert("RGBA")
        except (OSError, ValueError):
            pass


def helper_refresh():
    """After an app ended (the Store may have refreshed the catalogue or installed something):
    bring what the helper keeps up to date. Cheap when nothing changed (a few stat calls)."""
    if _cat_cache[1] is not None and _cat_cache[0] == catalogue_key():
        installed_packages()
        return False
    helper_preload()
    return True


def make_all_thumbs():
    """In the helper's quiet background copy: every icon in both sizes, on disk for next time"""
    apps, _ = load_catalogue()
    for a in apps:
        if a.icon:
            for px in (LIST_PX, DETAIL_PX):
                if not os.path.exists(_thumb_path(a.icon, px)):
                    make_thumb(a.icon, px)


def _parse_catalogue():
    apps, seen, when = [], set(), None
    for path in registry_files():
        try:
            with open(path) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        src = (rec.get("full") or {}).get("apps") or (rec.get("index") or {}).get("apps") or []
        icons = rec.get("icons") or {}
        when = when or rec.get("synced_at")
        for a in src:
            if not isinstance(a, dict):
                continue
            if (a.get("review") or {}).get("status", a.get("review_status", "approved")) != "approved":
                continue
            app = App(a, icons, rec.get("name", ""))
            if app.id in seen:
                continue
            seen.add(app.id)
            apps.append(app)
    apps.sort(key=lambda a: (a.updated, a.title.lower()), reverse=True)      # newest first
    return apps, when


# ------------------------------------------------------------------ icons
_thumbs, _thumb_lock = {}, threading.Lock()


def _thumb_path(src, px):
    return os.path.join(THUMBS, hashlib.sha1(f"{src}:{px}".encode()).hexdigest()[:16] + ".png")


def make_thumb(src, px):
    """A rounded square icon at px, from M5's 256 px icon; cached on disk for the next visit"""
    dst = _thumb_path(src, px)
    try:
        return Image.open(dst).convert("RGBA")
    except (OSError, ValueError):
        pass
    try:
        im = Image.open(src)
        im.draft("RGBA", (px * 2, px * 2))
        im = im.convert("RGBA").resize((px, px), Image.LANCZOS)
    except (OSError, ValueError):
        return None
    mask = T.rrect_mask(px, px, max(4, px // 4))
    a = Image.new("L", (px, px), 0)
    a.paste(im.getchannel("A"), (0, 0), mask)
    im.putalpha(a)
    try:
        os.makedirs(THUMBS, exist_ok=True)
        im.save(dst + ".tmp", "PNG")
        os.replace(dst + ".tmp", dst)
    except OSError:
        pass
    return im


def thumb(app, px, wake=None):
    """-> image or None now; loads in the background and wakes the app when ready"""
    if not app.icon:
        return None
    key = (app.icon, px)
    with _thumb_lock:
        if key in _thumbs:
            return _thumbs[key]
        _thumbs[key] = None
    def work():
        im = make_thumb(app.icon, px)
        with _thumb_lock:
            _thumbs[key] = im
        if wake and im is not None:
            wake()
    _thumb_pool.submit(work)
    return None


class _Pool:
    """One worker for icon loading, newest request first (what's on screen now)"""
    def __init__(self):
        self.jobs, self.cv, self.started = [], threading.Condition(), False

    def submit(self, fn):
        with self.cv:
            if not self.started:            # started on first use: loading this code starts no threads
                self.started = True
                threading.Thread(target=self.run, daemon=True).start()
            self.jobs.append(fn)
            self.cv.notify()

    def run(self):
        while True:
            with self.cv:
                while not self.jobs:
                    self.cv.wait()
                fn = self.jobs.pop()
            try:
                fn()
            except Exception:
                pass


_thumb_pool = _Pool()


def draw_icon(c, app, x, y, px, wake):
    im = thumb(app, px, wake)
    if im is not None:
        c.img.paste(im, (x, y), im)
        return
    c.tile((x, y, x + px, y + px), max(4, px // 4), (26, 26, 30), (52, 52, 58))
    c.text((x + px // 2, y + px // 2), (app.title[:1] or "?").upper(), "semibold", max(10, px // 2), T.DIM, "mm")


def human(n):
    if not n:
        return ""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


STATE_LABEL = {1: "Installed", 2: "Update"}


# ------------------------------------------------------------------ the list
class StoreHome(ui.Menu):
    row_h = 32
    CHIPS = 20

    def __init__(self):
        super().__init__("Store", [], icon="store", on_back=None, empty="Loading the catalogue…")
        self.apps, self.when, self.query = [], None, ""
        self.cats, self.cat = ["All"], 0
        self.loading, self.syncing = True, False
        self.hints = (("⏎", "Details"), ("◀ ▶", "Category"), ("Type", "Search"), ("Ctrl+R", "Refresh"))

    # -- data
    def on_show(self):
        if self.apps:                       # back from details or an install: states may differ
            inst = installed_packages()
            for a in self.apps:
                a.set_installed(inst.get(a.package) if a.package else None)
            self.filter()
            return
        ui.Menu.on_show(self)
        ready = ready_catalogue()               # kept by the helper: the list is there at once
        if ready:
            self._loaded(*ready)
            return
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        apps, when = load_catalogue()
        self.app.call_soon(lambda: self._loaded(apps, when))

    def _loaded(self, apps, when):
        self.loading = False
        self.apps, self.when = apps, when
        if not apps:
            self.empty = "No catalogue yet: downloading it…"
            self.refresh()
        cats = []
        for a in apps:
            for c in a.categories:
                if c not in cats:
                    cats.append(c)
        order = ["Games", "System Tools", "Development", "AI", "Media", "Radio & Comms", "Hardware & IoT",
                 "Creative & Office", "Security", "Emulators", "Education", "Lifestyle"]
        cats.sort(key=lambda c: (order.index(c) if c in order else 99, c))
        self.cats = ["All", "Installed", "Updates"] + [c for c in cats if c != "Other"] + (["Other"] if "Other" in cats else [])
        self.filter()

    def refresh(self):
        if self.syncing:
            return
        self.syncing = True
        self.app.toast("Updating the catalogue…", 600)

        def work():
            rc, rows = backend("--sync", timeout=900)
            apps, when = load_catalogue()
            return rc, rows, apps, when

        def done(res):
            self.syncing = False
            rc, rows, apps, when = res
            self.app.toast("Catalogue up to date" if rc == 0 else
                           (first_error(rows) or "Couldn't reach the Store: offline?"))
            if apps:
                self._loaded(apps, when)
            else:
                self.empty = "No catalogue: connect to Wi-Fi, then Ctrl+R"
                self.invalidate()
        threading.Thread(target=lambda: self.app.call_soon(lambda r=work(): done(r)), daemon=True).start()

    def filter(self):
        cat = self.cats[self.cat] if self.cat < len(self.cats) else "All"
        q = self.query.lower().split()
        sel_id = self.items[self.sel].data.id if self.items and self.sel < len(self.items) else None
        out = []
        for a in self.apps:
            if cat == "Installed" and a.state == 0:
                continue
            if cat == "Updates" and a.state != 2:
                continue
            if cat not in ("All", "Installed", "Updates") and cat not in a.categories:
                continue
            if q and not all(w in a.search for w in q):
                continue
            out.append(a)
        if q:                                           # a share code, then title matches first
            code = self.query.strip().upper()
            out.sort(key=lambda a: (a.share != code, not a.title.lower().startswith(q[0]),
                                    q[0] not in a.title.lower()))
        self.items = [ui.MenuItem(a.title, (lambda a=a: self.open(a)), data=a) for a in out]
        self.sel = next((i for i, it in enumerate(self.items) if it.data.id == sel_id), 0) if not q else 0
        self.empty = ("Loading the catalogue…" if self.loading else
                      f"Nothing matches “{self.query}”" if q else
                      "No updates: everything is current" if cat == "Updates" else
                      "Nothing installed from the Store yet" if cat == "Installed" else "Nothing here")
        self.invalidate()

    def open(self, a):
        self.app.push(Detail(self, a))

    # -- keys
    def extra_key(self, k):
        if k.is_("left", "right") or (k.is_("tab") and not self.query):
            d = -1 if k.is_("left") or (k.is_("tab") and k.shift) else 1
            self.cat = (self.cat + d) % len(self.cats)
            self.sel = 0
            self.filter()
            return True
        if k.ctrl and k.name in ("r", "R"):
            self.refresh()
            return True
        if k.is_("esc"):
            if self.query:
                self.query = ""
                self.filter()
            else:
                self.app.quit()
            return True
        if k.is_("backspace"):
            if self.query:
                self.query = self.query[:-1]
                self.filter()
            else:
                self.app.quit()
            return True
        if k.char and not k.ctrl and (k.char.isprintable()) and not k.is_("enter"):
            if k.char == " " and not self.query:
                return False
            self.query += k.char
            if self.cats[self.cat] not in ("All", "Installed", "Updates"):
                self.cat = 0
            self.filter()
            return True
        return False

    # -- drawing
    def visible_rows(self):
        return (H - HEADER - self.CHIPS - FOOTER - 4) // self.row_h

    def _draw_row(self, c, i, y, on):
        a = self.items[i].data
        draw_icon(c, a, 12, y + 2, LIST_PX, self.app.wake)
        ink = T.SEL_TEXT if on else (214, 214, 220)
        dim = T.SEL_DIM if on else T.DIM
        right = STATE_LABEL.get(a.state) or (human(a.size) if a.size else "")
        rf = T.font("semibold" if a.state else "medium", 10)
        rw = T.text_w(rf, right) + 8 if right else 0
        x, maxw = 46, W - 46 - 18 - rw
        c.text((x, y + 3), T.ellipsize(T.font("semibold", 12), a.title, maxw), "semibold", 12, ink)
        sub = (a.summary or a.author).split("\n")[0]
        c.text((x, y + 17), T.ellipsize(T.font("regular", 9), sub, maxw), "regular", 9, dim)
        if right:
            col = (T.GREEN if a.state == 1 else T.AMBER if a.state == 2 else T.FAINT)
            if on:
                col = (22, 120, 60) if a.state == 1 else (150, 90, 0) if a.state == 2 else T.SEL_DIM
            c.text((W - 16, y + (self.row_h - 3) // 2), right, "semibold" if a.state else "medium", 10, col, "rm")

    def draw(self, c):
        import math
        c.background()
        n, rows = len(self.items), self.visible_rows()
        body_top, body_bot = HEADER + self.CHIPS + 2, H - FOOTER - 2
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + rows:
            self.top = self.sel - rows + 1
        self.top = max(0, min(self.top, max(0, n - rows)))
        now = time.monotonic()
        key = (self.cat, self.query)
        if getattr(self, "_key", None) != key:          # another list: no glide from the old one
            self._key, self._tw = key, {}
        self._scroll, a1 = self._tween("scroll", self.top * self.row_h, now)
        self._hl, a2 = self._tween("hl", self.sel * self.row_h, now)
        self._chip, a3 = self._tween("chip", self.cat * 1000, now)
        self.animating = a1 or a2 or a3
        if not self.items:
            c.text((W // 2, (body_top + body_bot) // 2), self.empty, "regular", 12, T.DIM, "mm")
        first = max(0, int(self._scroll // self.row_h))
        last = min(n, int(math.ceil((self._scroll + body_bot - body_top) / self.row_h)) + 1)
        for i in range(first, last):
            self._draw_row(c, i, int(round(body_top + i * self.row_h - self._scroll)), False)
        if self.items:
            hy = int(round(body_top + self._hl - self._scroll))
            pw, ph = W - 16, self.row_h - 2
            spot = Image.new("RGB", (W, H), T.SEL)
            sc = ui.Canvas(spot)
            for i in range(first, last):
                y = int(round(body_top + i * self.row_h - self._scroll))
                if y + self.row_h > hy and y < hy + ph:
                    self._draw_row(sc, i, y, True)
            c.img.paste(spot.crop((6, hy, 6 + pw, hy + ph)), (6, hy), T.rrect_mask(pw, ph, 8))
        bg = T.background()
        c.img.paste(bg.crop((0, body_bot - 12, W, body_bot)), (0, body_bot - 12), ui._fade_mask(W, 12))
        c.img.paste(bg.crop((0, 0, W, body_top)), (0, 0))
        c.img.paste(bg.crop((0, body_bot, W, H)), (0, body_bot))
        # header: the search when typing, else the store
        if self.query:
            c.header("", None, right=f"{n} found")
            c.tile((6, 3, W - 70, HEADER - 3), 7, (20, 20, 22), (90, 90, 96))
            c.icon("search", 11, 5, 12, color=T.DIM)
            f = T.font("medium", 11)
            q = self.query
            while T.text_w(f, q) > W - 104 and len(q) > 1:
                q = q[1:]
            c.text((28, 4), q, "medium", 11, T.TEXT)
            if int(time.time() * 2) % 2 == 0:
                cx = 29 + T.text_w(f, q)
                c.rect((cx, 6, cx + 1, HEADER - 6), 0, fill=T.ACCENT)
            self.tick = 0.5
        else:
            self.tick = None
            c.header("Store", "store")
        self._draw_chips(c, HEADER + 2)
        if n > rows:
            track = body_bot - body_top - 2
            th = max(12, track * rows // n)
            span = max(1, (n - rows) * self.row_h)
            ty = body_top + int((track - th) * min(1.0, self._scroll / span))
            c.rect((W - 5, ty, W - 3, ty + th), 1, fill=(150, 150, 156))
        c.footer(self.hints)

    def _draw_chips(self, c, y):
        f = T.font("medium", 10)
        widths = [T.text_w(f, s) + 16 for s in self.cats]
        xs, x = [], 8
        for w in widths:
            xs.append(x)
            x += w + 4
        # keep the chosen chip in view: glide the strip
        pos = self._chip / 1000
        i0 = min(len(xs) - 1, int(pos)); fr = pos - i0
        cx = xs[i0] + widths[i0] / 2
        if i0 + 1 < len(xs):
            cx += (xs[i0 + 1] + widths[i0 + 1] / 2 - cx) * fr
        off = max(0, min(cx - W / 2, x - W + 4))
        for i, (s, w) in enumerate(zip(self.cats, widths)):
            x0 = int(xs[i] - off)
            if x0 > W or x0 + w < 0:
                continue
            on = i == self.cat
            if on:
                c.tile((x0, y, x0 + w, y + 16), 8, T.SEL, T.SEL)
            elif s == "Updates" and any(a.state == 2 for a in self.apps):
                c.tile((x0, y, x0 + w, y + 16), 8, (44, 32, 8), (120, 86, 20))
            else:
                c.tile((x0, y, x0 + w, y + 16), 8, (18, 18, 20), (44, 44, 48))
            c.text((x0 + w // 2, y + 8), s, "semibold" if on else "medium", 10,
                   T.SEL_TEXT if on else (190, 190, 196), "mm")


# ------------------------------------------------------------------ details
class Detail(ui.Screen):
    def __init__(self, home, a):
        super().__init__()
        self.home, self.a = home, a
        self.title, self.icon = a.title, "store"
        self.scroll, self.shot_i, self.shots, self.busy = 0, 0, {}, False
        self.lines = None
        self.btn = 0

    def actions(self):
        a = self.a
        if a.state == 0:
            return [("Install", "install")]
        if a.state == 2:
            return [("Update", "upgrade"), ("Remove", "uninstall")]
        return [("Reinstall", "reinstall"), ("Remove", "uninstall")]

    @property
    def hints(self):
        h = [("⏎", self.actions()[self.btn][0])]
        if len(self.actions()) > 1:
            h.append(("◀ ▶", "Choose"))
        if self.a.shots:
            h.append(("S", "Screenshots"))
        h.append(("Esc", "Back"))
        return tuple(h)

    def on_key(self, k):
        acts = self.actions()
        if k.is_("left", "right", "tab") and len(acts) > 1:
            self.btn = (self.btn + (1 if k.is_("right", "tab") else -1)) % len(acts)
        elif k.is_("down"):
            self.scroll += 1
        elif k.is_("up"):
            self.scroll = max(0, self.scroll - 1)
        elif k.is_("enter"):
            label, action = acts[self.btn]
            if action == "uninstall":
                self.app.push(ui.Confirm("Remove", f"Remove {self.a.title}? Its settings in your home folder stay.",
                                         lambda: self.run(action), yes="Remove", danger=True, icon="trash"))
            else:
                self.run(action)
        elif k.char in ("s", "S") and self.a.shots:
            self.app.push(Screenshots(self.a))
        elif k.is_("esc", "backspace"):
            self.app.pop(self)

    def run(self, action):
        self.app.push(Install(self.a, action, on_done=self._done))

    def _done(self, ok):
        inst = installed_packages()
        self.a.set_installed(inst.get(self.a.package) if self.a.package else None)
        self.btn = 0

    def draw(self, c):
        a = self.a
        c.background()
        c.img.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), Image.new("L", (W, H), 120))
        c.header(a.title, "store", right=a.share or None)
        y = HEADER + 6
        draw_icon(c, a, 10, y, DETAIL_PX, self.app.wake)
        x = 62
        c.text((x, y), T.ellipsize(T.font("semibold", 14), a.title, W - x - 10), "semibold", 14)
        meta = " · ".join(p for p in (a.author, f"v{a.version}" if a.version else "", human(a.size)) if p)
        c.text((x, y + 18), T.ellipsize(T.font("regular", 10), meta, W - x - 10), "regular", 10, T.DIM)
        stat = (f"Installed {a.installed}" if a.state == 1 else f"Update: {a.installed} → {a.version}"
                if a.state == 2 else " · ".join(a.categories[:2]))
        c.text((x, y + 31), T.ellipsize(T.font("medium", 10), stat, W - x - 10), "medium", 10,
               T.GREEN if a.state == 1 else T.AMBER if a.state == 2 else T.FAINT)
        # buttons
        by = y + 50
        bx = 10
        for i, (label, action) in enumerate(self.actions()):
            f = T.font("semibold", 11)
            bw = max(74, T.text_w(f, label) + 26)
            on = i == self.btn
            danger = action == "uninstall"
            if on:
                c.tile((bx, by, bx + bw, by + 20), 10, (110, 30, 28) if danger else T.SEL, T.RED if danger else T.SEL)
            else:
                c.tile((bx, by, bx + bw, by + 20), 10, (20, 20, 22), (60, 60, 66))
            c.text((bx + bw // 2, by + 10), label, "semibold", 11,
                   (T.TEXT if danger else T.SEL_TEXT) if on else T.DIM, "mm")
            bx += bw + 6
        # description
        text = a.summary
        if a.description and a.description != a.summary:
            text = (text + "\n\n" if text else "") + a.description
        if a.perms:
            text += "\n\nUses: " + ", ".join(p.replace("_", " ") for p in a.perms)
        text += f"\n\n{a.license or 'No licence given'} · updated {a.updated}" + (f"\n{a.source}" if a.source else "")
        if self.lines is None:
            self.lines = wrap_lines(text, T.font("regular", 10), W - 24)
        top = by + 26
        self.scroll = min(self.scroll, max(0, len(self.lines) - 4))
        yy = top
        for ln in self.lines[self.scroll:]:
            if yy > H - FOOTER - 12:
                break
            c.text((12, yy), ln, "regular", 10, (200, 200, 206))
            yy += 13
        c.footer(self.hints)


def wrap_lines(text, f, width):
    out = []
    for para in text.split("\n"):
        words, line = para.split(" "), ""
        if not para.strip():
            out.append("")
            continue
        for w in words:
            t = (line + " " + w).strip()
            if T.text_w(f, t) <= width:
                line = t
            else:
                if line:
                    out.append(line)
                while T.text_w(f, w) > width and len(w) > 1:     # a long URL: break it
                    cut = len(w)
                    while cut > 1 and T.text_w(f, w[:cut]) > width:
                        cut -= 1
                    out.append(w[:cut]); w = w[cut:]
                line = w
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return out


class Screenshots(ui.Screen):
    hints = (("◀ ▶", "Next"), ("Esc", "Back"))

    def __init__(self, a):
        super().__init__()
        self.a, self.i, self.paths, self.err = a, 0, [], None
        self.title, self.icon = a.title, "image"
        self.cache = {}

    def on_show(self):
        if self.paths:
            return
        def work():
            rc, rows = backend("--fetch-screenshots", self.a.id, timeout=180)
            paths = [r[2] for r in rows if r and r[0] == "SCREENSHOT" and len(r) > 2 and os.path.exists(r[2])]
            self.app.call_soon(lambda: self._got(paths, first_error(rows)))
        threading.Thread(target=work, daemon=True).start()

    def _got(self, paths, err):
        self.paths, self.err = paths, (None if paths else err or "No screenshots")
        self.invalidate()

    def on_key(self, k):
        if k.is_("left") and self.paths:
            self.i = (self.i - 1) % len(self.paths)
        elif k.is_("right", "space") and self.paths:
            self.i = (self.i + 1) % len(self.paths)
        elif k.is_("esc", "backspace", "enter"):
            self.app.pop(self)

    def draw(self, c):
        c.img.paste(Image.new("RGB", (W, H), (0, 0, 0)))
        if not self.paths:
            c.text((W // 2, H // 2), self.err or "Downloading screenshots…", "regular", 12, T.DIM, "mm")
            return
        p = self.paths[self.i]
        im = self.cache.get(p)
        if im is None:
            try:
                im = Image.open(p).convert("RGB")
                im.thumbnail((W, H - FOOTER), Image.LANCZOS)
            except (OSError, ValueError):
                im = Image.new("RGB", (W, H - FOOTER), (20, 20, 20))
            self.cache[p] = im
        c.img.paste(im, ((W - im.width) // 2, (H - FOOTER - im.height) // 2))
        c.footer(self.hints)
        c.text((W - 8, H - FOOTER + 1), f"{self.i + 1} / {len(self.paths)}", "medium", 9, T.DIM, "ra")


# ------------------------------------------------------------------ install / remove
class Install(ui.Screen):
    """M5's three steps: prepare (download, checks), the root helper (dpkg/apt), finalize."""
    hints = (("Esc", "Hide"),)

    def __init__(self, a, action, on_done=None):
        super().__init__()
        self.a, self.action, self.on_done = a, action, on_done
        self.title, self.icon = {"install": "Installing", "upgrade": "Updating", "reinstall": "Reinstalling",
                                 "uninstall": "Removing"}[action], "download"
        self.phase, self.pct, self.detail, self.err, self.done = "Preparing", None, "", None, False
        self.started, self.tick = time.time(), 0.1
        self.animating = False
        self._shown = 0.0
        self.log = []

    def on_show(self):
        if self.started and not getattr(self, "_go", False):
            self._go = True
            threading.Thread(target=self.prepare, daemon=True).start()

    # -- step 1, as you
    def prepare(self):
        if self.action != "uninstall":
            self.phase = "Downloading"
            watch = threading.Thread(target=self._watch_download, daemon=True)
            watch.start()
        rc, rows = backend("--prepare-package", self.action, self.a.id, timeout=1800)
        self._dl_done = True
        job = next((r for r in rows if r and r[0] == "PACKAGE_JOB" and len(r) >= 7), None)
        if rc != 0 or not job:
            return self.fail(first_error(rows) or "The Store couldn't prepare this package")
        self.job = job
        self.app.call_soon(self.helper)

    def _watch_download(self):
        self._dl_done = False
        total = self.a.size or 0
        while not self._dl_done:
            parts = glob.glob(os.path.join(CACHE, "downloads", "*.parted"))
            if parts and total:
                try:
                    got = max(os.path.getsize(p) for p in parts)
                    self.pct = min(99, got * 100 // total)
                    self.detail = f"{human(got)} of {human(total)}"
                    self.app.wake()
                except OSError:
                    pass
            time.sleep(0.25)

    # -- step 2, as root (asks your password once)
    def helper(self):
        self.phase, self.pct, self.detail = "Installing" if self.action != "uninstall" else "Removing", None, ""
        _, action, value, reinstall, desktop, tx, pending = self.job[:7]
        execs = [e for e in self.job[7:] if e]
        b = backend_bin()
        args = [b, "--package-helper", action, "--package-value", value]
        if reinstall == "1":
            args.append("--package-reinstall")
        if desktop:
            args += ["--package-desktop", desktop]
        args += ["--package-transaction", tx, "--package-pending-path", pending]
        for e in execs:
            args += ["--package-exec", e]
        if os.access("/usr/bin/systemd-run", os.X_OK) and os.path.exists("/run/systemd/system"):
            args = ["/usr/bin/systemd-run", "--scope", "--quiet", "--collect", "--expand-environment=no", "--"] + args
        self.helper_args = args
        if root.have_password() or root.run_wait(["true"], timeout=15)[0]:
            threading.Thread(target=self._helper_run, daemon=True).start()
        else:                                   # ask for the password, then run with it
            root.run(self.app, ["true"], lambda ok, out: threading.Thread(target=self._helper_run, daemon=True).start()
                     if ok else self.fail("sudo didn't work"), why=f"Your password (to {self.action} {self.a.title}):")

    def _helper_run(self):
        pw = root._password
        cmd = ["sudo", "-S", "-p", "", *self.helper_args] if pw else ["sudo", "-n", *self.helper_args]
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 env=ENV_C, bufsize=0)
            if pw:
                p.stdin.write((pw + "\n").encode())
            p.stdin.close()
        except OSError as e:
            return self.fail(str(e))
        buf = b""
        while True:
            chunk = p.stdout.read(256)
            if not chunk:
                break
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                self._helper_line(raw.decode("utf-8", "replace").strip())
        rc = p.wait()
        if rc != 0:
            # M5's finalize records the failure and rolls back; run it, then report
            self._finalize(failed_rc=rc)
            return
        self._finalize()

    def _helper_line(self, s):
        if not s:
            return
        self.log = (self.log + [s])[-40:]
        m = re.match(r"(?:pm|dl)status:[^:]*:([0-9.]+):(.*)", s)
        if m:
            self.pct = int(float(m[1]))
            self.detail = m[2].strip()
        elif s.startswith("ERROR\t"):
            self.err = unescape(s.split("\t")[1]) if "\t" in s else s
        elif not s.startswith(("PROGRESS", "PACKAGE")):
            self.detail = s[-80:]
        self.app.wake()

    # -- step 3, as you
    def _finalize(self, failed_rc=None):
        self.phase, self.pct = "Finishing", None
        self.app.wake()
        tx = self.job[5]
        rc, rows = backend("--finalize-package", self.action, self.a.id, tx, timeout=300)
        if failed_rc is not None or rc != 0:
            why = self.err or first_error(rows) or (self.log[-1] if self.log else f"exit code {failed_rc}")
            return self.fail(why)
        self.app.call_soon(self.finish)

    def finish(self):
        self.done, self.tick, self.pct = True, None, 100
        self.phase = {"install": "Installed", "upgrade": "Updated", "reinstall": "Reinstalled",
                      "uninstall": "Removed"}[self.action]
        self.detail = "It's on the home screen, under Downloads" if self.action != "uninstall" else ""
        self.hints = (("⏎", "Done"),)
        if self.on_done:
            self.on_done(True)
        self.invalidate()

    def fail(self, why):
        def show():
            self.done, self.tick, self.err = True, None, why
            self.phase = "Didn't work"
            self.hints = (("⏎", "Back"),)
            if self.on_done:
                self.on_done(False)
            self.invalidate()
        self.app.call_soon(show)

    def on_key(self, k):
        if self.done and k.is_("enter", "esc", "backspace", "space"):
            self.app.pop(self)
        elif not self.done and k.is_("esc"):
            self.app.toast("It goes on in the background", 2)

    def draw(self, c):
        a = self.a
        c.background()
        c.header(self.title, "download", right=None)
        draw_icon(c, a, W // 2 - 22, HEADER + 8, DETAIL_PX, self.app.wake)
        c.text((W // 2, HEADER + 64), a.title, "semibold", 13, T.TEXT, "mm")
        col = T.RED if self.err and self.done else T.GREEN if self.done else T.DIM
        c.text((W // 2, HEADER + 80), self.phase, "medium", 11, col, "mm")
        x0, x1, y = 40, W - 40, HEADER + 94
        c.rect((x0, y, x1, y + 6), 3, fill=(36, 36, 40))
        if self.pct is not None:
            self._shown += (self.pct - self._shown) * 0.35
            fx = x0 + int((x1 - x0) * self._shown / 100)
            if fx > x0 + 3:
                c.rect((x0, y, fx, y + 6), 3, fill=T.RED if self.err and self.done else T.SEL)
            self.animating = abs(self._shown - self.pct) > 0.5
        else:                                           # unknown length: a sliding segment
            t = (time.time() - self.started) * 0.8 % 1.0
            sx = x0 + int((x1 - x0 - 50) * (0.5 - 0.5 * __import__("math").cos(t * 6.2832)))
            c.rect((sx, y, sx + 50, y + 6), 3, fill=T.SEL)
            self.animating = not self.done
        msg = self.err if self.err and self.done else self.detail
        if msg:
            lines = wrap_lines(msg, T.font("regular", 9), W - 30)[:2]
            for i, ln in enumerate(lines):
                c.text((W // 2, y + 16 + i * 11), ln, "regular", 9, T.DIM, "mm")
        c.footer(self.hints)


# ------------------------------------------------------------------ share code
def main():
    import sys
    home = StoreHome()
    app = ui.App("Store")
    code = sys.argv[1].upper() if len(sys.argv) > 1 else None
    if code:                                    # wave-app store CODE: open that app
        orig = home._loaded

        def loaded(apps, when):
            orig(apps, when)
            hit = next((a for a in apps if a.share == code), None)
            if hit:
                home.open(hit)
        home._loaded = loaded
    app.run(home)


if __name__ == "__main__":
    main()
