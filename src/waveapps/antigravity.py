"""Google Antigravity CLI (agy) on the CardputerZero.

agy is one native arm64 program (~350 MB on disk, ~120 MB of memory while it runs), installed
from Google into ~/.local/bin the first time the app is opened. Sign-in happens in WAVE: `agy
login --no-browser` prints Google's sign-in link, shown here as a QR code; the code Google
gives back is pasted from the phone and handed to agy.
"""
import os, re, subprocess, threading, time

from wavekit import ui
from waveapps.aicli import CliSpec, find_binary, run, search_path

# Google's own installer: it checks the download against the release's SHA-512 and puts the
# binary in ~/.local/bin/agy (it stops early if agy is there already: updates go by `agy update`)
_INSTALL = "curl -fsSL https://antigravity.google/cli/install.sh | bash 2>&1"
_UPDATE = '"$HOME/.local/bin/agy" update 2>&1'

ENV = {
    # agy keeps a second copy of itself running to update in the background (~57 MB here);
    # WAVE's Update item does that instead, when asked
    "AGY_CLI_DISABLE_AUTO_UPDATE": "1",
    # more of the 53x12 screen for the conversation
    "AGY_CLI_HIDE_LOGO": "1",
    "AGY_CLI_HIDE_ACCOUNT_INFO": "1",
    # no desktop, so no system keyring: keep the sign-in in agy's own file
    "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
}

URL_RE = re.compile(r"https://accounts\.google\.com/\S+")
_login = {"proc": None}


def login_status(path, env):
    """agy login --status: 0 when signed in (about half a second, nothing on screen)"""
    e = dict(os.environ)
    e.update(env)
    try:
        return subprocess.run([path, "login", "--status"], env=e, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=60).returncode == 0
    except Exception:
        return False


def _why(lines):
    """agy's error, in a sentence (it prints the Go log line and the OAuth reply)"""
    text = " ".join(lines)
    if "invalid_grant" in text:
        return ("Google didn't accept that code. A code works once and only for a few minutes: "
                "choose Sign in with Google again and paste the new code.")
    if "access to Antigravity" in text:
        return "This Google account doesn't have access to Antigravity. Try another account."
    errs = [l.split("Error:", 1)[1].strip() for l in lines if "Error:" in l]
    if errs:
        return errs[-1][:240]
    return "agy didn't accept the code. Check Wi-Fi and try again."


def _stop_login():
    p = _login.get("proc")
    _login["proc"] = None
    if p and p.poll() is None:
        try:
            p.kill()
        except OSError:
            pass


def sign_in(home):
    """Google sign-in without a browser on the device: QR of the link, then the code."""
    app = home.app
    path = find_binary(home.spec)
    if not path:
        home.refresh()
        return
    _stop_login()
    env = dict(os.environ)
    env.update(home.env())
    env["PATH"] = search_path()
    try:
        proc = subprocess.Popen([path, "login", "--no-browser"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                cwd=os.path.expanduser("~"), text=True, bufsize=1)
    except OSError as e:
        app.push(ui.Message("Couldn't start agy", str(e), "key"))
        return
    _login["proc"] = proc
    out = []
    state = {"sent": False, "link": None, "url": None}
    app.toast("Getting the sign-in link…", 60)

    def read_link():
        url = None
        t0 = time.monotonic()
        for line in proc.stdout:              # agy prints the link, then waits for the code
            out.append(line.rstrip())
            m = URL_RE.search(line)
            if m:
                url = m.group(0)
                break
            if time.monotonic() - t0 > 60:
                break
        app.call_soon(lambda: got_link(url))

    def got_link(url):
        app.toast_until = 0                    # the "Getting the link" note must not cover the QR
        if _login.get("proc") is not proc:
            return
        if not url:
            _stop_login()
            detail = "\n".join(l for l in out if l.strip())[-300:] or "No sign-in link came back."
            app.push(ui.Message("Couldn't sign in", detail + "\n\nCheck Wi-Fi, then try again.", "key"))
            return
        state["url"] = url
        # under the QR: the code prompt on the device (Esc on the QR shows it)
        prompt = ui.TextInput("Sign in with Google", "Code from Google", "", lambda v: send_code(v),
                              icon="key", help="Paste the code Google shows after you sign in. "
                              "Fn+H pastes it from your phone.")
        app.push(prompt)
        # Google's link is ~600 characters: as a QR code each square would be one pixel. The
        # QR opens a short page on the device instead (phone link), with the Google link as a
        # button and a box to send the code straight back.
        from wavekit import phone
        link = phone.PhoneLink(app, on_text=lambda text, enter: app.call_soon(lambda: from_phone(text)),
                               links=lambda: [url], title="Antigravity sign-in")
        short = link.start()
        state["link"] = link
        where = "on your computer" if phone.in_emulator() else "with your phone (same Wi-Fi)"
        if short:
            app.push(ui.QRScreen("Sign in with Google", short,
                                 f"Open {where}. Tap the Google link, sign in, copy the code, paste it "
                                 "back on that page and Send.", "key"))
        else:                                  # no network for the page: the long link itself
            app.push(ui.QRScreen("Sign in with Google", url,
                                 "Scan, sign in to Google and copy the code. Then press Esc and paste it.", "key"))

        def from_phone(text):
            for scr in list(app.stack):        # the QR and the prompt are done with
                if scr is prompt or isinstance(scr, ui.QRScreen):
                    app.pop(scr)
            send_code(text)

        def give_up():                         # the code prompt was left with Esc: tidy up later
            time.sleep(600)
            if _login.get("proc") is proc and not state["sent"]:
                _stop_login()
                if state["link"]:
                    state["link"].stop()
        threading.Thread(target=give_up, daemon=True).start()

    def send_code(code):
        code = code.strip()
        if state["sent"]:
            return
        if state["link"]:
            state["link"].stop()
            state["link"] = None
        if _login.get("proc") is not proc or proc.poll() is not None:
            app.push(ui.Message("Sign-in expired", "Start it again from the Antigravity menu.", "key"))
            return
        if not code:
            _stop_login()
            return
        state["sent"] = True
        app.toast("Signing in…", 90)

        def finish():
            try:
                proc.stdin.write(code + "\n")
                proc.stdin.flush()
                proc.stdin.close()
            except OSError:
                pass
            rest = []
            try:
                for line in proc.stdout:
                    rest.append(line.rstrip())
                proc.wait(timeout=90)
            except Exception:
                pass
            rc = proc.poll()
            if rc is None:
                _stop_login()
            _login["proc"] = None

            def done():
                app.toast_until = 0
                if rc == 0:
                    app.toast("Signed in to Antigravity")
                else:
                    app.push(ui.Message("Couldn't sign in", _why(rest), "key"))
                home.login_changed()
            app.call_soon(done)
        threading.Thread(target=finish, daemon=True).start()

    threading.Thread(target=read_link, daemon=True).start()


SPEC = CliSpec(
    key="antigravity", title="Antigravity", icon="antigravity", binary="agy",
    user_bins=("~/.local/bin/agy",),
    install_cmd=_INSTALL,
    update_cmd=_UPDATE,
    key_env="GEMINI_API_KEY",
    key_help="Optional: a Gemini API key (free at aistudio.google.com) instead of signing in with Google.",
    env=ENV,
    start_hint="Antigravity takes a few seconds to start",
    sign_in_flow=sign_in,
    login_status=login_status,
)


def main():
    run(SPEC)
