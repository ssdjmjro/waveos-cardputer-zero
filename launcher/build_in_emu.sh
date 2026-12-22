#!/bin/sh
# Build the WAVE home screen (APPLaunch launcher-v0.6.111 + waveos-launcher.patch)
# natively inside the CardputerZero emulator, and copy the binary to
# build/launcher/M5CardputerZero-APPLaunch for tools/build_pkg.py.
#
# Needs a running emulator with ~3 GB RAM:  ../emu/cp0emu.py --headless --mem 3072
# A full build takes about 45 minutes under emulation.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
CTL=${CTL:-$HOME/CardputerZero/emu/cp0ctl.py}
SRC=$HERE/src
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

if [ ! -d "$SRC/.git" ]; then
  git init -q "$SRC"
  git -C "$SRC" remote add origin https://github.com/CardputerZero/launcher.git
  git -C "$SRC" fetch -q --depth 1 origin tag launcher-v0.6.111
  git -C "$SRC" checkout -q launcher-v0.6.111
  git -C "$SRC" submodule update --init --depth 1 SDK
  git -C "$SRC" apply "$HERE/waveos-launcher.patch"
  git -C "$SRC/SDK" apply "$HERE/waveos-sdk.patch"
fi

tar czf "$TMP/src.tgz" -C "$SRC" --exclude=.git --exclude=SDK/doc --exclude=SDK/examples \
  --exclude=projects/APPLaunch/build --exclude=projects/APPLaunch/dist \
  SDK ext_components projects/APPLaunch
cat > "$TMP/build.sh" <<'EOF'
#!/bin/sh
cd /home/pi/wave-launcher/projects/APPLaunch || exit 1
export APPLAUNCH_VERSION=0.6.111 APPLAUNCH_CHANNEL=wave SOURCE_DATE_EPOCH=1797724800
yes Y | scons -j@JOBS@ 2>&1
echo "BUILD_RC $?"
EOF
sed -i "s/@JOBS@/${JOBS:-3}/" "$TMP/build.sh"

"$CTL" push "$TMP/src.tgz" /home/pi/wave-launcher.tgz
"$CTL" push "$TMP/build.sh" /home/pi/build-launcher.sh
"$CTL" sh --timeout 900 '
set -e
apt-get update -q >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
  build-essential pkg-config scons python3-parse python3-requests python3-tqdm git \
  libffi-dev libfreetype-dev libcurl4-openssl-dev libglib2.0-dev libdbus-1-dev \
  libinput-dev libxkbcommon-dev libudev-dev libpng-dev libjpeg-dev libcamera-dev >/dev/null
mkdir -p /home/pi/wave-launcher
tar xzf /home/pi/wave-launcher.tgz -C /home/pi/wave-launcher
rm /home/pi/wave-launcher.tgz
chmod +x /home/pi/build-launcher.sh
chown -R pi:pi /home/pi/wave-launcher /home/pi/build-launcher.sh
systemd-run --quiet --unit=wave-build --collect -p User=pi -p WorkingDirectory=/home/pi \
  --setenv=HOME=/home/pi -p StandardOutput=truncate:/tmp/build.log \
  -p StandardError=truncate:/tmp/build.log /home/pi/build-launcher.sh
echo started'

# the guest agent answers slowly while compiling: poll with generous timeouts
while :; do
  sleep 120
  st=$("$CTL" sh --timeout 170 'systemctl is-active wave-build; grep -c "^CXX\|^CC" /tmp/build.log' 2>/dev/null || echo busy)
  echo "$(date +%H:%M) $(echo "$st" | tr '\n' ' ')"
  case "$st" in inactive*|failed*) break ;; esac
done
"$CTL" sh --timeout 60 'tail -3 /tmp/build.log; grep -q "BUILD_RC 0" /tmp/build.log'
mkdir -p "$ROOT/build/launcher"
"$CTL" pull /home/pi/wave-launcher/projects/APPLaunch/dist/M5CardputerZero-APPLaunch \
  "$ROOT/build/launcher/M5CardputerZero-APPLaunch"
echo "built $ROOT/build/launcher/M5CardputerZero-APPLaunch"
