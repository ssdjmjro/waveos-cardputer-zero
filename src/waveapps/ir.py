"""WAVE IR: universal remote, TV-off sweep, learning, sniffer, remotes library and macros.

Remotes are Flipper Zero .ir files in ~/IR (copy yours in, or share them back).
Command line:  wave-app ir list | send <remote> <button> | macro <name> | tvoff | learn
"""
import json, os, re, sys, threading, time

from wavekit import irlib, theme as T, ui

HOME_IR = os.path.expanduser("~/IR")
SHARE = os.environ.get("WAVE_SHARE", "/usr/share/waveos")
LIB = os.path.join(SHARE, "ir", "irdb")
UNIVERSAL = os.path.join(SHARE, "ir", "universal.json")
MACROS = os.path.join(HOME_IR, "macros.json")

CATS = [("tv", "TV", "tv"), ("audio", "Audio / soundbar", "audio"), ("projector", "Projector", "projector"),
        ("media", "Streaming / media", "play"), ("ac", "Air conditioner", "ac"), ("fan", "Fan / heater", "fan"),
        ("light", "LED lights", "light")]
BUTTON_INFO = {
    "power": ("Power", "power"), "vol_up": ("Vol +", "volup"), "vol_dn": ("Vol −", "voldown"),
    "mute": ("Mute", "mute"), "ch_next": ("Ch +", "up"), "ch_prev": ("Ch −", "down"),
    "input": ("Input", "input"), "ok": ("OK", "check"), "up": ("Up", "up"), "down": ("Down", "down"),
    "left": ("Left", "left"), "right": ("Right", "right"), "menu": ("Menu", "list"),
    "back": ("Back", "back"), "home": ("Home", "home"), "play": ("Play", "play"),
}
BUTTON_ORDER = ["power", "input", "vol_up", "vol_dn", "mute", "ch_next", "ch_prev", "up", "down", "left",
                "right", "ok", "menu", "back", "home", "play"]
SUGGESTED = ["Power", "Vol_up", "Vol_dn", "Mute", "Ch_next", "Ch_prev", "Input", "Ok", "Up", "Down",
             "Left", "Right", "Menu", "Back", "Home", "Play", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def glyph_for(name):
    n = name.lower().replace(" ", "_")
    rules = [(r"power|pwr|^on|^off|standby", "power"), (r"vol.*(up|\+)|^v\+", "volup"),
             (r"vol.*(d(o)?wn|-)|^v-", "voldown"), (r"mute", "mute"), (r"(ch|prog).*(up|next|\+)", "up"),
             (r"(ch|prog).*(down|dn|prev|-)", "down"), (r"input|source|src|^av", "input"),
             (r"^ok$|enter|select", "check"), (r"^up$|cursor_up", "up"), (r"^down$|cursor_down", "down"),
             (r"^left", "left"), (r"^right", "right"), (r"menu|setup|setting", "list"),
             (r"back|return|exit", "back"), (r"home", "home"), (r"play|pause", "play"),
             (r"temp|cool|heat|mode", "ac"), (r"fan|speed|swing|osc", "fan"), (r"light|bright|dim|color", "light")]
    for rx, g in rules:
        if re.search(rx, n):
            return g
    return None


def list_remotes():
    os.makedirs(HOME_IR, exist_ok=True)
    return sorted((f for f in os.listdir(HOME_IR) if f.lower().endswith(".ir")), key=str.lower)


def remote_path(name):
    if not name.lower().endswith(".ir"):
        name += ".ir"
    return os.path.join(HOME_IR, name)


def safe_name(s):
    s = re.sub(r"[^\w .+-]", "_", s.strip())
    return s[:40] or "Remote"


_UNI = None
_UNI_LOCK = threading.Lock()


def load_universal():
    """The universal code DB (1.5 MB of JSON): parsed once, then shared. Parsing takes a few
    hundred ms on the device, too long to repeat whenever a screen opens."""
    global _UNI
    with _UNI_LOCK:
        if _UNI is None:
            try:
                with open(UNIVERSAL) as f:
                    _UNI = json.load(f)
            except (OSError, ValueError):
                _UNI = {}
        return _UNI


def universal_ready():
    return _UNI is not None


def preload_universal(app, then=None):
    """Parse the DB in the background; `then` runs on the UI thread when it is ready."""
    def work():
        load_universal()
        if then and app:
            app.call_soon(then)
    threading.Thread(target=work, daemon=True).start()


_LIB_INDEX = None


def lib_index():
    global _LIB_INDEX
    if _LIB_INDEX is None:
        try:
            with open(os.path.join(SHARE, "ir", "library.json")) as f:
                _LIB_INDEX = json.load(f)
        except (OSError, ValueError):
            _LIB_INDEX = {}
    return _LIB_INDEX


def load_macros():
    try:
        with open(MACROS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_macros(m):
    os.makedirs(HOME_IR, exist_ok=True)
    with open(MACROS, "w") as f:
        json.dump(m, f, indent=1)


class Sender:
    """Sends IR in a worker thread so the UI never stalls; one job at a time."""

    def __init__(self, app):
        self.app, self.busy, self.err = app, False, None

    def send(self, sig, label="", repeats=1, quiet=False):
        if self.busy:
            return False
        self.busy = True

        def run():
            try:
                irlib.send(sig, repeats=repeats)
                if not quiet:
                    self.app.call_soon(lambda: self.app.toast(f"Sent {label}" if label else "Sent"))
            except irlib.IrError as e:
                msg = str(e)
                self.app.call_soon(lambda: self.app.toast(msg, 3))
            finally:
                self.busy = False
                self.app.wake()
        threading.Thread(target=run, daemon=True).start()
        return True


RECORDING = {"name": None, "steps": [], "last": None}


def record_step(remote, button):
    if RECORDING["name"] is None:
        return
    now = time.time()
    delay = 0.0 if RECORDING["last"] is None else round(min(now - RECORDING["last"], 30), 1)
    RECORDING["steps"].append({"remote": remote, "button": button, "delay": delay})
    RECORDING["last"] = now


# ------------------------------------------------------------------------------- home
class IrHome(ui.Menu):
    def __init__(self):
        super().__init__("IR", [], icon="ir")
        self.hints = (("⏎", "Open"), ("Esc", "Exit"))

    def on_show(self):
        if universal_ready():
            tvn = len(load_universal().get("tv", {}).get("power", []))
        else:                          # fill in the count once the DB is parsed, without waiting
            tvn = 0
            preload_universal(self.app, self._universal_loaded)
        nrem = len(list_remotes())
        nlib = self._lib_count()
        rec = RECORDING["name"]
        items = []
        if rec:
            items.append(ui.MenuItem(f"Stop recording '{rec}'", self.stop_recording, "cross",
                                     sub=f"{len(RECORDING['steps'])} steps so far"))
        items += [
            ui.MenuItem("TV Off", lambda: self.app.push(Sweep("tv", "power", "TV Off")), "power",
                        sub=(f"Universal power sweep · {tvn} codes" if tvn else
                             "Universal power sweep" if not universal_ready() else "Built-in codes")),
            ui.MenuItem("Universal remote", self.universal, "tv", sub="TV, audio, projector, AC, fan, lights"),
            ui.MenuItem("My remotes", lambda: self.app.push(RemoteList()), "ir", sub=f"{nrem} in ~/IR"),
            ui.MenuItem("Learn a button", lambda: self.app.push(Learn()), "learn", sub="Copy any remote"),
            ui.MenuItem("Sniffer", lambda: self.app.push(Sniffer()), "eye", sub="See every IR signal around you"),
            ui.MenuItem("Library", lambda: self.app.push(Library(LIB, "Library")), "library",
                        sub=f"{nlib} remotes, Flipper-IRDB" if nlib else "Not installed"),
            ui.MenuItem("Macros", lambda: self.app.push(Macros()), "macro", sub="One key, many buttons"),
            ui.MenuItem("IR status & help", lambda: self.app.push(Status()), "question"),
        ]
        self.set_items(items)

    def _universal_loaded(self):
        if self.app and self.app.stack and self.app.stack[-1] is self:
            self.on_show()

    def _lib_count(self):
        return lib_index().get("remotes", 0)

    def universal(self):
        uni = load_universal()
        items = []
        for key, label, g in CATS:
            if key in uni or key == "tv":
                nb = len(uni.get(key, {}))
                items.append(ui.MenuItem(label, (lambda k=key, l=label: self.app.push(UniversalRemote(k, l))), g,
                                         sub=plural(nb, "button")))
        self.app.push(ui.Menu("Universal", items, icon="tv"))

    def stop_recording(self):
        name, steps = RECORDING["name"], RECORDING["steps"]
        RECORDING.update(name=None, steps=[], last=None)
        if steps:
            m = load_macros()
            m[name] = steps
            save_macros(m)
            self.app.toast(f"Macro '{name}' saved ({len(steps)} steps)")
        else:
            self.app.toast("Nothing recorded")
        self.on_show()


# ------------------------------------------------------------------------------- sweep
BUILTIN_POWER = [
    {"type": "parsed", "protocol": "NEC", "address": 0x04, "command": 0x08},
    {"type": "parsed", "protocol": "Samsung32", "address": 0x07, "command": 0x02},
    {"type": "parsed", "protocol": "SIRC", "address": 0x01, "command": 0x15},
    {"type": "parsed", "protocol": "RC5", "address": 0x00, "command": 0x0C},
    {"type": "parsed", "protocol": "RC6", "address": 0x00, "command": 0x0C},
    {"type": "parsed", "protocol": "NEC", "address": 0x40, "command": 0x12},
]


class Sweep(ui.Screen):
    """Send every known code for one button until the device reacts."""
    hints = (("⏎", "It worked!"), ("Space", "Pause"), ("←→", "Step"), ("Esc", "Stop"))

    def __init__(self, cat, button, title=None):
        super().__init__()
        self.cat, self.button = cat, button
        label, self.glyph = BUTTON_INFO.get(button, (button, "send"))
        self.title = title or f"{dict((k, l) for k, l, _ in CATS).get(cat, cat)} · {label}"
        self.icon = "power" if button == "power" else "tv"
        self.codes = self._codes() if universal_ready() else []   # else: loaded by the worker
        self.i, self.paused, self.done, self.stop = 0, False, False, threading.Event()
        self.tick = 0.12
        self.err = None

    def on_show(self):
        if not hasattr(self, "thread"):
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def on_hide(self):
        if self.app and self not in self.app.stack:
            self.stop.set()

    def _codes(self):
        codes = load_universal().get(self.cat, {}).get(self.button, [])
        return [c[1] for c in codes] or (BUILTIN_POWER if self.button == "power" else [])

    def _run(self):
        if not self.codes:
            self.codes = self._codes()
        while not self.stop.is_set() and self.i < len(self.codes):
            if self.paused:
                time.sleep(0.05)
                continue
            sig = self.codes[self.i]
            try:
                irlib.send(sig)
            except irlib.UnsupportedProtocol:
                self.i += 1
                continue
            except irlib.IrError as e:
                self.err = str(e)
                break
            except Exception as e:
                self.err = f"skip: {e}"
            time.sleep(0.16 if not str(sig.get("protocol", "")).upper().startswith("SIRC") else 0.06)
            if not self.paused:
                self.i += 1
            if self.app:
                self.app.wake()
        self.done = True
        if self.app:
            self.app.wake()

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.stop.set()
            self.app.pop(self)
        elif k.is_("space"):
            self.paused = not self.paused
        elif k.is_("left") and self.paused:
            self.i = max(0, self.i - 1); self._send_current()
        elif k.is_("right") and self.paused:
            self.i = min(len(self.codes) - 1, self.i + 1); self._send_current()
        elif k.is_("enter"):
            self.paused = True
            idx = max(0, self.i - (0 if self.done else 1))
            self.app.push(SaveFound(self.codes[idx] if self.codes else None, self.button, self.cat, self))

    def _send_current(self):
        try:
            irlib.send(self.codes[self.i])
        except Exception as e:
            self.app.toast(str(e))

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        n = len(self.codes)
        cx = 58
        sending = not self.paused and not self.done and not (self.err and not self.err.startswith("skip"))
        self.animating = sending
        if sending:                                   # IR "pulses" ripple out from the icon
            cy = ui.HEADER + 46
            for k in (0.0, 0.5):
                ph = ((time.monotonic() / 1.1) + k) % 1.0
                r = int(30 + ph * 22)
                col = T.lerp(T.ACCENT if k == 0 else T.lerp(T.ACCENT, T.BG, 0.4), T.BG, ph ** 0.8)
                c.d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=2)
        c.icon(self.glyph, cx - 30, ui.HEADER + 16, 60, glow=not self.paused and not self.done)
        x = 112
        if self.err and not self.err.startswith("skip"):
            c.wrap((x, ui.HEADER + 18), self.err, ui.W - x - 10, "medium", 12, T.RED)
        else:
            state = ("Done" if self.done else "Loading codes…" if not n else
                     "Paused" if self.paused else "Sending…")
            c.text((x, ui.HEADER + 12), state, "bold", 16, T.TEXT)
            c.text((x, ui.HEADER + 34), f"Code {min(self.i + 1, n)} of {n}", "regular", 11, T.DIM)
            if n and self.i < n:
                c.text((x, ui.HEADER + 50), irlib.describe(self.codes[min(self.i, n - 1)]), "mono", 10, T.ACCENT)
            left = max(0, n - self.i) * 0.2
            if not self.done:
                c.text((x, ui.HEADER + 66), f"about {int(left)} s left", "regular", 10, T.FAINT)
        # progress bar
        y = ui.H - ui.FOOTER - 22
        c.rect((10, y, ui.W - 10, y + 6), 3, fill=T.PANEL2)
        if n:
            w = int((ui.W - 20) * min(self.i, n) / n)
            if w > 6:
                c.rect((10, y, 10 + w, y + 6), 3, fill=T.ACCENT)
        c.text((ui.W // 2, y - 9), "Aim the top of the device at it. Enter when it reacts.", "regular", 9, T.DIM, "mm")
        c.footer(self.hints)


class SaveFound(ui.Menu):
    def __init__(self, sig, button, cat, sweep):
        self.sig, self.button, self.cat, self.sweep = sig, button, cat, sweep
        label = BUTTON_INFO.get(button, (button,))[0]
        items = [
            ui.MenuItem("Save to a remote", self.save, "plus", sub=f"as '{label}'"),
            ui.MenuItem("Keep going", lambda: (self.app.pop(self), setattr(sweep, "paused", False)), "play"),
            ui.MenuItem("Done", lambda: (self.app.pop(self), sweep.stop.set(), self.app.pop(sweep)), "check"),
        ]
        super().__init__("Found it", items, icon="check")

    def save(self):
        if not self.sig:
            return
        name = {"power": "Power", "vol_up": "Vol_up", "vol_dn": "Vol_dn", "mute": "Mute", "ch_next": "Ch_next",
                "ch_prev": "Ch_prev"}.get(self.button, self.button.capitalize())
        sig = dict(self.sig, name=name)
        default = dict((k, l) for k, l, _ in CATS).get(self.cat, "Remote").split(" /")[0]

        def saved(remote):
            self.app.pop(self)
            self.sweep.stop.set()
            self.app.pop(self.sweep)
        self.app.push(PickRemote(sig, default_new=f"My {default}", on_saved=saved))


# ------------------------------------------------------------------------------- universal remote
class UniversalRemote(ui.Screen):
    hints = (("⏎", "Try all codes"), ("Esc", "Back"))

    def __init__(self, cat, label):
        super().__init__()
        self.cat, self.title, self.icon = cat, label, dict((k, g) for k, _, g in CATS).get(cat, "tv")
        uni = load_universal().get(cat, {})
        self.buttons = [b for b in BUTTON_ORDER if b in uni and len(uni[b]) >= 1] or ["power"]
        self.counts = {b: len(uni.get(b, [])) for b in self.buttons}
        self.sel = 0

    def on_key(self, k):
        cols = 4
        n = len(self.buttons)
        if k.is_("left"):
            self.sel = (self.sel - 1) % n
        elif k.is_("right"):
            self.sel = (self.sel + 1) % n
        elif k.is_("up"):
            self.sel = (self.sel - cols) % n
        elif k.is_("down"):
            self.sel = (self.sel + cols) % n
        elif k.is_("enter", "space"):
            self.app.push(Sweep(self.cat, self.buttons[self.sel]))
        elif k.is_("esc", "backspace"):
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        draw_grid(c, [(BUTTON_INFO[b][0], BUTTON_INFO[b][1], f"{self.counts.get(b, 0)}") for b in self.buttons],
                  self.sel)
        c.footer(self.hints)


def draw_grid(c, tiles, sel, flash=None, cols=4):
    """tiles: [(label, glyph or None, small note)]"""
    top = ui.HEADER + 4
    area_h = ui.H - ui.FOOTER - top - 2
    rows_vis = 3
    th = area_h // rows_vis
    tw = (ui.W - 8) // cols
    row_sel = sel // cols
    first_row = max(0, min(row_sel - 1, (len(tiles) - 1) // cols - rows_vis + 1))
    for i, (label, g, note) in enumerate(tiles):
        r, col = divmod(i, cols)
        if r < first_row or r >= first_row + rows_vis:
            continue
        x0 = 4 + col * tw
        y0 = top + (r - first_row) * th
        box = (x0 + 2, y0 + 2, x0 + tw - 2, y0 + th - 2)
        on = i == sel
        if on:                                    # selected key: white; a send flashes it grey
            c.tile(box, 8, (170, 170, 176) if flash == i else T.SEL, T.SEL)
        else:
            c.tile(box, 8, (18, 18, 20), (40, 40, 44))
        cx = (box[0] + box[2]) // 2
        if g:
            c.icon(g, cx - 8, box[1] + 5, 16, color=T.SEL_TEXT if on else (176, 176, 182))
            ty = box[1] + 27
        else:
            ty = box[1] + (box[3] - box[1]) // 2 - 1
        f = T.font("medium", 10)
        c.text((cx, ty), T.ellipsize(f, label, tw - 10), "semibold" if on else "medium", 10 if g else 12,
               T.SEL_TEXT if on else (206, 206, 212), "mm")
        if note and i == sel and g:
            pass
    total_rows = (len(tiles) + cols - 1) // cols
    if total_rows > rows_vis:
        track = area_h - 4
        th2 = max(10, track * rows_vis // total_rows)
        ty = top + 2 + (track - th2) * first_row // max(1, total_rows - rows_vis)
        c.rect((ui.W - 3, ty, ui.W - 1, ty + th2), 1, fill=(150, 150, 156))


# ------------------------------------------------------------------------------- remotes
class RemoteList(ui.Menu):
    def __init__(self):
        super().__init__("My remotes", [], icon="ir", empty="No remotes yet: learn or add one")
        self.hints = (("⏎", "Open"), ("N", "New"), ("D", "Delete"), ("Esc", "Back"))

    def on_show(self):
        items = []
        for f in list_remotes():
            try:
                n = len(irlib.load_ir(os.path.join(HOME_IR, f)))
            except Exception:
                n = 0
            items.append(ui.MenuItem(f[:-3], (lambda f=f: self.app.push(Remote(os.path.join(HOME_IR, f)))),
                                     "ir", sub=plural(n, "button"), data=f))
        items.append(ui.MenuItem("New remote…", self.new, "plus", sub="Then learn its buttons"))
        self.set_items(items)

    def new(self):
        def made(name):
            p = remote_path(safe_name(name))
            if not os.path.exists(p):
                irlib.save_ir(p, [])
            self.app.push(Remote(p))
        self.app.push(ui.TextInput("New remote", "Name", "", made, icon="ir", help="e.g. Living room TV"))

    def extra_key(self, k):
        it = self.items[self.sel] if self.items else None
        if k.char in ("n", "N"):
            self.new(); return True
        if k.char in ("d", "D") and it and it.data:
            def rm():
                try:
                    os.remove(os.path.join(HOME_IR, it.data))
                except OSError:
                    pass
                self.on_show()
            self.app.push(ui.Confirm("Delete remote", f"Delete {it.label}?", rm, yes="Delete", icon="trash",
                                     danger=True))
            return True
        return False


class Remote(ui.Screen):
    def __init__(self, path, readonly=False):
        super().__init__()
        self.path, self.readonly = path, readonly
        self.title = os.path.basename(path)[:-3]
        self.icon = "ir"
        self.sel, self.flash, self.flash_until = 0, None, 0
        self.tick = None
        self.reload()

    @property
    def hints(self):
        if self.readonly:
            return (("⏎", "Send"), ("S", "Save copy"), ("Esc", "Back"))
        return (("⏎", "Send"), ("L", "Learn"), ("R", "Rename"), ("D", "Del"), ("Esc", "Back"))

    def reload(self):
        try:
            self.sigs = irlib.load_ir(self.path)
        except Exception as e:
            self.sigs = []
            if self.app:
                self.app.toast(str(e))
        self.sel = min(self.sel, max(0, len(self.sigs) - 1))
        self.invalidate()

    def on_show(self):
        if not hasattr(self, "sender"):
            self.sender = Sender(self.app)
        if not self.readonly:
            self.reload()

    def send(self, i):
        if not (0 <= i < len(self.sigs)):
            return
        s = self.sigs[i]
        if self.sender.send(s, s["name"], quiet=True):
            self.flash, self.flash_until, self.tick = i, time.time() + 0.25, 0.05
            record_step(self.title, s["name"])

    def on_key(self, k):
        n = len(self.sigs)
        cols = 4
        if k.is_("esc", "backspace"):
            self.app.pop(self)
            return
        if n:
            if k.is_("left"):
                self.sel = (self.sel - 1) % n; return
            if k.is_("right"):
                self.sel = (self.sel + 1) % n; return
            if k.is_("up"):
                self.sel = (self.sel - cols) % n; return
            if k.is_("down"):
                self.sel = (self.sel + cols) % n; return
            if k.is_("enter", "space"):
                self.send(self.sel); return
        ch = k.char
        if not ch:
            return
        # a button named exactly like the key (digits on TV remotes)
        for i, s in enumerate(self.sigs):
            if s["name"].lower() == ch.lower() and not ch.isalpha():
                self.sel = i
                self.send(i)
                return
        if self.readonly:
            if ch in "sS":
                self.save_copy()
            return
        if ch in "lL":
            self.app.push(Learn(target=self.path))
        elif ch in "dD" and n:
            name = self.sigs[self.sel]["name"]

            def rm():
                self.sigs.pop(self.sel)
                irlib.save_ir(self.path, self.sigs)
                self.reload()
            self.app.push(ui.Confirm("Delete button", f"Delete '{name}'?", rm, yes="Delete", icon="trash", danger=True))
        elif ch in "rR" and n:
            def ren(v):
                if v.strip():
                    self.sigs[self.sel]["name"] = v.strip().replace(" ", "_")
                    irlib.save_ir(self.path, self.sigs)
                    self.reload()
            self.app.push(ui.TextInput("Rename", "Button name", self.sigs[self.sel]["name"], ren, icon="edit"))

    def save_copy(self):
        dst = remote_path(safe_name(self.title))
        irlib.save_ir(dst, self.sigs)
        self.app.toast(f"Saved to My remotes as {os.path.basename(dst)[:-3]}")

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon, right=plural(len(self.sigs), "button"))
        if self.flash is not None and time.time() > self.flash_until:
            self.flash, self.tick = None, None
        if not self.sigs:
            c.text((ui.W // 2, 70), "No buttons yet", "medium", 13, T.TEXT, "mm")
            c.text((ui.W // 2, 92), "Press L to learn one from your remote", "regular", 11, T.DIM, "mm")
        else:
            tiles = [(s["name"].replace("_", " "), glyph_for(s["name"]), None) for s in self.sigs]
            draw_grid(c, tiles, self.sel, self.flash)
            # selected signal info line
        c.footer(self.hints)


class PickRemote(ui.Menu):
    """Choose (or create) the remote a signal is saved into, then its button name."""

    def __init__(self, sig, default_new="My remote", on_saved=None, ask_name=False):
        self.sig, self.default_new, self.on_saved, self.ask_name = sig, default_new, on_saved, ask_name
        items = [ui.MenuItem(f[:-3], (lambda f=f: self.pick(os.path.join(HOME_IR, f))), "ir") for f in list_remotes()]
        items.insert(0, ui.MenuItem("New remote…", self.new, "plus"))
        super().__init__("Save to…", items, icon="plus")

    def new(self):
        self.app.push(ui.TextInput("New remote", "Name", self.default_new,
                                   lambda v: self.pick(remote_path(safe_name(v))), icon="ir"))

    def pick(self, path):
        if self.ask_name or not self.sig.get("name"):
            self.app.push(NamePicker(lambda name: self._save(path, name)))
        else:
            self._save(path, self.sig["name"])

    def _save(self, path, name):
        sigs = irlib.load_ir(path) if os.path.exists(path) else []
        s = dict(self.sig, name=name)
        s.pop("repeat", None)
        sigs = [x for x in sigs if x["name"] != name] + [s]
        irlib.save_ir(path, sigs)
        self.app.pop(self)
        self.app.toast(f"Saved '{name}' to {os.path.basename(path)[:-3]}")
        if self.on_saved:
            self.on_saved(path)


class NamePicker(ui.Menu):
    def __init__(self, on_name):
        self.on_name = on_name
        items = [ui.MenuItem("Type a name…", self.custom, "edit")]
        items += [ui.MenuItem(n.replace("_", " "), (lambda n=n: self.done(n)), glyph_for(n)) for n in SUGGESTED]
        super().__init__("Button name", items, icon="edit")

    def custom(self):
        self.app.push(ui.TextInput("Button name", "Name", "", lambda v: v.strip() and self.done(v.strip().replace(" ", "_")),
                                   icon="edit"))

    def done(self, n):
        self.app.pop(self)
        self.on_name(n)


# ------------------------------------------------------------------------------- learn / sniff
class RxScreen(ui.Screen):
    def __init__(self):
        super().__init__()
        self.rx, self.rx_err = None, None
        self.tick = 0.1

    def on_show(self):
        if not self.rx and not self.rx_err:
            try:
                self.rx = irlib.Receiver()
            except irlib.IrError as e:
                self.rx_err = str(e)

    def on_hide(self):
        if self.app and self not in self.app.stack and self.rx:
            self.rx.close()
            self.rx = None

    def fds(self):
        return [self.rx.fd] if self.rx else []

    def on_fd(self, fd):
        for d in self.rx.read():
            self.got(d)

    def draw(self, c):
        if self.rx:
            for d in self.rx.poll_timeout():
                self.got(d)

    def got(self, d):
        pass


def wave_plot(c, d, box):
    x0, y0, x1, y1 = box
    total = sum(d[:120]) or 1
    scale = (x1 - x0) / total
    x = x0
    hi, lo = y0 + 2, y1 - 2
    level = 1
    pts = [(x0, lo)]
    for v in d[:120]:
        y = hi if level else lo
        pts += [(x, y), (x + v * scale, y)]
        x += v * scale
        level ^= 1
    pts.append((x, lo))
    c.d.line(pts, fill=T.ACCENT, width=1)


class Learn(RxScreen):
    title, icon = "Learn", "learn"

    def __init__(self, target=None):
        super().__init__()
        self.target, self.sig, self.raw = target, None, None
        self.started = time.time()

    @property
    def hints(self):
        if self.sig:
            return (("⏎", "Save"), ("T", "Test"), ("Space", "Again"), ("Esc", "Back"))
        return (("Esc", "Back"),)

    def got(self, d):
        if self.sig:
            return
        dec = irlib.decode(d)
        if dec and dec.get("repeat"):
            return
        self.raw = d
        self.sig = dec or {"type": "raw", "frequency": 38000, "duty_cycle": 0.33, "data": d}
        self.invalidate()

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.pop(self)
        elif self.sig and k.is_("space"):
            self.sig = None
        elif self.sig and k.char in ("t", "T"):
            try:
                irlib.send(self.sig)
                self.app.toast("Sent")
            except irlib.IrError as e:
                self.app.toast(str(e))
        elif self.sig and k.is_("enter"):
            sig = dict(self.sig)
            if self.target:
                def named(n):
                    sigs = irlib.load_ir(self.target)
                    sigs = [x for x in sigs if x["name"] != n] + [dict(sig, name=n)]
                    irlib.save_ir(self.target, sigs)
                    self.app.toast(f"Saved '{n}'")
                    self.sig = None
                self.app.push(NamePicker(named))
            else:
                self.app.push(PickRemote(sig, ask_name=True, on_saved=lambda p: setattr(self, "sig", None)))

    def draw(self, c):
        super().draw(c)
        c.background()
        c.header("Learn" + (f" → {os.path.basename(self.target)[:-3]}" if self.target else ""), self.icon)
        if self.rx_err:
            c.wrap((14, 40), self.rx_err, ui.W - 28, "medium", 12, T.RED)
        elif not self.sig:
            t = time.time() - self.started
            for i in range(3):
                r = 10 + ((t * 30 + i * 14) % 42)
                a = max(0.0, 1 - r / 52)
                col = T.lerp(T.BG, T.ACCENT, a)
                c.d.arc([ui.W // 2 - r, 70 - r, ui.W // 2 + r, 70 + r], 200, 340, fill=col, width=2)
            c.icon("ir", ui.W // 2 - 14, 64, 28, glow=True)
            c.text((ui.W // 2, 112), "Point your remote at the top edge", "medium", 12, T.TEXT, "mm")
            c.text((ui.W // 2, 128), "and press the button to copy", "regular", 11, T.DIM, "mm")
        else:
            s = self.sig
            ok = s.get("type") == "parsed"
            c.icon("check" if ok else "wave", 14, ui.HEADER + 10, 22, glow=True)
            c.text((44, ui.HEADER + 9), s.get("protocol", "Raw signal") if ok else "Raw signal", "bold", 15)
            c.text((44, ui.HEADER + 28), irlib.describe(s), "mono", 10, T.ACCENT)
            wave_plot(c, self.raw or [], (14, ui.HEADER + 50, ui.W - 14, ui.HEADER + 82))
            c.text((14, ui.HEADER + 92), f"{len(self.raw or [])} edges · {sum(self.raw or [0]) / 1000:.1f} ms",
                   "regular", 10, T.DIM)
        c.footer(self.hints)


class Sniffer(RxScreen):
    title, icon = "Sniffer", "eye"
    hints = (("⏎", "Use"), ("C", "Clear"), ("Esc", "Back"))

    def __init__(self):
        super().__init__()
        self.log, self.sel = [], 0
        self.started = time.time()
        self.last_rx = 0

    def got(self, d):
        dec = irlib.decode(d)
        now = time.time()
        self.last_rx = now
        if dec and dec.get("repeat"):
            if self.log:
                self.log[0]["reps"] += 1
            self.invalidate()
            return
        sig = dec or {"type": "raw", "frequency": 38000, "duty_cycle": 0.33, "data": d}
        key = irlib.signal_key(sig)
        if self.log and self.log[0]["key"] == key and now - self.log[0]["t"] < 1.0:
            self.log[0]["reps"] += 1
            self.log[0]["t"] = now
        else:
            self.log.insert(0, {"sig": sig, "raw": d, "t": now, "reps": 1, "key": key})
            self.log = self.log[:60]
            self.sel = 0
        self.invalidate()

    def on_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.pop(self)
        elif k.is_("up"):
            self.sel = max(0, self.sel - 1)
        elif k.is_("down"):
            self.sel = min(len(self.log) - 1, self.sel + 1)
        elif k.char in ("c", "C"):
            self.log, self.sel = [], 0
        elif k.is_("enter") and self.log:
            e = self.log[self.sel]
            items = [
                ui.MenuItem("Send it again", lambda: self._replay(e["sig"]), "send"),
                ui.MenuItem("Save to a remote", lambda: (self.app.pop(), self.app.push(PickRemote(dict(e["sig"]), ask_name=True))), "plus"),
                ui.MenuItem("Show timings", lambda: (self.app.pop(), self.app.push(ui.Message(
                    "Timings", " ".join(str(x) for x in e["raw"][:400]), "wave", mono=True))), "wave"),
            ]
            self.app.push(ui.Menu("Signal", items, icon="eye"))

    def _replay(self, sig):
        try:
            irlib.send(sig)
            self.app.toast("Sent")
        except irlib.IrError as ex:
            self.app.toast(str(ex))

    def draw(self, c):
        super().draw(c)
        c.background()
        live = time.time() - self.last_rx < 0.3
        c.header("Sniffer", self.icon, right=("● RX" if live else f"{len(self.log)} signals"))
        if self.rx_err:
            c.wrap((14, 40), self.rx_err, ui.W - 28, "medium", 12, T.RED)
        elif not self.log:
            c.icon("eye", ui.W // 2 - 14, 52, 28, glow=True)
            c.text((ui.W // 2, 100), "Listening for any IR remote…", "medium", 12, T.TEXT, "mm")
        else:
            y = ui.HEADER + 3
            for i, e in enumerate(self.log[:5]):
                on = i == self.sel
                if on:
                    c.img.paste(T.SEL, (6, y, ui.W - 6, y + 23), T.rrect_mask(ui.W - 12, 23, 7))
                s = e["sig"]
                ago = int(time.time() - e["t"])
                c.text((14, y + 3), irlib.describe(s), "mono", 10, T.SEL_TEXT if on else (206, 206, 212))
                c.text((14, y + 14), f"{ago}s ago" + (f" · ×{e['reps']}" if e["reps"] > 1 else ""),
                       "regular", 8, T.SEL_DIM if on else T.DIM)
                y += 25
        c.footer(self.hints)


# ------------------------------------------------------------------------------- library
class Library(ui.Menu):
    def __init__(self, path, title):
        self.path = path
        super().__init__(title, [], icon="library", empty="Library not installed")
        self.hints = (("⏎", "Open"), ("Esc", "Back"))

    def on_show(self):
        if self.items:
            return
        items = []
        try:
            entries = sorted(os.listdir(self.path), key=lambda s: (s.startswith("_"), s.lower()))
        except OSError:
            entries = []
        for e in entries:
            p = os.path.join(self.path, e)
            label = e.replace("_", " ").strip()
            if e == "_Converted_":
                label = "More (converted databases)"
            if os.path.isdir(p):
                n = lib_index().get("entries", {}).get(os.path.relpath(p, LIB), "")
                items.append(ui.MenuItem(label, (lambda p=p, l=label: self.app.push(Library(p, l))), "folder",
                                         right=str(n)))
            elif e.lower().endswith(".ir"):
                items.append(ui.MenuItem(label[:-3], (lambda p=p: self.app.push(Remote(p, readonly=True))), "ir"))
        self.set_items(items)


# ------------------------------------------------------------------------------- macros
class Macros(ui.Menu):
    def __init__(self):
        super().__init__("Macros", [], icon="macro", empty="No macros yet")
        self.hints = (("⏎", "Run"), ("N", "New"), ("D", "Delete"), ("Esc", "Back"))

    def on_show(self):
        m = load_macros()
        items = [ui.MenuItem(name, (lambda name=name: self.run(name)), "macro",
                             sub=" → ".join(s["button"] for s in steps[:5]), data=name) for name, steps in m.items()]
        items.append(ui.MenuItem("Record a new macro…", self.new, "plus",
                                 sub="Then press buttons in any remote"))
        self.set_items(items)

    def new(self):
        def start(name):
            if not name.strip():
                return
            RECORDING.update(name=name.strip(), steps=[], last=None)
            self.app.toast("Recording: press buttons in your remotes")
            self.app.pop(self)                   # back to IR home, which shows "Stop recording"
        self.app.push(ui.TextInput("New macro", "Name", "", start, icon="macro",
                                   help="Open your remotes and press buttons; the pauses are recorded too. "
                                        "Stop it from the IR home screen."))

    def run(self, name):
        steps = load_macros().get(name, [])
        self.app.push(MacroRun(name, steps))

    def extra_key(self, k):
        it = self.items[self.sel] if self.items else None
        if k.char in ("n", "N"):
            self.new(); return True
        if k.char in ("d", "D") and it and it.data:
            def rm():
                m = load_macros(); m.pop(it.data, None); save_macros(m); self.on_show()
            self.app.push(ui.Confirm("Delete macro", f"Delete '{it.data}'?", rm, yes="Delete", icon="trash", danger=True))
            return True
        return False


def run_macro_steps(steps, progress=None, stop=None):
    for i, st in enumerate(steps):
        if stop and stop.is_set():
            return
        time.sleep(min(float(st.get("delay", 0)), 30))
        p = remote_path(st["remote"])
        sig = next((s for s in irlib.load_ir(p) if s["name"] == st["button"]), None)
        if sig is None:
            raise irlib.IrError(f"{st['remote']}: no button {st['button']}")
        irlib.send(sig)
        if progress:
            progress(i + 1)


class MacroRun(ui.Screen):
    hints = (("Esc", "Stop"),)

    def __init__(self, name, steps):
        super().__init__()
        self.title, self.icon, self.steps = name, "macro", steps
        self.n, self.err, self.done, self.stop = 0, None, False, threading.Event()
        self.tick = 0.1

    def on_show(self):
        if hasattr(self, "t"):
            return

        def go():
            try:
                run_macro_steps(self.steps, lambda n: setattr(self, "n", n), self.stop)
            except Exception as e:
                self.err = str(e)
            self.done = True
            if self.app:
                self.app.wake()
        self.t = threading.Thread(target=go, daemon=True)
        self.t.start()

    def on_key(self, k):
        if k.is_("esc", "backspace", "enter"):
            self.stop.set()
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        c.icon("macro", 20, 46, 40, glow=not self.done)
        state = self.err or ("Done" if self.done else "Running…")
        c.text((76, 50), state, "bold", 15, T.RED if self.err else T.TEXT)
        c.text((76, 72), f"Step {self.n} of {len(self.steps)}", "regular", 11, T.DIM)
        if self.n < len(self.steps):
            st = self.steps[self.n]
            c.text((76, 88), f"next: {st['remote']} · {st['button']}", "regular", 10, T.FAINT)
        c.footer(self.hints)


# ------------------------------------------------------------------------------- status
class Status(ui.Screen):
    title, icon = "IR status", "question"
    hints = (("Esc", "Back"),)

    def on_key(self, k):
        if k.is_("esc", "backspace", "enter"):
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        tx, rx = irlib.find_tx(), irlib.find_rx()
        y = ui.HEADER + 8
        for label, dev in (("Transmitter", tx), ("Receiver", rx)):
            c.rect((14, y + 4, 22, y + 12), 4, fill=T.GREEN if dev else T.RED)
            c.text((30, y), f"{label}: {dev or 'not found'}", "medium", 12)
            y += 18
        y += 4
        c.wrap((14, y), "Remotes live in ~/IR as Flipper Zero .ir files: copy yours in or share them back. "
               "From SSH: wave-app ir send <remote> <button>, wave-app ir macro <name>, wave-app ir tvoff.",
               ui.W - 28, "regular", 10, T.DIM, 13, 6)
        c.footer(self.hints)


# ------------------------------------------------------------------------------- command line
def cli(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    try:
        if cmd == "list":
            for f in list_remotes():
                sigs = irlib.load_ir(os.path.join(HOME_IR, f))
                print(f"{f[:-3]}: " + ", ".join(s["name"] for s in sigs))
            for name in load_macros():
                print(f"macro {name}")
        elif cmd == "send":
            remote, button = argv[1], argv[2]
            sigs = irlib.load_ir(remote if os.path.exists(remote) else remote_path(remote))
            sig = next((s for s in sigs if s["name"].lower() == button.lower()), None)
            if not sig:
                print(f"no button {button}; have: " + ", ".join(s["name"] for s in sigs))
                return 1
            irlib.send(sig, repeats=int(argv[3]) if len(argv) > 3 else 1)
        elif cmd == "macro":
            run_macro_steps(load_macros()[argv[1]])
        elif cmd == "tvoff":
            codes = [c[1] for c in load_universal().get("tv", {}).get("power", [])] or BUILTIN_POWER
            for i, s in enumerate(codes):
                irlib.send(s)
                time.sleep(0.16)
                print(f"\r{i + 1}/{len(codes)}", end="", flush=True)
            print()
        elif cmd == "learn":
            rx = irlib.Receiver()
            print("Press a remote button…")
            while True:
                import select
                select.select([rx.fd], [], [], 0.2)
                for d in rx.read() + rx.poll_timeout():
                    dec = irlib.decode(d)
                    if dec and dec.get("repeat"):
                        continue
                    s = dec or {"type": "raw", "frequency": 38000, "duty_cycle": 0.33, "data": d}
                    print(irlib.describe(s))
                    print(irlib.format_ir([dict(s, name="Learned")]).split("\n", 2)[2])
                    return 0
        else:
            print(f"unknown command {cmd}")
            return 1
    except (irlib.IrError, KeyError, IndexError, OSError) as e:
        print(f"error: {e}")
        return 1
    return 0


def main():
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    ui.run_app(IrHome(), "IR")
