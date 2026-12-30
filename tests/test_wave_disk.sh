#!/bin/bash
# Checks wave-disk in the emulator, as root:  test_wave_disk.sh /path/to/wave-disk /dev/sdX PART
# ERASES /dev/sdX (a virtual USB drive, 700 MB). The parts are independent and can run at the
# same time on a drive each: flash, format, guard.
D=$1; DEV=$2; PART=$3; T=$(mktemp -d /var/tmp/wdtest.XXXX); bad=0
export SUDO_UID=1000 SUDO_GID=1000
[ "$(lsblk -dno VENDOR "$DEV" | tr -d ' ')" = QEMU ] || { echo "only for the emulator's drive"; exit 1; }
say() { printf '%-46s %s\n' "$1" "$2"; }
run() { timeout 100 "$D" "$@" 2>&1 0<>$T/quiet | tail -1; }
want() { local out; out=$(run "${@:3}"); if [[ $out == *$2* ]]; then say "$1" ok; else say "$1" "FAIL: $out"; bad=1; fi; }
sys=$(findmnt -no SOURCE /); sysdisk=/dev/$(lsblk -no PKNAME "$sys")
mkfifo $T/quiet          # an open input that never says anything
head -c 4M /dev/urandom > $T/a.img; truncate -s 12M $T/a.img
printf 'start=2048, type=c\n' | sfdisk -q $T/a.img; xz -0k $T/a.img; gzip -1k $T/a.img; zstd -q $T/a.img
(cd $T && python3 -m zipfile -c a.zip a.img)
head -c 2M $T/a.img.xz > $T/cut.img.xz; truncate -s 2G $T/big.img; sum=$(sha256sum < $T/a.img)
if [ $PART = guard ]; then
sb=$(head -c 1M "$sysdisk" | sha256sum)
want "refuses the system disk (flash)" "not a USB drive" flash $T/a.img "$sysdisk"
want "refuses the system disk (format)" "not a USB drive" format "$sysdisk" fat32
want "refuses the system partition" "gone" flash $T/a.img "$sys"
want "refuses to mount the system partition" "not a USB drive" mount "$sys"
want "refuses a made-up drive" "gone" format /dev/sdzz fat32
[ "$sb" = "$(head -c 1M "$sysdisk" | sha256sum)" ] && say "system disk untouched" ok || { say "system disk untouched" FAIL; bad=1; }
want "image larger than the drive" "too small" flash $T/big.img $DEV
fi
if [ $PART = flash ]; then
for e in "" .xz .gz .zst; do
  want "flash .img$e" '"ok": true' flash $T/a.img$e $DEV
  [ "$(head -c 12M $DEV | sha256sum)" = "$sum" ] || { say "  content .img$e" FAIL; bad=1; }
done
want "flash .zip" '"ok": true' flash $T/a.zip $DEV
want "damaged image" "damaged" flash $T/cut.img.xz $DEV
fi
if [ $PART = guard ]; then
truncate -s 600M $T/long.img
out=$({ echo secret; sleep 4; echo stop; sleep 5; } | "$D" flash $T/long.img $DEV 2>&1 | tail -1)
[[ $out == *Stopped* ]] && say "stop while writing" ok || { say "stop while writing" "FAIL: $out"; bad=1; }
out=$({ sleep 4; } | "$D" flash $T/long.img $DEV 2>&1 | tail -1)
[[ $out == *Stopped* ]] && say "app gone while writing" ok || { say "app gone while writing" "FAIL: $out"; bad=1; }
fi
if [ $PART = format ]; then
for fs in ext4 exfat fat32; do
  want "format $fs" '"ok": true' format $DEV $fs "My usb! 'x"
  want "  open $fs" "/media/" mount ${DEV}1
  at=$(findmnt -no TARGET ${DEV}1)
  runuser -u pi -- sh -c "echo hi > '$at/f' && cat '$at/f'" | grep -q hi && say "  pi can write ($at)" ok || { say "  pi can write" FAIL; bad=1; }
done
cp $T/a.img "$at/a.img"; want "image stored on the same drive" "same drive" flash "$at/a.img" $DEV
(cd "$at" && sleep 20) & sleep 0.5
want "drive in use" "in use" format $DEV fat32 X; [ -f "$at/a.img" ] && say "  nothing erased" ok || { say "  nothing erased" FAIL; bad=1; }
kill %1; pkill -x sleep -P $!; wait 2>/dev/null
want "eject" '"ok": true' eject $DEV; sleep 1
[ ! -e /sys/block/${DEV#/dev/} ] && [ ! -d "$at" ] && say "  gone, folder removed" ok || { say "  gone, folder removed" FAIL; bad=1; }
fi
rm -rf "$T"; [ $bad = 0 ] && echo "wave-disk $PART: all checks passed" || echo "wave-disk $PART: FAILURES"
