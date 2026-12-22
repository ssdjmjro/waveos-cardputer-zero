"""WAVE Terminal: a login shell with tabs, small crisp fonts, link QR and phone paste."""
import os, pwd

from wavekit import ui
from wavekit.term import Session, TermScreen


def shell_argv():
    sh = os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell or "/bin/bash"
    return [sh, "-l"]


def main():
    home = os.path.expanduser("~")

    def make(cols, rows):
        return Session(shell_argv(), cols, rows, cwd=home, title="shell")

    scr = TermScreen("Terminal", make, icon="terminal",
                     on_all_closed=lambda screen, s: screen.app.quit())
    ui.run_app(scr, "Terminal")


if __name__ == "__main__":
    main()
