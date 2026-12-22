"""Small system facts for the header and the apps: battery, clock, IP address."""
import glob, os, socket, subprocess, time


_bat = (0.0, (None, False))


def battery():
    """-> (percent or None, charging bool); re-read at most every 5 s"""
    global _bat
    if time.monotonic() - _bat[0] < 5:
        return _bat[1]
    _bat = (time.monotonic(), _battery())
    return _bat[1]


def _battery():
    cands = sorted(glob.glob("/sys/class/power_supply/*"), key=lambda p: ("bq27" not in p, p))
    for p in cands:
        try:
            if open(os.path.join(p, "type")).read().strip() != "Battery":
                continue
            cap = int(open(os.path.join(p, "capacity")).read().strip())
            st = open(os.path.join(p, "status")).read().strip()
            return cap, st in ("Charging", "Full")
        except (OSError, ValueError):
            continue
    return None, False


def status_text():
    cap, chg = battery()
    t = time.strftime("%H:%M")
    if cap is None:
        return t
    return f"{t}   {'⚡' if chg else ''}{cap}%"


def ip_address():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        pass
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout.split()
        return out[0] if out else None
    except Exception:
        return None


def online(host="1.1.1.1", port=53, timeout=1.5):
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False
