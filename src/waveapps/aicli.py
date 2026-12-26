"""Shared front end for AI coding CLIs (Claude Code, Antigravity) on the CardputerZero.

Start the CLI in a project folder, sign in with the link-as-QR + phone paste helpers,
optionally store an API key, and install / update the CLI.
"""
import json, os, re, shutil, subprocess, threading

from wavekit import ui
from wavekit.term import Session, TermScreen

CONF = os.path.expanduser("~/.config/waveos")
PROJECTS = os.path.expanduser("~/projects")
DEFAULT_PROJECT = os.path.join(PROJECTS, "scratch")
NODE_INSTALL = "/usr/lib/waveos/wave-node-install"


class CliSpec:
    def __init__(self, key, title, icon, binary, install_cmd, update_cmd, key_env, key_help,
                 env=None, args=(), sign_in_help="", user_bins=(), relaunch_code=None, start_hint="",
                 needs_trust=None, mark_trusted=None, prepare=None, fast_node=False,
                 sign_in_flow=None, login_status=None):
        self.key, self.title, self.icon, self.binary = key, title, icon, binary
        self.install_cmd, self.update_cmd = install_cmd, update_cmd
        self.key_env, self.key_help, self.env, self.args = key_env, key_help, env or {}, list(args)
        self.sign_in_help, self.user_bins = sign_in_help, user_bins
        self.relaunch_code, self.start_hint = relaunch_code, start_hint
        self.needs_trust, self.mark_trusted, self.prepare = needs_trust, mark_trusted, prepare
        self.fast_node = fast_node
        # optional: sign_in_flow(home) signs in from WAVE itself (link as QR, code pasted back);
        # login_status(path, env) -> True / False, checked in the background
        self.sign_in_flow, self.login_status = sign_in_flow, login_status


def load_state(spec):
    try:
        with open(os.path.join(CONF, f"{spec.key}.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(spec, st):
    os.makedirs(CONF, exist_ok=True)
    p = os.path.join(CONF, f"{spec.key}.json")
    with open(p + ".tmp", "w") as f:
        json.dump(st, f)
    os.chmod(p + ".tmp", 0o600)
    os.replace(p + ".tmp", p)


def search_path():
    home = os.path.expanduser("~")
    first = [os.path.join(home, ".local", "bin"), "/usr/local/bin"]
    rest = [p for p in os.environ.get("PATH", "/usr/bin:/bin").split(":") if p and p not in first]
    return ":".join(first + rest)


def find_binary(spec):
    for p in spec.user_bins:
        p = os.path.expanduser(p)
        if os.access(p, os.X_OK):
            return p
    return shutil.which(spec.binary, path=search_path())


def version(path):
    """The installed version without starting the CLI (that takes seconds and ~150 MB here):
    Claude Code's native install keeps each build in a folder named after its version, and
    npm packages carry a package.json."""
    real = os.path.realpath(path)
    base = os.path.basename(real)
    if re.fullmatch(r"\d+\.\d+\.\d+(?:[-+.][\w.]+)?", base):
        return base
    d = os.path.dirname(real)
    for _ in range(4):
        pj = os.path.join(d, "package.json")
        if os.path.exists(pj):
            try:
                with open(pj) as f:
                    v = json.load(f).get("version")
                if v:
                    return str(v)
            except (OSError, ValueError):
                pass
        d = os.path.dirname(d)
    try:
        with open(real + ".version") as f:          # written by the firmware build
            return f.read().strip()[:40] or "installed"
    except OSError:
        return "installed"


def node_major():
    node = shutil.which("node", path=search_path())
    if not node:
        return 0
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout
        m = re.match(r"v(\d+)", out.strip())
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


class AiHome(ui.Menu):
    def __init__(self, spec):
        self.spec = spec
        self.state = load_state(spec)
        self.ver = None
        self.node = None
        self.signed_in = None                   # unknown until login_status answers
        self._checking = False
        super().__init__(spec.title, [], icon=spec.icon)
        self.hints = (("⏎", "Open"), ("Esc", "Exit"))

    def on_show(self):
        self.refresh()

    def last_cwd(self):
        cwd = self.state.get("cwd")
        home = os.path.expanduser("~")
        if not cwd or os.path.realpath(cwd) == os.path.realpath(home) or not os.path.isdir(cwd):
            cwd = DEFAULT_PROJECT             # the home folder can't be trusted for good: use a project
        return cwd

    def refresh(self):
        sp = self.spec
        path = find_binary(sp)
        items = []
        if path:
            if self.ver is None:
                self._check_version(path)
            last = self.last_cwd()
            items.append(ui.MenuItem(f"Start {sp.title}", lambda: self.start(last), "play",
                                     sub=f"in {self.short(last)}"))
            items.append(ui.MenuItem("Open a project…", self.pick_project, "folder", sub="~/projects"))
            if sp.sign_in_flow:
                if self.signed_in is None and sp.login_status and not self._checking:
                    self._check_login(path)
                if self.signed_in:
                    items.append(ui.MenuItem("Signed in ✓", self.sign_in, "key", sub="Enter to sign in again"))
                else:
                    items.append(ui.MenuItem("Sign in with Google", self.sign_in, "key",
                                             sub="Scan a QR, paste the code back"))
            else:
                items.append(ui.MenuItem("How to sign in", self.sign_in, "key", sub="Link as QR + paste from phone"))
            has_key = bool(self.state.get("api_key"))
            items.append(ui.MenuItem("API key" + (" ✓" if has_key else ""), self.api_key, "edit",
                                     sub="Saved privately" if has_key else f"Optional: {sp.key_env}"))
            if sp.fast_node and os.access(NODE_INSTALL, os.X_OK):
                if self.node is not None and self.node < 22:
                    items.append(ui.MenuItem("Speed up start", self.install_node, "update",
                                             sub="Newer Node.js (~40 MB download)"))
            items.append(ui.MenuItem("Update", self.update, "update", sub=self.ver))
        else:
            items.append(ui.MenuItem(f"Install {sp.title}", self.install, "download",
                                     sub="Needs internet, a few minutes"))
        self.set_items(items)

    def _check_login(self, path):
        self._checking = True                   # shown as "Sign in" until the answer comes

        def work():
            try:
                ok = bool(self.spec.login_status(path, self.env()))
            except Exception:
                ok = False

            def done():
                self._checking = False
                if ok != self.signed_in:
                    self.signed_in = ok
                    if self.app and self.app.stack and self.app.stack[-1] is self:
                        self.refresh()
            if self.app:
                self.app.call_soon(done)
        threading.Thread(target=work, daemon=True).start()

    def login_changed(self):
        """After a sign-in from WAVE: check again and redraw the menu."""
        self.signed_in = None
        self.refresh()

    def _check_version(self, path):
        self.ver = version(path)
        if self.spec.fast_node and self.node is None:
            self.node = 99                            # unknown yet: no extra item meanwhile

            def work():
                n = node_major()

                def done():
                    self.node = n
                    if self.app and self.app.stack and self.app.stack[-1] is self:
                        self.refresh()
                if self.app:
                    self.app.call_soon(done)
            threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def short(p):
        h = os.path.expanduser("~")
        return "~" + p[len(h):] if p.startswith(h) else p

    def env(self):
        e = dict(self.spec.env)
        e["PATH"] = search_path()
        if self.state.get("api_key"):
            e[self.spec.key_env] = self.state["api_key"]
        for k, v in list(e.items()):
            if isinstance(v, str) and v.startswith("~/"):
                e[k] = os.path.expanduser(v)
        return e

    def start(self, cwd):
        """Start in cwd; first ask (with a clear WAVE prompt) whether the folder is trusted when
        the CLI would otherwise stop at its own trust question."""
        path = find_binary(self.spec)
        if not path:
            self.refresh(); return
        os.makedirs(cwd, exist_ok=True)
        sp = self.spec
        if sp.sign_in_flow and self.signed_in is False and not getattr(self, "_asked_sign_in", False):
            self._asked_sign_in = True              # once per visit: "Start anyway" then means it
            self.app.push(ui.Confirm(
                "Sign in first?",
                f"{sp.title} needs your Google account. Sign in here with a QR code: nothing to "
                "type on the device.",
                self.sign_in, yes="Sign in", no="Start anyway", icon="key",
                on_no=lambda: self.start(cwd)))
            return
        if sp.needs_trust and sp.needs_trust(cwd):
            def yes():
                try:
                    sp.mark_trusted(cwd)
                except Exception as e:
                    self.app.toast(f"Could not save: {e}")
                self._launch(path, cwd)
            self.app.push(ui.Confirm(
                "Trust this folder?",
                f"{self.short(cwd)}\n{sp.title} will be able to read, change and run the files in it. "
                "Only say yes for your own projects.",
                yes, yes="Trust", no="Cancel", icon="key"))
            return
        self._launch(path, cwd)

    def _launch(self, path, cwd):
        sp = self.spec
        self.state["cwd"] = cwd
        save_state(sp, self.state)
        if sp.prepare:
            try:
                sp.prepare(self.state)
            except Exception:
                pass
        env = self.env()

        def make(cols, rows):
            return Session([path] + sp.args, cols, rows, env=env, cwd=cwd, title=sp.title)

        def ended(screen, s):
            pass                       # TermScreen shows "Session ended: Enter restart, Esc back"

        scr = TermScreen(sp.title, make, icon=sp.icon, allow_tabs=True, on_all_closed=ended,
                         prefs_key=sp.key, relaunch_code=sp.relaunch_code, start_hint=sp.start_hint)
        if "%s.size" % sp.key not in scr.prefs:
            scr.size = "small"
            scr._setup_font()
        self.app.push(scr)

    def pick_project(self):
        os.makedirs(DEFAULT_PROJECT, exist_ok=True)
        dirs = sorted(d for d in os.listdir(PROJECTS) if os.path.isdir(os.path.join(PROJECTS, d))
                      and not d.startswith("."))
        items = [ui.MenuItem(d, (lambda d=d: (self.app.pop(), self.start(os.path.join(PROJECTS, d)))), "folder")
                 for d in dirs]
        items.append(ui.MenuItem("New project…", self.new_project, "plus"))
        self.app.push(ui.Menu("Projects", items, icon="folder"))

    def new_project(self):
        def made(name):
            name = name.strip().replace("/", "-").lstrip(".")
            if not name:
                return
            p = os.path.join(PROJECTS, name)
            os.makedirs(p, exist_ok=True)
            self.app.pop()             # projects menu
            self.start(p)
        self.app.push(ui.TextInput("New project", "Folder name", "", made, icon="folder",
                                   help="Created in ~/projects and opened right away."))

    def sign_in(self):
        if self.spec.sign_in_flow:
            self.spec.sign_in_flow(self)
            return
        self.app.push(ui.Message("Signing in", self.spec.sign_in_help, "key"))

    def api_key(self):
        def done(v):
            v = v.strip()
            if v:
                self.state["api_key"] = v
            else:
                self.state.pop("api_key", None)
            save_state(self.spec, self.state)
            self.app.toast("API key saved" if v else "API key removed")
            self.refresh()
        self.app.push(ui.TextInput("API key", self.spec.key_env, self.state.get("api_key", ""), done,
                                   password=True, icon="key", help=self.spec.key_help +
                                   "  Fn+H pastes it from your phone. Leave empty to remove."))

    def _run(self, title, cmd):
        def finished(rc, out):
            self.ver = None
            self.node = None
            self.signed_in = None
            self.app.toast("Done" if rc == 0 else "Failed, see log")
            self.refresh()
        self.app.push(ui.Busy(title, ["/bin/sh", "-c", cmd], finished, icon="download",
                              env={"PATH": search_path()}))

    def install(self):
        self._run(f"Installing {self.spec.title}", self.spec.install_cmd)

    def update(self):
        self._run(f"Updating {self.spec.title}", self.spec.update_cmd)

    def install_node(self):
        self._run("Installing Node.js", f"{NODE_INSTALL} 2>&1")


def run(spec):
    ui.run_app(AiHome(spec), spec.title)
