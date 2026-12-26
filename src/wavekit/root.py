"""Run commands as root from an app: sudo, asking the user's password once per app session.

    root.run(app, ["nmcli", ...], on_done)      on_done(ok, output) runs on the UI thread

The password stays in this process's memory only, until the app closes.
"""
import os, subprocess, threading

from wavekit import ui

_password = None
_lock = threading.Lock()


def _sudo(args, password, timeout, input_text):
    env = dict(os.environ, LC_ALL="C")
    if password is None:
        cmd, data = ["sudo", "-n", *args], input_text
    else:
        cmd, data = ["sudo", "-S", "-p", "", *args], password + "\n" + (input_text or "")
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, False, "timed out"
    except OSError as e:
        return False, False, str(e)
    err = r.stderr.lower()
    wants = r.returncode != 0 and any(m in err for m in (
        "password is required", "incorrect password", "try again", "no password was provided",
        "a terminal is required"))
    return r.returncode == 0, wants, (r.stdout + r.stderr).strip()


def run(app, args, on_done=None, timeout=120, input_text=None, why=None):
    """Run args as root in a thread. Asks for the password (once) when sudo needs it."""
    def work(password, retry):
        global _password
        ok, wants, out = _sudo(args, password, timeout, input_text)
        if ok and password is not None:
            _password = password

        def done():
            if wants:
                prompt = "Wrong password, try again:" if retry else (why or "Your password (for sudo):")
                app.push(ui.TextInput("Your password", prompt, on_done=lambda pw: pw and start(pw, True),
                                      password=True, icon="key"))
                return
            if on_done:
                on_done(ok, out)
        app.call_soon(done)

    def start(password, retry=False):
        threading.Thread(target=work, args=(password, retry), daemon=True).start()

    start(_password)


def run_wait(args, timeout=60, input_text=None):
    """Blocking variant for worker threads: uses the password already given, never asks."""
    ok, _, out = _sudo(args, _password, timeout, input_text)
    return ok, out


def have_password():
    return _password is not None
