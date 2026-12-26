"""WAVE OS: pick the home screen, and what WAVE OS includes.

WAVE home screen: M5's own launcher rebuilt with a list in place of the carousel: search by
typing, WAVE apps on top, Store downloads below, M5's apps in one folder, the WAVE look.
M5's home screen: the stock carousel; the WAVE apps sit in it next to M5's.

Either way the WAVE apps are installed, and you can switch back here at any time. Switching
needs your password (it replaces the launcher's files; /usr/lib/waveos/wave-home does it).
"""
import subprocess, threading

from wavekit import ui
from waveapps.ssh import sudo

HELPER = "/usr/lib/waveos/wave-home"
APPS = [
    ("terminal", "Terminal", "Tabs, three text sizes, paste from your phone"),
    ("files", "Files", "Browse, view, copy, move and delete; USB drives"),
    ("camera", "Camera", "8 MP photos, video, time-lapse, QR codes"),
    ("ssh", "SSH Hosts", "Saved hosts, keys and this device's SSH"),
    ("python", "Python IDE", "Editor with highlighting; run scripts, shell, pip"),
    ("ir", "IR", "Universal remote, TV off, learning, 9,000 remotes"),
    ("claude", "Claude Code", "Anthropic's coding agent, installed on first use"),
    ("antigravity", "Antigravity", "Google's Antigravity CLI (agy), installed on first use"),
    ("settings", "Settings", "Wi-Fi, Bluetooth, display, sound, battery, time and more"),
    ("store", "Store", "The M5 App Store, browsed and installed in the WAVE look"),
]


def version():
    for pkg in ("wave", "waveos-zero"):
        r = subprocess.run(["dpkg-query", "-W", "-f=${Version}", pkg], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return "?"


def status():
    """-> (current "wave" | "stock", None or the installed launcher version WAVE can't replace)"""
    try:
        out = subprocess.run([HELPER, "status"], capture_output=True, text=True, timeout=20).stdout.split("\n")
    except (OSError, subprocess.TimeoutExpired):
        return "stock", None
    cur = out[0].strip() if out else "stock"
    sup = out[1].strip() if len(out) > 1 else "supported"
    return cur, (sup.split(" ", 1)[1] if sup.startswith("unsupported") else None)


class WaveOS(ui.Menu):
    def __init__(self):
        super().__init__("WAVE OS", [], icon="wave", on_back=None)
        self.cur, self.unsupported, self.busy = "stock", None, False
        self.ver = version()

    def on_show(self):
        self.cur, self.unsupported = status()
        on = "✓  In use"
        wave_sub = ("Needs M5's launcher 0.6.111; this device has " + self.unsupported) if self.unsupported \
            else "A list with search; M5's apps in one folder"
        self.items = [
            ui.MenuItem("WAVE home screen", lambda: self.switch("wave"), "home", sub=wave_sub,
                        right=on if self.cur == "wave" else None),
            ui.MenuItem("M5's home screen", lambda: self.switch("stock"), "apps",
                        sub="M5's carousel, with the WAVE apps in it", right=on if self.cur == "stock" else None),
            ui.MenuItem("What's in WAVE OS", self.about, "info", sub=f"Version {self.ver} · {len(APPS)} apps"),
        ]
        self.invalidate()

    def extra_key(self, k):
        if self.busy and k.is_("esc", "backspace"):    # the helper is still replacing files: stay
            self.app.toast("Switching… (up to a minute)", 600)
            return True
        return False

    def about(self):
        items = [ui.MenuItem(name, None, app_id, sub=what) for app_id, name, what in APPS]
        items.append(ui.MenuItem("Unofficial", None, "info", sub="A community project, not made by M5Stack"))
        menu = ui.Menu(f"WAVE OS {self.ver}", items, icon="wave")
        menu.hints = (("Esc", "Back"),)
        self.app.push(menu)

    def switch(self, to, password=None):
        if self.busy:
            return
        if to == self.cur:
            self.app.toast("Already in use")
            return
        if to == "wave" and self.unsupported:
            self.app.push(ui.Message("Not for this launcher",
                                     f"WAVE's home screen is built from M5's launcher 0.6.111, and this device "
                                     f"has {self.unsupported}. A WAVE OS update for it will bring it back. "
                                     "The WAVE apps work either way.", "info"))
            return
        self.busy = True
        self.app.toast("Switching… (up to a minute)", 600)

        def work():
            ok, wants = sudo([HELPER, to], password)

            def done():
                self.busy = False
                self.app.toast("", 0)
                if ok:
                    what = "WAVE's home screen" if to == "wave" else "M5's home screen"
                    self.app.push(ui.Message("Done", f"{what} starts when you close this app.\n\n"
                                             "Press Enter to close it now.", "check",
                                             on_close=lambda: self.app.pop(self)))
                elif wants:
                    self.app.push(ui.TextInput("Your password", "Wrong password, try again:"
                                               if password is not None else "Your password (for sudo):",
                                               on_done=lambda pw: pw and self.switch(to, pw), password=True,
                                               icon="key"))
                else:
                    self.app.push(ui.Message("Didn't switch", "This account can't use sudo, or the switch "
                                             "failed. In Terminal: sudo " + HELPER + " " + to, "cross"))
                self.on_show()
            self.app.call_soon(done)
        threading.Thread(target=work, daemon=True).start()


def main():
    ui.run_app(WaveOS(), "WAVE OS")


if __name__ == "__main__":
    main()
