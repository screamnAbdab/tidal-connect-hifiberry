# Tidal Connect for HiFiBerry OS NG

Turn a HiFiBerry into a Tidal Connect endpoint: pick it in the Tidal app on your phone
and stream straight to the attached DAC.

Packaged as `hifiberry-tidal-connect`, an arm64 Debian package for HiFiBerry OS NG
(Debian Trixie, or Raspberry Pi OS with the HiFiBerry OS packages). It installs as a
HiFiBerry **extension**, shows up as a **player** in the Web UI, and runs two pre-built
binaries plus the glue that registers Tidal Connect with the rest of HiFiBerry OS. There is
no Docker container, no qemu and no 32-bit chroot in the runtime path.

> **This is a fork** of [pulpier/tidal-connect-hifiberry](https://github.com/pulpier/tidal-connect-hifiberry),
> maintained at [screamnAbdab/tidal-connect-hifiberry](https://github.com/screamnAbdab/tidal-connect-hifiberry).
> It exists to ship fixes that upstream doesn't have yet. See [Fixes in this fork](#fixes-in-this-fork).
> All the Tidal Connect work in `tdcn` is Pulpier's.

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
v=2.0.8   # the version you want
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
| 3.0.0 | **`tdcn` is a closed binary with unfixable bugs** — `next`/`previous` don't skip (the speaker keeps the old track), queue edits are ignored, shuffle/repeat are greyed out, it's IPv4-only, and its mDNS advert crashes the Android app (hence the 2.0.8 workaround). None can be fixed in a binary with no source. | **Replace the daemon with an open player** ([`tcplayer`](https://github.com/screamnAbdab/tidal-connect-player), vendored under `player/`): a clean-room reimplementation of the device protocol that fixes all of the above, plays through `mpv`, does its own correct mDNS (so the 2.0.8 workaround and the `tdcn` daemon are dropped), and bridges to audiocontrol for Web UI now-playing + transport. TLS still uses the vendored `tdcn-ssl` at startup. New deps: `python3-websockets`, `mpv`. |
| 2.0.6 | **Extension never appeared in the Web UI.** The configurator only lists a GitHub source whose *latest* release has an `extension.json` catalog card next to the `.deb`. Upstream releases since 2.0.4 ship only the `.deb`, so the source was silently skipped (`release has no extension.json asset`). | The release workflow generates `extension.json` from the built package (name, version, category, reboot hint, sha256, icon) and attaches it to every release. |
| 2.0.7 | Player card and package metadata named upstream as maintainer. | `players.d/tidal.json`, `Maintainer`, `Homepage` and the copyright `Source` point at this fork. Pulpier stays credited as the original author. |
| 2.0.8 | **Android Tidal app crashes** as soon as you open the device picker (upstream [#6](https://github.com/pulpier/tidal-connect-hifiberry/issues/6)). `tdcn`'s built-in mDNS responder advertises only `fn` and `id`. The Android app needs `ve`, `mn` and `ca` too, and throws a `NullPointerException` without them. `tdcn` is a closed binary, so its advertisement can't be fixed here. | **Interim workaround:** `block-mdns.so` (`LD_PRELOAD` in `tdcn.service`) stops `tdcn` binding UDP 5353, and `tdcn-mdns.service` publishes a complete record through avahi (`ve=1 fn=… id=… ca=0 mn=…`, instance `<model>-<id>`) for exactly as long as `tdcn` runs. Full analysis: [docs/mdns-crash-investigation.md](docs/mdns-crash-investigation.md). |
| 2.0.8 | **Player not started after install, and not restarted on upgrade**, on Raspberry Pi OS + HiFiBerry packages. The maintainer scripts find the audio user through `/etc/hifiberry.user`, which exists but is empty there, so they silently did nothing. | `postinst`/`prerm`/`postrm` fall back to the logged-in regular user's systemd manager. `postinst` now *restarts* an enabled player, so an upgrade can't leave the old process running. |

The mDNS workaround should be removed once upstream's `tdcn` advertises a complete TXT
record (see the investigation doc, §4 option 1).

## What gets installed

| Path | Purpose |
|---|---|
| `/usr/bin/tdcn` | The device daemon: Tidal Connect protocol and playback |
| `/usr/bin/tdcn-ssl` | Handles the certificate and encryption side; run by `tdcn`, not by you |
| `/etc/tdcn/config.toml` | Device, audio and audiocontrol settings (a conffile) |
| `/usr/lib/systemd/user/tdcn.service` | The systemd **user** unit that runs `tdcn` |
| `/usr/lib/systemd/user/tdcn-mdns.service` | User unit publishing the mDNS record (started and stopped with `tdcn`) |
| `/usr/lib/hifiberry-tidal-connect/block-mdns.so` | `LD_PRELOAD` shim that silences `tdcn`'s own mDNS responder |
| `/usr/lib/hifiberry-tidal-connect/tdcn-advertise` | Resolves `tdcn`'s model/id/name/port and runs `avahi-publish-service` |
| `/usr/share/hifiberry-tidal-connect/vendor/` | Vendored Tidal Connect binary and certificate bundle, used by `tdcn-ssl` |
| `/usr/share/hifiberry/players.d/tidal.json` | Web UI player registry entry (plus its icon) |
| `/etc/audiocontrol/players.d/tidalconnect.json` | Registers the player with audiocontrol |
| `/etc/configserver/conf.d/tidal-connect.json` | Lets the Web UI start/stop the service |

## How it works

`tdcn` runs as an unprivileged `systemd --user` service, the same as HiFiBerry OS's other
player daemons (Music Assistant/sendspin, Soloist, analog input). It writes to the DAC
directly over ALSA, with no PipeWire or PulseAudio in between.

**Discovery.** `tdcn` has its own mDNS responder, but its record is incomplete (see above),
so the package suppresses it and advertises through `avahi-daemon` instead.
`tdcn.service` has `Wants=tdcn-mdns.service`, and `tdcn-mdns.service` has
`BindsTo=tdcn.service`. Switching the player on or off in the Web UI therefore adds or
removes the device in the Tidal app too. `tdcn-advertise` reads `[device]` from
`/etc/tdcn/config.toml` and falls back to `tdcn`'s own defaults, so the advertised `id`,
name and port always match what `tdcn` uses:

- `model`: default `ZenStream`
- `id`: default `/etc/uuid` without dashes
- `friendly_name`: default `PRETTY_HOSTNAME`, else the hostname
- `port`: default `2019`

**Control and metadata.** Metadata, transport commands and volume are exchanged with
**audiocontrol** over HTTP by `tdcn`'s own bridge. `tdcn` posts events (`song_changed`,
`state_changed`, `position_changed`, …) to audiocontrol's generic-player API on
`http://127.0.0.1:1080`, and listens for transport commands on
`http://127.0.0.1:8090/command`.

`tdcn-ssl` handles the certificate and encryption side, using the vendored Tidal Connect
binary and certificate bundle under `/usr/share/hifiberry-tidal-connect/vendor/`. `tdcn`
runs it itself at startup.

`systemd`'s `Restart=` settings handle crash recovery, so there is no external watchdog.

## Configuration

`/etc/tdcn/config.toml` lists every setting tdcn accepts, with each default shown on a
commented-out line. Uncomment one to change it, then restart the player:
`systemctl --user restart tdcn`, which also re-publishes the mDNS record. Nothing in it
needs editing for a working device.

The two settings most worth knowing about:

```toml
# Name shown in the Tidal app. Defaults to this machine's "pretty" hostname
# (PRETTY_HOSTNAME in /etc/machine-info, what `hostnamectl set-hostname --pretty`
# writes), falling back to the plain system hostname.
#friendly_name = "Living Room"

# ALSA device. "default" follows the system config, which already points at the DAC.
#device = "default"
```

The only settings with no default are the `[cert]` paths, which the package points at its
vendored files. `model` and `id` default to the ZenStream identity that matches the
shipped certificate bundle, and must be changed together if at all.

Unknown keys are ignored rather than rejected, so a misspelled setting silently leaves the
default in place.

## Requirements

- HiFiBerry OS NG (Debian Trixie, arm64), or Raspberry Pi OS Lite (Trixie, 64-bit) with the
  HiFiBerry OS packages (`hbos-minimal` or `hbos-full`)
- A HiFiBerry DAC (any model)
- Raspberry Pi 3/4/5 or CM4/CM5
- `hifiberry-audiocontrol` >= 0.6.18, for metadata and transport integration
- `avahi-daemon` running (a package dependency; HiFiBerry OS already has it)

## Troubleshooting

Everything below runs as the audio user, since `tdcn` is a user service.

**Android Tidal app crashes when opening the device list**

You're running a version without the mDNS workaround (before 2.0.8), or `tdcn`'s own
responder is still running. Check that:

```bash
systemctl --user status tdcn tdcn-mdns
ss -ulpn | grep 5353                     # tdcn must NOT appear here
avahi-browse -rt _tidalconnect._tcp      # expect ve=1, mn=, ca=0, fn=, id=
```

**Device does not appear in the Tidal app**

- Is the player switched on in the Web UI? Then `systemctl --user status tdcn-mdns` should
  be active. `journalctl --user -u tdcn-mdns` shows what it published.
- Browse from another machine with `avahi-browse -rt _tidalconnect._tcp`.
- The phone and the Pi have to be on the same network, and on one that passes multicast
  (some guest/IoT Wi-Fi networks don't).

**Service is not running**

```bash
systemctl --user status tdcn
journalctl --user -u tdcn -f
```

If the player is enabled but stopped right after install, start it with
`systemctl --user start tdcn` or reboot. 2.0.8 fixed the cause on systems with an empty
`/etc/hifiberry.user`.

If `tdcn-ssl` fails, `tdcn` logs its output there too.

**No audio**

```bash
aplay -l                               # does ALSA see the HiFiBerry card?
```

If the card is not the default, set `[audio] device` in `/etc/tdcn/config.toml`.

## Building the package

```bash
sudo apt install build-essential debhelper libasound2t64
dpkg-buildpackage -us -uc -b
```

Build on arm64 (the Pi itself, or the GitHub arm64 runner). `debian/rules` decompresses the
binaries from `vendor/`, compiles the small `src/block-mdns.c` shim, and installs
everything alongside the config, the systemd units and the integration drop-ins.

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

The service is stopped on removal, and `/etc/tdcn/config.toml` goes on purge. The GitHub
source stays configured until you remove it on the sources page.

## Credits and licensing

`tdcn` and `tdcn-ssl`, and the original packaging, are by
[Pulpier](https://github.com/pulpier/tidal-connect-hifiberry). The Android crash analysis
builds on the reports by ben-lotze and kontaktwackler in upstream
[#6](https://github.com/pulpier/tidal-connect-hifiberry/issues/6).

The Tidal Connect binary and device certificate under `vendor/` originate from
[TonyTromp/tidal-connect-docker](https://github.com/TonyTromp/tidal-connect-docker) and
remain the property of TIDAL. Third-party license texts bundled with them are shipped
unmodified under `/usr/share/hifiberry-tidal-connect/licenses/`.

The packaging and documentation in this repository are provided as-is under the MIT/Expat
license. See `debian/copyright` for the per-file breakdown.
