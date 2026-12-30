# WAVE OS for CardputerZero

*Unofficial: a community firmware, not made or endorsed by M5Stack.*

A remix of M5Stack's official CardputerZero OS: same Debian trixie base, same launcher
services, same App Store (Store apps install and run exactly as before), with a monochrome
WAVE look, a vertical-list home screen and eleven prebuilt apps.

**Look.** Black and white after the line-wave artwork, set in Inter, with a touch of colour:
every app has its own accent (Terminal green, Files yellow, Camera lime, SSH blue, Python teal, IR orange,
Claude clay, Antigravity periwinkle; other apps get one from a soft palette) for its line icon on a
dark tile, which stays the same when the row is selected, and inside a WAVE app for the
hairline under its title. The wave
sits in the middle of the screen behind the home list, the apps and the lock screen. The selection is a white pill with black text: it glides between rows and the
inverted text follows it pixel by pixel (the rows under the pill are drawn again in black ink
inside it). Store apps' own colourful icons keep their colours.

**Home screen.** A vertical list replaces the carousel: **WAVE OS** (Terminal, Files, Camera, SSH
Hosts, Python IDE, IR, Claude Code, Antigravity, then Settings, Store and Toolbox, then the **M5Stack**
folder) and **DOWNLOADS** (apps you installed from the Store, in install order). The
M5Stack folder holds all of M5's own apps (SSH, Python, Camera, Music, LoRa…): Enter opens
it, ESC goes back. Up/Down
move, Left/Right jump a page, Enter opens. **Search:** start typing a name and the list
filters to the matching apps (every app, the folder's too; names that start with what you typed first); Enter opens the
highlighted one, Backspace deletes, ESC closes the search. F, X, Z and C stay the arrow keys
until a search is open: type them with Shift, or press `/` to open an empty search first. It is the stock launcher
(APPLaunch 0.6.111) rebuilt with `launcher/waveos-launcher.patch`, so Settings, sudo prompts,
battery and Store handling work exactly as before. The lock screen gets a large clock
in the middle of the wave (the lines pass behind the digits) and keeps M5's keys: any key wakes the screen, then Tab and Enter unlock it. The patch also makes
the whole launcher react the moment a key arrives (instead of on the next 33 ms poll) and
animate at up to 60 fps instead of 30.

## Install

1. Get `waveos-zero-<date>.img.xz` (and its `.sha256`) from this repository's
   [Releases](https://github.com/ssdjmjro/waveos-cardputer-zero/releases), or build it yourself
   (below). It needs a microSD card of **16 GB or more**: the
   image is 15.9 GB, the same as M5's, and a few cards sold as 16 GB are slightly smaller
   (`fw/flash.sh` refuses those). Everything on the card is erased; on a bigger card the setup
   grows the system to fill it, as stock does.
2. Flash it with Raspberry Pi Imager (*Choose OS → Use custom*), balenaEtcher, or on Linux:
   `fw/flash.sh` lists the cards it may write, `fw/flash.sh /dev/sdX` writes the newest image
   in `out/` (it refuses internal disks, asks you to type the device name, and reads the card
   back to verify).
3. Put the card in the CardputerZero and switch it on. The first boot is M5's own setup,
   exactly as on the stock image: the keyboard guide, then *First Setup* (time zone, device
   name, **your user name and password**, network, **SSH on/off**), then a restart into the
   WAVE home screen. No accounts, keys or Wi-Fi networks are built into the image. The setup
   suggests the user `pi` with the password `pi`: type your own password there (if you keep
   it, SSH takes keys only until you change it, see below).

Already running M5's image? Install **WAVE OS** from the App Store (share code `WAVE`), or
`sudo apt install ./wave_<version>_arm64.deb`. It adds the WAVE apps and keeps M5's home
screen; switch to the WAVE home screen (and back) in WAVE **Settings > Software > Home screen**. Claude Code and
Antigravity are installed from their apps. Removing the package restores the stock look and launcher.

Two packages since 1.7.0:

| Package | What | Where |
| --- | --- | --- |
| `wave` | the apps, the theme and the WAVE home screen (off until chosen in Settings > Software) | App Store, releases |
| `waveos-zero` | the image's system settings: the network hardening, SSH password guard, Wi-Fi country, `wave-update`, the WAVE boot pictures; turns the WAVE home on | the image, releases |

The home screen switch is `/usr/lib/waveos/wave-home status | wave | stock` (root). It moves
M5's launcher binary and the images it replaces aside with `dpkg-divert`, so M5's files come
back byte for byte.

### Wi-Fi

The CardputerZero's own Wi-Fi is 2.4 GHz only; a 5 GHz network needs a USB Wi-Fi adapter
(the kernel has drivers for Realtek RTL88xx/RTL8852, MediaTek MT76xx/MT792x and more), and the
home screen's Wi-Fi settings connect through the adapter that hears the network best. If a
network shows up but won't connect, run `wave-wifi` in Terminal: it lists the adapters, their
drivers and bands, flags an adapter with no driver or stuck in its "driver CD" mode, and checks
each network's band and security. `wave-wifi connect "Name"` connects through the right
adapter (and retries a WPA2/WPA3 router as WPA2, which some chips need); `wave-wifi log` shows
why the last attempts failed. M5's image sets the Wi-Fi country to AE (United Arab Emirates)
on every device; WAVE follows your time zone instead until you pick one with
`wave-wifi country XX`.

### Quick starts and the Esc key

WAVE apps open in well under a second: `wave-app` hands each start to a resident helper
(`wave-app --daemon`, started with the launcher) that keeps Python, Pillow, the toolkit and
every WAVE app's code loaded and starts the app as a copy of itself. Icons are drawn ahead
when the package is built (`glyphs.bin`). Without the helper an app simply starts the old way.

Holding **Esc** for 3 s closes any app, WAVE's or a Store app; while you hold it a *Hold Esc
to close* pill shows the time left as a ring.

### Updating (keeps your data)

A new WAVE OS release does not need the card flashed again: its packages replace
only WAVE's own files (apps, theme, home screen). Your files, Wi-Fi, accounts, settings and
Store apps stay as they are. In Terminal:

```sh
wave-update            # from 1.5.0 on: fetch the newest release, check its SHA-256, install it
                       # (1.5/1.6 fetch only waveos-zero; from 1.7.0 on releases carry both
                       #  packages: run `sudo apt install ./wave_*.deb ./waveos-zero_*.deb` once)
```

From 1.3.0 (the first image), once:

```sh
curl -fLO https://github.com/ssdjmjro/waveos-cardputer-zero/releases/download/v1.5.0/waveos-zero_1.5.0_arm64.deb
sudo apt install ./waveos-zero_1.5.0_arm64.deb
```

Installed from inside an app (Terminal), the new home screen starts when you close that app, so
the install is never cut off by its own launcher restart.

**Security.** M5's stock image starts two servers that give a root shell to anyone on the
same network, without a password: `adbd` (Android Debug Bridge, TCP 5555, also over USB; a
helper restarts it whenever USB reconnects) and an `fio --server` benchmark daemon (TCP 8765).
WAVE OS keeps them off: a systemd preset stops the device's first boot from enabling them, and
installing the package on a running device turns them off once. For ADB over USB during
development, `sudo systemctl enable --now adbd cardputer-adb-hotplug` turns it back on, network
port included, so only do that on networks you trust.

**SSH** follows the setup's *Enable SSH* answer. On the stock image SSH runs from the first
boot, while the image's `pi` account still has the password `raspberry`, and port 22 stays open
even after answering NO (systemd's `ssh.socket` starts sshd on demand). In WAVE OS SSH is off
until you answer YES. While any account has a default or easy-to-guess password (`raspberry`,
`pi`, or the user name itself), SSH takes keys only and its login banner says why; change the
password with `passwd` in Terminal, or *SSH Hosts → This device → P*, and password logins come
back on by themselves. *This device* also turns SSH on and off later (it asks for your
password). Installing the package on a running device leaves its SSH setting as it is.

**Other network servers.** The stock first boot also switches on two VNC servers (`wayvnc` on
port 5900, RealVNC's virtual desktops on 5999; both take any account's password, `pi` /
`raspberry` too while the setup runs, and stay on after SSH NO), scanner sharing (`saned`, port
6566) and `systemd-networkd`, which manages nothing next to NetworkManager but held up
`network-online.target` for 2 minutes on every boot. Stock itself enables the NFS portmapper
`rpcbind` (port 111). WAVE OS keeps all of these off, so until you turn SSH on the device answers
only mDNS (`<name>.local`). To use one, turn it on, e.g. `sudo systemctl enable --now wayvnc`.
Installing the package on a running device leaves them as they are.

**Raspberry Pi's user dialog.** Stock also leaves Raspberry Pi's own first-user dialog switched
on next to M5's setup. It waits on a console the CardputerZero never shows, so the system never
finishes starting (`systemctl is-system-running` stays at `starting`, and everything ordered
after `multi-user.target` never runs), and SSH greets every login with "SSH may not work until a
valid user has been set up". WAVE OS runs that dialog only for a `userconf.txt` on the boot
partition, and removes the banner once no account has a default password.

**M5 launcher updates.** If you update the launcher from Settings, M5's updater installs a
newer APPLaunch. WAVE notices (a dpkg trigger) and hands the home screen back to the
stock launcher of that version, so its files and binary always match; the WAVE apps stay.
A WAVE OS release built for that version brings the list home screen back.

| App | What it does |
| --- | --- |
| **Terminal** | Login shell with tabs, three text sizes (up to 64x14 characters), truecolor, 2000 lines of scrollback. **Fn+H** opens the WAVE menu: show any link on screen as a QR code, paste text typed on your phone, scroll back, text size, new tab. |
| **Files** | A file manager for the card and USB drives. Places: Home, Downloads/Documents/Pictures, every mounted USB drive or card (with free space), and the whole system. In a folder: Enter opens (folders, text and code in a viewer, pictures fitted to the screen with zoom and next/previous), Esc goes up, Space marks several items, Tab opens the action menu, `/` filters by name. Shortcuts: **C** copy, **X** cut, **V** paste, **R** rename, **D** trash, **N** new folder, **I** info (size of a folder too), **H** hidden files, **S** sort (name, newest, largest), **T** a terminal in this folder. Text files open in the Toolbox editor from the viewer (**E**) or the menu (nano for files over 1 MB), **Organize this folder** and *Flash to a USB drive* are in the menu, and `.sh`/`.py` files can run in a terminal. Replaces M5's file manager, which is hidden by default and can be turned back on in Settings. **Moving:** **M** (move) or **O** (copy) lists the last folder used, nearby folders and USB drives; Enter opens one, Enter again puts the files there, and you stay where you were. **U** takes back the last move, copy, rename or delete. **D** puts things in the trash (shared with desktop file managers; *Trash* is on the start page). **L** marks everything from the last mark to here, **A** marks all, **R** with several marked renames them together with numbers, **F** finds in all folders below, **G** goes to a path, **Z** zips; Enter on a zip or tar unpacks it. Folders can be pinned to the start page. Big copies show progress and Esc stops them. **?** lists the keys. |
| **Camera** | A fast, full-screen viewfinder and a real camera, in place of M5's camera app (which stays in the M5Stack folder). **Photo**: the sensor's full 8 MP (or 2 MP / 0.8 MP), 4:3, 16:9 or 1:1, self-timer (3 or 10 s, with beeps), bursts of 3–10, saved as JPEG with EXIF (date, exposure, ISO) to `~/Pictures/Camera`. **Video**: H.264 MP4 in 1080p, 720p or 480p on the hardware encoder, with sound from the microphone, to `~/Videos/Camera`. **Time-lapse**: a photo every 1–60 s, turned into an MP4 at the end (or kept as photos). **QR code**: reads QR codes and barcodes; joins a Wi-Fi network from its QR code, saves the text, or sends it to your phone. **Controls**: exposure ±3 EV, ISO 100–1600, shutter 1/2000 s to 4 s, white balance, looks (vivid, mono, noir, soft), 1–4× digital zoom, grid, live histogram, exposure readout, rotate/mirror. **Photos** (P): a gallery with thumbnails; photos zoom to 8× with a map of where you are, I shows the details, D deletes; videos play with sound (pause, ±5 s, ±30 s); **S** sends a photo or video to your phone over Wi-Fi (scan the QR; the page lists everything, videos stream). Keys: Enter shoots, ◀ ▶ mode, ▲ ▼ zoom, Tab settings, H help; in the viewfinder plain Z/C/F/X are the arrows. A USB webcam works too. The QR reader is `python3-zxing-cpp`: the app offers to install it the first time. |
| **Toolbox** | The jobs that otherwise need remembered commands. *Edit a file*: a text editor with find, replace, undo, text selection (**Ctrl+T** then the arrows, or Shift+arrows), Ctrl+C/X/V and word jumps (Ctrl+Left/Right); system files open and save through your password, and changes left unsaved when the app is closed are offered again. *Flash a USB*: writes an `.img` or `.iso` (also `.xz`, `.gz`, `.bz2`, `.zst`, or one inside a `.zip`) to a USB drive, reads it back to compare, then ejects. *USB drives*: open, eject, format (FAT32, exFAT, ext4). *Organize a folder*: sorts loose files by kind, month or file ending, with a preview first and an undo. *Commands*: type what you want to do ("unpack", "disk space"), fill in the blanks, see the command, run it; Tab adds your own. Only whole USB drives that hold no part of the system can be written (`/usr/lib/waveos/wave-disk` checks this itself). |
| **Python IDE** | Write and run Python on the device. Scripts live in `~/Python` (four examples to start). The editor highlights Python, numbers lines, keeps indentation (and indents after `:`), and has undo (Ctrl+Z), find (Ctrl+F, Ctrl+N), go to line (Ctrl+G), comment (Ctrl+/), delete/duplicate line (Ctrl+K/D). **Ctrl+R** (or F5) saves and runs the script in a terminal, `input()` included; the output stays until you press a key, and after an error the cursor jumps to the line the traceback points at. Also the Python shell (REPL) and *Install a package* (pip, for your user; installs pip first if needed). Files opens `.py` files here too. |
| **SSH Hosts** | Saved hosts (also reads `~/.ssh/config`), quick connect, an add-host wizard, ed25519 key creation, the public key as a QR code or phone page, `ssh-copy-id`, and *This device*: its SSH server on/off, a password change, and its address as a QR code. M5's own SSH app is in the M5Stack folder. |
| **IR** | **TV Off**: sweeps 700 power codes, most common first. **Universal remote**: TV, audio, projector, streaming, AC, fan and lights, where each button tries every known code; press Enter when it works to save that code. **Learn** any remote (protocol decoded, waveform shown). **Sniffer**: a live log of every IR signal nearby, which you can replay or save. **Library**: 9,000+ remotes from Flipper-IRDB. **Macros**: record button sequences with their timing. Remotes are Flipper Zero `.ir` files in `~/IR`. From SSH: `wave-ir list`, `wave-ir send "Living room TV" power`, `wave-ir macro "Movie night"`, `wave-ir tvoff`, `wave-ir learn`. |
| **Claude Code** | Claude Code (native arm64 build, installed from Anthropic the first time you open the app) in a WAVE terminal: start in the last folder or a project, sign in by scanning the link QR with Fn+H and pasting the code back from your phone, optional API key, update. |
| **Antigravity** | Google's Antigravity CLI (`agy`, native arm64, about 350 MB, installed from Google the first time you open the app) in a WAVE terminal. **Sign in with Google** right from the menu: a QR code opens a page on your phone with Google's sign-in link and a box to send the code back, so nothing has to be typed on the device; a `GEMINI_API_KEY` works too. Start in the last folder or a project, update. agy's own background updater is off (the Update item does it), which saves about 57 MB of memory. `wave-app gemini` still opens it. |
| **Settings** | WAVE's own settings, opening at once with the last known status: Wi-Fi (scan, signal bars, saved networks, hidden networks), Bluetooth, Display (brightness, screen-off time, the full desktop for HDMI/VNC on or off), Sound, Battery, Date & time (automatic time, time zone), Storage (usage, free up space), Users & security (device name, password, SSH), Software (WAVE OS updates, system packages, home screen), About and Power. M5's own Settings stays in the M5Stack folder. |
| **Store** | The M5 App Store's catalogue in the WAVE look, through M5's own Store backend (same downloads, same installs): categories, Installed and Updates, type to search or enter a 4-letter share code, screenshots, install, update and remove with a progress bar. `wave-app store CODE` opens an app directly. M5's own Store stays in the M5Stack folder. |

The theme replaces 73 launcher images: the colour icon tiles, the spaced WAVE wordmark, the
wallpaper and boot logo, and a slim status bar. It's applied with `dpkg-divert`, so
removing the package restores the stock look.

## Layout

```
src/wavekit/   toolkit: framebuffer, raw evdev keyboard, theme, glyphs, widgets, terminal, IR, phone link
src/waveapps/  terminal, files, camera, ssh, python, ir, claude, antigravity (aicli.py shared), settings, store, wave (home choice)
src/system/    wave-home (home screen switch), first-run defaults, the launcher drop-in, the Node.js
               installer, the SSH password guard
theme/         make_theme.py (art/ -> launcher images, wallpapers, icons)
tools/         build_irdb.py, build_pkg.py (-> dist/wave_*.deb + dist/waveos-zero_*.deb), devrun.sh
store/         the App Store listing: app-builder.json, icon, screenshots, PUBLISHING.md
launcher/      waveos-launcher.patch + waveos-sdk.patch on APPLaunch launcher-v0.6.111, build_in_emu.sh
fw/            build_fw.sh (-> out/waveos-zero-<date>.img.xz), provision.sh, finalize.sh, qcow2_stream.py,
               verify_image.py, flash.sh (write an image to a microSD card)
theme/stock-images/  the stock APPLaunch images the theme replaces (M5Stack, MIT)
```

## Build

```
# needs the CardputerZero emulator (github.com/ssdjmjro/cardputer-zero-emu) in ~/CardputerZero/emu
# and the stock image cardputerzero-trixie-arm64-20261119.img in ~/CardputerZero/images
python3 tools/build_irdb.py cache/irdb build/ir   # once (Flipper-IRDB tarball unpacked in cache/irdb)
launcher/build_in_emu.sh                          # the list launcher (native build in the emulator,
                                                  #  started with --mem 3072; ~45 min)
python3 tools/build_pkg.py                        # wave_*.deb (also on a stock device) + waveos-zero_*.deb
fw/build_fw.sh                                    # the flashable image
```

`build_fw.sh` boots the untouched stock image in the emulator (`~/CardputerZero/emu`) with its
first-boot services masked for those boots only. Boot 1 installs the dependencies, the WAVE
package (and Claude Code, for personal images only). Boot 2 attaches the stock image read-only and puts every
piece of per-device and first-boot state back exactly as stock has it: machine-id, SSH host
keys, NetworkManager secret, VNC keys, cloud-init, the `pi` home folder. It turns off ADB, the
fio server and SSH (checking the presets the device's first boot will apply), turns on the
password guard, and removes the emulator's files. The disk is then streamed into xz, so no
15 GB raw copy is written, and `fw/verify_image.py` checks the image byte for byte against the
build disk as QEMU reads it. The real device still runs the normal setup wizard on its first
boot. `fw/work/finalize.log` lists what was restored, plus any remaining non-package change,
for review. `--keep` keeps the build disk; `--resume` then installs the newest package into it
and re-runs only boot 2.

Claude Code is not in the image: Anthropic's terms allow using it but not redistributing it.
The Claude Code app installs it from Anthropic the first time you open it (one press, needs
Wi-Fi). For your own cards, `fw/build_fw.sh --with-claude` preinstalls it and names the image
`…-personal.img.xz`: do not publish that one.

Flash `out/waveos-zero-<date>.img.xz` as described under *Install*.

## Develop

Preview any screen on the host as a PNG (after `python3 -m venv .venv && .venv/bin/pip install
pillow pyte qrcode`; `WAVE_SHARE` adds the wallpapers, icons and IR library that
`tools/build_pkg.py` stages):
`WAVE_LIB=src WAVE_SHARE=build/pkg/usr/share/waveos WAVE_PNG=out.png WAVE_KEYS="down enter wait:1" .venv/bin/python bin/wave-app ir`

On the emulator: `tools/devrun.sh ir` (pushes src, stops the launcher, runs the app),
`tools/devrun.sh --log`, `tools/devrun.sh --launcher`. `modprobe rc-loopback` in the guest
gives a `/dev/lirc0` that loops sent IR back into the receiver.

## Credits

WAVE OS code: MIT (`LICENSE`). The wallpaper artwork in `art/`, and the theme images made
from it, are not covered by that license. The theme generator uses Inter (`theme/fonts`,
SIL OFL 1.1, see `theme/fonts/COPYRIGHT-Inter.txt`); the device uses Debian's `fonts-inter`. IR library: [Flipper-IRDB](https://github.com/Lucaslhm/Flipper-IRDB)
(CC0). Launcher, Store and the stock images in `theme/stock-images`: M5Stack (MIT); the
launcher binary also contains third-party code under its own licenses (see `LICENSES/` in
[CardputerZero/launcher](https://github.com/CardputerZero/launcher), including GPL-3.0 `tree.hh`),
and its complete source is that repository's `launcher-v0.6.111` tag plus
`launcher/waveos-launcher.patch` and `launcher/waveos-sdk.patch`. Claude Code (Anthropic, proprietary) is downloaded from Anthropic by the Claude Code app, and
the Antigravity CLI (Google, proprietary) from Google by the Antigravity app; neither is in the
image.
