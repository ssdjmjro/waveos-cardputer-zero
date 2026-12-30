#!/usr/bin/env python3
"""Build the WAVE OS packages for the CardputerZero:

  wave_<ver>_arm64.deb         the apps and the WAVE home screen (the App Store package): it only
                               adds files; the home screen changes only when chosen in the
                               WAVE OS app (wave-home), and removing the package puts M5's back
  waveos-zero_<ver>_arm64.deb  the WAVE OS firmware's system settings (safer network defaults,
                               SSH password guard, Wi-Fi country, wave-update); needs wave and
                               turns the WAVE home screen on
"""
import os, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "1.8.1"
APPLAUNCH_BASE = "0.6.111"     # the APPLaunch release launcher/ builds the WAVE home screen from
STAGE = os.path.join(ROOT, "build", "pkg")              # wave
STAGE_FW = os.path.join(ROOT, "build", "pkg-fw")        # waveos-zero
OUTDIR = os.path.join(ROOT, "dist")
MAINTAINER = "ssdjmjro <190813391+ssdjmjro@users.noreply.github.com>"
HOMEPAGE = "https://github.com/ssdjmjro/waveos-cardputer-zero"

APPS = [
    # id, Name, Comment
    ("terminal", "Terminal", "Shell with tabs, small fonts, link QR and phone paste"),
    ("files", "Files", "Browse, view, copy, move, rename and delete files; USB drives"),
    ("camera", "Camera", "Photos up to 8 MP, video with sound, time-lapse, QR codes, manual controls"),
    ("ssh", "SSH", "Saved hosts, keys and this device's SSH"),
    ("python", "Python IDE", "Write and run Python: editor with highlighting, shell, pip"),
    ("ir", "IR", "Universal remote, TV off, learn, sniff, library, macros"),
    ("claude", "Claude Code", "Claude Code coding agent"),
    ("antigravity", "Antigravity", "Google Antigravity CLI coding agent"),
    ("settings", "Settings", "Wi-Fi, Bluetooth, display, sound, battery, time, storage, security, updates"),
    ("toolbox", "Toolbox", "Edit files, flash and format USB drives, organize folders, find commands"),
    ("store", "Store", "The M5 CardputerZero App Store, in the WAVE look"),
]
# APPLaunch reserves the label "SSH" for its built-in app: use a distinct label
LABEL = {"ssh": "SSH Hosts"}

CONTROL = f"""Package: wave
Version: {VERSION}
Section: misc
Priority: optional
Architecture: arm64
Maintainer: {MAINTAINER}
Homepage: {HOMEPAGE}
Depends: python3, python3-pil, python3-pyte, python3-qrcode, openssh-client, curl, xz-utils,
 fonts-spleen | fonts-terminus-otb, fonts-inter, fdisk, dosfstools
Recommends: exfatprogs, python3-picamera2, python3-simplejpeg, python3-av, python3-numpy, ffmpeg, python3-zxing-cpp
Suggests: v4l-utils
Replaces: waveos-zero (<< 1.7.0)
Description: WAVE OS: eleven apps and a home screen for the CardputerZero
 Terminal, Files, Camera (8 MP photos, video with sound, time-lapse, QR codes),
 SSH Hosts, Python IDE, IR (universal remote, TV off, learning, 9000-remote
 library), Claude Code and Antigravity front ends, Settings (Wi-Fi, Bluetooth,
 display, sound, battery, time, storage, security, updates), Toolbox (text
 editor, USB flashing and formatting, folder sorting, commands by what they do)
 and a Store app that
 browses and installs from the M5 App Store through M5's own Store program. The
 WAVE OS app picks the home screen: WAVE's list (search, M5's apps in one folder)
 or M5's own carousel.
 Unofficial: a community project, not made by M5Stack.
"""

CONTROL_FW = f"""Package: waveos-zero
Version: {VERSION}
Section: misc
Priority: optional
Architecture: arm64
Maintainer: {MAINTAINER}
Homepage: {HOMEPAGE}
Depends: wave (>= {VERSION}), python3
Description: WAVE OS firmware settings for the CardputerZero
 The system side of the WAVE OS image: ADB and fio servers off, SSH keys-only while
 a password is a default one, VNC and other network servers off, Wi-Fi country from
 the time zone, wave-update. Turns the WAVE home screen on (the wave package).
"""

POSTINST = r"""#!/bin/sh
set -e
# M5's launcher updater (Settings) installed another APPLaunch: wave-home hands the home screen
# back to it if the WAVE one is in use (WAVE's is built for one APPLaunch release)
if [ "$1" = triggered ]; then
  /usr/lib/waveos/wave-home trigger || true
  exit 0
fi
if [ "$1" = configure ]; then
  # earlier builds shipped group-writable folders, and dpkg leaves existing folders as they are
  find /usr/lib/waveos /usr/share/waveos -type d \( -perm -020 -o -perm -002 \) -exec chmod go-w {} + 2>/dev/null || true
  # WAVE apps run as the desktop user, who cannot write __pycache__ here: precompile once so
  # every app start skips recompiling (about 0.5 s per launch on the device)
  python3 -m compileall -q -j 0 /usr/lib/waveos/wavekit /usr/lib/waveos/waveapps >/dev/null 2>&1 || true
  # IR: the desktop user sends and receives without sudo (the udev rule)
  udevadm control --reload 2>/dev/null || true
  udevadm trigger --subsystem-match=lirc 2>/dev/null || true
  # the home screen chosen in the WAVE OS app stays after an update; a first install changes
  # nothing until one is chosen there
  /usr/lib/waveos/wave-home reapply || true
fi
exit 0
"""

PRERM = r"""#!/bin/sh
set -e
if [ "$1" = remove ] || [ "$1" = purge ]; then
  # M5's home screen and images back, exactly as they were
  /usr/lib/waveos/wave-home uninstall || true
  find /usr/lib/waveos -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
fi
exit 0
"""

POSTINST_FW = r"""#!/bin/sh
set -e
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
  # the WAVE OS image uses the WAVE home screen unless its owner picked another one
  [ -e /var/lib/waveos/home ] || /usr/lib/waveos/wave-home wave || true
  # 1.7.1 test builds put a restyled copy of M5's Store program in place: put M5's back
  # (WAVE OS now has its own Store app, which uses M5's program for every install)
  /usr/lib/waveos/wave-store remove || true
  # the boot splash: WAVE's picture in M5's splash file (M5's kept as <file>.stock)
  /usr/lib/waveos/wave-splash apply || true
fi
exit 0
"""

PRERM_FW = r"""#!/bin/sh
set -e
if [ "$1" = remove ] || [ "$1" = purge ]; then
  /usr/lib/waveos/wave-store remove || true
  /usr/lib/waveos/wave-splash restore || true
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
Icon=share/images/{icon}.png
Terminal=false
Categories=Utility;
StartupNotify=false
"""


def copytree(src, dst):
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)


def finish(stage, control, scripts, out_name, triggers=None):
    """DEBIAN/ for one package, normal file modes, then dpkg-deb."""
    deb = os.path.join(stage, "DEBIAN")
    os.makedirs(deb)
    with open(os.path.join(deb, "control"), "w") as f:
        f.write(control)
    for name, body in scripts:
        p = os.path.join(deb, name)
        with open(p, "w") as f:
            f.write(body)
        os.chmod(p, 0o755)
    if triggers:
        with open(os.path.join(deb, "triggers"), "w") as f:
            f.write(triggers)
    # system file modes whatever this computer's umask is: dpkg keeps a directory's mode once it
    # exists, so a group-writable one would stay that way on the device
    for top, dirs, files in os.walk(stage):
        os.chmod(top, 0o755)
        for name in files:
            p = os.path.join(top, name)
            if not os.path.islink(p):
                os.chmod(p, 0o755 if os.stat(p).st_mode & 0o111 else 0o644)
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, out_name)
    subprocess.check_call(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", stage, out],
                          stdout=subprocess.DEVNULL)
    print(out, os.path.getsize(out) // 1024, "KB")
    return out


def install(src, dst, mode=0o644):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy(src, dst)
    os.chmod(dst, mode)


def build_wave():
    """The App Store package: every path is named after the package ("wave…"), as the Store's
    install-path policy asks, and nothing runs as root at boot."""
    lib = os.path.join(STAGE, "usr/lib/waveos")
    copytree(os.path.join(ROOT, "src/wavekit"), os.path.join(lib, "wavekit"))
    copytree(os.path.join(ROOT, "src/waveapps"), os.path.join(lib, "waveapps"))
    for tool in ("wave-app", "wave-wifi"):
        install(os.path.join(ROOT, "bin", tool), os.path.join(STAGE, "usr/bin", tool), 0o755)
    with open(os.path.join(STAGE, "usr/bin/wave-ir"), "w") as f:
        f.write('#!/bin/sh\nexec /usr/bin/wave-app ir "$@"\n')
    os.chmod(os.path.join(STAGE, "usr/bin/wave-ir"), 0o755)

    theme = os.path.join(ROOT, "build/theme")
    shutil.rmtree(theme, ignore_errors=True)        # no icons left over from apps since renamed
    subprocess.check_call([sys.executable, os.path.join(ROOT, "theme/make_theme.py"), theme])
    share = os.path.join(STAGE, "usr/share/waveos")
    copytree(os.path.join(theme, "share/waveos"), share)
    copytree(os.path.join(theme, "applaunch/images"), os.path.join(share, "theme/applaunch"))
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from wavekit import glyphs                      # every icon drawn ahead, for quick starts
    print("glyphs.bin:", glyphs.write_atlas(os.path.join(share, "glyphs.bin")), "icons")
    ir = os.path.join(ROOT, "build/ir")
    if os.path.exists(os.path.join(ir, "universal.json")):
        os.makedirs(os.path.join(share, "ir"), exist_ok=True)
        shutil.copy(os.path.join(ir, "universal.json"), os.path.join(share, "ir"))
        copytree(os.path.join(ir, "irdb"), os.path.join(share, "ir/irdb"))
        # the Store rejects any path containing ".." (one remote is named "…Soundbar..ir")
        import re
        for d, dirs, files in os.walk(os.path.join(share, "ir/irdb"), topdown=False):
            for name in files + dirs:
                if ".." in name:
                    os.rename(os.path.join(d, name), os.path.join(d, re.sub(r"\.{2,}", ".", name)))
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
            f.write(DESKTOP.format(id=app_id, name=LABEL.get(app_id, name), comment=comment,
                                   icon=f"waveos-{app_id}"))
        shutil.copy(os.path.join(share, "icons", f"{app_id}.png"), os.path.join(img_dir, f"waveos-{app_id}.png"))
    # The WAVE OS app (home screen choice). The App Store opens applications/<share code>.desktop
    # after installing: share code WAVE -> wave.desktop. (The Store rewrites that file's Exec to
    # /usr/bin/<package> when one exists, so the package ships no /usr/bin/wave.)
    with open(os.path.join(apps_dir, "wave.desktop"), "w") as f:
        # hidden from the home list (its home-screen choice is in Settings > Software); kept so
        # the Store finds the app it installed (share code WAVE)
        f.write(DESKTOP.format(id="wave", name="WAVE OS", comment="Choose the home screen: WAVE's list or M5's carousel",
                               icon="waveos-wave") + "NoDisplay=true\n")
    shutil.copy(os.path.join(share, "icons", "wave.png"), os.path.join(img_dir, "waveos-wave.png"))
    shutil.copy(os.path.join(share, "icons", "m5stack.png"), os.path.join(img_dir, "waveos-m5stack.png"))
    # the home list's wallpaper (the wave), where the launcher reads its images
    shutil.copy(os.path.join(share, "bg", "home.png"), os.path.join(img_dir, "waveos-home.png"))

    launcher = os.path.join(ROOT, "build/launcher/M5CardputerZero-APPLaunch")
    if not os.path.exists(launcher):
        sys.exit("missing " + launcher + " (build it with launcher/build_in_emu.sh)")
    install(launcher, os.path.join(lib, "applaunch-wave"), 0o755)
    with open(os.path.join(ROOT, "src/system/wave-home")) as f:
        helper = f.read().replace("@BASE@", APPLAUNCH_BASE)
    with open(os.path.join(lib, "wave-home"), "w") as f:
        f.write(helper)
    os.chmod(os.path.join(lib, "wave-home"), 0o755)
    for tool in ("waveos-defaults", "wave-node-install", "wave-disk"):
        install(os.path.join(ROOT, "src/system", tool), os.path.join(lib, tool), 0o755)
    os.makedirs(os.path.join(STAGE, "usr/lib/udev/rules.d"))
    with open(os.path.join(STAGE, "usr/lib/udev/rules.d/70-waveos-lirc.rules"), "w") as f:
        f.write(UDEV)
    # re-check the home screen whenever another package (M5's launcher updater) changes APPLaunch
    return finish(STAGE, CONTROL, (("postinst", POSTINST), ("prerm", PRERM)),
                  f"wave_{VERSION}_arm64.deb", "interest-noawait /usr/share/APPLaunch/bin\n")


def build_fw():
    """The firmware image's system settings (not for the App Store: it changes system services)."""
    lib = os.path.join(STAGE_FW, "usr/lib/waveos")
    install(os.path.join(ROOT, "bin/wave-update"), os.path.join(STAGE_FW, "usr/bin/wave-update"), 0o755)
    install(os.path.join(ROOT, "src/system/password-guard"), os.path.join(lib, "password-guard"), 0o755)
    install(os.path.join(ROOT, "src/system/ssh-default-password.txt"),
            os.path.join(STAGE_FW, "usr/share/waveos/ssh-default-password.txt"))
    units = os.path.join(STAGE_FW, "usr/lib/systemd/system")
    for unit in ("waveos-password-guard.service", "waveos-password-guard.path", "waveos-wifi-country.service"):
        install(os.path.join(ROOT, "src/system", unit), os.path.join(units, unit))
    install(os.path.join(ROOT, "src/system/userconfig-waveos.conf"),
            os.path.join(units, "userconfig.service.d", "waveos.conf"))
    install(os.path.join(ROOT, "src/system/applaunch-waveos.conf"),
            os.path.join(STAGE_FW, "usr/lib/systemd/user/APPLaunch.service.d/waveos.conf"))
    os.makedirs(os.path.join(STAGE_FW, "usr/lib/systemd/system-preset"))
    with open(os.path.join(STAGE_FW, "usr/lib/systemd/system-preset/10-waveos.preset"), "w") as f:
        f.write(PRESET)
    with open(os.path.join(ROOT, "src/system/wave-store")) as f:
        helper = f.read().replace("@BASE@", APPLAUNCH_BASE)
    with open(os.path.join(lib, "wave-store"), "w") as f:
        f.write(helper)
    os.chmod(os.path.join(lib, "wave-store"), 0o755)
    # the boot splash (theme/make_splash.py draws it; wave-splash writes it into M5's file)
    subprocess.run([sys.executable, os.path.join(ROOT, "theme/make_splash.py")], check=True,
                   stdout=subprocess.DEVNULL)
    install(os.path.join(ROOT, "theme/out/splash/waveos-splash.rgb565"),
            os.path.join(STAGE_FW, "usr/share/waveos/splash/waveos-splash.rgb565"))
    install(os.path.join(ROOT, "src/system/wave-splash"), os.path.join(lib, "wave-splash"), 0o755)
    # the second boot picture: M5's fb_load draws its built-in M5 logo on the LCD once Linux
    # starts; this drop-in hands it the WAVE picture instead (M5's unit and program untouched)
    install(os.path.join(ROOT, "theme/out/splash/waveos-splash.bmp"),
            os.path.join(STAGE_FW, "usr/share/waveos/splash/waveos-splash.bmp"))
    dropin = os.path.join(STAGE_FW, "usr/lib/systemd/system/fb_load.service.d")
    os.makedirs(dropin, exist_ok=True)
    with open(os.path.join(dropin, "waveos.conf"), "w") as f:
        f.write("[Service]\nExecStart=\n"
                "ExecStart=/usr/sbin/fb_load --keep-open /usr/share/waveos/splash/waveos-splash.bmp\n")
    postinst = POSTINST_FW.replace("@BASE@", APPLAUNCH_BASE)
    return finish(STAGE_FW, CONTROL_FW, (("postinst", postinst), ("prerm", PRERM_FW)),
                  f"waveos-zero_{VERSION}_arm64.deb")


def main():
    for d in (STAGE, STAGE_FW):
        if os.path.exists(d):
            shutil.rmtree(d)
    build_wave()
    build_fw()


if __name__ == "__main__":
    main()
