"""Claude Code on the CardputerZero."""
import json, os

from waveapps.aicli import CliSpec, run

CLAUDE_JSON = os.path.expanduser("~/.claude.json")


def _load():
    try:
        with open(CLAUDE_JSON) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    tmp = CLAUDE_JSON + ".wave-tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CLAUDE_JSON)


def needs_trust(cwd):
    """Claude Code asks "Trust this folder?" with *No, exit* pre-selected, so a quick Enter
    quits it. WAVE asks first, with a clear prompt, and records the answer for Claude."""
    p = _load().get("projects", {}).get(os.path.realpath(cwd), {})
    return not p.get("hasTrustDialogAccepted")


def mark_trusted(cwd):
    d = _load()
    proj = d.setdefault("projects", {}).setdefault(os.path.realpath(cwd), {})
    proj["hasTrustDialogAccepted"] = True
    _save(d)


def prepare(state):
    """An API key saved in WAVE is one the user chose to use: approve it up front (Claude Code
    otherwise asks, with *No* pre-selected)."""
    key = state.get("api_key")
    if not key:
        return
    tail = key[-20:]
    d = _load()
    r = d.setdefault("customApiKeyResponses", {"approved": [], "rejected": []})
    approved, rejected = r.setdefault("approved", []), r.setdefault("rejected", [])
    if tail in approved and tail not in rejected:
        return
    if tail not in approved:
        approved.append(tail)
    if tail in rejected:
        rejected.remove(tail)
    _save(d)


# Anthropic's native installer. Downloaded first rather than piped into bash, which would end
# with "Done" even when the download failed (no Wi-Fi), and checked for the binary it installs.
_INSTALL = ('t=$(mktemp) || exit 1; '
            'curl -fsSL https://claude.ai/install.sh -o "$t" && bash "$t" && test -x "$HOME/.local/bin/claude"; '
            'rc=$?; rm -f "$t"; exit $rc')

SPEC = CliSpec(
    key="claude", title="Claude Code", icon="claude", binary="claude",
    user_bins=("~/.local/bin/claude",),
    install_cmd=_INSTALL,
    update_cmd=_INSTALL,
    key_env="ANTHROPIC_API_KEY",
    key_help="Only needed for API billing. Signing in with your Claude account works without it.",
    env={"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
    start_hint="Takes a few seconds",
    needs_trust=needs_trust, mark_trusted=mark_trusted, prepare=prepare,
    sign_in_help=(
        "1. Start Claude Code. Press Enter for the theme, then Enter for 'Claude account'.\n"
        "2. A sign-in link appears. Press Fn+H, 'Show link as QR', scan it with your phone "
        "and sign in there.\n"
        "3. Copy the code it shows. Press Fn+H, 'Paste from phone', scan, paste the code, "
        "tick 'press Enter after' and Send.\n"
        "In the emulator, open the link on your computer instead: Fn+H, 'Paste from phone' "
        "lists it, or press Ctrl+V in the emulator window to type the code.\n"
        "With an API key instead: set it in 'API key' (Fn+H pastes it from your phone)."),
)


def main():
    run(SPEC)
