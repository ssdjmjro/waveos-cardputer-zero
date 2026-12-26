# Publishing WAVE OS to the CardputerZero App Store

The Store package is `dist/wave_<version>_arm64.deb` (package `wave`, share code `WAVE`).
`waveos-zero` is the image's system package and does not go to the Store.

## Build and check

```sh
python3 tools/build_pkg.py          # dist/wave_<v>_arm64.deb + dist/waveos-zero_<v>_arm64.deb
python3 store/make_assets.py        # store/icon.png (256x256)
```

Screenshots (`store/screenshots/`, 320x170 PNG) are taken in the emulator with
`cp0ctl.py shot` while the package is installed.

Before uploading, run the Store's own checks (from github.com/CardputerZero/packages,
`.github/scripts/`): `install_path_policy.py wave <deb> bad.txt help.md` must write no
`bad.txt`, and `store_meta_policy.py` on the meta.json `czdev` makes from `app-builder.json`
must report no errors. `czdev publish` runs the metadata check again itself.

## Upload (from your own GitHub account)

The account that uploads a package name owns it: only it can publish updates.

```sh
git clone https://github.com/CardputerZero/AppBuilder
cd store                                   # app-builder.json lives here
../AppBuilder/czdev login                  # GitHub device login in the browser
../AppBuilder/czdev publish --deb ../dist/wave_1.7.0_arm64.deb
```

Or upload the .deb, icon and screenshots at https://dev.cardputer.cc with the same fields.

## First release: the device video

A maintainer merges the first release after watching a short video of it on a real
CardputerZero, posted as a comment on the PR. Show the Store package itself, on a device
running M5's stock image (not the WAVE OS image):

1. Store → search `WAVE` → install WAVE OS.
2. The carousel now has the WAVE apps; open a couple (Terminal, Files, IR).
3. Open **WAVE OS** → *WAVE home screen* → password → close the app: the list home appears.
4. Settings and the Store still open from the list; a Store app still runs.
5. WAVE OS → *M5's home screen* → close: the carousel is back.
6. Optional: uninstall from the Store; M5's home screen is exactly as before.

Later versions (a higher `Version`) merge automatically once the checks pass.
