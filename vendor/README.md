# vendor/

Files this package needs but doesn't build itself.

## Binaries (`bin/`)

- **`tdcn-ssl`** — recovers this device's TLS key/certificate from the original
  Tidal Connect binary and the supplied device certificate (see below).
  `debian/fetch-tls-pem` runs it at every startup, through the `src/tdcn-ssl-guard.c`
  wrapper. The `tdcn` daemon that used to live here was replaced by the open
  player (`player/tcplayer`) in 3.0.0.

Pre-built arm64 binary, gzipped. `debian/rules` decompresses and installs it.

## Proprietary binary + certificate

- `tidal_connect_application.gz` — the original Tidal Connect binary.
- `certificate.dat.gz` — this device's certificate bundle.
- `ids.txt` — device id reference.
- `licenses/` — third-party license texts for the original binary.
