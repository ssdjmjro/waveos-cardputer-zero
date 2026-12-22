"""Infrared toolkit: protocol encoders/decoders, LIRC send/receive, Flipper .ir files.

Signals are dicts in the Flipper Zero format:
  {"name": "Power", "type": "parsed", "protocol": "NEC", "address": 0x07, "command": 0x02}
  {"name": "Power", "type": "raw", "frequency": 38000, "duty_cycle": 0.33, "data": [9000, 4500, ...]}
"""
import array, fcntl, glob, os, struct, time

# ----------------------------------------------------------------------------- LIRC
LIRC_GET_FEATURES = 0x80046900
LIRC_SET_SEND_MODE = 0x40046911
LIRC_SET_REC_MODE = 0x40046912
LIRC_SET_SEND_CARRIER = 0x40046913
LIRC_SET_REC_CARRIER = 0x40046914
LIRC_SET_SEND_DUTY_CYCLE = 0x40046915
LIRC_SET_REC_TIMEOUT = 0x40046918
LIRC_SET_REC_CARRIER_RANGE = 0x4004691F
LIRC_MODE_PULSE, LIRC_MODE_MODE2 = 0x2, 0x4
CAN_SEND_PULSE, CAN_REC_MODE2 = 0x2, 0x40000
CAN_SET_SEND_CARRIER, CAN_SET_SEND_DUTY = 0x100, 0x200
CAN_SET_REC_TIMEOUT, CAN_SET_REC_CARRIER_RANGE = 0x10000000, 0x80000000 >> 0
MODE2_SPACE, MODE2_PULSE, MODE2_FREQ, MODE2_TIMEOUT, MODE2_OVERFLOW = 0, 1, 2, 3, 4
MAX_SAMPLE = 500000          # us; longer gaps are split into several writes


def _ioctl_u32(fd, req, val=None):
    if val is None:
        return struct.unpack("I", fcntl.ioctl(fd, req, b"\0" * 4))[0]
    fcntl.ioctl(fd, req, struct.pack("I", val))


def lirc_devices():
    """-> list of (path, features) for /dev/lirc*"""
    out = []
    for p in sorted(glob.glob("/dev/lirc*")):
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
            try:
                feat = _ioctl_u32(fd, LIRC_GET_FEATURES)
            finally:
                os.close(fd)
            out.append((p, feat))
        except OSError:
            out.append((p, None))
    return out


def find_tx():
    for p, f in lirc_devices():
        if f and f & CAN_SEND_PULSE:
            return p
    return None


def find_rx():
    for p, f in lirc_devices():
        if f and f & CAN_REC_MODE2:
            return p
    return None


class IrError(Exception):
    pass


def transmit(durations, carrier=38000, duty=0.33, device=None):
    """Send pulse/space durations (us, starting with a pulse)."""
    dev = device or find_tx()
    if not dev:
        raise IrError("No IR transmitter found (/dev/lirc*)")
    try:
        fd = os.open(dev, os.O_RDWR)
    except PermissionError:
        raise IrError(f"No permission for {dev}")
    try:
        try:
            feat = _ioctl_u32(fd, LIRC_GET_FEATURES)
        except OSError:
            feat = 0
        if feat & CAN_SET_SEND_CARRIER and carrier:
            try:
                _ioctl_u32(fd, LIRC_SET_SEND_CARRIER, int(carrier))
            except OSError:
                pass
        if feat & CAN_SET_SEND_DUTY and duty:
            try:
                _ioctl_u32(fd, LIRC_SET_SEND_DUTY_CYCLE, max(1, min(99, int(round(duty * 100)))))
            except OSError:
                pass
        # split at very long gaps (repeated frames in raw captures)
        seg = []
        for i, d in enumerate(durations):
            d = max(1, int(d))
            if i % 2 == 1 and d > 50000:
                _write_seg(fd, seg)
                seg = []
                time.sleep(min(d, MAX_SAMPLE) / 1e6)
                continue
            seg.append(min(d, MAX_SAMPLE))
        _write_seg(fd, seg)
    finally:
        os.close(fd)


def _write_seg(fd, seg):
    if len(seg) % 2 == 0:
        seg = seg[:-1]
    if not seg:
        return
    data = array.array("I", seg).tobytes()
    try:
        os.write(fd, data)
    except OSError as e:
        raise IrError(f"IR send failed: {e}")


class Receiver:
    """Mode2 receiver: read() returns completed signals as lists of durations."""

    def __init__(self, device=None, gap_us=40000):
        self.dev = device or find_rx()
        if not self.dev:
            raise IrError("No IR receiver found (/dev/lirc*)")
        try:
            self.fd = os.open(self.dev, os.O_RDONLY | os.O_NONBLOCK)
        except PermissionError:
            raise IrError(f"No permission for {self.dev}")
        try:
            _ioctl_u32(self.fd, LIRC_SET_REC_MODE, LIRC_MODE_MODE2)
        except OSError:
            pass
        try:
            feat = _ioctl_u32(self.fd, LIRC_GET_FEATURES)
        except OSError:
            feat = 0
        if feat & CAN_SET_REC_TIMEOUT:
            try:
                _ioctl_u32(self.fd, LIRC_SET_REC_TIMEOUT, 30000)
            except OSError:
                pass
        if feat & 0x80000000:          # LIRC_CAN_SET_REC_CARRIER_RANGE: accept any carrier
            try:
                _ioctl_u32(self.fd, LIRC_SET_REC_CARRIER_RANGE, 20000)
                _ioctl_u32(self.fd, LIRC_SET_REC_CARRIER, 60000)
            except OSError:
                pass
        self.gap = gap_us
        self.cur, self.freq, self.last = [], None, time.time()

    def fileno(self):
        return self.fd

    def read(self):
        out = []
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            data = b""
        except OSError:
            data = b""
        vals = array.array("I")
        vals.frombytes(data[: len(data) // 4 * 4])
        for v in vals:
            kind, val = v >> 24, v & 0xFFFFFF
            if kind == MODE2_PULSE:
                if self.cur and len(self.cur) % 2 == 0:
                    self.cur.append(val)          # unexpected: two pulses, merge
                elif len(self.cur) % 2 == 1:
                    self.cur[-1] += val
                else:
                    self.cur.append(val)
                self.last = time.time()
            elif kind == MODE2_SPACE:
                if not self.cur:
                    continue
                if val >= self.gap:
                    out.append(self._finish())
                else:
                    self.cur.append(val)
            elif kind == MODE2_FREQ:
                self.freq = val
            elif kind in (MODE2_TIMEOUT, MODE2_OVERFLOW):
                if self.cur:
                    out.append(self._finish())
        return [s for s in out if len(s) >= 3]

    def poll_timeout(self):
        """Call periodically: closes a signal if nothing arrived for a while."""
        if self.cur and time.time() - self.last > self.gap / 1e6 + 0.02:
            s = self._finish()
            return [s] if len(s) >= 3 else []
        return []

    def _finish(self):
        s, self.cur = self.cur, []
        if len(s) % 2 == 0:
            s = s[:-1]
        return s

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


# ----------------------------------------------------------------------------- encoders
def _bits_lsb(value, n):
    return [(value >> i) & 1 for i in range(n)]


def _bits_msb(value, n):
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def _pulse_distance(bits, mark, zero, one):
    out = []
    for b in bits:
        out += [mark, one if b else zero]
    return out


def _manchester(bits, unit, one_first_pulse):
    """-> list of (level, duration) halves; one_first_pulse: '1' = pulse then space (RC6)"""
    halves = []
    for b in bits:
        if (b == 1) == one_first_pulse:
            halves += [(1, unit), (0, unit)]
        else:
            halves += [(0, unit), (1, unit)]
    return halves


def _halves_to_durations(halves):
    out = []
    level = None
    for lvl, d in halves:
        if level == lvl:
            out[-1] += d
        else:
            out.append(d)
            level = lvl
    # must start with a pulse
    first_level = halves[0][0] if halves else 1
    if first_level == 0 and out:
        out = out[1:]
    if len(out) % 2 == 0:
        out = out[:-1]
    return out


def enc_nec_bytes(bs, header=(9000, 4500)):
    bits = []
    for b in bs:
        bits += _bits_lsb(b, 8)
    return list(header) + _pulse_distance(bits, 560, 560, 1690) + [560]


def encode(sig):
    """signal -> (durations, carrier, duty)"""
    if sig.get("type") == "raw":
        return [int(x) for x in sig["data"]], int(sig.get("frequency", 38000)), float(sig.get("duty_cycle", 0.33))
    p = sig.get("protocol", "").upper().replace("-", "")
    a, c = int(sig.get("address", 0)), int(sig.get("command", 0))
    if p == "NEC":
        return enc_nec_bytes([a & 0xFF, ~a & 0xFF, c & 0xFF, ~c & 0xFF]), 38000, 0.33
    if p == "NECEXT":
        cb = [c & 0xFF, ~c & 0xFF] if c <= 0xFF else [c & 0xFF, (c >> 8) & 0xFF]
        return enc_nec_bytes([a & 0xFF, (a >> 8) & 0xFF] + cb), 38000, 0.33
    if p == "NEC32":
        v = (a & 0xFFFF) | ((c & 0xFFFF) << 16)
        return enc_nec_bytes([(v >> (8 * i)) & 0xFF for i in range(4)]), 38000, 0.33
    if p == "SAMSUNG32":
        return enc_nec_bytes([a & 0xFF, a & 0xFF, c & 0xFF, ~c & 0xFF], (4500, 4500)), 38000, 0.33
    if p in ("SIRC", "SIRC15", "SIRC20"):
        nbits = {"SIRC": 5, "SIRC15": 8, "SIRC20": 13}[p]
        bits = _bits_lsb(c, 7) + _bits_lsb(a, nbits)
        frame = [2400, 600]
        for b in bits:
            frame += [1200 if b else 600, 600]
        frame = frame[:-1]
        total = sum(frame)
        out = []
        for i in range(3):              # Sony sends every command three times, 45 ms apart
            out += frame
            if i < 2:
                out.append(max(600, 45000 - total))
        return out, 40000, 0.33
    if p in ("RC5", "RC5X"):
        s2 = 1 if p == "RC5" else (0 if c & 0x40 else 1)
        bits = [1, s2, 0] + _bits_msb(a & 0x1F, 5) + _bits_msb(c & 0x3F, 6)
        return _halves_to_durations(_manchester(bits, 889, one_first_pulse=False)), 36000, 0.33
    if p == "RC6":
        halves = [(1, 2666), (0, 889)]
        halves += _manchester([1, 0, 0, 0], 444, one_first_pulse=True)
        halves += _manchester([0], 889, one_first_pulse=True)        # toggle / trailer bit, double width
        halves += _manchester(_bits_msb(a & 0xFF, 8) + _bits_msb(c & 0xFF, 8), 444, one_first_pulse=True)
        return _halves_to_durations(halves), 36000, 0.33
    if p == "KASEIKYO":
        vendor = a & 0xFFFF
        genre1, genre2, ident = (a >> 16) & 0xF, (a >> 20) & 0xF, (a >> 24) & 0x3
        vp = vendor ^ (vendor >> 8)
        vp = (vp ^ (vp >> 4)) & 0xF
        d = [vendor & 0xFF, vendor >> 8, vp | (genre1 << 4), genre2 | ((c & 0xF) << 4),
             ((c >> 4) & 0x3F) | (ident << 6)]
        d.append(d[2] ^ d[3] ^ d[4])
        bits = []
        for b in d:
            bits += _bits_lsb(b, 8)
        return [3456, 1728] + _pulse_distance(bits, 432, 432, 1296) + [432], 37000, 0.33
    if p == "NEC42":
        # 13-bit address, inverted address, 8-bit command, inverted command, LSB first
        bits = _bits_lsb(a & 0x1FFF, 13) + _bits_lsb(~a & 0x1FFF, 13) + _bits_lsb(c & 0xFF, 8) + _bits_lsb(~c & 0xFF, 8)
        return [9000, 4500] + _pulse_distance(bits, 560, 560, 1690) + [560], 38000, 0.33
    if p == "PIONEER":
        bits = []
        for b in (a & 0xFF, ~a & 0xFF, c & 0xFF, ~c & 0xFF):
            bits += _bits_lsb(b, 8)
        frame = [8500, 4225] + _pulse_distance(bits, 500, 500, 1500) + [500]
        return frame + [26000] + frame, 40000, 0.33      # Pioneer sends each frame twice
    if p == "RCA":
        bits = _bits_msb(a & 0xF, 4) + _bits_msb(c & 0xFF, 8) + _bits_msb(~a & 0xF, 4) + _bits_msb(~c & 0xFF, 8)
        return [4000, 4000] + _pulse_distance(bits, 500, 1000, 2000) + [500], 56000, 0.33
    raise UnsupportedProtocol(f"Protocol {sig.get('protocol')} is not supported (use raw)")


class UnsupportedProtocol(IrError):
    pass


# ----------------------------------------------------------------------------- decoders
def _near(v, target, tol=0.30):
    return abs(v - target) <= target * tol + 60


def _read_pd(d, start, n, mark, zero, one):
    bits = []
    i = start
    for _ in range(n):
        if i + 1 >= len(d):
            return None, i
        if not _near(d[i], mark, 0.45):
            return None, i
        sp = d[i + 1]
        if _near(sp, one, 0.35):
            bits.append(1)
        elif _near(sp, zero, 0.45):
            bits.append(0)
        else:
            return None, i
        i += 2
    return bits, i


def _val(bits):
    return sum(b << i for i, b in enumerate(bits))


def _decode_manchester(d, unit, one_first_pulse, skip_first_space=False):
    """Expand to half-bit levels; returns list of levels (1 = pulse)."""
    levels = []
    lvl = 1
    for x in d:
        n = int(round(x / unit))
        if n < 1 or n > 6:
            return None
        levels += [lvl] * n
        lvl ^= 1
    return levels


def decode(d):
    """durations -> signal dict (parsed if a protocol matches, else None)"""
    if not d or len(d) < 3:
        return None
    # NEC family / Samsung
    for hdr, proto in (((9000, 4500), "NEC"), ((4500, 4500), "SAMSUNG")):
        if _near(d[0], hdr[0], 0.2) and len(d) > 1 and _near(d[1], hdr[1], 0.25):
            bits, _ = _read_pd(d, 2, 32, 560, 560, 1690)
            if bits:
                b = [_val(bits[i * 8:(i + 1) * 8]) for i in range(4)]
                if proto == "SAMSUNG":
                    if b[0] == b[1] and b[2] ^ b[3] == 0xFF:
                        return {"type": "parsed", "protocol": "Samsung32", "address": b[0], "command": b[2]}
                    return {"type": "parsed", "protocol": "NEC32", "address": b[0] | b[1] << 8, "command": b[2] | b[3] << 8}
                if b[0] ^ b[1] == 0xFF and b[2] ^ b[3] == 0xFF:
                    return {"type": "parsed", "protocol": "NEC", "address": b[0], "command": b[2]}
                if b[2] ^ b[3] == 0xFF:
                    return {"type": "parsed", "protocol": "NECext", "address": b[0] | b[1] << 8, "command": b[2]}
                return {"type": "parsed", "protocol": "NECext", "address": b[0] | b[1] << 8, "command": b[2] | b[3] << 8}
        if _near(d[0], 9000, 0.2) and len(d) >= 3 and _near(d[1], 2250, 0.25):
            return {"type": "parsed", "protocol": "NEC", "repeat": True, "address": 0, "command": 0}
    # Kaseikyo
    if _near(d[0], 3456, 0.2) and len(d) > 1 and _near(d[1], 1728, 0.25):
        bits, _ = _read_pd(d, 2, 48, 432, 432, 1296)
        if bits:
            b = [_val(bits[i * 8:(i + 1) * 8]) for i in range(6)]
            if b[5] == b[2] ^ b[3] ^ b[4]:
                vendor = b[0] | b[1] << 8
                genre1, genre2 = b[2] >> 4, b[3] & 0xF
                cmd = (b[3] >> 4) | ((b[4] & 0x3F) << 4)
                ident = b[4] >> 6
                return {"type": "parsed", "protocol": "Kaseikyo",
                        "address": vendor | genre1 << 16 | genre2 << 20 | ident << 24, "command": cmd}
    # RC6 mode 0
    if _near(d[0], 2666, 0.2) and len(d) > 1 and _near(d[1], 889, 0.3):
        levels = _decode_manchester(d[2:], 444, True)
        if levels:
            # start(2) mode(6) trailer(4) addr(16) cmd(16) = 44 halves
            try:
                bits = []
                pos = 0
                def bit(width=1):
                    nonlocal pos
                    a, b = levels[pos], levels[pos + width]
                    pos += 2 * width
                    return 1 if (a == 1 and b == 0) else 0
                start = bit()
                [bit() for _ in range(3)]          # mode bits: skipped
                bit(2)
                data = [bit() for _ in range(16)]
                if start == 1:
                    a = sum(b << (7 - i) for i, b in enumerate(data[:8]))
                    c = sum(b << (7 - i) for i, b in enumerate(data[8:16]))
                    return {"type": "parsed", "protocol": "RC6", "address": a, "command": c}
            except IndexError:
                pass
    # Sony SIRC
    if _near(d[0], 2400, 0.2) and len(d) > 1 and _near(d[1], 600, 0.3) and d[1] < 760:
        bits = []
        i = 2
        while i < len(d):
            p = d[i]
            if _near(p, 1200, 0.3):
                bits.append(1)
            elif _near(p, 600, 0.35):
                bits.append(0)
            else:
                break
            if i + 1 < len(d) and d[i + 1] > 2000:
                i += 1
                break
            i += 2
        n = len(bits)
        if n in (12, 15, 20):
            cmd = _val(bits[:7])
            addr = _val(bits[7:])
            proto = {12: "SIRC", 15: "SIRC15", 20: "SIRC20"}[n]
            return {"type": "parsed", "protocol": proto, "address": addr, "command": cmd}
    # RC5: manchester 889, first bit is 1 (space then pulse; leading space lost)
    if _near(d[0], 889, 0.35) or _near(d[0], 1778, 0.3):
        levels = _decode_manchester(d, 889, False)
        if levels:
            levels = [0] + levels           # restore the lost leading space half
            if len(levels) % 2:
                levels.append(0)
            bits = []
            for i in range(0, len(levels) - 1, 2):
                a, b = levels[i], levels[i + 1]
                if a == b:
                    break
                bits.append(1 if (a == 0 and b == 1) else 0)
            if len(bits) >= 14:
                bits = bits[:14]
                addr = sum(b << (4 - i) for i, b in enumerate(bits[3:8]))
                cmd = sum(b << (5 - i) for i, b in enumerate(bits[8:14]))
                if bits[1] == 0:
                    return {"type": "parsed", "protocol": "RC5X", "address": addr, "command": cmd | 0x40}
                return {"type": "parsed", "protocol": "RC5", "address": addr, "command": cmd}
    return None


def describe(sig):
    if sig.get("type") == "raw":
        n = len(sig.get("data", []))
        return f"RAW · {n} samples · {int(sig.get('frequency', 38000)) // 1000} kHz"
    a, c = int(sig.get("address", 0)), int(sig.get("command", 0))
    aw = 4 if a > 0xFF else 2
    return f"{sig.get('protocol')} · A {a:0{aw}X} · C {c:02X}"


def guess_frequency(sig_durations):
    return 38000


# ----------------------------------------------------------------------------- Flipper .ir files
def _le_bytes(v, n=4):
    return " ".join(f"{(v >> (8 * i)) & 0xFF:02X}" for i in range(n))


def parse_ir(text):
    """-> list of signal dicts"""
    sigs, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "name":
            cur = {"name": v}
            sigs.append(cur)
        elif cur is None:
            continue
        elif k == "type":
            cur["type"] = v.lower()
        elif k == "protocol":
            cur["protocol"] = v
        elif k in ("address", "command"):
            try:
                bs = [int(x, 16) for x in v.split()]
                cur[k] = sum(b << (8 * i) for i, b in enumerate(bs))
            except ValueError:
                cur[k] = 0
        elif k == "frequency":
            cur["frequency"] = int(float(v))
        elif k == "duty_cycle":
            cur["duty_cycle"] = float(v)
        elif k == "data":
            try:
                cur.setdefault("data", []).extend(int(x) for x in v.split())
            except ValueError:
                pass
    return [s for s in sigs if s.get("type") in ("parsed", "raw")]


def format_ir(sigs):
    out = ["Filetype: IR signals file", "Version: 1"]
    for s in sigs:
        out.append("# ")
        out.append(f"name: {s['name']}")
        if s.get("type") == "raw":
            out += ["type: raw", f"frequency: {int(s.get('frequency', 38000))}",
                    f"duty_cycle: {float(s.get('duty_cycle', 0.33)):.6f}",
                    "data: " + " ".join(str(int(x)) for x in s["data"])]
        else:
            out += ["type: parsed", f"protocol: {s['protocol']}", f"address: {_le_bytes(int(s.get('address', 0)))}",
                    f"command: {_le_bytes(int(s.get('command', 0)))}"]
    return "\n".join(out) + "\n"


def load_ir(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_ir(f.read())


def save_ir(path, sigs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        f.write(format_ir(sigs))
    os.replace(path + ".tmp", path)


def send(sig, device=None, repeats=1):
    dur, freq, duty = encode(sig)
    for i in range(repeats):
        transmit(dur, freq, duty, device)
        if i + 1 < repeats:
            time.sleep(0.04)


def signal_key(sig):
    """Identity of a signal for de-duplication."""
    if sig.get("type") == "raw":
        d = sig.get("data", [])
        return ("raw", tuple(int(round(x / 100.0)) for x in d[:24]))
    return (sig.get("protocol", "").upper(), int(sig.get("address", 0)), int(sig.get("command", 0)))
