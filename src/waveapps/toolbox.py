"""WAVE Toolbox: the everyday jobs that otherwise need commands you have to remember.

Edit any text file, flash and format USB drives, sort a messy folder, and look up commands
by what they do ("disk space", "unzip"): pick one, fill in the blanks, and it runs.
"""
import json, os, shlex

from wavekit import theme as T, ui
from wavekit.term import Session, TermScreen
from waveapps import files

PREFS = os.path.expanduser("~/.config/waveos/toolbox.json")
W, H = ui.W, ui.H


def load():
    try:
        with open(PREFS) as f:
            p = json.load(f)
        return p if isinstance(p, dict) else {}
    except (OSError, ValueError):
        return {}


def store(p):
    try:
        os.makedirs(os.path.dirname(PREFS), exist_ok=True)
        with open(PREFS + ".tmp", "w") as f:
            json.dump(p, f, indent=1)
        os.replace(PREFS + ".tmp", PREFS)
        return True
    except OSError:
        return False


def remember(path):
    """Put a file at the top of the recently edited ones."""
    p = load()
    p["recent"] = [path] + [x for x in p.get("recent", []) if x != path][:11]
    store(p)


# -- commands ----------------------------------------------------------------------------------
# {file} {folder}: picked from a list. {Anything else}: typed. All are quoted when filled in.
COMMANDS = [
    # what it does, the command, other words people use for it
    ("How much disk space is left", "df -h -x tmpfs -x devtmpfs", "storage full free size"),
    ("What fills up a folder", "du -xh --max-depth=1 {folder} | sort -rh | head -20", "space big size largest"),
    ("Find the biggest files", "find {folder} -xdev -type f -printf '%s %p\\n' | sort -rn | head -15 | numfmt --to=iec",
     "space large size"),
    ("Find a file by name", "find {folder} -iname '*'{Part of the name}'*' 2>/dev/null", "search locate lost where"),
    ("Find text inside files", "grep -rniI --color=always -- {Text to find} {folder}", "search grep contains word"),
    ("Unpack a zip", "unzip {file} -d {folder}", "extract unzip archive open"),
    ("Unpack a tar.gz or tar.xz", "tar -xvf {file} -C {folder}", "extract untar archive tgz open"),
    ("Zip up a folder", "tar -czvf ~/{Name for the archive}.tar.gz -C {folder} .", "compress pack archive backup tar"),
    ("Make a script runnable", "chmod +x {file}", "permission denied execute chmod run"),
    ("Take ownership of a folder", "sudo chown -R \"$USER\": {folder}", "permission denied owner chown root"),
    ("Install a downloaded app (.deb)", "sudo apt install {file}", "package dpkg deb setup"),
    ("Install a program", "sudo apt install {Program name}", "apt package get add"),
    ("Search for a program", "apt search {What to look for} | less", "apt package find"),
    ("Remove a program", "sudo apt remove {Program name}", "uninstall delete apt package"),
    ("Update everything", "sudo apt update && sudo apt full-upgrade", "upgrade apt system packages"),
    ("Clean up old packages", "sudo apt autoremove && sudo apt clean", "space free apt cache"),
    ("Show my IP address", "ip -brief address", "network wifi ifconfig address"),
    ("Is the internet working", "ping -c 4 1.1.1.1 && ping -c 2 debian.org", "network ping connection test wifi"),
    ("List Wi-Fi networks", "nmcli device wifi list", "wireless scan network"),
    ("Download a file", "cd ~ && curl -fLO --progress-bar {Web address}", "wget curl url get"),
    ("Copy a file to another computer", "scp {file} {user@computer}:", "ssh send transfer scp"),
    ("What is running (top)", "top", "processes cpu memory slow lag htop"),
    ("Memory in use", "free -h", "ram swap"),
    ("Stop a stuck program", "pkill -i -- {Program name}", "kill close frozen hang process"),
    ("How hot is it", "awk '{{printf \"%.1f C\\n\", $1/1000}}' /sys/class/thermal/thermal_zone0/temp", "temperature cpu heat"),
    ("Recent system errors", "journalctl -b -p err --no-pager | tail -40", "log crash problem debug journal"),
    ("Messages from the kernel", "sudo dmesg | tail -40", "usb plugged hardware log driver"),
    ("What is plugged into USB", "lsusb", "device hardware"),
    ("List all disks", "lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS", "drive partition sd usb"),
    ("Check a download (sha256)", "sha256sum {file}", "checksum verify hash"),
    ("Compare two files", "diff --color=always -u {file} {file}", "difference changes diff"),
    ("Show the end of a log file", "tail -n 50 {file}", "read last lines"),
    ("How long has it been on", "uptime -p && date", "time clock boot"),
    ("Restart", "sudo reboot", "reboot power"),
    ("Shut down", "sudo poweroff", "power off turn"),
]
SHOW_END = 'eval "$0"; rc=$?; printf "\\n\\033[2m── %s · press any key ──\\033[0m" "$([ $rc = 0 ] && echo done || echo "failed ($rc)")"; read -rsn1 _'


def blanks(cmd):
    """"tar {file} {{x}}" -> [("tar ", None), ("", "file"), (" {x}", None)]"""
    out, text, i = [], "", 0
    while i < len(cmd):
        if cmd[i:i + 2] in ("{{", "}}"):
            text += cmd[i]
            i += 2
        elif cmd[i] == "{" and "}" in cmd[i:]:
            j = cmd.index("}", i)
            out += [(text, None), ("", cmd[i + 1:j])]
            text, i = "", j + 1
        else:
            text += cmd[i]
            i += 1
    return out + [(text, None)]


def run_command(app, cmd, cwd=None, after=None):
    def ended(scr, s):
        scr.app.pop(scr)
        if after:
            after()
    app.push(TermScreen(T.ellipsize(T.font("medium", 11), cmd, 180),
                        lambda c, r: Session(["bash", "-c", SHOW_END, cmd], c, r, cwd=cwd or os.path.expanduser("~"),
                                             title=cmd.split()[0]),
                        icon="terminal", allow_tabs=False, prefs_key="toolbox", on_all_closed=ended))


class Ready(ui.Screen):
    """The finished command, shown before it runs: seeing it is how it gets remembered."""
    hints = (("⏎", "Run"), ("E", "Change"), ("Esc", "Back"))

    def __init__(self, title, cmd):
        super().__init__()
        self.title, self.cmd, self.icon = title, cmd, "terminal"

    def on_key(self, k):
        if k.is_("enter"):
            run_command(self.app, self.cmd, after=lambda: self.app.pop(self))
        elif k.char in ("e", "E"):
            self.app.push(ui.TextInput("Change the command", "Command", self.cmd,
                                       lambda v: v.strip() and setattr(self, "cmd", v), icon="terminal"))
        elif k.is_("esc", "backspace"):
            self.app.pop(self)

    def draw(self, c):
        c.background()
        c.header(T.ellipsize(T.font("semibold", 13), self.title, 200), self.icon)
        c.text((14, ui.HEADER + 8), "Enter runs this command:", "regular", 11, T.DIM)
        c.tile((10, ui.HEADER + 26, W - 10, H - ui.FOOTER - 8), 7, (10, 10, 11), T.LINE)
        c.wrap((18, ui.HEADER + 33), self.cmd, W - 36, "mono", 11, T.TEXT, 14, 6)
        c.footer(self.hints)


def start_command(app, title, cmd):
    """Ask for each blank in turn, then show the command."""
    parts = blanks(cmd)

    def step(i, done):
        while i < len(parts) and parts[i][1] is None:
            done += parts[i][0]
            i += 1
        if i == len(parts):
            app.push(Ready(title, done))
            return
        what = parts[i][1]

        def got(v):
            if v:
                step(i + 1, done + shlex.quote(v))
        if what == "file":
            files.pick_file(app, got)
        elif what == "folder":
            files.pick_folder(app, got)
        else:
            app.push(ui.TextInput(title, what, "", lambda v: got(v.strip()), icon="terminal"))
    step(0, "")


class Commands(ui.Menu):
    """Type what you want to do; the list narrows to the commands that do it."""
    hints = (("a-z", "Search"), ("⏎", "Open"), ("Tab", "Add your own"), ("Esc", "Back"))

    def __init__(self):
        super().__init__("Commands", [], icon="terminal", empty="Nothing found: Tab adds your own")
        self.q = ""

    def on_show(self):
        self.fill()

    def fill(self):
        own = [(t, c, "", True) for t, c in load().get("commands", [])]
        words = self.q.lower().split()
        rows = []
        for title, cmd, more, mine in own + [(*r, False) for r in COMMANDS]:
            low = title.lower()
            if all(w in low or w in more or w in cmd.lower() for w in words):
                rows.append((sum(w not in low for w in words), title, cmd, mine))
        rows.sort(key=lambda r: r[0])                   # words in the title first
        self.set_items([ui.MenuItem(t, (lambda t=t, c=c, m=m: self.start(t, c, m)), "star" if m else "terminal",
                                    sub="".join(a or f"<{b}>" if b else a for a, b in (blanks(c) if not m else [(c, None)])),
                                    data=(t, c, m)) for _, t, c, m in rows])

    def start(self, title, cmd, mine):
        if mine:
            self.app.push(Ready(title, cmd))            # typed by the user: braces are the shell's
        else:
            start_command(self.app, title, cmd)

    def extra_key(self, k):
        if k.is_("tab"):
            self.add()
        elif k.is_("delete") and self.items and self.items[self.sel].data[2]:
            t, c, _ = self.items[self.sel].data
            self.app.push(ui.Confirm("Delete", f'Take "{t}" off the list?', lambda: self.drop(t, c), yes="Delete",
                                     icon="trash", danger=True))
        elif k.is_("backspace") and self.q:
            self.q = self.q[:-1]
        elif k.is_("esc") and self.q:
            self.q = ""
        elif k.char and not k.ctrl and (self.q or k.char != " "):
            self.q += k.char
        else:
            return False
        self.sel = 0 if not k.is_("tab", "delete") else self.sel
        self.fill()
        return True

    def drop(self, t, c):
        p = load()
        p["commands"] = [x for x in p.get("commands", []) if x != [t, c]]
        store(p)
        self.fill()

    def add(self):
        def named(cmd, title):
            if title.strip():
                p = load()
                p.setdefault("commands", []).insert(0, [title.strip(), cmd])
                self.app.toast("Added. Fn+Delete removes it" if store(p) else "Not saved")
                self.q = ""
                self.fill()
        self.app.push(ui.TextInput("Your own command", "Command", "", lambda cmd: cmd.strip() and self.app.push(
            ui.TextInput("Your own command", "What does it do?", "", lambda t: named(cmd.strip(), t), icon="star")),
            icon="star", help="It is saved in this list, so you never have to remember it."))

    def draw(self, c):
        super().draw(c)
        if self.q:
            files.draw_filter(c, self.q, len(self.items))


# -- edit a file -------------------------------------------------------------------------------
class EditMenu(ui.Menu):
    def __init__(self):
        super().__init__("Edit a file", [], icon="edit")

    def on_show(self):
        from waveapps.editor import open_editor
        items = [ui.MenuItem("Open a file…", lambda: files.pick_file(self.app, lambda p: open_editor(self.app, p)),
                             "folderopen", sub="Any text file, system files too"),
                 ui.MenuItem("New file", self.new, "plus", sub="Pick a folder and a name")]
        for p in load().get("recent", []):
            if os.path.exists(p):
                glyph, _ = files.kind_of(os.path.basename(p), False)
                items.append(ui.MenuItem(os.path.basename(p), (lambda p=p: open_editor(self.app, p)), glyph,
                                         sub=files.pretty(os.path.dirname(p))))
        self.set_items(items)

    def new(self):
        from waveapps.editor import open_editor

        def named(folder, name):
            name = name.strip()
            if not name:
                return
            if "/" in name or name in (".", ".."):
                self.app.toast("A name can't contain /")
                return
            open_editor(self.app, os.path.join(folder, name))
        files.pick_folder(self.app, lambda folder: self.app.push(
            ui.TextInput("New file", "Name, like notes.txt", "", lambda n: named(folder, n), icon="plus")))


def home():
    from waveapps import drives, organize
    m = ui.Menu("Toolbox", [], icon="toolbox")

    def go(cls):
        return lambda: m.app.push(cls())
    m.set_items([
        ui.MenuItem("Edit a file", go(EditMenu), "edit", sub="Notes, scripts, settings"),
        ui.MenuItem("Flash a USB", lambda: drives.Flash(m.app).next(), "bolt", sub="Write an .img or .iso to a USB drive"),
        ui.MenuItem("USB drives", go(drives.Drives), "usb", sub="Open, eject, format"),
        ui.MenuItem("Organize a folder", go(organize.Organize), "grid", sub="Sort files into folders, with undo"),
        ui.MenuItem("Commands", go(Commands), "terminal", sub="Find one by what it does, then run it"),
    ])
    m.hints = (("⏎", "Open"), ("Esc", "Quit"))
    return m


def main():
    ui.run_app(home(), "Toolbox")
