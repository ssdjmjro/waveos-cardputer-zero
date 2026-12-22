#!/bin/bash
# Dev loop in the emulator: push src, stop the launcher, run a WAVE app as pi.
#   tools/devrun.sh <app> [args]      tools/devrun.sh --launcher   (stop the app, launcher back)
#   tools/devrun.sh --log             (app output)
set -e
cd "$(dirname "$0")/.."
CTL=~/CardputerZero/emu/cp0ctl.py
STOP="systemctl stop wave-dev.service 2>/dev/null; systemctl reset-failed wave-dev.service 2>/dev/null; true"
case "$1" in
  --launcher) $CTL sh "$STOP; systemctl --user -M pi@ start APPLaunch.service; echo launcher back"; exit ;;
  --log) $CTL sh "tail -40 /tmp/wave-dev.log"; exit ;;
esac
tar czf /tmp/wavesrc.tgz --exclude=__pycache__ -C src wavekit waveapps
$CTL push /tmp/wavesrc.tgz /tmp/wavesrc.tgz >/dev/null
$CTL sh "cd /usr/lib/waveos && tar xzf /tmp/wavesrc.tgz && find /usr/lib/waveos -name __pycache__ -prune -exec rm -rf {} + ;
  systemctl --user -M pi@ stop APPLaunch.service 2>/dev/null; $STOP
  systemd-run --quiet --unit=wave-dev --collect -p User=pi -p WorkingDirectory=/home/pi \
    -p StandardOutput=truncate:/tmp/wave-dev.log -p StandardError=truncate:/tmp/wave-dev.log \
    --setenv=XDG_RUNTIME_DIR=/run/user/1000 --setenv=LANG=C.UTF-8 /usr/bin/wave-app $*; echo started $*"
