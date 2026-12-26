#!/bin/bash
# Build the WAVE OS firmware image for the CardputerZero:
#   stock M5 image + wave.deb + waveos-zero.deb + Claude Code + Gemini CLI  ->  out/waveos-zero-<date>.img.xz
#
# The stock image is never modified: the work happens in a qcow2 overlay booted in the emulator
# (~/CardputerZero/emu) with the stock first-boot services masked for those boots only.
#   boot 1  provision.sh  installs everything
#   boot 2  finalize.sh   with the stock image attached read-only: restores all per-device and
#                         first-boot state to stock, removes the emulator, trims
# so the real device still runs its own first boot (setup wizard, ssh keys, resize, cloud-init).
#
#   fw/build_fw.sh [--keep] [--resume] [--with-claude]
#     --keep         keep the work overlay (fw/work/state/disk.qcow2) after writing the image
#     --resume       skip boot 1: install the newest waveos-zero package into the overlay a previous
#                    --keep run left, then finalize it again (package fixes without re-provisioning)
#     --with-claude  also preinstall Claude Code. For your own cards only: Anthropic's terms let you
#                    use Claude Code but not redistribute it, so do not publish such an image.
#                    Without it, the Claude Code app installs it from Anthropic on first use.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
EMU=${EMU:-$HOME/CardputerZero/emu}
STOCK=${STOCK:-$HOME/CardputerZero/images/cardputerzero-trixie-arm64-20261119.img}
DEB=$(ls "$ROOT"/dist/waveos-zero_*_arm64.deb | sort -V | tail -1)
APPDEB="$ROOT/dist/wave_$(basename "$DEB" | sed 's/^waveos-zero_//')"     # wave_<same version>_arm64.deb
OUT="$ROOT/out"
WORK=${WORK:-$HERE/work}
export CP0EMU_STATE="$WORK/state"
[ -x "$EMU/qemu/qemu-img" ] && export QEMU_IMG="$EMU/qemu/qemu-img"   # for qcow2_stream.py
CTL="$EMU/cp0ctl.py"
KEEP=0; RESUME=0; WITH_CLAUDE=0
for a in "$@"; do case $a in --keep) KEEP=1;; --resume) RESUME=1;; --with-claude) WITH_CLAUDE=1;;
  *) echo "unknown option $a"; exit 2;; esac; done
log() { printf '\033[1;36m[fw]\033[0m %s\n' "$*"; }

# units that must run on the real device's first boot, not in the build
MASK="LaunchWizard.service userconfig.service cardputerzero-diskid.service rpi-resize.service
      regenerate_ssh_host_keys.service sshswitch.service ssh.service ssh.socket sshd.service
      rpi-eeprom-update.service wayvnc.service wayvnc-control.service vncserver-x11-serviced.service
      cups.service cups.socket cups.path packagekit.service"
APPEND="cloud-init=disabled systemd.firstboot=no"
for u in $MASK; do APPEND="$APPEND systemd.mask=$u"; done

boot() {   # boot [extra emulator args...]
  # 2 GB: apt and npm need room (the emulator's default models the device's ~370 MB)
  ( setsid "$EMU/cp0emu.py" --headless --image "$STOCK" --mem 2048 --ssh-port 2299 --append "$APPEND" "$@" \
      >> "$WORK/emu.log" 2>&1 & )
  sleep 5
  for i in $(seq 120); do
    if timeout 15 "$CTL" sh --timeout 10 'systemctl is-system-running --wait >/dev/null 2>&1; echo up' 2>/dev/null | grep -q up; then
      return 0
    fi
    sleep 5
  done
  log "guest did not come up"; exit 1
}
wait_off() {
  local pid; pid=$(cat "$CP0EMU_STATE/qemu.pid")
  for i in $(seq 300); do kill -0 "$pid" 2>/dev/null || return 0; sleep 2; done
  log "guest did not power off"; exit 1
}
cleanup_emu() { [ -f "$CP0EMU_STATE/qemu.pid" ] && kill "$(cat "$CP0EMU_STATE/qemu.pid")" 2>/dev/null || true; }
trap cleanup_emu EXIT

[ -f "$STOCK" ] || { echo "stock image not found: $STOCK"; exit 1; }
mkdir -p "$OUT"

if [ $RESUME = 0 ]; then
  [ -f "$DEB" ] && [ -f "$APPDEB" ] || { echo "build the packages first: tools/build_pkg.py"; exit 1; }
  rm -rf "$WORK"; mkdir -p "$CP0EMU_STATE"
  log "boot 1: provisioning the stock image with $(basename "$DEB")"
  boot --fresh
  "$CTL" push "$APPDEB" /root/wave.deb >/dev/null
  "$CTL" push "$DEB" /root/waveos-zero.deb >/dev/null
  "$CTL" push "$HERE/provision.sh" /root/provision.sh >/dev/null
  "$CTL" sh "chmod +x /root/provision.sh; systemd-run --quiet --unit=wave-provision --collect --setenv=WAVE_WITH_CLAUDE=$WITH_CLAUDE -p StandardOutput=file:/root/provision.log -p StandardError=file:/root/provision.log /root/provision.sh; echo started"
  last=""
  while :; do           # the guest agent is single-threaded and slow while apt runs: poll gently
    sleep 20
    st=$(timeout 60 "$CTL" sh --timeout 50 'systemctl is-active wave-provision 2>/dev/null; tail -1 /root/provision.log' 2>/dev/null || true)
    line=$(echo "$st" | tail -1)
    [ "$line" != "$last" ] && log "  ${line:0:100}" && last=$line
    echo "$st" | head -1 | grep -qE '^(inactive|failed)$' && break
  done
  "$CTL" pull /root/provision.log "$WORK/provision.log" >/dev/null || true
  grep -q '^PROVISION OK' "$WORK/provision.log" || { log "provisioning failed: see $WORK/provision.log"; tail -30 "$WORK/provision.log"; exit 1; }
  log "provisioned: $(grep -E '^(claude|gemini|node) ' "$WORK/provision.log" | tr '\n' ' ')"
  "$CTL" sh 'systemctl poweroff --no-block; echo bye' >/dev/null || true
  wait_off
else
  [ -f "$CP0EMU_STATE/disk.qcow2" ] || { echo "nothing to resume: $CP0EMU_STATE/disk.qcow2 missing"; exit 1; }
fi

log "boot 2: finalizing with the stock image attached read-only"
: > "$CP0EMU_STATE/serial.log"
boot --extra-disk "$STOCK"
if [ $RESUME = 1 ]; then
  [ -f "$DEB" ] && [ -f "$APPDEB" ] || { echo "build the packages first: tools/build_pkg.py"; exit 1; }
  log "  installing $(basename "$APPDEB") and $(basename "$DEB")"
  "$CTL" push "$APPDEB" /root/wave.deb >/dev/null
  "$CTL" push "$DEB" /root/waveos-zero.deb >/dev/null
  out=$(timeout 900 "$CTL" sh --timeout 890 'WAVEOS_NO_RESTART=1 dpkg -i /root/wave.deb /root/waveos-zero.deb >/root/deb.log 2>&1; echo "rc=$?"; dpkg-query -W -f="\${Version}" waveos-zero' || true)
  echo "$out" | grep -q '^rc=0' || { log "package install failed: $out"; "$CTL" sh 'tail -20 /root/deb.log' || true; exit 1; }
  "$CTL" sh 'rm -f /root/deb.log' >/dev/null || true
  log "  waveos-zero $(echo "$out" | tail -1) installed"
fi
"$CTL" push "$HERE/finalize.sh" /root/finalize.sh >/dev/null
"$CTL" sh 'chmod +x /root/finalize.sh; systemd-run --quiet --unit=wave-finalize /root/finalize.sh; echo ok' >/dev/null || true
wait_off
trap - EXIT
sed -n '/== stock root/,/FINALIZE/p' "$CP0EMU_STATE/serial.log" | tr -d '\r' > "$WORK/finalize.log"
grep -q 'FINALIZE OK' "$WORK/finalize.log" || { log "finalize failed: see $WORK/finalize.log"; tail -20 "$WORK/finalize.log"; exit 1; }
log "finalize log: $WORK/finalize.log"

DATE=$(date +%Y%m%d)
IMG="$OUT/waveos-zero-$DATE.img.xz"
# a personal image (Claude Code inside) gets its own name so it is not mistaken for a release
grep -q '^claude [0-9]' "$WORK/provision.log" 2>/dev/null && IMG="$OUT/waveos-zero-$DATE-personal.img.xz"
log "writing $IMG (streamed, no raw copy on disk)"
"$HERE/qcow2_stream.py" "$CP0EMU_STATE/disk.qcow2" | xz -T0 -6 > "$IMG.part"
[ "${PIPESTATUS[0]}" = 0 ] || { log "stream failed"; rm -f "$IMG.part"; exit 1; }
log "checking it against the build disk as QEMU reads that, 1 GiB at a time"
"$HERE/verify_image.py" "$IMG.part" "$CP0EMU_STATE/disk.qcow2" "${QEMU_IMG:-qemu-img}" "$WORK" > "$WORK/verify.log" 2>&1 \
  || { log "the image does not match the build disk: see $WORK/verify.log"; tail -3 "$WORK/verify.log"; rm -f "$IMG.part"; exit 1; }
mv "$IMG.part" "$IMG"
[ $KEEP = 1 ] || rm -f "$CP0EMU_STATE/disk.qcow2"
( cd "$OUT" && sha256sum "$(basename "$IMG")" > "$(basename "$IMG").sha256" )
log "done: $IMG ($(du -h "$IMG" | cut -f1))"
