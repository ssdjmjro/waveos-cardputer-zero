#!/usr/bin/env python3
"""Turn the Flipper-IRDB (CC0) checkout into WAVE's IR library.

out/irdb/<Category>/<Brand>/*.ir   the remotes (without the duplicate _Converted_ tree)
out/universal.json                 per category and button: unique codes, most used first
"""
import json, os, re, shutil, sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from wavekit import irlib  # noqa: E402

SRC = sys.argv[1]
OUT = sys.argv[2]

CATEGORIES = {
    "tv": ["TVs", "Monitors", "Universal_TV_Remotes"],
    "projector": ["Projectors"],
    "audio": ["SoundBars", "Speakers", "Audio_and_Video_Receivers"],
    "ac": ["ACs"],
    "fan": ["Fans", "Air_Purifiers", "Heaters"],
    "light": ["LED_Lighting"],
    "media": ["Streaming_Devices", "Cable_Boxes", "Blu-Ray", "DVD_Players"],
}
BUTTONS = [
    ("power", r"^(power|pwr|on[_ ]?off|power[_ ]?(toggle|on[_ ]?off)|standby|power_?off|off)$"),
    ("vol_up", r"^(vol(ume)?[_ +]*(up|plus|\+)|v\+|vol\+)$"),
    ("vol_dn", r"^(vol(ume)?[_ -]*(down|dn|minus|-)|v-|vol-)$"),
    ("mute", r"^(mute|vol(ume)?[_ ]?mute)$"),
    ("ch_next", r"^((ch|chan|channel|prog|program|p)[_ +]*(up|next|plus|\+))$"),
    ("ch_prev", r"^((ch|chan|channel|prog|program|p)[_ -]*(down|dn|prev|minus|-))$"),
    ("input", r"^(input|source|src|av|tv[_/]?av|input[_ ]?select)$"),
    ("ok", r"^(ok|enter|select)$"),
    ("up", r"^(up|cursor[_ ]?up|arrow[_ ]?up)$"),
    ("down", r"^(down|cursor[_ ]?down|arrow[_ ]?down)$"),
    ("left", r"^(left|cursor[_ ]?left|arrow[_ ]?left)$"),
    ("right", r"^(right|cursor[_ ]?right|arrow[_ ]?right)$"),
    ("menu", r"^(menu|setup|settings)$"),
    ("back", r"^(back|return|exit)$"),
    ("home", r"^(home|smart[_ ]?hub)$"),
    ("play", r"^(play|play[_ ]?pause|pause)$"),
]
LIMIT = {"power": 700}


def canon(name):
    n = name.strip().lower().replace(" ", "_")
    for key, rx in BUTTONS:
        if re.match(rx, n):
            return key
    return None


def main():
    lib = os.path.join(OUT, "irdb")
    if os.path.exists(lib):
        shutil.rmtree(lib)
    files = 0
    counts = defaultdict(lambda: defaultdict(Counter))       # cat -> button -> key -> count
    sample = {}
    for top in sorted(os.listdir(SRC)):
        p = os.path.join(SRC, top)
        if not os.path.isdir(p) or top.startswith(".") or (top.startswith("_") and top != "_Converted_"):
            continue
        for root, _, names in os.walk(p):
            for n in names:
                if not n.lower().endswith(".ir"):
                    continue
                src = os.path.join(root, n)
                rel = os.path.relpath(src, SRC)
                dst = os.path.join(lib, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                files += 1
                cats = [c for c, tops in CATEGORIES.items() if top in tops]
                if top == "_Converted_":
                    # converted from other databases: the universal power-off list and TV remotes
                    if n == "Power_off.ir" or re.search(r"(^|[^a-z])(tv|television)([^a-z]|$)", rel.lower()):
                        cats = ["tv"]
                if not cats:
                    continue
                try:
                    sigs = irlib.load_ir(src)
                except Exception:
                    continue
                seen = set()
                for s in sigs:
                    b = canon(s.get("name", ""))
                    if not b:
                        continue
                    k = irlib.signal_key(s)
                    if (b, k) in seen:
                        continue
                    seen.add((b, k))
                    for c in cats:
                        counts[c][b][k] += 1
                    if k not in sample:
                        sig = {x: s[x] for x in ("type", "protocol", "address", "command", "frequency",
                                                 "duty_cycle", "data") if x in s}
                        sample[k] = sig
    uni = {}
    for c, buttons in counts.items():
        uni[c] = {}
        for b, ctr in buttons.items():
            lim = LIMIT.get(b, 250)
            uni[c][b] = [[n, sample[k]] for k, n in ctr.most_common(lim)]
    with open(os.path.join(OUT, "universal.json"), "w") as f:
        json.dump(uni, f, separators=(",", ":"))
    summary = {c: {b: len(v) for b, v in bs.items()} for c, bs in uni.items()}
    print(f"irdb: {files} remotes copied; universal codes: {json.dumps(summary)}")


if __name__ == "__main__":
    main()
