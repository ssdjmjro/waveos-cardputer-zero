"""Keyboard input for the CardputerZero TCA8418 keyboard (raw evdev, no dependencies).

The device driver already applies its layers: Fn gives arrows / F-keys / media keys as
standard key codes, Aa is Left Shift, and Sym produces the M5 codes in SYM_CHARS
(e.g. code 26 = '!'). Key events come out as Key(name, char, shift, ctrl, alt).
"""
import glob, os, struct, time

EV_KEY = 1
EVENT = struct.Struct("llHHi")
KB_PATHS = ("/dev/input/cardputer-zero-internal",              # the image's udev name
            "/dev/input/by-path/platform-3f804000.i2c-event")   # the TCA8418 on I2C1

# Sym layer: key code -> character (from the image's cardputerzero keymap)
SYM_CHARS = {
    26: "!", 27: "@", 39: "#", 40: "$", 41: "%", 43: "^", 51: "&", 52: "*", 53: "(", 94: ")",
    55: "~", 69: "`", 70: "_", 71: "-", 72: "+", 73: "=", 74: "[", 75: "]", 76: "{", 77: "}",
    79: ";", 80: ":", 81: "'", 82: '"', 83: "<", 85: ">", 86: "\\", 89: "|", 90: ",", 91: ".",
    92: "/", 93: "?",
}
LETTERS = dict(zip([16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 30, 31, 32, 33, 34, 35, 36, 37, 38,
                    44, 45, 46, 47, 48, 49, 50], "qwertyuiopasdfghjklzxcvbnm"))
DIGITS = dict(zip(range(2, 12), "1234567890"))
NAMED = {
    1: "esc", 14: "backspace", 15: "tab", 28: "enter", 57: "space", 103: "up", 108: "down",
    105: "left", 106: "right", 102: "home", 107: "end", 104: "pgup", 109: "pgdn", 110: "insert",
    111: "delete", 138: "help", 99: "print", 113: "mute", 114: "voldown", 115: "volup",
    164: "playpause", 163: "next", 165: "prev", 224: "brightdown", 225: "brightup",
    59: "f1", 60: "f2", 61: "f3", 62: "f4", 63: "f5", 64: "f6", 65: "f7", 66: "f8", 67: "f9",
    68: "f10", 87: "f11", 88: "f12", 96: "enter",
}
SHIFT, CTRL, ALT = {42, 54}, {29, 97}, {56, 100}
IGNORE = {383, 389, 78}          # Sym / Fn status codes, unused Sym+Aa


class Key:
    __slots__ = ("code", "name", "char", "shift", "ctrl", "alt", "repeat")

    def __init__(self, code, name, char, shift=False, ctrl=False, alt=False, repeat=False):
        self.code, self.name, self.char = code, name, char
        self.shift, self.ctrl, self.alt, self.repeat = shift, ctrl, alt, repeat

    def __repr__(self):
        m = "".join(p for p, on in (("C-", self.ctrl), ("A-", self.alt), ("S-", self.shift)) if on)
        return f"<Key {m}{self.name}{' ' + repr(self.char) if self.char else ''}>"

    def is_(self, *names):
        return self.name in names


def translate(code, shift, ctrl, alt, repeat=False):
    if code in LETTERS:
        c = LETTERS[code]
        return Key(code, c, c.upper() if shift else c, shift, ctrl, alt, repeat)
    if code in DIGITS:
        return Key(code, DIGITS[code], DIGITS[code], shift, ctrl, alt, repeat)
    if code in SYM_CHARS:
        return Key(code, SYM_CHARS[code], SYM_CHARS[code], shift, ctrl, alt, repeat)
    if code in NAMED:
        n = NAMED[code]
        return Key(code, n, " " if n == "space" else None, shift, ctrl, alt, repeat)
    return None


def find_keyboard():
    if os.environ.get("WAVE_KBD"):
        return os.environ["WAVE_KBD"]
    for p in KB_PATHS:
        if os.path.exists(p):
            return p
    for p in sorted(glob.glob("/dev/input/by-path/*-event-kbd")) + sorted(glob.glob("/dev/input/event*")):
        return p
    return None


class Keyboard:
    def __init__(self, path=None):
        self.path = path or find_keyboard()
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        self.held = set()

    def fileno(self):
        return self.fd

    def read(self):
        out = []
        while True:
            try:
                data = os.read(self.fd, EVENT.size * 32)
            except BlockingIOError:
                break
            except OSError:
                break
            if not data:
                break
            for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, typ, code, val = EVENT.unpack_from(data, i)
                if typ != EV_KEY or code in IGNORE:
                    continue
                if code in SHIFT | CTRL | ALT:
                    (self.held.add if val else self.held.discard)(code)
                    continue
                if val == 0:
                    continue
                k = translate(code, bool(self.held & SHIFT), bool(self.held & CTRL),
                              bool(self.held & ALT), val == 2)
                if k:
                    out.append(k)
        return out

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


class ScriptKeyboard:
    """Development stand-in: keys from WAVE_KEYS ("down down enter text:hello wait:1")."""
    def __init__(self, script):
        import queue, threading
        self.q = queue.Queue()
        self.fd, self.w = os.pipe()
        os.set_blocking(self.fd, False)
        self.items = None                    # becomes [] when the script has run out
        def feed():
            for it in script.split():
                if it.startswith("wait:"):
                    time.sleep(float(it[5:])); continue
                if it.startswith("text:"):
                    for ch in it[5:].replace("_", " "):
                        self.q.put(Key(0, ch, ch))
                else:
                    mods = it.split("+"); name = mods[-1]
                    ch = name if len(name) == 1 else (" " if name == "space" else None)
                    self.q.put(Key(0, name, ch, "shift" in mods, "ctrl" in mods, "alt" in mods))
                os.write(self.w, b"x"); time.sleep(0.05)
            time.sleep(float(os.environ.get("WAVE_TAIL", "0.3")))
            self.q.put(None); os.write(self.w, b"x")
        threading.Thread(target=feed, daemon=True).start()

    def fileno(self):
        return self.fd

    def read(self):
        try:
            os.read(self.fd, 4096)
        except OSError:
            pass
        out = []
        while not self.q.empty():
            k = self.q.get()
            if k is None:
                self.items = []
            else:
                out.append(k)
        return out

    def close(self):
        pass


def open_keyboard():
    s = os.environ.get("WAVE_KEYS")
    return ScriptKeyboard(s) if s is not None else Keyboard()
