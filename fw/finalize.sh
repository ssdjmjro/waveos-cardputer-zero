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

# The stock image enables these on its first boot (systemd presets): adbd (TCP 5555) and
# "fio --server" (TCP 8765) give a root shell to anyone on the same network without a password,
# and cardputer-adb-hotplug restarts adbd whenever USB reconnects. WAVE's preset file keeps them
# off on the device's first boot: check that it does, and that nothing enables them now.
echo "== network root shells stay off"
systemctl daemon-reload            # unit files and presets changed since boot: drop cached state
for u in cardputer-adb-hotplug.service adbd.service fio.service; do
  systemctl cat "$u" >/dev/null 2>&1 || { echo "  $u: not installed"; continue; }
  systemctl disable "$u" >/dev/null 2>&1 || true
  p=$(systemctl show -P UnitFilePreset "$u" 2>/dev/null)
  [ "$p" = disabled ] || fail "$u: first-boot preset is '$p', not disabled"
  systemctl is-enabled --quiet "$u" 2>/dev/null && fail "$u is still enabled"
  echo "  $u: off, first-boot preset disabled"
done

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
rm -rf /root/waveos-zero.deb /root/provision.sh /root/provision.log /root/.provision-start \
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
