"""WAVE SSH: saved hosts, quick connect, keys (with QR / phone copy), and this device's own SSH."""
import getpass, json, os, re, socket, subprocess, threading

from wavekit import theme as T, ui, sysinfo
from wavekit.term import Session, TermScreen

HOSTS = os.path.expanduser("~/.config/waveos/ssh_hosts.json")
KEY = os.path.expanduser("~/.ssh/id_ed25519")


def load_hosts():
    try:
        with open(HOSTS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_hosts(hosts):
    os.makedirs(os.path.dirname(HOSTS), exist_ok=True)
    with open(HOSTS, "w") as f:
        json.dump(hosts, f, indent=1)


def config_hosts():
    """Host entries from ~/.ssh/config (no wildcards)."""
    out = []
    try:
        cur = None
        for line in open(os.path.expanduser("~/.ssh/config")):
            parts = line.strip().split(None, 1)
            if len(parts) != 2 or parts[0].startswith("#"):
                continue
            k, v = parts[0].lower(), parts[1].strip()
            if k == "host":
                cur = None
                for name in v.split():
                    if not any(c in name for c in "*?!"):
                        cur = {"name": name, "host": name, "user": "", "port": 22, "from_config": True}
                        out.append(cur)
                        break
            elif cur and k == "hostname":
                cur["hostname_real"] = v
            elif cur and k == "user":
                cur["user"] = v
            elif cur and k == "port":
                cur["port"] = int(v) if v.isdigit() else 22
    except OSError:
        pass
    return out


def parse_target(s):
    m = re.match(r"^(?:([^@\s]+)@)?([^:\s]+)(?::(\d+))?$", s.strip())
    if not m:
        return None
    return {"user": m.group(1) or "", "host": m.group(2), "port": int(m.group(3) or 22)}


def ssh_argv(h):
    argv = ["ssh", "-o", "ServerAliveInterval=30"]
    if h.get("port") and int(h["port"]) != 22:
        argv += ["-p", str(h["port"])]
    argv.append(f"{h['user']}@{h['host']}" if h.get("user") else h["host"])
    return argv


def describe(h):
    t = f"{h['user']}@{h['host']}" if h.get("user") else h["host"]
    if int(h.get("port") or 22) != 22:
        t += f":{h['port']}"
    return t


class SshHome(ui.Menu):
    def __init__(self):
        super().__init__("SSH", [], icon="ssh")
        self.hints = (("⏎", "Connect"), ("E", "Edit"), ("D", "Delete"), ("Esc", "Exit"))

    def on_show(self):
        self.refresh()

    def refresh(self):
        items = [ui.MenuItem("Quick connect", self.quick, "send", sub="user@host:port")]
        for i, h in enumerate(load_hosts()):
            items.append(ui.MenuItem(h.get("name") or h["host"], (lambda h=h: self.connect(h)), "ssh",
                                     sub=describe(h), data=("saved", i)))
        for h in config_hosts():
            items.append(ui.MenuItem(h["name"], (lambda h=h: self.connect(h)), "ssh",
                                     sub="from ~/.ssh/config", right="cfg", data=("cfg", h)))
        items.append(ui.MenuItem("Add a host", self.add_host, "plus"))
        has_key = os.path.exists(KEY + ".pub")
        items.append(ui.MenuItem("My SSH key", self.key_menu, "key",
                                 sub="ed25519 · share or copy to a host" if has_key else "Create one"))
        items.append(ui.MenuItem("This device", self.this_device, "ippanel",
                                 sub="SSH into the CardputerZero"))
        self.set_items(items)

    # --- connecting
    def connect(self, h):
        argv = ssh_argv(h)
        title = h.get("name") or h["host"]

        def make(cols, rows):
            return Session(argv, cols, rows, title=title)

        self.app.push(TermScreen(title, make, icon="ssh", allow_tabs=True, prefs_key="ssh",
                                 on_all_closed=lambda scr, s: None))

    def quick(self):
        def done(v):
            t = parse_target(v)
            if not t:
                self.app.toast("Use user@host or user@host:port")
                return
            last = {"name": t["host"], **t}
            self.app.call_soon(lambda: self.offer_save(last))
            self.connect(t)
        self.app.push(ui.TextInput("Quick connect", "user@host[:port]", "", done, icon="send",
                                   help="Example: pi@192.168.1.20 or me@server.example.com:2222"))

    def offer_save(self, h):
        hosts = load_hosts()
        if any(x["host"] == h["host"] and x.get("user") == h.get("user") and int(x.get("port", 22)) == h["port"]
               for x in hosts):
            return
        hosts.append(h)
        save_hosts(hosts)

    # --- hosts
    def add_host(self, existing=None, index=None):
        h = dict(existing or {"name": "", "host": "", "user": getpass.getuser(), "port": 22})

        def step_port(v):
            h["port"] = int(v) if v.strip().isdigit() else 22
            hosts = load_hosts()
            if index is None:
                hosts.append(h)
            else:
                hosts[index] = h
            save_hosts(hosts)
            self.app.toast("Saved")
            self.refresh()

        def step_user(v):
            h["user"] = v.strip()
            self.app.push(ui.TextInput("Host", "Port", str(h.get("port", 22)), step_port, icon="ssh"))

        def step_host(v):
            if not v.strip():
                return
            t = parse_target(v)
            if t:
                h["host"] = t["host"]
                if t["user"]:
                    h["user"] = t["user"]
                if t["port"] != 22:
                    h["port"] = t["port"]
            h["name"] = h["name"] or h["host"]
            self.app.push(ui.TextInput("Host", "User name", h.get("user", ""), step_user, icon="ssh"))

        def step_name(v):
            h["name"] = v.strip()
            self.app.push(ui.TextInput("Host", "Address (host or IP)", h.get("host", ""), step_host, icon="ssh",
                                       help="You can also type user@host:port here."))

        self.app.push(ui.TextInput("Host", "Name (optional)", h.get("name", ""), step_name, icon="ssh"))

    def extra_key(self, k):
        if not self.items:
            return False
        it = self.items[self.sel]
        if not it.data or it.data[0] != "saved":
            return False
        idx = it.data[1]
        hosts = load_hosts()
        if idx >= len(hosts):
            return False
        if k.char in ("e", "E"):
            self.add_host(hosts[idx], idx)
            return True
        if k.char in ("d", "D"):
            def rm():
                hs = load_hosts()
                if idx < len(hs):
                    hs.pop(idx)
                    save_hosts(hs)
                self.refresh()
            self.app.push(ui.Confirm("Delete host", f"Remove {describe(hosts[idx])} from the list?", rm,
                                     yes="Delete", icon="trash", danger=True))
            return True
        return False

    # --- keys
    def key_menu(self):
        if not os.path.exists(KEY + ".pub"):
            self.app.push(ui.Confirm("SSH key", "Create a new ed25519 key for this device?\n"
                                     "It is stored in ~/.ssh and never leaves the device; only the public "
                                     "half is shared.", self.make_key, yes="Create", icon="key"))
            return
        pub = open(KEY + ".pub").read().strip()
        items = [
            ui.MenuItem("Show public key as QR", lambda: self.app.push(
                ui.QRScreen("Public key", pub, pub)), "qr"),
            ui.MenuItem("Open on phone (copy)", lambda: self.share_text("SSH public key", pub), "phone"),
            ui.MenuItem("Copy key to a host…", self.copy_key, "send", sub="ssh-copy-id, asks the password once"),
            ui.MenuItem("Fingerprint", self.fingerprint, "eye"),
        ]
        self.app.push(ui.Menu("My SSH key", items, icon="key"))

    def make_key(self):
        os.makedirs(os.path.dirname(KEY), mode=0o700, exist_ok=True)
        cmd = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", KEY, "-C",
               f"{getpass.getuser()}@{socket.gethostname()}"]

        def done(rc, out):
            self.refresh()
            if rc == 0:
                self.key_menu()
        self.app.push(ui.Busy("Creating key", cmd, done, icon="key"))

    def fingerprint(self):
        out = subprocess.run(["ssh-keygen", "-l", "-f", KEY + ".pub"], capture_output=True, text=True).stdout
        self.app.push(ui.Message("Fingerprint", out.strip() or "unavailable", "eye", mono=True))

    def share_text(self, title, text):
        from wavekit import phone
        link = phone.PhoneLink(self.app, on_text=lambda t, e: None, share=lambda: text, title=title)
        url = link.start()
        if not url:
            self.app.push(ui.Message("No network", "Connect to a network first.", "wifi"))
            return
        self._link = link
        self.app.push(ui.QRScreen(title, url, f"Scan, then tap Copy on the page.\n\n{url}", "phone"))

    def copy_key(self):
        hosts = load_hosts() + config_hosts()
        if not hosts:
            self.app.toast("Add a host first")
            return

        def go(h):
            argv = ["ssh-copy-id", "-i", KEY + ".pub"]
            if int(h.get("port") or 22) != 22:
                argv += ["-p", str(h["port"])]
            argv.append(f"{h['user']}@{h['host']}" if h.get("user") else h["host"])
            self.app.pop()
            self.app.push(TermScreen("Copy key", lambda c, r: Session(argv, c, r, title="ssh-copy-id"),
                                     icon="key", allow_tabs=False, prefs_key="ssh",
                                     on_all_closed=lambda scr, s: None))
        items = [ui.MenuItem(h.get("name") or h["host"], (lambda h=h: go(h)), "ssh", sub=describe(h)) for h in hosts]
        self.app.push(ui.Menu("Copy key to…", items, icon="send"))

    # --- this device
    def this_device(self):
        self.app.push(DeviceSsh())


def sudo(args, password=None):
    """Run a command as root. -> (ok, wants_password). The user the first-boot setup creates
    needs their password for sudo (only the setup's own account had none)."""
    if password is None:
        cmd, data = ["sudo", "-n", *args], None
    else:
        cmd, data = ["sudo", "-S", "-p", "", *args], password + "\n"
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, text=True, timeout=90,
                           env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        return False, False
    if r.returncode == 0:
        return True, False
    err = r.stderr.lower()
    return False, any(m in err for m in ("password is required", "incorrect password",
                                         "try again", "no password was provided"))


class DeviceSsh(ui.Screen):
    title, icon = "This device", "ippanel"
    hints = (("S", "SSH on/off"), ("Q", "QR"), ("Esc", "Back"))

    def on_show(self):
        self.refresh()

    def refresh(self):
        self.ip = sysinfo.ip_address()
        self.user = getpass.getuser()
        try:
            self.active = subprocess.run(["systemctl", "is-active", "ssh"], capture_output=True,
                                         text=True, timeout=5).stdout.strip() == "active"
        except Exception:
            self.active = False
        self.invalidate()

    def toggle(self, password=None):
        act = "disable" if self.active else "enable"
        self.app.toast("Turning SSH " + ("off…" if self.active else "on…"))

        def work():
            ok, wants = sudo(["systemctl", act, "--now", "ssh"], password)

            def done():
                if ok:
                    self.app.toast("SSH " + ("on" if act == "enable" else "off"))
                elif wants:
                    self.app.push(ui.TextInput(
                        "SSH " + ("on" if act == "enable" else "off"),
                        "Wrong password, try again:" if password is not None else "Your password:",
                        on_done=lambda pw: pw and self.toggle(pw), password=True, icon="key"))
                else:
                    self.app.toast("Needs sudo rights")
                self.refresh()
            self.app.call_soon(done)
        threading.Thread(target=work, daemon=True).start()

    def on_key(self, k):
        if k.char in ("s", "S"):
            self.toggle()
        elif k.char in ("q", "Q") and self.ip:
            self.app.push(ui.QRScreen("Connect", f"ssh://{self.user}@{self.ip}", f"ssh {self.user}@{self.ip}"))
        elif k.is_("esc", "backspace"):
            self.app.pop()

    def draw(self, c):
        c.background()
        c.header(self.title, self.icon)
        y = ui.HEADER + 10
        dot = T.GREEN if self.active else T.RED
        c.rect((14, y + 4, 22, y + 12), 4, fill=dot)
        c.text((30, y), "SSH server " + ("running" if self.active else "off"), "medium", 13)
        y += 26
        c.text((14, y), "From your computer:", "regular", 11, T.DIM)
        y += 16
        cmd = f"ssh {self.user}@{self.ip}" if self.ip else "No network connection"
        c.gradient_outline((10, y, ui.W - 10, y + 26), 5, 1, (10, 12, 22))
        c.text((20, y + 13), cmd, "mono", 12, T.TEXT, "lm")
        y += 36
        c.text((14, y), f"Host name: {socket.gethostname()}", "regular", 11, T.DIM)
        c.footer(self.hints)


def main():
    ui.run_app(SshHome(), "SSH")
