#!/bin/bash
# Runs as root in the build guest, in a second boot that has the untouched stock image attached
# read-only. Puts every piece of per-device / first-boot state back exactly as the stock image
# has it (or removes it if stock has none), removes the emulator, then powers off.
set -uo pipefail
exec >/dev/ttyAMA0 2>&1          # the emulator records the serial console: no log left in the image
fail() { echo "FINALIZE FAILED: $*"; exit 1; }

STOCK=/mnt/stock
mkdir -p $STOCK
dev=""
for d in /dev/vd[a-z]; do
  [ -b "${d}2" ] || continue
  findmnt -n -S "${d}2" >/dev/null && continue
  dev="${d}2"
done
[ -n "$dev" ] || fail "stock image disk not found"
mount -o ro,noload "$dev" $STOCK || fail "cannot mount $dev"
[ -f $STOCK/etc/os-release ] && [ ! -e $STOCK/usr/lib/waveos ] || fail "$dev is not the stock root"
echo "== stock root: $dev"

# state the build boots create or change that the device must create itself on its first boot
RESTORE="
/etc/machine-id /var/lib/dbus/machine-id
/etc/resolv.conf /etc/X11/xorg.conf.d/99-v3d.conf
/etc/wayvnc /etc/vnc/updateid /root/.vnc
/etc/cups/subscriptions.conf /etc/cups/subscriptions.conf.O
/var/lib/NetworkManager /var/lib/upower /var/lib/plymouth /var/lib/PackageKit/transactions.db
/var/lib/systemd/timesync /var/lib/systemd/random-seed /var/lib/systemd/credential.secret
/var/lib/cloud
/home/pi /home/rpi-first-boot-wizard
/root/.gemini /root/.claude /root/.claude.json /root/.local /root/.npm /root/.cache /root/.config
/root/.bash_history /root/.wget-hsts /root/.lesshst
"
# systemd runs "preset-all" on every build boot (machine-id is uninitialized), enabling units stock
# never enabled (systemd-networkd, wayvnc, ...): unit enablement goes back to stock too
echo "== unit enablement that differs from stock (put back to stock)"
for d in /etc/systemd/system /etc/systemd/user; do
  diff -rq --no-dereference "$STOCK$d" "$d" 2>&1 | sed "s|$STOCK||g; s|^|  |" | grep -v cp0emu | head -40
done
RESTORE="/etc/systemd/system /etc/systemd/user $RESTORE"

echo "== restoring first-boot state from stock"
for p in $RESTORE; do
  if [ -e "$STOCK$p" ] || [ -L "$STOCK$p" ]; then
    rm -rf "$p"
    mkdir -p "$(dirname "$p")"
    cp -a "$STOCK$p" "$p" && echo "  stock   $p"
  elif [ -e "$p" ] || [ -L "$p" ]; then
    rm -rf "$p" && echo "  removed $p"
  fi
done
rm -f /etc/ssh/ssh_host_*

# Unit state is changed and checked offline ("systemctl --root"), on the unit and preset files
# themselves: calls to the running systemd time out in the emulator while it is busy, and a failed
# call must never pass as "disabled". The root is a bind mount of /, so it shows the files as the
# image will have them, without the runtime state the build boots keep in /run (they mask ssh).
IMGROOT=/mnt/imgroot
mkdir -p $IMGROOT && mount --bind / $IMGROOT || fail "cannot bind-mount / on $IMGROOT"
unit_state()  { systemctl --root=$IMGROOT is-enabled "$1" 2>/dev/null; }
unit_preset() { systemctl --root=$IMGROOT list-unit-files --no-legend "$1" 2>/dev/null | awk '{print $3}'; }
unit_known()  { [ -n "$(systemctl --root=$IMGROOT list-unit-files --no-legend "$1" 2>/dev/null)" ]; }
set_unit() {      # set_unit enable|disable UNIT: change it now and check it, and its first-boot preset
  local want=${1}d u=$2
  SYSTEMCTL_SKIP_SYSV=1 systemctl --root=$IMGROOT "$1" "$u" 2>&1 | sed 's/^/    /'
  [ "$(unit_state "$u")" = "$want" ] || fail "$u is '$(unit_state "$u")', not $want"
  [ "$(unit_preset "$u")" = "$want" ] || fail "$u: first-boot preset is '$(unit_preset "$u")', not $want"
  echo "  $u: $want, first-boot preset $want"
}

# The stock image enables these on its first boot (systemd presets): adbd (TCP 5555) and
# "fio --server" (TCP 8765) give a root shell to anyone on the same network without a password,
# and cardputer-adb-hotplug restarts adbd whenever USB reconnects. WAVE's preset file keeps them
# off on the device's first boot.
echo "== network root shells stay off"
for u in cardputer-adb-hotplug.service adbd.service fio.service; do
  unit_known "$u" || { echo "  $u: not installed"; continue; }
  set_unit disable "$u"
done

# Stock's first boot also switches on two VNC servers (they take any account's password, the
# image's "pi"/"raspberry" too), scanner sharing and networkd; stock /etc itself enables the NFS
# portmapper on port 111. Nothing on the device uses them; the preset keeps the first boot off them.
echo "== remote desktop, scanner sharing, portmapper and networkd stay off"
for u in wayvnc.service wayvnc-control.service vncserver-virtuald.service vncserver-x11-serviced.service \
         saned.socket rpcbind.service rpcbind.socket \
         systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service; do
  unit_known "$u" || { echo "  $u: not installed"; continue; }
  set_unit disable "$u"
done

# Stock enables SSH from the first boot on, while the image's "pi" account still has the password
# "raspberry", and its socket keeps port 22 open even after the setup's "Enable SSH: NO". In WAVE
# OS SSH is off until that question is answered YES (which enables ssh.service), and the password
# guard keeps SSH to keys only while an account has a default or easy-to-guess password.
echo "== SSH off until the first-boot setup turns it on; password guard on"
set_unit disable ssh.service
set_unit disable ssh.socket
for l in multi-user.target.wants/ssh.service sshd.service sockets.target.wants/ssh.socket; do
  [ -e "/etc/systemd/system/$l" ] || [ -L "/etc/systemd/system/$l" ] && fail "/etc/systemd/system/$l is still there"
done
set_unit enable waveos-password-guard.service
set_unit enable waveos-password-guard.path

# The device's first boot runs systemd's preset-all: it enables every unit whose preset says so,
# and through their Also= lines more (saned@.service would bring saned.socket back). The checks
# above see each unit's own preset only, so run that preset-all here on a scratch copy of /etc
# (an overlay, thrown away after) and check what it leaves.
echo "== the device's first boot, simulated: systemd preset-all on a scratch copy of /etc"
SIM=/run/waveos-presetsim
mkdir -p $SIM/upper $SIM/work
mount -t overlay overlay -o lowerdir=/etc,upperdir=$SIM/upper,workdir=$SIM/work $IMGROOT/etc \
  || fail "cannot mount a scratch /etc"
SYSTEMCTL_SKIP_SYSV=1 systemctl --root=$IMGROOT preset-all --preset-mode=enable-only >/dev/null 2>&1 \
  || { umount $IMGROOT/etc; fail "the simulated preset-all failed"; }
bad=
for u in cardputer-adb-hotplug.service adbd.service fio.service wayvnc.service wayvnc-control.service \
         vncserver-virtuald.service vncserver-x11-serviced.service saned.socket rpcbind.service \
         rpcbind.socket systemd-networkd.service systemd-networkd.socket \
         systemd-networkd-wait-online.service ssh.service ssh.socket; do
  s=$(unit_state "$u")
  case "$s" in disabled|"") ;; *) bad="$bad $u=$s" ;; esac
done
for u in waveos-password-guard.service waveos-password-guard.path; do
  s=$(unit_state "$u"); [ "$s" = enabled ] || bad="$bad $u=$s"
done
n=$(find $SIM/upper -type l | wc -l)
umount $IMGROOT/etc && rm -rf $SIM || fail "cannot remove the scratch /etc"
[ -z "$bad" ] || fail "after the first boot's preset-all:$bad"
echo "  it enables $n more unit links; every unit above stays as set"
umount $IMGROOT && rmdir $IMGROOT
# the SysV links follow (stock keeps them in step with ssh.service; systemd itself ignores them)
_SKIP_SYSTEMD_NATIVE=1 update-rc.d ssh disable >/dev/null 2>&1 || fail "update-rc.d ssh disable failed"
ls /etc/rc[2-5].d/S??ssh >/dev/null 2>&1 && fail "SysV links still start ssh"
rm -f /etc/ssh/sshd_config.d/01-waveos-default-password.conf   # written by the build boots

echo "== emulator pieces"
for stamp in /usr/lib/modules/*/.cp0emu; do       # the emulator's own kernel modules
  [ -e "$stamp" ] && rm -rf "$(dirname "$stamp")" && echo "  removed $(dirname "$stamp")"
done
rm -rf /usr/lib/cp0emu
rm -f /etc/systemd/system/cp0emu-*.service /etc/systemd/system/sysinit.target.wants/cp0emu-*.service
rm -f /etc/udev/rules.d/70-cp0emu-keyboard.rules /etc/modules-load.d/cp0emu.conf
rm -f /etc/pipewire/pipewire.conf.d/50-cp0emu.conf /etc/pipewire/pipewire-pulse.conf.d/50-cp0emu.conf
rmdir /etc/pipewire/pipewire.conf.d /etc/pipewire/pipewire-pulse.conf.d /etc/pipewire 2>/dev/null || true
[ "$(readlink /etc/systemd/system/lightdm.service)" = /dev/null ] && rm -f /etc/systemd/system/lightdm.service

echo "== logs and temp files"
rm -rf /var/log/journal/*/
find /var/log -type f \( -name '*.gz' -o -name '*.[0-9]' -o -name '*.old' \) -delete
find /var/log -type f -exec truncate -s 0 {} +
rm -rf /root/waveos-zero.deb /root/wave.deb /root/provision.sh /root/provision.log /root/.provision-start \
       /tmp/* /var/tmp/* /var/cache/apt/archives/*.deb

echo "== still different from stock in /etc /var/lib /home /root (review: should be package changes only)"
find /etc /var/lib /home /root -xdev -newermt "2026-11-20 00:00" \( -type f -o -type l \) 2>/dev/null \
  | grep -vE '^/var/lib/(dpkg|apt)/|^/etc/(ld.so.cache|alternatives/)' \
  | sort > /tmp/changed.txt
cat /var/lib/dpkg/info/*.list /var/lib/dpkg/info/*.conffiles 2>/dev/null | awk '{print $1}' | sort -u > /tmp/owned.txt
comm -23 /tmp/changed.txt /tmp/owned.txt | sed 's/^/  /' | head -60
rm -f /tmp/changed.txt /tmp/owned.txt

umount $STOCK
echo "== trim free space"
fstrim -v / || true
rm -f /root/finalize.sh
sync
echo "FINALIZE OK"
systemctl poweroff --no-block
