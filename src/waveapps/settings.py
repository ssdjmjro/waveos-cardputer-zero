"""WAVE Settings: Wi-Fi, Bluetooth, display, sound, battery, time, storage, security, software.

Everything in the WAVE look. It works on the system itself (NetworkManager, BlueZ, PipeWire,
systemd) and shares the launcher's own settings file, so M5's launcher, M5's Settings and this
app always agree. Changes that need root ask for your password once per visit.
"""
import glob, json, os, re, shutil, socket, subprocess, threading, time

from PIL import Image

from wavekit import root, sysinfo, ui
from wavekit import theme as T
from wavekit.display import W, H
from wavekit.ui import HEADER, FOOTER

LAUNCHER_CONFIG = os.path.expanduser("~/.config/cardputerzero/config.json")
BACKLIGHT = "/sys/class/backlight/backlight"
ENV_C = dict(os.environ, LC_ALL="C", LANG="C")


# ------------------------------------------------------------------ small helpers
def sh(args, timeout=15, input=None):
    """-> (rc, stdout+stderr); never raises"""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=input, env=ENV_C)
        return r.returncode, (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
    except FileNotFoundError:
        return 127, f"{args[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path, default=None):
    try:
        return int(read(path, ""))
    except ValueError:
        return default


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def bg(app, work, done):
    """work() in a thread, then done(result) on the UI thread"""
    def run():
        try:
            res = work()
        except Exception as e:          # a broken tool must not take the app down
            res = e
        app.call_soon(lambda: done(res))
    threading.Thread(target=run, daemon=True).start()


def launcher_config_get(key, default=None):
    try:
        with open(LAUNCHER_CONFIG) as f:
            return json.load(f).get(key, default)
    except (OSError, ValueError, AttributeError):
        return default


def launcher_config_set(key, value):
    """The launcher reads this file again when an app closes (WAVE's launcher reloads it)."""
    try:
        with open(LAUNCHER_CONFIG) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[key] = value
    os.makedirs(os.path.dirname(LAUNCHER_CONFIG), exist_ok=True)
    tmp = LAUNCHER_CONFIG + ".wave"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, LAUNCHER_CONFIG)
    try:                                # the rename too, in case the power is switched off
        fd = os.open(os.path.dirname(LAUNCHER_CONFIG), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def timezone():
    """from /etc/timezone or /etc/localtime: instant (timedatectl starts a service: ~1.5 s)"""
    tz = read("/etc/timezone")
    if tz:
        return tz
    try:
        link = os.readlink("/etc/localtime")
        return link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else "UTC"
    except OSError:
        return "UTC"


def pkg_versions(*pkgs):
    """{package: version} straight from dpkg's database (dpkg-query takes ~0.5 s a call)"""
    want, out, cur, ok = set(pkgs), {}, None, False
    try:
        with open("/var/lib/dpkg/status", errors="replace") as f:
            for line in f:
                if line.startswith("Package: "):
                    cur, ok = line[9:].strip(), False
                elif cur in want and line.startswith("Status: "):
                    ok = line.split()[-1] == "installed"
                elif cur in want and ok and line.startswith("Version: "):
                    out[cur] = line[9:].strip()
                    if len(out) == len(want):
                        break
    except OSError:
        pass
    return out


def parallel(**jobs):
    """run the jobs side by side (each waits on a tool, not the CPU); -> {name: result or None}"""
    res = {}

    def run(k, fn):
        try:
            res[k] = fn()
        except Exception:
            res[k] = None
    ts = [threading.Thread(target=run, args=kv, daemon=True) for kv in jobs.items()]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    return res


STATUS_CACHE = os.path.expanduser("~/.cache/waveos/settings-status.json")


def item(label, action=None, icon=None, sub=None, right=None, data=None):
    return ui.MenuItem(label, action, icon, sub=sub, right=right, data=data)


class InfoMenu(ui.Menu):
    """A list of facts; rows with an action open on Enter."""
    hints = (("Esc", "Back"),)

    def __init__(self, title, icon, build, refresh=None):
        super().__init__(title, [], icon=icon, empty="Loading…")
        self.build, self.tick = build, refresh
        self._last = 0

    def on_show(self):
        self.reload()

    def reload(self):
        bg(self.app, self.build, self._got)

    def _got(self, items):
        if isinstance(items, Exception):
            items = [item("Couldn't read this", None, "cross", sub=str(items))]
        self.set_items(items)
        self.hints = (("⏎", "Open"), ("Esc", "Back")) if any(i.action for i in items) else (("Esc", "Back"),)

    def draw(self, c):
        if self.tick and time.monotonic() - self._last > self.tick:
            self._last = time.monotonic()
            self.reload()
        super().draw(c)


# ------------------------------------------------------------------ value pages
class Slider(ui.Screen):
    """One value: a big number and a bar. Left/right change it (live), Enter or Esc closes."""
    hints = (("◀ ▶", "Change"), ("⏎", "Done"))

    def __init__(self, title, icon, value, lo, hi, step, fmt, on_change, on_done=None, caption=""):
        super().__init__()
        self.title, self.icon = title, icon
        self.value, self.lo, self.hi, self.step, self.fmt = value, lo, hi, step, fmt
        self.on_change, self.on_done, self.caption = on_change, on_done, caption
        self._shown, self._t = float(value), time.monotonic()
        self._pending, self._busy = None, False

    def on_key(self, k):
        old = self.value
        if k.is_("left", "down"):
            self.value = max(self.lo, self.value - self.step)
        elif k.is_("right", "up"):
            self.value = min(self.hi, self.value + self.step)
        elif k.is_("home"):
            self.value = self.lo
        elif k.is_("end"):
            self.value = self.hi
        elif k.char and k.char.isdigit() and not k.ctrl:     # 1..9 = 10..90 %, 0 = 100 %
            d = int(k.char) or 10
            self.value = max(self.lo, min(self.hi, self.lo + (self.hi - self.lo) * d // 10))
        elif k.is_("enter", "esc", "backspace", "space"):
            self.app.pop(self)
            if self.on_done:
                self.on_done(self.value)
            return
        if self.value != old:
            self._apply()

    def _apply(self):
        """Apply in a worker; while one runs, only the newest value waits (no backlog)."""
        self._pending = self.value
        if self._busy:
            return
        self._busy = True

        def work():
            while self._pending is not None:
                v, self._pending = self._pending, None
                try:
                    self.on_change(v)
                except Exception:
                    pass
            self._busy = False
        threading.Thread(target=work, daemon=True).start()

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        now = time.monotonic()
        dt, self._t = now - self._t, now
        self._shown += (self.value - self._shown) * min(1.0, dt * 14)
        self.animating = abs(self._shown - self.value) > 0.2
        span = max(1, self.hi - self.lo)
        c.text((W // 2, HEADER + 34), self.fmt(self.value), "light", 40, T.TEXT, "mm")
        x0, x1, y = 24, W - 24, HEADER + 70
        c.rect((x0, y, x1, y + 8), 4, fill=(36, 36, 40))
        fx = x0 + int((x1 - x0) * (self._shown - self.lo) / span)
        if fx > x0 + 4:
            c.rect((x0, y, fx, y + 8), 4, fill=T.SEL)
        c.d.ellipse([fx - 7, y - 3, fx + 7, y + 11], fill=T.SEL, outline=(0, 0, 0), width=2)
        if self.caption:
            c.text((W // 2, y + 26), self.caption, "regular", 10, T.DIM, "mm")
        c.footer(self.hints)


class Choice(ui.Menu):
    """Pick one of a few options; the current one carries a check mark."""
    def __init__(self, title, icon, options, current, on_pick, subs=None):
        super().__init__(title, [], icon=icon)
        self.on_pick = on_pick
        items = []
        for i, (value, label) in enumerate(options):
            items.append(item(label, (lambda v=value: self._pick(v)), None,
                              sub=(subs or {}).get(value), right="✓" if value == current else None))
            if value == current:
                self.sel = i
        self.items = items
        self.hints = (("⏎", "Choose"), ("Esc", "Back"))

    def _pick(self, v):
        self.app.pop(self)
        self.on_pick(v)


class DateTimeEditor(ui.Screen):
    """Year-month-day hour:minute; left/right picks a field, up/down changes it."""
    hints = (("◀ ▶", "Field"), ("▲ ▼", "Change"), ("⏎", "Set"), ("Esc", "Cancel"))
    FIELDS = ("year", "month", "day", "hour", "minute")

    def __init__(self, on_set):
        super().__init__()
        self.title, self.icon, self.on_set = "Set date & time", "clock", on_set
        t = time.localtime()
        self.v = [t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min]
        self.f = 3

    def _days(self):
        import calendar
        return calendar.monthrange(self.v[0], self.v[1])[1]

    def on_key(self, k):
        lim = [(2024, 2099), (1, 12), (1, self._days()), (0, 23), (0, 59)]
        if k.is_("left"):
            self.f = (self.f - 1) % 5
        elif k.is_("right", "tab"):
            self.f = (self.f + 1) % 5
        elif k.is_("up", "down"):
            lo, hi = lim[self.f]
            d = 1 if k.is_("up") else -1
            self.v[self.f] = lo + (self.v[self.f] - lo + d) % (hi - lo + 1)
            self.v[2] = min(self.v[2], self._days())
        elif k.is_("enter"):
            self.app.pop(self)
            y, mo, d, h, mi = self.v
            self.on_set(f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:00")
        elif k.is_("esc", "backspace"):
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        y, mo, d, h, mi = self.v
        parts = [(f"{y:04d}", "year"), ("-", None), (f"{mo:02d}", "month"), ("-", None), (f"{d:02d}", "day"),
                 ("   ", None), (f"{h:02d}", "hour"), (":", None), (f"{mi:02d}", "min")]
        f = T.font("light", 30)
        total = sum(T.text_w(f, p) for p, _ in parts)
        x = (W - total) // 2
        cy = HEADER + 40
        fi = 0
        for text, label in parts:
            w = T.text_w(f, text)
            if label:
                on = fi == self.f
                if on:
                    c.tile((x - 4, cy - 20, x + w + 4, cy + 20), 7, T.SEL, T.SEL)
                c.text((x + w // 2, cy), text, "light", 30, T.SEL_TEXT if on else T.TEXT, "mm")
                c.text((x + w // 2, cy + 30), label, "regular", 9, T.TEXT if on else T.FAINT, "mm")
                fi += 1
            else:
                c.text((x + w // 2, cy), text, "light", 30, T.FAINT, "mm")
            x += w
        c.footer(self.hints)


# ------------------------------------------------------------------ Wi-Fi (NetworkManager)
def nm_split(line):
    """nmcli -t escapes ':' and '\\' with a backslash"""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch; esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur); cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def nm(app, args, done, why="Your password (to change Wi-Fi):"):
    """nmcli as you first; as root only if NetworkManager says you may not"""
    def work():
        return sh(["nmcli", *args], timeout=60)

    def got(res):
        rc, out = res if not isinstance(res, Exception) else (1, str(res))
        if rc != 0 and ("not authorized" in out.lower() or "insufficient privileges" in out.lower()):
            root.run(app, ["nmcli", *args], lambda ok, o: done(0 if ok else 1, o), timeout=90, why=why)
        else:
            done(rc, out)
    bg(app, work, got)


def wifi_state():
    radio = sh(["nmcli", "radio", "wifi"])[1].strip() == "enabled"
    dev, conn = None, None
    for line in sh(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"])[1].splitlines():
        p = nm_split(line)
        if len(p) >= 4 and p[1] == "wifi":
            if dev is None or p[2] == "connected":
                dev, conn = p[0], (p[3] if p[2] == "connected" else None)
    return radio, dev, conn


def wifi_saved():
    names = set()
    for line in sh(["nmcli", "-t", "-f", "NAME,TYPE", "con", "show"])[1].splitlines():
        p = nm_split(line)
        if len(p) >= 2 and p[1] == "802-11-wireless":
            names.add(p[0])
    return names


def wifi_scan(rescan):
    rows = sh(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,FREQ", "dev", "wifi", "list",
               "--rescan", "yes" if rescan else "auto"], timeout=40)[1].splitlines()
    best = {}
    for line in rows:
        p = nm_split(line)
        if len(p) < 5 or not p[1]:
            continue
        inuse, ssid, sig, sec, freq = p[0] == "*", p[1], int(p[2] or 0), p[3], p[4]
        ghz = "5G" if freq.startswith("5") else ("6G" if freq.startswith("6") else "")
        cur = best.get(ssid)
        if cur is None or inuse or sig > cur["signal"]:
            best[ssid] = dict(ssid=ssid, signal=sig, secure=bool(sec and sec != "--"), sec=sec,
                              inuse=inuse or (cur or {}).get("inuse", False), band=ghz)
    return sorted(best.values(), key=lambda n: (not n["inuse"], -n["signal"]))


class WifiMenu(ui.Menu):
    row_h = 30

    def __init__(self):
        super().__init__("Wi-Fi", [], icon="wifi")
        self.radio, self.dev, self.conn, self.nets, self.saved = True, None, None, [], set()
        self.scanning, self.tick = False, None
        self.hints = (("⏎", "Join"), ("R", "Rescan"), ("Esc", "Back"))

    def on_show(self):
        self.refresh(rescan=False, then_scan=not self.nets)

    def refresh(self, rescan=False, then_scan=False):
        if self.scanning:
            return
        self._then_scan = then_scan
        self.scanning, self.tick = True, 0.1
        self.rebuild()

        def work():
            radio, dev, conn = wifi_state()
            nets = wifi_scan(rescan) if radio and dev else []
            return radio, dev, conn, nets, wifi_saved()

        def got(res):
            self.scanning, self.tick = False, None
            if not isinstance(res, Exception):
                self.radio, self.dev, self.conn, self.nets, self.saved = res
            self.rebuild()
            if self._then_scan:                 # the cached list is up: now a fresh scan
                self.refresh(rescan=True)
        bg(self.app, work, got)

    def rebuild(self):
        items = [item("Wi-Fi", self.toggle, "wifi", right="On" if self.radio else "Off",
                      sub=("Scanning…" if self.scanning else
                           f"Connected to {self.conn}" if self.conn else
                           "No Wi-Fi adapter" if not self.dev and self.radio else
                           "Not connected" if self.radio else "Off"))]
        if self.radio:
            for n in self.nets:
                sub = ("Connected" if n["inuse"] else "Saved" if n["ssid"] in self.saved else
                       ("Secured" if n["secure"] else "Open")) + (f" · {n['band']}" if n["band"] else "")
                items.append(item(n["ssid"], (lambda n=n: self.open_net(n)), None, sub=sub, data=n))
            items.append(item("Other network…", self.hidden, "plus", sub="A hidden network, by name"))
        items.append(item("Wi-Fi help", self.diagnose, "question", sub="Why it doesn't connect; 5 GHz; country"))
        self.set_items(items)

    def _draw_row(self, c, i, y, on):
        it = self.items[i]
        n = it.data
        if not n:
            return super()._draw_row(c, i, y, on)
        ink = T.SEL_TEXT if on else (206, 206, 212)
        dim = T.SEL_DIM if on else T.DIM
        # signal: four rising bars
        bars = 1 + (n["signal"] >= 30) + (n["signal"] >= 55) + (n["signal"] >= 75)
        bx, by = 18, y + 20
        for b in range(4):
            h = 4 + b * 3
            col = ink if b < bars else ((190, 190, 196) if on else (52, 52, 56))
            c.rect((bx + b * 5, by - h, bx + b * 5 + 3, by), 1, fill=col)
        x = 44
        maxw = W - 24 - x - 40
        c.text((x, y + 3), T.ellipsize(T.font("semibold", 12), n["ssid"], maxw), "semibold", 12, ink)
        c.text((x, y + 16), it.sub, "regular", 9, dim)
        if n["secure"]:
            c.icon("lock", W - 32, y + 7, 12, color=dim)
        if n["inuse"]:
            c.icon("check", W - 50, y + 7, 12, color=ink if on else T.GREEN)

    def extra_key(self, k):
        if k.char in ("r", "R") and not k.ctrl:
            self.refresh(rescan=True)
            return True
        if k.is_("delete") or (k.char in ("f", "F") and not k.ctrl):
            it = self.items[self.sel] if self.items else None
            if it and it.data and it.data["ssid"] in self.saved:
                self.forget(it.data["ssid"])
            return True
        return False

    def toggle(self):
        to = "off" if self.radio else "on"
        nm(self.app, ["radio", "wifi", to], lambda rc, out: (
            self.app.toast(f"Wi-Fi {to}" if rc == 0 else "Couldn't switch Wi-Fi"), self.refresh(rescan=to == "on")))

    def open_net(self, n):
        ssid = n["ssid"]
        if n["inuse"]:
            self.app.push(WifiDetail(self, ssid))
        elif ssid in self.saved:
            self.connect_saved(ssid)
        elif n["secure"]:
            self.app.push(ui.TextInput(ssid, "Wi-Fi password:", on_done=lambda pw: pw and self.join(ssid, pw),
                                       password=True, icon="wifi",
                                       help="Fn+H: paste it from your phone instead."))
        else:
            self.join(ssid, None)

    def connect_saved(self, ssid):
        self.app.toast(f"Connecting to {ssid}…", 60)
        nm(self.app, ["con", "up", "id", ssid], lambda rc, out: self._joined(ssid, rc, out))

    def join(self, ssid, pw, hidden=False):
        self.app.toast(f"Connecting to {ssid}…", 60)
        args = ["dev", "wifi", "connect", ssid]
        if pw:
            args += ["password", pw]
        if hidden:
            args += ["hidden", "yes"]
        if self.dev:
            args += ["ifname", self.dev]
        nm(self.app, args, lambda rc, out: self._joined(ssid, rc, out))

    def _joined(self, ssid, rc, out):
        self.app.toast("", 0)
        if rc == 0:
            self.app.toast(f"Connected to {ssid}")
        else:
            low = out.lower()
            why = ("The password is wrong." if "secrets were required" in low or "802-1x" in low
                   or "password" in low else
                   "The network didn't answer. Is it 2.4 GHz? The CardputerZero's own Wi-Fi can't "
                   "see 5 GHz networks." if "no network with ssid" in low or "not found" in low else
                   out.splitlines()[-1] if out else "Unknown error.")
            self.app.push(ui.Message("Couldn't connect", f"{ssid}\n\n{why}\n\nWi-Fi help (at the bottom "
                                     "of the list) checks the adapter and the country.", "cross"))
        self.refresh()

    def forget(self, ssid):
        self.app.push(ui.Confirm("Forget network", f"Forget {ssid}? You'll need its password again.",
                                 lambda: nm(self.app, ["con", "delete", "id", ssid], lambda rc, out: (
                                     self.app.toast("Forgotten" if rc == 0 else "Couldn't forget it"),
                                     self.refresh())), yes="Forget", danger=True, icon="trash"))

    def hidden(self):
        def got_name(name):
            if not name:
                return
            self.app.push(ui.TextInput(name, "Password (empty for an open network):",
                                       on_done=lambda pw: self.join(name, pw or None, hidden=True),
                                       password=True, icon="wifi"))
        self.app.push(ui.TextInput("Other network", "Network name (SSID):", on_done=got_name, icon="wifi"))

    def diagnose(self):
        self.app.push(ui.Busy("Wi-Fi help", ["/usr/bin/wave-wifi"], icon="wifi"))


class WifiDetail(InfoMenu):
    def __init__(self, parent, ssid):
        self.parent, self.ssid = parent, ssid
        super().__init__(ssid, "wifi", self.facts)

    def facts(self):
        rc, out = sh(["nmcli", "-t", "-f", "IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,GENERAL.HWADDR", "dev", "show",
                      self.parent.dev or ""])
        f = {}
        for line in out.splitlines():
            k, _, v = line.partition(":")
            f.setdefault(k.split("[")[0], v.replace("\\:", ":"))
        sig = next((n["signal"] for n in self.parent.nets if n["ssid"] == self.ssid), None)
        return [
            item("IP address", None, "globe", right=f.get("IP4.ADDRESS", "-").split("/")[0]),
            item("Router", None, "signal", right=f.get("IP4.GATEWAY", "-") or "-"),
            item("DNS", None, "globe", right=f.get("IP4.DNS", "-") or "-"),
            item("Signal", None, "wifi", right=f"{sig}%" if sig is not None else "-"),
            item("MAC address", None, "info", right=f.get("GENERAL.HWADDR", "-")),
            item("Disconnect", self.disconnect, "cross"),
            item("Forget this network", lambda: (self.app.pop(self), self.parent.forget(self.ssid)), "trash"),
        ]

    def disconnect(self):
        nm(self.app, ["con", "down", "id", self.ssid], lambda rc, out: (
            self.app.toast("Disconnected" if rc == 0 else "Couldn't disconnect"), self.app.pop(self)))


# ------------------------------------------------------------------ Bluetooth (BlueZ)
def bt(*args, timeout=15):
    return sh(["bluetoothctl", *args], timeout=timeout)


def bt_state():
    rc, out = bt("show")
    if rc != 0 or "No default controller" in out:
        return None
    return {"powered": "Powered: yes" in out, "discoverable": "Discoverable: yes" in out,
            "name": (re.search(r"Alias: (.*)", out) or re.search(r"Name: (.*)", out) or [None, "-"])[1]}


def bt_devices(which="Paired"):
    rc, out = bt("devices", which)
    if rc != 0 or "Invalid" in out:
        rc, out = bt("paired-devices" if which == "Paired" else "devices")
    devs = []
    for line in out.splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.*)", line.strip())
        if m:
            devs.append((m[1], m[2]))
    return devs


def bt_info(mac):
    out = bt("info", mac)[1]
    return {"connected": "Connected: yes" in out, "paired": "Paired: yes" in out,
            "icon": (re.search(r"Icon: (.*)", out) or [None, ""])[1]}


class BluetoothMenu(ui.Menu):
    def __init__(self):
        super().__init__("Bluetooth", [], icon="bluetooth")
        self.state, self.paired, self.found, self.scanning = None, [], [], False
        self.hints = (("⏎", "Open"), ("S", "Scan"), ("Esc", "Back"))

    def on_show(self):
        self.refresh()

    def refresh(self):
        def work():
            st = bt_state()
            paired = [(m, n, bt_info(m)) for m, n in bt_devices("Paired")] if st else []
            return st, paired
        bg(self.app, work, self._got)

    def _got(self, res):
        if not isinstance(res, Exception):
            self.state, self.paired = res
        self.rebuild()

    def rebuild(self):
        st = self.state
        if st is None:
            self.set_items([item("No Bluetooth adapter", None, "bluetooth", sub="bluetoothd isn't running")])
            return
        items = [item("Bluetooth", self.toggle, "bluetooth", right="On" if st["powered"] else "Off",
                      sub=f"Visible as {st['name']}" if st["powered"] else "Off")]
        if st["powered"]:
            for mac, name, info in self.paired:
                items.append(item(name, (lambda m=mac, n=name: self.app.push(BtDevice(self, m, n))), "check",
                                  sub="Connected" if info["connected"] else "Paired", right=None))
            items.append(item("Scanning…" if self.scanning else "Pair a new device", self.scan, "search",
                              sub="Keyboards, mice, speakers, headphones"))
            paired_macs = {m for m, _, _ in self.paired}
            for mac, name in self.found:
                if mac not in paired_macs:
                    items.append(item(name, (lambda m=mac, n=name: self.pair(m, n)), "plus", sub=mac))
        self.set_items(items)

    def extra_key(self, k):
        if k.char in ("s", "S") and not k.ctrl:
            self.scan()
            return True
        return False

    def toggle(self):
        to = "off" if self.state["powered"] else "on"

        def work():
            if to == "on":
                sh(["rfkill", "unblock", "bluetooth"])
            return bt("power", to)

        def got(res):
            rc, out = res if not isinstance(res, Exception) else (1, str(res))
            if rc != 0 and to == "on":
                root.run(self.app, ["rfkill", "unblock", "bluetooth"], lambda ok, o: (bt("power", "on"), self.refresh()))
            else:
                self.app.toast(f"Bluetooth {to}" if "succeeded" in out or rc == 0 else "Couldn't switch it")
                self.refresh()
        bg(self.app, work, got)

    def scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.rebuild()

        def work():
            bt("--timeout", "10", "scan", "on", timeout=20)
            return [(m, n) for m, n in bt_devices("") if not re.fullmatch(r"[0-9A-F]{2}([-:][0-9A-F]{2}){5}", n)]

        def got(res):
            self.scanning = False
            self.found = res if not isinstance(res, Exception) else []
            if not self.found:
                self.app.toast("Nothing found: put the device in pairing mode")
            self.refresh()
        bg(self.app, work, got)

    def pair(self, mac, name):
        self.app.toast(f"Pairing with {name}…", 60)

        def work():
            rc, out = bt("--timeout", "25", "pair", mac, timeout=35)
            if rc != 0 and "AlreadyExists" not in out and "Pairing successful" not in out:
                return False, out
            bt("trust", mac)
            rc, out = bt("--timeout", "15", "connect", mac, timeout=25)
            return True, out

        def got(res):
            self.app.toast("", 0)
            ok, out = res if not isinstance(res, Exception) else (False, str(res))
            if ok:
                self.app.toast(f"Paired with {name}")
            else:
                self.app.push(ui.Message("Couldn't pair", f"{name}\n\n{out.splitlines()[-1] if out else ''}\n\n"
                                         "Devices that show a PIN to type aren't supported here yet: pair them "
                                         "in Terminal with bluetoothctl.", "cross"))
            self.refresh()
        bg(self.app, work, got)


class BtDevice(InfoMenu):
    def __init__(self, parent, mac, name):
        self.parent, self.mac = parent, mac
        super().__init__(name, "bluetooth", self.facts)

    def facts(self):
        info = bt_info(self.mac)
        return [
            item("Status", None, "info", right="Connected" if info["connected"] else "Not connected"),
            item("Address", None, "bluetooth", right=self.mac),
            item("Disconnect" if info["connected"] else "Connect", lambda: self.do(
                "disconnect" if info["connected"] else "connect"), "bluetooth"),
            item("Forget this device", lambda: self.do("remove"), "trash"),
        ]

    def do(self, what):
        self.app.toast({"connect": "Connecting…", "disconnect": "Disconnecting…", "remove": "Forgetting…"}[what], 30)

        def got(res):
            rc, out = res if not isinstance(res, Exception) else (1, str(res))
            self.app.toast("Done" if rc == 0 else (out.splitlines()[-1] if out else "Failed"))
            if what == "remove" and rc == 0:
                self.app.pop(self)
            else:
                self.reload()
            self.parent.refresh()
        bg(self.app, lambda: bt("--timeout", "15", what, self.mac, timeout=25), got)


# ------------------------------------------------------------------ display
def backlight():
    return read_int(f"{BACKLIGHT}/brightness"), read_int(f"{BACKLIGHT}/max_brightness", 100) or 100


def set_backlight(raw):
    try:
        with open(f"{BACKLIGHT}/brightness", "w") as f:
            f.write(str(raw))
        return True
    except OSError:
        return root.run_wait(["sh", "-c", f"echo {int(raw)} > {BACKLIGHT}/brightness"])[0]


def desktop_on():
    """M5's image starts a Raspberry Pi desktop (lightdm, labwc) for HDMI and VNC"""
    if os.path.exists("/etc/systemd/system/display-manager.service"):
        return True
    return os.path.exists("/run/systemd/units/invocation:lightdm.service")


SLEEP_TIMES = [(10, "10 seconds"), (30, "30 seconds"), (60, "1 minute"), (300, "5 minutes"), (0, "Never")]


def sleep_label(s):
    return dict(SLEEP_TIMES).get(s, f"{s} s")


class DisplayMenu(ui.Menu):
    def __init__(self):
        super().__init__("Display", [], icon="sun")

    def on_show(self):
        raw, mx = backlight()
        pct = f"{round(raw * 100 / mx)}%" if raw is not None else "-"
        dark = launcher_config_get("dark_time", 30)
        self.desktop = desktop_on()
        self.set_items([
            item("Brightness", self.brightness, "sun", right=pct, sub="◀ ▶ on the next page"),
            item("Screen off after", self.sleep, "moon", right=sleep_label(dark),
                 sub="When no key is pressed (on the home screen)"),
            item("Desktop (HDMI, VNC)", self.toggle_desktop, "grid", right="On" if self.desktop else "Off",
                 sub="Off frees ~100 MB: apps and the camera run faster" if self.desktop else
                 "Off: the CardputerZero has more memory for apps"),
        ])

    def toggle_desktop(self):
        if self.desktop:
            msg = ("Turn the desktop off? It runs in the background for HDMI and VNC and uses about "
                   "100 MB of memory. The CardputerZero's own screen and apps don't need it. You can "
                   "turn it on again here.")
            cmd = "systemctl set-default multi-user.target && systemctl disable lightdm && systemctl stop lightdm"
            label, done = "Turn off", "Desktop off"
        else:
            msg = "Turn the desktop on again? It starts now and at every boot, for HDMI and VNC."
            cmd = "systemctl set-default graphical.target && systemctl enable lightdm && systemctl start lightdm"
            label, done = "Turn on", "Desktop on"
        self.app.push(ui.Confirm("Desktop", msg, lambda: root.run(
            self.app, ["sh", "-c", cmd], lambda ok, out: (self.app.toast(done if ok else "Couldn't change it"),
                                                         self.on_show()), why="Your password (to change the desktop):"),
            yes=label, icon="grid"))

    def brightness(self):
        raw, mx = backlight()
        if raw is None:
            self.app.toast("No backlight control on this device")
            return
        pct = round(raw * 100 / mx)

        def change(v):
            set_backlight(max(1, round(v * mx / 100)))

        def done(v):
            try:
                launcher_config_set("brightness", max(1, round(v * mx / 100)))
            except OSError:
                pass
            self.on_show()
        self.app.push(Slider("Brightness", "sun", max(10, pct - pct % 5), 10, 100, 5, lambda v: f"{v}%",
                             change, done, caption="Kept after a restart"))

    def sleep(self):
        cur = launcher_config_get("dark_time", 30)

        def pick(v):
            try:
                launcher_config_set("dark_time", v)
                self.app.toast(f"Screen off after: {sleep_label(v)}")
            except OSError:
                self.app.toast("Couldn't save it")
            self.on_show()
        self.app.push(Choice("Screen off after", "moon", SLEEP_TIMES, cur, pick))


# ------------------------------------------------------------------ sound (PipeWire)
def volume():
    rc, out = sh(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    m = re.search(r"Volume: ([0-9.]+)", out)
    if not m:
        return None, False
    return round(float(m[1]) * 100), "MUTED" in out


def set_volume(pct):
    sh(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct / 100:.2f}"])


class SoundMenu(ui.Menu):
    def __init__(self):
        super().__init__("Sound", [], icon="audio")

    def on_show(self):
        bg(self.app, volume, self._got)

    def _got(self, res):
        vol, muted = res if not isinstance(res, Exception) else (None, False)
        self.vol, self.muted = vol, muted
        if vol is None:
            self.set_items([item("No speaker found", None, "mute", sub="PipeWire isn't running")])
            return
        self.set_items([
            item("Volume", self.volume, "audio", right=f"{vol}%"),
            item("Mute", self.mute, "mute", right="On" if muted else "Off"),
            item("Play a test sound", self.test, "play"),
        ])

    def volume(self):
        def done(v):
            try:
                launcher_config_set("volume", v)
            except OSError:
                pass
            self.on_show()
        self.app.push(Slider("Volume", "audio", self.vol - self.vol % 5, 0, 100, 5, lambda v: f"{v}%",
                             set_volume, done, caption="The launcher's key sounds follow it"))

    def mute(self):
        sh(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
        _vol, muted = volume()
        try:                            # the launcher puts mute back after a reboot
            launcher_config_set("mute", 1 if muted else 0)
        except OSError:
            pass
        self.on_show()

    def test(self):
        for f in ("/usr/share/sounds/alsa/Front_Center.wav", "/usr/share/APPLaunch/share/audio/startup.wav",
                  *sorted(glob.glob("/usr/share/APPLaunch/share/**/*.wav", recursive=True))[:1]):
            if os.path.exists(f):
                subprocess.Popen(["pw-play", f], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
        self.app.toast("No test sound on this device")


# ------------------------------------------------------------------ battery
def battery_dir():
    for p in sorted(glob.glob("/sys/class/power_supply/*"), key=lambda p: ("bq27" not in p, p)):
        if read(f"{p}/type") == "Battery":
            return p
    return None


def battery_facts():
    p = battery_dir()
    if not p:
        return [item("No battery found", None, "battery", sub="Running from USB power")]
    g = lambda n, d=None: read_int(f"{p}/{n}", d)
    cap, st = g("capacity"), read(f"{p}/status", "Unknown")
    items = [item("Charge", None, "battery", right=f"{cap}%" if cap is not None else "-", sub=st)]
    v, i = g("voltage_now"), g("current_now")
    if v:
        items.append(item("Voltage", None, "bolt", right=f"{v / 1e6:.2f} V"))
    if i is not None:
        items.append(item("Current", None, "bolt", right=f"{i / 1000:+.0f} mA"))
        if v:
            items.append(item("Power", None, "bolt", right=f"{abs(i * v) / 1e12:.2f} W"))
    for key, label in (("time_to_empty_now", "Time left"), ("time_to_full_now", "Full in")):
        t = g(key)
        if t and t > 0:
            items.append(item(label, None, "clock", right=f"{t // 3600} h {t % 3600 // 60:02d} min"))
    full, design = g("charge_full"), g("charge_full_design")
    if full and design:
        items.append(item("Health", None, "check", right=f"{min(100, round(full * 100 / design))}%",
                          sub=f"{full // 1000} of {design // 1000} mAh"))
    cyc = g("cycle_count")
    if cyc is not None:
        items.append(item("Charge cycles", None, "update", right=str(cyc)))
    t = g("temp")
    if t is not None:
        items.append(item("Temperature", None, "info", right=f"{t / 10:.1f} °C"))
    return items


# ------------------------------------------------------------------ date & time
class TimeMenu(InfoMenu):
    def __init__(self):
        super().__init__("Date & Time", "clock", self.facts, refresh=5)

    def facts(self):
        self.ntp = any(os.path.exists(f"/etc/systemd/system/{w}.wants/systemd-timesyncd.service")
                       for w in ("sysinit.target", "multi-user.target")) or \
            os.path.exists("/run/systemd/units/invocation:systemd-timesyncd.service")
        self.tz = timezone()
        f = {"NTPSynchronized": "yes" if os.path.exists("/run/systemd/timesync/synchronized") else "no"}
        return [
            item(time.strftime("%H:%M"), None, "clock", sub=time.strftime("%A %-d %B %Y")),
            item("Set automatically", self.toggle_ntp, "globe", right="On" if self.ntp else "Off",
                 sub="Synced" if f.get("NTPSynchronized") == "yes" else "From the internet when online"),
            item("Time zone", self.zone, "globe", right=self.tz.split("/")[-1].replace("_", " "), sub=self.tz),
            item("Set the time by hand", self.manual, "edit", sub="Turns automatic time off"),
        ]

    def toggle_ntp(self):
        root.run(self.app, ["timedatectl", "set-ntp", "false" if self.ntp else "true"],
                 lambda ok, out: (self.app.toast("Done" if ok else "Couldn't change it"), self.reload()))

    def zone(self):
        zones = sh(["timedatectl", "list-timezones"])[1].split()
        regions = sorted({z.split("/")[0] for z in zones if "/" in z})
        here = self.tz.split("/")[0]

        def pick_region(r):
            cities = [z for z in zones if z.startswith(r + "/")]
            self.app.push(Choice(r, "globe", [(z, z.split("/", 1)[1].replace("_", " ")) for z in cities],
                                 self.tz, self.set_zone))
        opts = [(r, r) for r in regions] + [("UTC", "UTC")]
        self.app.push(Choice("Time zone", "globe", opts, here,
                             lambda r: self.set_zone("UTC") if r == "UTC" else pick_region(r)))

    def set_zone(self, z):
        root.run(self.app, ["timedatectl", "set-timezone", z], lambda ok, out: (
            self.app.toast(f"Time zone: {z}" if ok else "Couldn't set it"), self.reload()))

    def manual(self):
        def set_time(stamp):
            root.run(self.app, ["sh", "-c", f"timedatectl set-ntp false && timedatectl set-time '{stamp}' "
                                            "&& (hwclock -w 2>/dev/null || true)"],
                     lambda ok, out: (self.app.toast("Time set" if ok else "Couldn't set it"), self.reload()))
        self.app.push(DateTimeEditor(set_time))


# ------------------------------------------------------------------ storage
def storage_facts(menu):
    items = []
    for path, label in (("/", "System & files"), ("/boot/firmware", "Boot partition")):
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
        items.append(item(label, None, "drive", right=f"{human(free)} free",
                          sub=f"{human(total - free)} used of {human(total)}", data=(total, free)))
    for mp in sorted(glob.glob("/media/*/*")):
        try:
            st = os.statvfs(mp)
            items.append(item(os.path.basename(mp), None, "usb", right=f"{human(st.f_bavail * st.f_frsize)} free",
                              sub="USB drive"))
        except OSError:
            pass
    junk = 0
    for d in (os.path.expanduser("~/.cache/cardputerzero-appstore/downloads"), "/var/cache/apt/archives"):
        for f in glob.glob(f"{d}/*.deb"):
            try:
                junk += os.path.getsize(f)
            except OSError:
                pass
    items.append(item("Free up space", menu.clean, "trash",
                      sub=f"Downloaded packages ({human(junk)}) and old logs"))
    return items


class StorageMenu(InfoMenu):
    def __init__(self):
        super().__init__("Storage", "drive", lambda: storage_facts(self))

    def _draw_row(self, c, i, y, on):
        it = self.items[i]
        if it.data:
            keep, it.right = it.right, None
            super()._draw_row(c, i, y, on)
            it.right = keep
            c.text((W - 18, y + 4), keep, "medium", 10, T.SEL_DIM if on else T.DIM, "ra")
        else:
            super()._draw_row(c, i, y, on)
        d = it.data
        if d:                                         # a thin usage bar under the row
            total, free = d
            x0, x1, by = W - 108, W - 18, y + 19
            c.rect((x0, by, x1, by + 3), 1, fill=(200, 200, 204) if on else (40, 40, 44))
            c.rect((x0, by, x0 + max(3, int((x1 - x0) * (total - free) / max(1, total))), by + 3), 1,
                   fill=T.SEL_TEXT if on else T.SEL)

    def clean(self):
        for f in glob.glob(os.path.expanduser("~/.cache/cardputerzero-appstore/downloads/*.deb")):
            try:
                os.remove(f)
            except OSError:
                pass
        before = os.statvfs("/").f_bavail * os.statvfs("/").f_frsize

        def done(ok, out):
            after = os.statvfs("/").f_bavail * os.statvfs("/").f_frsize
            self.app.toast(f"Freed {human(max(0, after - before))}")
            self.reload()
        root.run(self.app, ["sh", "-c", "apt-get clean; journalctl --vacuum-size=16M >/dev/null 2>&1; true"], done)


# ------------------------------------------------------------------ security
class SecurityMenu(InfoMenu):
    def __init__(self):
        super().__init__("Users & Security", "lock", self.facts)

    def facts(self):
        user = os.environ.get("USER") or os.getlogin()
        ssh_on = any(os.path.exists(f"/etc/systemd/system/multi-user.target.wants/{u}")
                     for u in ("ssh.service", "sshd.service")) and \
            not os.path.exists("/etc/ssh/sshd_not_to_be_run")
        self.ssh_on = ssh_on
        weak = user in read("/run/waveos/default-password").split()
        return [
            item("Device name", self.rename, "edit", right=socket.gethostname(), sub="On the network and in SSH"),
            item("Change password", self.password, "key", sub=f"For {user}: sudo, SSH and the lock screen"
                 if not weak else "Still a default password: change it", right="!" if weak else None),
            item("SSH", self.toggle_ssh, "ssh", right="On" if ssh_on else "Off",
                 sub=f"ssh {user}@{sysinfo.ip_address() or socket.gethostname() + '.local'}" if ssh_on
                 else "Log in to this device from a computer"),
        ]

    def rename(self):
        def done(name):
            name = (name or "").strip().lower()
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", name):
                if name:
                    self.app.toast("Letters, digits and - only")
                return
            old = socket.gethostname()
            root.run(self.app, ["sh", "-c", f"hostnamectl set-hostname '{name}' && "
                                            f"sed -i 's/^127\\.0\\.1\\.1.*/127.0.1.1\\t{name}/' /etc/hosts"],
                     lambda ok, out: (self.app.toast(f"Now called {name}" if ok else "Couldn't rename it"),
                                      self.reload()))
        self.app.push(ui.TextInput("Device name", "New name:", value=socket.gethostname(), on_done=done, icon="edit"))

    def password(self):
        from waveapps import ssh as S

        def got_old(old):
            if old is None:
                return
            self.app.push(ui.TextInput("Change password", "New password:", on_done=lambda new: new and got_new(old, new),
                                       password=True, icon="key"))

        def got_new(old, new):
            self.app.push(ui.TextInput("Change password", "The new password again:",
                                       on_done=lambda again: again is not None and check(old, new, again),
                                       password=True, icon="key"))

        def check(old, new, again):
            if new != again:
                self.app.push(ui.Message("Not changed", "The two new passwords were different.", "cross"))
                return

            def work():
                return S.passwd(old, new)

            def done(res):
                ok, msg, wrong = res if not isinstance(res, Exception) else (False, str(res), False)
                self.app.push(ui.Message("Password changed" if ok else "Not changed",
                                         "Use it for sudo, SSH and the lock screen from now on." if ok else
                                         ("The current password was wrong." if wrong else msg), "check" if ok else "cross"))
                self.reload()
            bg(self.app, work, done)
        self.app.push(ui.TextInput("Change password", "Current password:", on_done=got_old, password=True, icon="key"))

    def toggle_ssh(self):
        cmd = ["systemctl", "disable" if self.ssh_on else "enable", "--now", "ssh"]
        root.run(self.app, cmd, lambda ok, out: (
            self.app.toast(("SSH off" if self.ssh_on else "SSH on") if ok else "Couldn't change SSH"), self.reload()))


# ------------------------------------------------------------------ software & about
def pkg_version(pkg):
    rc, out = sh(["dpkg-query", "-W", "-f=${Version}", pkg])
    return out.strip() if rc == 0 and out.strip() else None


def os_name():
    for line in read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return "Linux"


class SoftwareMenu(InfoMenu):
    def __init__(self):
        super().__init__("Software", "update", self.facts)

    def facts(self):
        v = pkg_versions("wave", "waveos-zero", "applaunch")
        wave = v.get("wave") or v.get("waveos-zero") or "?"
        return [
            item("WAVE OS", None, "wave", right=wave),
            item("Check for a WAVE OS update", self.update, "update", sub="From WAVE OS's GitHub releases"),
            item("Update system packages", self.apt, "download", sub="Debian and M5 updates (apt)"),
            item("Home screen", self.home, "home", sub="WAVE's list or M5's carousel"),
            item("M5 launcher", None, "apps", right=v.get("applaunch") or "-"),
            item("System", None, "info", right=os_name().replace(" GNU/Linux", "")),
            item("Kernel", None, "cpu", right=os.uname().release.split("+")[0]),
        ]

    def update(self):
        def done(rc, out):
            self.reload()
        self.app.push(ui.Busy("WAVE OS update", ["/usr/bin/wave-update"], on_done=done, icon="update"))

    def apt(self):
        script = ("export DEBIAN_FRONTEND=noninteractive; apt-get update && "
                  "apt-get -y -o Dpkg::Options::=--force-confold upgrade")
        if root.have_password() or root.run_wait(["true"], timeout=10)[0]:
            self._apt(script)
        else:
            root.run(self.app, ["true"], lambda ok, out: ok and self._apt(script),
                     why="Your password (to install updates):")

    def _apt(self, script):
        pw = root._password
        cmd = ["sudo", "-S", "-p", "", "sh", "-c", script] if pw else ["sudo", "-n", "sh", "-c", script]
        busy = ui.Busy("System update", cmd, icon="download", env={"LC_ALL": "C"})
        if pw:                                      # sudo reads the password from stdin
            orig = busy.on_show

            def on_show():
                if busy.proc:
                    return
                env = dict(os.environ, LC_ALL="C")
                busy.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             stdin=subprocess.PIPE, env=env, bufsize=0)
                busy.proc.stdin.write((pw + "\n").encode())
                busy.proc.stdin.close()
                threading.Thread(target=busy._reader, daemon=True).start()
            busy.on_show = on_show
        self.app.push(busy)

    def home(self):
        from waveapps import wave
        self.app.push(wave.WaveOS())


def about_facts():
    model = read("/proc/device-tree/model").rstrip("\x00") or "CardputerZero"
    mem = {}
    for line in read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        mem[k] = int(v.split()[0]) * 1024 if v.split() else 0
    temp = read_int("/sys/class/thermal/thermal_zone0/temp")
    up = float(read("/proc/uptime", "0").split()[0])
    mac = next((read(f"/sys/class/net/{n}/address") for n in ("wlan0", "eth0") if os.path.exists(f"/sys/class/net/{n}")), "-")
    serial = next((line.split(":")[1].strip() for line in read("/proc/cpuinfo").splitlines()
                   if line.startswith("Serial")), "-")
    return [
        item("Device", None, "info", right="CardputerZero", sub=model),
        item("Name", None, "user", right=socket.gethostname()),
        item("IP address", None, "globe", right=sysinfo.ip_address() or "offline"),
        item("Memory", None, "cpu", right=f"{human(mem.get('MemAvailable', 0))} free",
             sub=f"of {human(mem.get('MemTotal', 0))}"),
        item("Processor", None, "cpu", right=f"{temp / 1000:.0f} °C" if temp else "-",
             sub=f"{os.cpu_count()} cores · up {int(up // 3600)} h {int(up % 3600 // 60)} min"),
        item("Wi-Fi MAC", None, "wifi", right=mac),
        item("Serial", None, "key", right=serial.lstrip("0") or "-"),
        item("WAVE OS", None, "wave", right="MIT licence", sub="Unofficial; not made by M5Stack"),
    ]


class PowerMenu(ui.Menu):
    def __init__(self):
        super().__init__("Power", [
            item("Restart", lambda: self.ask("reboot"), "restart"),
            item("Shut down", lambda: self.ask("poweroff"), "power", sub="Hold the power key to start it again"),
        ], icon="power")

    def ask(self, what):
        label = "Restart" if what == "reboot" else "Shut down"
        self.app.push(ui.Confirm(label, f"{label} the CardputerZero now?", lambda: self.go(what), yes=label,
                                 icon="power"))

    def go(self, what):
        rc, out = sh(["systemctl", what])
        if rc != 0:
            root.run(self.app, ["systemctl", what], lambda ok, out: ok or self.app.toast("Couldn't do it"))


# ------------------------------------------------------------------ home
class Settings(ui.Menu):
    row_h = 30

    def __init__(self):
        super().__init__("Settings", [], icon="settings", on_back=None)
        self.hints = (("⏎", "Open"), ("Esc", "Close"))
        try:                                    # last visit's status: shown at once
            with open(STATUS_CACHE) as f:
                self.status = json.load(f)
        except (OSError, ValueError):
            self.status = {}
        self.items = self.build()

    def on_show(self):
        bg(self.app, self.collect, self._got)

    def collect(self):
        r = parallel(wifi=wifi_state, bt=bt_state, vol=volume)
        s = {}
        try:
            radio, dev, conn = r["wifi"]
            s["wifi"] = f"Connected to {conn}" if conn else ("Not connected" if radio and dev else
                                                            "No adapter" if radio else "Off")
        except Exception:
            pass
        st = r["bt"]
        s["bt"] = "No adapter" if st is None else ("On" if st["powered"] else "Off")
        raw, mx = backlight()
        dark = launcher_config_get("dark_time", 30)
        s["display"] = (f"Brightness {round(raw * 100 / mx)}% · " if raw is not None else "") + \
            f"off after {sleep_label(dark).replace('seconds', 's').replace('minutes', 'min')}"
        vol, muted = r["vol"] or (None, False)
        s["sound"] = "Muted" if muted else (f"Volume {vol}%" if vol is not None else "No speaker")
        p = battery_dir()
        if p:
            cap = read_int(f"{p}/capacity")
            s["battery"] = f"{cap}% · {read(f'{p}/status', '').lower()}" if cap is not None else "-"
        tz = timezone()
        s["time"] = f"{time.strftime('%H:%M')} · {tz}"
        try:
            v = os.statvfs("/")
            s["storage"] = f"{human(v.f_bavail * v.f_frsize)} free of {human(v.f_blocks * v.f_frsize)}"
        except OSError:
            pass
        v = pkg_versions("wave", "waveos-zero")
        s["software"] = f"WAVE OS {v.get('wave') or v.get('waveos-zero') or '?'}"
        s["about"] = socket.gethostname()
        return s

    def _got(self, s):
        if isinstance(s, dict):
            self.status = s
            try:
                os.makedirs(os.path.dirname(STATUS_CACHE), exist_ok=True)
                with open(STATUS_CACHE, "w") as f:
                    json.dump(s, f)
            except OSError:
                pass
            keep = self.sel
            self.items = self.build()
            self.sel = keep
            self.invalidate()

    def build(self):
        s = self.status.get
        return [
            item("Wi-Fi", lambda: self.app.push(WifiMenu()), "wifi", sub=s("wifi", "…")),
            item("Bluetooth", lambda: self.app.push(BluetoothMenu()), "bluetooth", sub=s("bt", "…")),
            item("Display", lambda: self.app.push(DisplayMenu()), "sun", sub=s("display", "Brightness, screen off")),
            item("Sound", lambda: self.app.push(SoundMenu()), "audio", sub=s("sound", "Volume")),
            item("Battery", lambda: self.app.push(InfoMenu("Battery", "battery", battery_facts, refresh=3)),
                 "battery", sub=s("battery", "No battery")),
            item("Date & Time", lambda: self.app.push(TimeMenu()), "clock", sub=s("time", "…")),
            item("Storage", lambda: self.app.push(StorageMenu()), "drive", sub=s("storage", "…")),
            item("Users & Security", lambda: self.app.push(SecurityMenu()), "lock", sub="Name, password, SSH"),
            item("Software", lambda: self.app.push(SoftwareMenu()), "update", sub=s("software", "Updates")),
            item("About", lambda: self.app.push(InfoMenu("About", "info", about_facts)), "info",
                 sub=s("about", "This device")),
            item("Power", lambda: self.app.push(PowerMenu()), "power", sub="Restart, shut down"),
        ]

    def extra_key(self, k):
        if k.is_("esc", "backspace"):
            self.app.quit()
            return True
        return False


def main():
    ui.run_app(Settings(), "Settings")


if __name__ == "__main__":
    main()
