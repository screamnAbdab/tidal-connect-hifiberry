# CLAUDE.md

Fork of [pulpier/tidal-connect-hifiberry](https://github.com/pulpier/tidal-connect-hifiberry)
(upstream remote). It packages Tidal Connect for **HiFiBerry OS NG** (Debian 13 trixie,
arm64) as the `hifiberry-tidal-connect` `.deb`.

## Current state

- **3.0.0 replaces the closed tdcn daemon with the open player (`tcplayer`)**,
  vendored under `player/` from
  [screamnAbdab/tidal-connect-player](https://github.com/screamnAbdab/tidal-connect-player)
  (pinned commit in `player/VENDORED_COMMIT`; re-vendor by copying its
  `src/tcplayer`). The player fixes tdcn's bugs (skip, queue edits, shuffle/repeat,
  IPv4-only) and does its own correct mDNS, so the 2.0.8 crash workaround
  (block-mdns shim, tdcn-advertise, tdcn-mdns.service) and the tdcn daemon binary
  are **gone**. The `tdcn.service` unit name is kept (maintainer scripts + Web UI /
  config-server registration key off it) but it now runs
  `python3 -m tcplayer.run_server`. Verified live on hifimbr: install → phone
  discovers, plays, skips; Web UI now-playing works. See `debian/changelog` 3.0.0.
- **TLS**: still via the vendored `tdcn-ssl`. `debian/fetch-tls-pem` runs it at
  startup (through `src/tdcn-ssl-guard.c`, compiled and installed as the libdir file
  `tdcn` so tdcn-ssl's parent-name guard passes) and writes key/cert to tmpfs. The
  proprietary blob + `certificate.dat` are still shipped as its input.
- **audiocontrol bridge** lives in the player (`tcplayer/audiocontrol.py`): pushes
  now-playing to `POST /api/player/tidalconnect/update` and listens on
  `127.0.0.1:8090` for Web UI transport commands. seek/shuffle/loop commands are
  accepted but not yet acted on.
- README's "Fixes in this fork" table lists every fork-only change. Keep it current.
- Known HiFiBerry configurator bug (not ours): once installed, the Web UI never offers
  updates for GitHub-sourced extensions (apt entry from dpkg status wins the catalog
  merge). Updates are installed from the release `.deb` with apt.

## What's in this repo (and what isn't)

- `player/tcplayer/`: the open player, **vendored** (copied) from the
  tidal-connect-player repo; `player/VENDORED_COMMIT` pins the source commit. Pure
  Python (stdlib + `python3-websockets`); plays through `mpv`. This is what runs.
- `vendor/bin/tdcn-ssl.gz`: certificate helper (MIT, no source published), run at
  startup by `debian/fetch-tls-pem` to recover the device key/cert.
- `vendor/tidal_connect_application.gz`, `vendor/certificate.dat.gz`: iFi's
  proprietary binary + ZenStream cert bundle, consumed only by tdcn-ssl. Must
  **not** be stripped (see `override_dh_strip` in `debian/rules`). The tdcn *daemon*
  binary (`vendor/bin/tdcn.gz`) and the mDNS workaround (`src/block-mdns.c`,
  `debian/tdcn-advertise`, `debian/tdcn-mdns.service`) were **removed** in 3.0.0.
- `src/tdcn-ssl-guard.c`: the only compiled code — a tiny wrapper that satisfies
  tdcn-ssl's parent-name guard; built by `debian/rules`, installed as the libdir
  file `tdcn`.
- `debian/`: the packaging. `debian/rules` compiles the guard, gunzips tdcn-ssl +
  the blob, and installs the player. There is no config file: the player takes
  ExecStart= options (users override with `systemctl --user edit tdcn`). The old
  `/etc/tdcn/config.toml` conffile is removed by `rm_conffile` in the maintscript
  (3.0.1). `debian/tdcn.service` → systemd **user** unit that runs the player.
  `debian/fetch-tls-pem` → the startup TLS recovery.
- `.github/workflows/release.yml`: builds the `.deb` on a native arm64 runner
  when a tag is pushed. The tag must equal the `debian/changelog` version.

## Constraints

- tdcn runs as an unprivileged **systemd user service** (uid 1000 on the device).
  Anything that needs root at runtime (writing `/etc/avahi/services`, nft,
  `SocketBindDeny=`/`IPAddressDeny=`) is not available from the unit itself.
- Target is arm64 only. `dh_shlibdeps` needs real arm64 libs (`libasound.so.2`),
  so build the package on arm64 (the Pi, the GitHub arm64 runner, or an arm64
  container/VM). tdcn can't be run on an x86 dev machine except under qemu.
- Raspberry Pi 5 default kernel uses 16K pages. Don't introduce armhf/32-bit
  dependencies (they fail with "ELF load command alignment not page-aligned").
- Keep `debian/changelog` style: detailed prose paragraphs explaining *why*,
  matching upstream's entries.

## Build & test

```bash
# on arm64 (Debian trixie), from repo root
sudo apt install build-essential debhelper devscripts libasound2t64
dpkg-buildpackage -us -uc -b
sudo apt install ../hifiberry-tidal-connect_<ver>_arm64.deb
```

Test device: Raspberry Pi 5, hostname `hifimbr`, HiFiBerry OS NG. Useful checks:

```bash
systemctl --user status tdcn
journalctl _SYSTEMD_USER_UNIT=tdcn.service -f        # as root
avahi-browse -rpt _tidalconnect._tcp                  # what's advertised
ss -tlpn | grep -E ':2019|:8090'                      # player + audiocontrol command port
```

`tdcn.service` has `PrivateTmp=yes`, so anything a test drop-in points at under `/tmp`
(e.g. a patched player on `PYTHONPATH`) is silently invisible to it. Put test builds
under `$HOME` or `/usr/lib`.

Final verification needs the **Android** Tidal app's device picker. The macOS app
doesn't crash either way, so it's not a valid test.

## Conventions

- Work on branches. Don't push to `master` without asking.
- Upstream-facing text (issue comments, PR descriptions) should be factual and
  credit the reporters in #6.
