"""Gemini CLI on the CardputerZero."""
from waveapps.aicli import NODE_INSTALL, CliSpec, run

# Gemini CLI is an npm package: without Node.js, fetch the official build (~40 MB) first
_WITH_NODE = f"{{ command -v npm >/dev/null || {NODE_INSTALL}; }} 2>&1 && "
_NPM = "npm install -g --no-fund --no-audit --prefix ~/.local "

SPEC = CliSpec(
    key="gemini", title="Gemini", icon="gemini", binary="gemini",
    user_bins=("~/.local/bin/gemini",),
    install_cmd=_WITH_NODE + _NPM + "@google/gemini-cli 2>&1",
    update_cmd=_WITH_NODE + _NPM + "@google/gemini-cli@latest 2>&1",
    key_env="GEMINI_API_KEY",
    key_help="Get one free at aistudio.google.com. Or sign in with Google instead.",
    env={
        "NO_BROWSER": "true",
        # Gemini CLI normally starts a second copy of itself to raise its memory limit; on this
        # device that doubles start-up time and RAM for nothing (the limit is already higher).
        # WAVE restarts it itself when it asks (exit code 199, after choosing how to sign in).
        "GEMINI_CLI_NO_RELAUNCH": "true",
        # Node.js 22+ keeps compiled code between runs: later starts are much quicker
        "NODE_COMPILE_CACHE": "~/.cache/waveos/node-compile-cache",
    },
    relaunch_code=199,
    start_hint="The first start takes about half a minute",
    fast_node=True,
    sign_in_help=(
        "1. Start Gemini, trust the folder (Enter), then choose 'Sign in with Google' "
        "(or set an API key here first, then no sign-in is needed).\n"
        "2. Gemini restarts and shows a link. Press Fn+H, 'Show link as QR', open it on your phone "
        "and sign in.\n"
        "3. Copy the code, press Fn+H, 'Paste from phone', paste it, tick 'press Enter after' and Send.\n"
        "In the emulator: Fn+H, 'Paste from phone' lists the link for your computer, and Ctrl+V in "
        "the emulator window types the code."),
)


def main():
    run(SPEC)
