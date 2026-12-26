#!/bin/bash
# Runs as root inside the build guest: install WAVE OS, Claude Code and Gemini CLI.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive HOME=/root
touch /root/.provision-start
step() { echo "== $*"; }

step "apt update"
apt-get update -q
step "dependencies"
apt-get install -y -q --no-install-recommends \
  python3-pyte python3-qrcode fonts-spleen fonts-terminus-otb fonts-inter \
  openssh-client curl ca-certificates xz-utils
step "WAVE OS package"
WAVEOS_NO_RESTART=1 dpkg -i /root/wave.deb /root/waveos-zero.deb

if [ "${WAVE_WITH_CLAUDE:-0}" = 1 ]; then
  # personal images only: Anthropic's terms allow using Claude Code, not redistributing it
  step "Claude Code (native build, installed system-wide)"
  curl -fsSL https://claude.ai/install.sh -o /root/claude-install.sh
  bash /root/claude-install.sh
  bin=$(readlink -f /root/.local/bin/claude)       # .../claude/versions/<version>
  ver=$(basename "$bin")
  install -D -m 0755 "$bin" "/usr/local/lib/claude/$ver"   # keeps the version readable without running it
  ln -sf "/usr/local/lib/claude/$ver" /usr/local/bin/claude
  rm -rf /root/.local/bin/claude /root/.local/share/claude /root/.claude /root/.claude.json* /root/.cache/claude* /root/claude-install.sh
else
  step "Claude Code: not bundled (the Claude Code app installs it from Anthropic on first use)"
fi

step "Node.js LTS (official build: compile cache, so Gemini starts about twice as fast)"
/usr/lib/waveos/wave-node-install /usr/local
npm config set update-notifier false --location=global
npm config set fund false --location=global
npm config set audit false --location=global

step "Gemini CLI"
npm install -g --no-fund --no-audit @google/gemini-cli
npm cache clean --force
rm -rf /root/.npm

step "versions"
if [ -x /usr/local/bin/claude ]; then
  echo "claude $(DISABLE_AUTOUPDATER=1 timeout 120 /usr/local/bin/claude --version 2>/dev/null | head -1)"
else
  echo "claude installed on first use"
fi
echo "gemini $(GEMINI_CLI_NO_RELAUNCH=true timeout 180 gemini --version 2>/dev/null | tail -1)"
echo "node $(node --version)"
apt-get clean
echo "PROVISION OK"
