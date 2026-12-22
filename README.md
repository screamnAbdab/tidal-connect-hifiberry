# Tidal Connect for HiFiBerry OS NG

Turn a HiFiBerry into a Tidal Connect endpoint: pick it in the Tidal app on your phone
and stream straight to the attached DAC.

Packaged as `hifiberry-tidal-connect`, an arm64 Debian package for HiFiBerry OS NG
(Debian Trixie, or Raspberry Pi OS with the HiFiBerry OS packages). It installs as a
HiFiBerry **extension**, shows up as a **player** in the Web UI, and runs an open-source
Tidal Connect player ([`tcplayer`](https://github.com/screamnAbdab/tidal-connect-player),
Python + `mpv`) plus the glue that registers it with the rest of HiFiBerry OS. There is
no Docker container, no qemu and no 32-bit chroot in the runtime path.

> **This is a fork** of [pulpier/tidal-connect-hifiberry](https://github.com/pulpier/tidal-connect-hifiberry),
> maintained at [screamnAbdab/tidal-connect-hifiberry](https://github.com/screamnAbdab/tidal-connect-hifiberry).
> It exists to ship fixes that upstream doesn't have yet. See [Fixes in this fork](#fixes-in-this-fork).
> Since 3.0.0 the closed `tdcn` daemon is replaced by the open player; the original
> packaging, and the `tdcn-ssl` helper still used for the device certificate, are Pulpier's.

## Install as a HiFiBerry player

### 1. Add this repo as an extension source (Web UI)

The Tidal extension isn't in HiFiBerry's own repository. It's published as a GitHub
release, so the Web UI has to be told about this repo once:

1. Open the extension sources page. It isn't in the menu, so either:
   - go straight to `http://<your-hifiberry>/services/extensions/sources`, or
   - open **Settings** → the **Extensions** card → the small **Sources** link next to
     **Refresh** at the top.
2. Scroll down to **GitHub sources** → **Add GitHub source**.
3. Enter `screamnAbdab/tidal-connect-hifiberry` and click **Add GitHub source**.

### 2. Install the extension

1. Go back to **Extensions** and click **Refresh**. **Tidal Connect** appears under players.
2. Click **Install**. No reboot is needed.

### 3. Turn the player on and connect

1. In the Web UI's **Players** section, make sure **Tidal** is switched on. The card should
   say "screamnAbdab" under the name (2.0.7 and later).
2. On a phone on the **same network**, open the Tidal app, start a track, tap the
   device/cast icon (top right of the player screen) and pick your HiFiBerry. It's listed
   under its hostname unless you set `friendly_name`.

There's no provisioning step. The device certificate is recovered at every start.

### Alternative: install from a shell

Download the `.deb` from the [latest release](https://github.com/screamnAbdab/tidal-connect-hifiberry/releases/latest)
and install it with apt, which pulls in the dependencies:

```bash
v=3.0.2   # the version you want
curl -LO https://github.com/screamnAbdab/tidal-connect-hifiberry/releases/download/v$v/hifiberry-tidal-connect_${v}_arm64.deb
sha256sum hifiberry-tidal-connect_${v}_arm64.deb   # compare with "sha256" in the release's extension.json
sudo apt install ./hifiberry-tidal-connect_${v}_arm64.deb
```

### Updating

> **Known HiFiBerry bug:** once installed, the Extensions page keeps showing the
> *installed* version and never offers the update. After install, apt also lists the
> package (from dpkg's own status file), and the configurator's catalog merge always
> prefers the apt entry over the GitHub one (`hifiberry-configurator` 2.21.0,
> `extensions_handler.py`; log line `hifiberry-tidal-connect in multiple sources; keeping the apt one`).

Until HiFiBerry fixes that, update one of two ways:

- **Shell (keeps your settings):** install the new release's `.deb` as shown above.
- **Web UI only:** uninstall Tidal Connect on the Extensions page, click **Refresh**, and
  install it again. It now comes from GitHub at the new version.

## Fixes in this fork

| Version | Problem | Fix |
|---|---|---|
| 3.0.2 | **Brief audio dropouts when the network stalls.** Lossless tracks reach `mpv` as a local `.mpd` file listing remote segments, so `mpv` treated them as local files and read only about 1 second ahead. | `mpv` runs with `--cache=yes` and reads ahead up to its 150 MiB limit, usually the rest of the track. A stall in the first seconds of a track can still cause a gap. |
| 3.0.0 | **`tdcn` is a closed binary with unfixable bugs** — `next`/`previous` don't skip (the speaker keeps the old track), queue edits are ignored, shuffle/repeat are greyed out, it's IPv4-only, and its mDNS advert crashes the Android app (hence the 2.0.8 workaround). None can be fixed in a binary with no source. | **Replace the daemon with an open player** ([`tcplayer`](https://github.com/screamnAbdab/tidal-connect-player), vendored under `player/`): a clean-room reimplementation of the device protocol that fixes all of the above, plays through `mpv`, does its own correct mDNS (so the 2.0.8 workaround and the `tdcn` daemon are dropped), and bridges to audiocontrol for Web UI now-playing + transport. TLS still uses the vendored `tdcn-ssl` at startup. New deps: `python3-websockets`, `mpv`. |
| 2.0.6 | **Extension never appeared in the Web UI.** The configurator only lists a GitHub source whose *latest* release has an `extension.json` catalog card next to the `.deb`. Upstream releases since 2.0.4 ship only the `.deb`, so the source was silently skipped (`release has no extension.json asset`). | The release workflow generates `extension.json` from the built package (name, version, category, reboot hint, sha256, icon) and attaches it to every release. |
| 2.0.7 | Player card and package metadata named upstream as maintainer. | `players.d/tidal.json`, `Maintainer`, `Homepage` and the copyright `Source` point at this fork. Pulpier stays credited as the original author. |
| 2.0.8 | **Android Tidal app crashes** as soon as you open the device picker (upstream [#6](https://github.com/pulpier/tidal-connect-hifiberry/issues/6)). `tdcn`'s built-in mDNS responder advertises only `fn` and `id`. The Android app needs `ve`, `mn` and `ca` too, and throws a `NullPointerException` without them. `tdcn` is a closed binary, so its advertisement can't be fixed here. | **Interim workaround:** `block-mdns.so` (`LD_PRELOAD` in `tdcn.service`) stops `tdcn` binding UDP 5353, and `tdcn-mdns.service` publishes a complete record through avahi (`ve=1 fn=… id=… ca=0 mn=…`, instance `<model>-<id>`) for exactly as long as `tdcn` runs. Full analysis: [docs/mdns-crash-investigation.md](docs/mdns-crash-investigation.md). |
| 2.0.8 | **Player not started after install, and not restarted on upgrade**, on Raspberry Pi OS + HiFiBerry packages. The maintainer scripts find the audio user through `/etc/hifiberry.user`, which exists but is empty there, so they silently did nothing. | `postinst`/`prerm`/`postrm` fall back to the logged-in regular user's systemd manager. `postinst` now *restarts* an enabled player, so an upgrade can't leave the old process running. |

The 2.0.8 mDNS workaround was removed in 3.0.0: the open player publishes the complete
record itself.

## What gets installed

| Path | Purpose |
|---|---|
| `/usr/lib/hifiberry-tidal-connect/tcplayer/` | The player: Tidal Connect protocol, `mpv` playback, mDNS advertisement and the audiocontrol bridge (pure Python) |
| `/usr/lib/hifiberry-tidal-connect/fetch-tls-pem` | Runs at every start to recover the device key/certificate into tmpfs |
| `/usr/lib/hifiberry-tidal-connect/tdcn` | Tiny wrapper (`src/tdcn-ssl-guard.c`) that `fetch-tls-pem` runs `tdcn-ssl` through; not the old daemon |
| `/usr/bin/tdcn-ssl` | Certificate helper that recovers the key/certificate; run by `fetch-tls-pem`, not by you |
| `/usr/share/hifiberry-tidal-connect/vendor/` | Vendored Tidal Connect binary and certificate bundle, read by `tdcn-ssl` |
| `/usr/lib/systemd/user/tdcn.service` | The systemd **user** unit that runs the player (name kept from earlier versions) |
| `/usr/share/hifiberry/players.d/tidal.json` | Web UI player registry entry (plus its icon) |
| `/etc/audiocontrol/players.d/tidalconnect.json` | Registers the player with audiocontrol |
| `/etc/configserver/conf.d/tidal-connect.json` | Lets the Web UI start/stop the service |

## How it works

The player runs as an unprivileged `systemd --user` service (`tdcn.service`), the same as
HiFiBerry OS's other player daemons (Music Assistant/sendspin, Soloist, analog input).

**Certificate.** Before the player starts, `ExecStartPre=` runs `fetch-tls-pem`. It runs the
vendored `tdcn-ssl` helper, which recovers this device's TLS key and certificate from the
vendored Tidal Connect binary and certificate bundle, exactly as `tdcn` used to do. The
result is checked with `openssl` and written to `$XDG_RUNTIME_DIR/tcplayer/` (tmpfs). Nothing
is written to the SD card, and there is nothing to provision or back up.

**Protocol and playback.** `tcplayer` serves the Tidal Connect WebSocket endpoint (`wss://`,
port 2019) on both IPv4 and IPv6. It fetches the queue and stream URLs from Tidal with the
tokens the app hands over, and plays through a single long-running `mpv` on the ALSA
`default` device, which on HiFiBerry OS is the DAC.

**Discovery.** The player publishes its own `_tidalconnect._tcp` record through
`avahi-publish-service`, with the full TXT record the Android app needs
(`ve=1 fn=… id=… ca=0 mn=…`, instance `<model>-<id>`). The record exists exactly while the
player runs, so switching the player on or off in the Web UI adds or removes the device in
the Tidal app.

- `model`: `ZenStream` (matches the shipped certificate bundle)
- `id`: `/etc/uuid` without dashes
- name: `PRETTY_HOSTNAME`, else the hostname

**Control and metadata.** The player reports state, track, position, shuffle and repeat to
**audiocontrol** (`POST http://127.0.0.1:1080/api/player/tidalconnect/update`), which feeds
the Web UI's now-playing card. It listens on `http://127.0.0.1:8090/command` for the Web UI's
transport buttons: play, pause, stop, next and previous work; seek, shuffle and repeat from
the Web UI are accepted but not acted on yet (they work from the Tidal app). If audiocontrol
isn't running, the player still works, just without the Web UI integration.

`systemd`'s `Restart=on-failure` handles crash recovery, so there is no external watchdog.

## Configuration

Nothing needs configuring for a working device. The player has no config file; it takes
its settings as command-line options in `tdcn.service`. (`/etc/tdcn/config.toml` belonged
to the old `tdcn` daemon and is removed on upgrade to 3.0.1; a copy you had edited is kept
as `config.toml.dpkg-bak`, but nothing reads it.)

To change a setting, override the unit's `ExecStart=` with a drop-in, as the audio user:

```bash
systemctl --user edit tdcn
```

```ini
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -m tcplayer.run_server \
    --cert %t/tcplayer/cert.pem --key %t/tcplayer/key.pem \
    --audio-device default \
    --name "Living Room"
```

Then `systemctl --user restart tdcn`. The empty `ExecStart=` line is required. Keep the
`--cert`/`--key` lines as they are. The useful options:

| Option | Default | Meaning |
|---|---|---|
| `--name` | pretty hostname, else hostname | Name shown in the Tidal app |
| `--audio-device` | `default` (set by the unit) | `mpv` audio device, e.g. `alsa/sysdefault:CARD=sndrpihifiberry`; list choices with `mpv --ao=alsa --audio-device=help` |
| `--mdns-id` | from `/etc/uuid` | Device id; only has to be unique on your network |
| `--model` | `ZenStream` | Must match the certificate bundle; leave it alone |
| `--port` | `2019` | The Tidal app expects 2019 |
| `--no-audiocontrol` | off | Skip the Web UI integration |

`python3 -m tcplayer.run_server --help` (with
`PYTHONPATH=/usr/lib/hifiberry-tidal-connect`) lists them all.

## Requirements

- HiFiBerry OS NG (Debian Trixie, arm64), or Raspberry Pi OS Lite (Trixie, 64-bit) with the
  HiFiBerry OS packages (`hbos-minimal` or `hbos-full`)
- A HiFiBerry DAC (any model)
- Raspberry Pi 3/4/5 or CM4/CM5
- `hifiberry-audiocontrol` >= 0.6.18, for metadata and transport integration (recommended)
- `avahi-daemon`, `mpv`, `python3` >= 3.11 and `python3-websockets` (package dependencies;
  apt pulls them in)

## Troubleshooting

Everything below runs as the audio user, since the player is a user service.

**Service is not running**

```bash
systemctl --user status tdcn
journalctl --user -u tdcn -f
```

`fetch-tls-pem: …` lines come from the certificate step; if it fails, the player is not
started. `could not start mpv` means `mpv` is missing or can't open the audio device.

If the player is enabled but stopped right after install, start it with
`systemctl --user start tdcn` or reboot. 2.0.8 fixed the cause on systems with an empty
`/etc/hifiberry.user`.

**Device does not appear in the Tidal app**

- Is the player switched on in the Web UI? The journal should show `advertising mDNS: …`.
- Browse from the Pi or another machine:
  `avahi-browse -rt _tidalconnect._tcp` should show `ve=1`, `mn=`, `ca=0`, `fn=` and `id=`.
- The phone and the Pi have to be on the same network, and on one that passes multicast
  (some guest/IoT Wi-Fi networks don't).

**Android Tidal app crashes when opening the device list**

You're on a version before 2.0.8. Update to the latest release.

**Web UI shows nothing playing, or its buttons do nothing**

Check that audiocontrol is running (`systemctl status audiocontrol`) and that the journal
shows `audiocontrol: reporting to …`. A `command port :8090 unavailable` message means
something else holds that port.

**No audio**

```bash
aplay -l                               # does ALSA see the HiFiBerry card?
mpv --ao=alsa --audio-device=help     # mpv's names for them (alsa/…)
```

If the card is not the default, set `--audio-device` (see [Configuration](#configuration)).

## Building the package

```bash
sudo apt install build-essential debhelper libasound2t64
dpkg-buildpackage -us -uc -b
```

Build on arm64 (the Pi itself, or the GitHub arm64 runner). `debian/rules` compiles the
small `src/tdcn-ssl-guard.c` wrapper, decompresses `tdcn-ssl` and the certificate inputs from
`vendor/`, and installs the player from `player/tcplayer/` alongside the config, the systemd
unit and the integration drop-ins.

To update the player, copy `src/tcplayer` from
[tidal-connect-player](https://github.com/screamnAbdab/tidal-connect-player) over
`player/tcplayer/` and record the commit in `player/VENDORED_COMMIT`.

## Releasing

1. Add a `debian/changelog` entry for the new version and merge it to `master`.
2. `git tag vX.Y.Z && git push origin vX.Y.Z`. The tag must equal the changelog version.
3. `.github/workflows/release.yml` builds on a native arm64 runner and attaches
   `hifiberry-tidal-connect_X.Y.Z_arm64.deb` and `extension.json` to the release. Both are
   required, or the Web UI won't list the extension.

## Uninstall

From the Web UI's Extensions page, or:

```bash
sudo apt remove hifiberry-tidal-connect
```

The service is stopped on removal. A `systemctl --user edit` override, if you made one,
stays in `~/.config/systemd/user/tdcn.service.d/`. The GitHub
source stays configured until you remove it on the sources page.

## Credits and licensing

`tdcn-ssl` and the original packaging are by
[Pulpier](https://github.com/pulpier/tidal-connect-hifiberry). The player, `tcplayer`, is a
clean-room reimplementation of the device side of the protocol, developed at
[screamnAbdab/tidal-connect-player](https://github.com/screamnAbdab/tidal-connect-player)
and vendored here under `player/`. The Android crash analysis
builds on the reports by ben-lotze and kontaktwackler in upstream
[#6](https://github.com/pulpier/tidal-connect-hifiberry/issues/6).

The Tidal Connect binary and device certificate under `vendor/` originate from
[TonyTromp/tidal-connect-docker](https://github.com/TonyTromp/tidal-connect-docker) and
remain the property of TIDAL. Third-party license texts bundled with them are shipped
unmodified under `/usr/share/hifiberry-tidal-connect/licenses/`.

The packaging and documentation in this repository are provided as-is under the MIT/Expat
license. See `debian/copyright` for the per-file breakdown.
