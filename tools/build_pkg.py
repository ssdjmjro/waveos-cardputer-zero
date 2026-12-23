#!/usr/bin/env python3
"""Build waveos-zero_<ver>_arm64.deb: WAVE apps, theme and home screen for the CardputerZero OS.

Works on the stock M5 image too (it only adds files; the launcher theme is applied with
dpkg-divert so removing the package restores the stock look).
"""
import os, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "1.5.0"
APPLAUNCH_BASE = "0.6.111"     # the APPLaunch release launcher/ builds the WAVE home screen from
STAGE = os.path.join(ROOT, "build", "pkg")
OUTDIR = os.path.join(ROOT, "dist")

APPS = [
    # id, Name, icon glyph, Comment
    ("terminal", "Terminal", "Shell with tabs, small fonts, link QR and phone paste"),
    ("files", "Files", "Browse, view, copy, move, rename and delete files; USB drives"),
    ("ssh", "SSH", "Saved hosts, keys and this device's SSH"),
    ("python", "Python IDE", "Write and run Python: editor with highlighting, shell, pip"),
    ("ir", "IR", "Universal remote, TV off, learn, sniff, library, macros"),
    ("claude", "Claude Code", "Claude Code coding agent"),
    ("gemini", "Gemini", "Gemini CLI coding agent"),
]
# APPLaunch reserves the label "SSH" for its built-in app: use a distinct label
LABEL = {"ssh": "SSH Hosts"}

CONTROL = f"""Package: waveos-zero
Version: {VERSION}
Section: misc
Priority: optional
Architecture: arm64
Maintainer: WAVE OS <waveos@localhost>
Depends: python3, python3-pil, python3-pyte, python3-qrcode, openssh-client, curl, xz-utils,
 fonts-spleen | fonts-terminus-otb, fonts-inter
Suggests: v4l-utils
Description: WAVE OS apps and look for the CardputerZero
 Terminal, SSH, IR (universal remote, TV off, learning, sniffer, 9000-remote library,
 macros), Claude Code and Gemini front ends, plus the WAVE launcher theme and its
 vertical-list home screen (APPLaunch 0.6.111 with a list in place of the carousel).
"""

POSTINST = r"""#!/bin/sh
set -e
IMG=/usr/share/APPLaunch/share/images
THEME=/usr/share/waveos/theme/applaunch
BIN=/usr/share/APPLaunch/bin/M5CardputerZero-APPLaunch
BASE=@BASE@        # APPLaunch release the WAVE home screen is built from

stock_version() { dpkg-query -W -f='${Version}' applaunch 2>/dev/null | sed 's/-.*//'; }
wave_home_active() { dpkg-divert --list "$BIN" 2>/dev/null | grep -q waveos-zero; }
restart_launchers() {    # APPLaunch is a systemd user service: restart it for logged-in users
  [ -z "$WAVEOS_NO_RESTART" ] || return 0
  for uid in $(ls /run/user 2>/dev/null); do
    u=$(id -nu "$uid" 2>/dev/null) || continue
    systemctl --user -M "$u@" daemon-reload >/dev/null 2>&1 || true
    # installed from an app the launcher started (WAVE Terminal, wave-update): restarting the
    # launcher now would kill this very install, so the app restarts it when it closes
    if [ -n "$WAVEOS_DEFER_RESTART" ] || grep -q "user@$uid\.service/.*APPLaunch\.service" /proc/$$/cgroup 2>/dev/null; then
      if [ -d "/run/user/$uid" ]; then
        : > "/run/user/$uid/waveos-relaunch" && chown "$uid" "/run/user/$uid/waveos-relaunch" || true
        echo "waveos-zero: the new home screen starts when you close this app"
      fi
      continue
    fi
    systemctl --user -M "$u@" try-restart APPLaunch.service >/dev/null 2>&1 || true
  done
}
use_stock_home() {       # hand the home screen back to the installed APPLaunch
  wave_home_active || return 0
  rm -f "$BIN"
  dpkg-divert --package waveos-zero --quiet --remove --rename "$BIN"
}

# M5's launcher updater (Settings) installed a different APPLaunch: its own home screen matches
# its files, WAVE's list is built for $BASE. A WAVE OS update for that release brings it back.
if [ "$1" = triggered ]; then
  v=$(stock_version)
  if [ -n "$v" ] && [ "$v" != "$BASE" ] && wave_home_active; then
    use_stock_home
    echo "waveos-zero: APPLaunch $v installed, using its home screen (WAVE's is built for $BASE)"
    restart_launchers
  fi
  exit 0
fi

if [ "$1" = configure ] && [ -d "$IMG" ] && [ -d "$THEME" ]; then
  for f in "$THEME"/*.png; do
    n=$(basename "$f")
    [ -e "$IMG/$n" ] || [ -e "$IMG/$n.stock" ] || continue
    dpkg-divert --package waveos-zero --quiet --add --rename --divert "$IMG/$n.stock" "$IMG/$n"
    cp -f "$f" "$IMG/$n"
  done
fi
# WAVE home screen: APPLaunch $BASE built from source with a vertical list
if [ "$1" = configure ] && [ -e "$BIN" -o -e "$BIN.stock" ] && [ -x /usr/lib/waveos/applaunch-wave ]; then
  v=$(stock_version)
  if [ -z "$v" ] || [ "$v" = "$BASE" ]; then
    dpkg-divert --package waveos-zero --quiet --add --rename --divert "$BIN.stock" "$BIN"
    install -m 0755 /usr/lib/waveos/applaunch-wave "$BIN.new"
    mv -f "$BIN.new" "$BIN"
  else
    use_stock_home
    echo "waveos-zero: APPLaunch $v is installed, keeping its home screen (WAVE's is built for $BASE)"
  fi
fi
if [ "$1" = configure ]; then
  /usr/lib/waveos/waveos-defaults || true
  # earlier builds shipped group-writable folders, and dpkg leaves existing folders as they are
  find /usr/lib/waveos /usr/share/waveos /usr/lib/systemd/user/APPLaunch.service.d -type d -perm /022 \
    -exec chmod go-w {} + 2>/dev/null || true
fi
# WAVE apps run as the desktop user, who cannot write __pycache__ here: precompile once so
# every app start skips recompiling (about 0.5 s per launch on the device)
if [ "$1" = configure ]; then
  python3 -m compileall -q -j 0 /usr/lib/waveos/wavekit /usr/lib/waveos/waveapps >/dev/null 2>&1 || true
fi
# IR: let the desktop user send/receive without sudo
if [ -d /etc/udev/rules.d ]; then udevadm control --reload 2>/dev/null || true; udevadm trigger --subsystem-match=lirc 2>/dev/null || true; fi
# The stock image starts two servers that hand a root shell to anyone on the same network, no
# password asked: adbd (ADB, TCP 5555) and "fio --server" (TCP 8765). Turn them off, once: if the
# owner turns ADB back on later ("sudo systemctl enable --now adbd"), that choice is kept.
HARDENED=/var/lib/waveos/network-services-off-2
if [ "$1" = configure ] && [ ! -e "$HARDENED" ]; then
  # the hotplug helper first: it restarts adbd (which starts it) whenever USB reconnects
  for u in cardputer-adb-hotplug.service adbd.service fio.service; do
    systemctl is-enabled --quiet "$u" 2>/dev/null || systemctl is-active --quiet "$u" 2>/dev/null || continue
    now=--now
    # installing over "adb shell": stopping adbd now would kill this very install
    if [ "$u" = adbd.service ] && grep -q '/adbd\.service' /proc/$$/cgroup 2>/dev/null; then now=""; fi
    systemctl disable $now "$u" >/dev/null 2>&1 || true
    if [ -n "$now" ]; then when=""; else when=" from the next restart"; fi
    echo "waveos-zero: turned off $u$when (it gave a root shell to anyone on the same network)"
  done
  mkdir -p /var/lib/waveos
  rm -f /var/lib/waveos/network-services-off
  : > "$HARDENED"
fi
# SSH takes keys only while an account has a default or easy-to-guess password ("raspberry",
# "pi", the user name): checked before sshd starts and whenever a password changes
if [ "$1" = configure ]; then
  systemctl enable waveos-password-guard.service waveos-password-guard.path >/dev/null 2>&1 || true
  if [ -d /run/systemd/system ]; then
    systemctl daemon-reload >/dev/null 2>&1 || true
    systemctl restart waveos-password-guard.path >/dev/null 2>&1 || true
    systemctl start waveos-password-guard.service >/dev/null 2>&1 || true
    # Raspberry Pi's userconfig dialog now runs only for a userconf.txt (its WAVE drop-in); one
    # already waiting on the invisible tty8 holds multi-user.target, so stop it
    uc=
    for f in /boot/firmware/userconf.txt /boot/firmware/userconf /boot/userconf.txt /boot/userconf; do
      [ -e "$f" ] && uc=1
    done
    if [ -z "$uc" ] && [ "$(systemctl is-active userconfig.service 2>/dev/null)" = activating ]; then
      systemctl stop userconfig.service >/dev/null 2>&1 || true
      systemctl reset-failed userconfig.service >/dev/null 2>&1 || true
    fi
    if [ -s /run/waveos/default-password ]; then
      echo "waveos-zero: SSH takes keys only until a default or easy-to-guess password is changed" \
           "(account: $(tr '\n' ' ' < /run/waveos/default-password | sed 's/ $//'); change it with passwd)"
    fi
  fi
fi
# Wi-Fi country: follow the time zone (M5's image sets AE, United Arab Emirates, on every
# device) until the owner picks one with "wave-wifi country XX"; again at every boot
if [ "$1" = configure ]; then
  systemctl enable waveos-wifi-country.service >/dev/null 2>&1 || true
  if [ -d /run/systemd/system ] && ! ischroot 2>/dev/null; then
    /usr/bin/wave-wifi auto-country || true
  fi
fi
if [ "$1" = configure ]; then
  restart_launchers
fi
exit 0
"""

PRERM = r"""#!/bin/sh
set -e
IMG=/usr/share/APPLaunch/share/images
if [ "$1" = remove ] || [ "$1" = purge ]; then
  for d in $(dpkg-divert --list waveos-zero 2>/dev/null | sed -n 's/^diversion of \(.*\) to .* by waveos-zero$/\1/p'); do
    rm -f "$d"
    dpkg-divert --package waveos-zero --quiet --remove --rename "$d"
  done
fi
if [ "$1" = remove ] || [ "$1" = purge ]; then
  find /usr/lib/waveos -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
  systemctl disable --now waveos-password-guard.path waveos-password-guard.service >/dev/null 2>&1 || true
  systemctl disable waveos-wifi-country.service >/dev/null 2>&1 || true
  rm -f /run/waveos/default-password
  if [ -e /etc/ssh/sshd_config.d/01-waveos-default-password.conf ]; then
    rm -f /etc/ssh/sshd_config.d/01-waveos-default-password.conf
    systemctl try-reload-or-restart ssh.service >/dev/null 2>&1 || true
  fi
fi
exit 0
"""

UDEV = 'SUBSYSTEM=="lirc", GROUP="video", MODE="0660"\n'

# The device's first boot applies systemd presets ("enable" unless a preset says otherwise), and
# that is when the stock image turns these on. They hand a root shell to anyone on the same
# network: adbd (ADB over TCP 5555, no authentication), "fio --server" (TCP 8765, runs commands
# as root), and M5's helper that restarts adbd whenever USB reconnects (restart starts it even
# when disabled). The owner can still turn ADB on: systemctl enable --now adbd cardputer-adb-hotplug
PRESET = """# WAVE OS: off unless the owner turns them on (see the waveos-zero package)
disable cardputer-adb-hotplug.service
disable adbd.service
disable fio.service
# SSH stays off until the first-boot setup's "Enable SSH" says YES (that enables ssh.service).
# Stock enables both from the start, while the image's "pi" account still has the password
# "raspberry"; and the socket keeps port 22 open (starting sshd on demand) even after a NO.
disable ssh.service
disable ssh.socket
# SSH takes keys only while an account has a default or easy-to-guess password
enable waveos-password-guard.service
enable waveos-password-guard.path
# Wi-Fi country from the time zone (M5's image sets AE on every device) until one is picked
enable waveos-wifi-country.service
# Remote desktop and other network servers. Stock never enables these in /etc, but its first
# boot does (Debian's presets enable every unit that is not listed): two VNC servers that take
# any account's password, "pi"/"raspberry" too during setup, and stay on after SSH NO; scanner
# sharing; the NFS portmapper on port 111. Nothing on the device uses them.
disable wayvnc.service
disable wayvnc-control.service
disable vncserver-virtuald.service
disable vncserver-x11-serviced.service
disable saned.socket
# (saned@.service's own Also= line would enable saned.socket again)
disable saned@.service
disable rpcbind.service
disable rpcbind.socket
# NetworkManager runs the network. networkd, also switched on by that first boot, manages no
# link here, and its wait-online check held network-online.target for 2 minutes every boot.
disable systemd-networkd.service
disable systemd-networkd.socket
disable systemd-networkd-wait-online.service
"""

DESKTOP = """[Desktop Entry]
Type=Application
Name={name}
Comment={comment}
Exec=/usr/bin/wave-app {id}
Icon=share/images/waveos-{id}.png
Terminal=false
Categories=Utility;
StartupNotify=false
"""


def copytree(src, dst):
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)


def main():
    if os.path.exists(STAGE):
        shutil.rmtree(STAGE)
    lib = os.path.join(STAGE, "usr/lib/waveos")
    copytree(os.path.join(ROOT, "src/wavekit"), os.path.join(lib, "wavekit"))
    copytree(os.path.join(ROOT, "src/waveapps"), os.path.join(lib, "waveapps"))
    os.makedirs(os.path.join(STAGE, "usr/bin"))
    for tool in ("wave-app", "wave-update", "wave-wifi"):
        shutil.copy(os.path.join(ROOT, "bin", tool), os.path.join(STAGE, "usr/bin", tool))
        os.chmod(os.path.join(STAGE, "usr/bin", tool), 0o755)
    for short in ("wave-ir",):
        p = os.path.join(STAGE, "usr/bin", short)
        with open(p, "w") as f:
            f.write('#!/bin/sh\nexec /usr/bin/wave-app ir "$@"\n')
        os.chmod(p, 0o755)

    theme = os.path.join(ROOT, "build/theme")
    subprocess.check_call([sys.executable, os.path.join(ROOT, "theme/make_theme.py"), theme])
    share = os.path.join(STAGE, "usr/share/waveos")
    copytree(os.path.join(theme, "share/waveos"), share)
    copytree(os.path.join(theme, "applaunch/images"), os.path.join(share, "theme/applaunch"))
    ir = os.path.join(ROOT, "build/ir")
    if os.path.exists(os.path.join(ir, "universal.json")):
        os.makedirs(os.path.join(share, "ir"), exist_ok=True)
        shutil.copy(os.path.join(ir, "universal.json"), os.path.join(share, "ir"))
        copytree(os.path.join(ir, "irdb"), os.path.join(share, "ir/irdb"))
        # entry counts per folder, so the app never walks 4600 folders on the device
        import json
        root = os.path.join(share, "ir/irdb")
        counts, total = {}, 0
        for d, dirs, files in os.walk(root):
            rel = os.path.relpath(d, root)
            counts[rel] = len(dirs) + sum(1 for f in files if f.endswith(".ir"))
            total += sum(1 for f in files if f.endswith(".ir"))
        with open(os.path.join(share, "ir/library.json"), "w") as f:
            json.dump({"remotes": total, "entries": counts}, f, separators=(",", ":"))

    apps_dir = os.path.join(STAGE, "usr/share/APPLaunch/applications")
    img_dir = os.path.join(STAGE, "usr/share/APPLaunch/share/images")
    os.makedirs(apps_dir)
    os.makedirs(img_dir)
    for app_id, name, comment in APPS:
        with open(os.path.join(apps_dir, f"waveos-{app_id}.desktop"), "w") as f:
            f.write(DESKTOP.format(id=app_id, name=LABEL.get(app_id, name), comment=comment))
        shutil.copy(os.path.join(share, "icons", f"{app_id}.png"), os.path.join(img_dir, f"waveos-{app_id}.png"))
    shutil.copy(os.path.join(share, "icons", "m5stack.png"), os.path.join(img_dir, "waveos-m5stack.png"))
    # the home list's wallpaper (the wave), where the launcher reads its images
    shutil.copy(os.path.join(share, "bg", "home.png"), os.path.join(img_dir, "waveos-home.png"))

    launcher = os.path.join(ROOT, "build/launcher/M5CardputerZero-APPLaunch")
    if not os.path.exists(launcher):
        sys.exit("missing " + launcher + " (build it with launcher/build_in_emu.sh)")
    shutil.copy(launcher, os.path.join(lib, "applaunch-wave"))
    os.chmod(os.path.join(lib, "applaunch-wave"), 0o755)

    shutil.copy(os.path.join(ROOT, "src/system/waveos-defaults"), os.path.join(lib, "waveos-defaults"))
    os.chmod(os.path.join(lib, "waveos-defaults"), 0o755)
    shutil.copy(os.path.join(ROOT, "src/system/wave-node-install"), os.path.join(lib, "wave-node-install"))
    os.chmod(os.path.join(lib, "wave-node-install"), 0o755)
    shutil.copy(os.path.join(ROOT, "src/system/password-guard"), os.path.join(lib, "password-guard"))
    os.chmod(os.path.join(lib, "password-guard"), 0o755)
    shutil.copy(os.path.join(ROOT, "src/system/ssh-default-password.txt"), share)
    units = os.path.join(STAGE, "usr/lib/systemd/system")
    os.makedirs(units)
    for unit in ("waveos-password-guard.service", "waveos-password-guard.path", "waveos-wifi-country.service"):
        shutil.copy(os.path.join(ROOT, "src/system", unit), units)
    os.makedirs(os.path.join(units, "userconfig.service.d"))
    shutil.copy(os.path.join(ROOT, "src/system/userconfig-waveos.conf"),
                os.path.join(units, "userconfig.service.d", "waveos.conf"))
    dropin = os.path.join(STAGE, "usr/lib/systemd/user/APPLaunch.service.d")
    os.makedirs(dropin)
    shutil.copy(os.path.join(ROOT, "src/system/applaunch-waveos.conf"), os.path.join(dropin, "waveos.conf"))
    os.makedirs(os.path.join(STAGE, "etc/udev/rules.d"))
    with open(os.path.join(STAGE, "etc/udev/rules.d/70-waveos-lirc.rules"), "w") as f:
        f.write(UDEV)
    os.makedirs(os.path.join(STAGE, "usr/lib/systemd/system-preset"))
    with open(os.path.join(STAGE, "usr/lib/systemd/system-preset/10-waveos.preset"), "w") as f:
        f.write(PRESET)

    deb = os.path.join(STAGE, "DEBIAN")
    os.makedirs(deb)
    with open(os.path.join(deb, "control"), "w") as f:
        f.write(CONTROL)
    for name, body in (("postinst", POSTINST.replace("@BASE@", APPLAUNCH_BASE)), ("prerm", PRERM)):
        p = os.path.join(deb, name)
        with open(p, "w") as f:
            f.write(body)
        os.chmod(p, 0o755)
    # re-check the home screen whenever another package (M5's launcher updater) changes APPLaunch
    with open(os.path.join(deb, "triggers"), "w") as f:
        f.write("interest-noawait /usr/share/APPLaunch/bin\n")
    # system file modes whatever this computer's umask is: dpkg keeps a directory's mode once it
    # exists, so a group-writable one would stay that way on the device
    for top, dirs, files in os.walk(STAGE):
        os.chmod(top, 0o755)
        for name in files:
            p = os.path.join(top, name)
            if not os.path.islink(p):
                os.chmod(p, 0o755 if os.stat(p).st_mode & 0o111 else 0o644)
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, f"waveos-zero_{VERSION}_arm64.deb")
    subprocess.check_call(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", STAGE, out],
                          stdout=subprocess.DEVNULL)
    print(out, os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
