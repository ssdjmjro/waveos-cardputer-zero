#!/bin/bash
# Write a WAVE OS image to a microSD card for the CardputerZero, carefully.
#
#   fw/flash.sh                         list the removable cards that could be written
#   fw/flash.sh /dev/sdX                write the newest out/waveos-zero-*.img.xz to /dev/sdX
#   fw/flash.sh image.img.xz /dev/sdX   write a specific image
#   options: --no-verify (skip reading the card back), --yes-i-am-sure (no typed confirmation)
#
# It only writes to a whole removable USB/SD card that holds no mounted system folder, and that
# is at least as large as the image. It shows the card's model, size and partitions, asks you to
# type the device name, writes the image, then reads it back and compares checksums.
# Raspberry Pi Imager ("Use custom") writes the same .img.xz on Windows and macOS.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
VERIFY=1; ASK=1; IMG=""; DEV=""
for a in "$@"; do
  case $a in
    --no-verify) VERIFY=0 ;;
    --yes-i-am-sure) ASK=0 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    /dev/*) DEV=$a ;;
    *) IMG=$a ;;
  esac
done
say() { printf '\033[1;36m[flash]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[flash]\033[0m %s\n' "$*" >&2; exit 1; }

candidates() {   # whole disks that are removable or on USB/SD
  lsblk -dnpo NAME,TYPE,RM,TRAN,SIZE,MODEL | awk '$2=="disk" && ($3=="1" || $4=="usb" || $4=="mmc" || $1 ~ /mmcblk/)'
}
mountpoints() {  # NAME MOUNTPOINT lines for the card and everything on it (util-linux < 2.37
                 # has no MOUNTPOINTS column, and a silent empty answer would skip the checks)
  lsblk -nlpo NAME,MOUNTPOINTS "$1" 2>/dev/null || lsblk -nlpo NAME,MOUNTPOINT "$1"
}

if [ -z "$DEV" ]; then
  say "removable cards and USB disks:"
  c=$(candidates || true)
  [ -n "$c" ] && echo "$c" | sed 's/^/  /' || echo "  (none: insert the microSD card, then run this again)"
  echo "usage: fw/flash.sh [image.img.xz] /dev/sdX"
  exit 0
fi

# ---- the image
if [ -z "$IMG" ]; then
  IMG=$(ls "$ROOT"/out/waveos-zero-*.img.xz 2>/dev/null | sort | tail -1 || true)
  [ -n "$IMG" ] || die "no image in $ROOT/out: build one with fw/build_fw.sh, or name it"
fi
[ -f "$IMG" ] || die "image not found: $IMG"
case $IMG in *.xz) ;; *) die "expected an .img.xz image: $IMG" ;; esac
if [ -f "$IMG.sha256" ]; then
  say "checking $(basename "$IMG") against its .sha256"
  (cd "$(dirname "$IMG")" && sha256sum -c --quiet "$(basename "$IMG").sha256") || die "the image is damaged (checksum mismatch)"
fi
RAW=$(xz --robot --list "$IMG" | awk '$1=="totals" {print $5}')
[ -n "$RAW" ] && [ "$RAW" -gt 0 ] || die "cannot read the image size (is it a complete .xz file?)"

# ---- the card
[ -b "$DEV" ] || die "$DEV is not a block device"
DEV=$(readlink -f "$DEV")
[ "$(lsblk -dno TYPE "$DEV")" = disk ] || die "$DEV is a partition: give the whole card (e.g. /dev/sdb, /dev/mmcblk0)"
candidates | awk '{print $1}' | grep -qx "$DEV" || die "$DEV is not a removable USB/SD card: refusing"
while read -r mp; do
  case $mp in
    /|/boot|/boot/*|/home|/home/*|/usr|/usr/*|/var|/var/*|/etc|/opt|/srv|/root|\[SWAP\])
      die "$DEV holds the system folder $mp of this computer: refusing" ;;
  esac
done < <(mountpoints "$DEV" | awk '
  /^[[:space:]]/ { sub(/^[[:space:]]+/, ""); if ($0 != "") print; next }   # 2nd, 3rd… mountpoint
  NF > 1 { $1 = ""; print substr($0, 2) }')
mountpoints "$DEV" >/dev/null || die "cannot list what is mounted from $DEV"
SIZE=$(lsblk -bdno SIZE "$DEV")
[ "$SIZE" -ge "$RAW" ] || die "$DEV is $((SIZE / 1000000)) MB, the image needs $((RAW / 1000000)) MB: use a larger card"

echo
say "image : $(basename "$IMG") ($((RAW / 1000000)) MB when written)"
say "card  : $DEV  $(lsblk -dno SIZE,TRAN,VENDOR,MODEL "$DEV" | tr -s ' ')"
lsblk -no NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT "$DEV" | sed 's/^/          /'
echo
echo "  EVERYTHING on $DEV will be erased. Make sure this is your CardputerZero's card."
if [ $ASK = 1 ]; then
  read -r -p "  Type the device name ($(basename "$DEV")) to write it, anything else to stop: " ans
  [ "$ans" = "$(basename "$DEV")" ] || die "stopped: nothing was written"
fi

# ---- write
sudo -v || die "writing the card needs sudo"
for p in $(mountpoints "$DEV" | awk 'NF>1 {print $1}' | sort -u); do
  say "unmounting $p"
  udisksctl unmount -b "$p" >/dev/null 2>&1 || sudo umount "$p" || die "cannot unmount $p: close what uses it"
done
[ -z "$(mountpoints "$DEV" | awk 'NF>1')" ] || die "something on $DEV is still mounted: refusing to write"
SUM=$(mktemp); trap 'rm -f "$SUM"' EXIT
say "writing (several minutes: the card is written in full)"
xz -dc "$IMG" | tee >(sha256sum | cut -d' ' -f1 > "$SUM") |
  sudo dd of="$DEV" bs=4M iflag=fullblock oflag=direct conv=fsync status=progress
sync
for i in 1 2 3 4 5 6 7 8 9 10; do [ -s "$SUM" ] && break; sleep 1; done
want=$(cat "$SUM")

if [ $VERIFY = 1 ]; then
  say "reading the card back to verify"
  sudo blockdev --flushbufs "$DEV" 2>/dev/null || true
  # direct reads: compare what is on the card, not what the computer still has cached
  got=$(sudo dd if="$DEV" bs=4M iflag=direct,count_bytes count="$RAW" status=none | sha256sum | cut -d' ' -f1)
  [ "$got" = "$want" ] || die "VERIFY FAILED: the card does not hold the image (try another card or reader)"
  say "verified: the card matches the image ($want)"
fi
sudo eject "$DEV" 2>/dev/null || udisksctl power-off -b "$DEV" 2>/dev/null || true
say "done: put the card in the CardputerZero and switch it on. The first boot sets it up and asks"
say "for your name, password and SSH settings (a few minutes; it restarts once)."
