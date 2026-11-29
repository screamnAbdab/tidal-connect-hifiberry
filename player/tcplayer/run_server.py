"""Runnable Tidal Connect device server: WebSocket transport + TLS + wiring.

This is the thin real-transport layer around Session (server.py). It:
  * starts one shared mpv backend,
  * serves WebSocket on the Tidal Connect port, bound dual-stack (IPv4 + IPv6,
    which fixes tdcn's IPv4-only bug),
  * builds a Tidal client per session from the loadCloudQueue tokens, and
  * terminates TLS with a certificate the OPERATOR supplies (--cert/--key).

The device certificate is out of this project's scope (see README): this server
only *loads* a cert/key you point it at. Without them it refuses to start unless
--no-tls is given, which is for local testing with a fake client only (the real
Tidal app requires TLS with a trusted device certificate).

    python -m tcplayer.run_server --cert dev.crt --key dev.key
    python -m tcplayer.run_server --no-tls            # local testing only

Needs the `websockets` package (apt: python3-websockets). The engine, Tidal
client and Session are tested without it; only this transport needs it.
"""

from __future__ import annotations

import argparse
import asyncio
import ssl
import sys

from .advertise import MdnsAdvertiser
from .audiocontrol import AcrReporter, CommandServer
from .mpv_backend import MpvBackend, MpvError
from .server import ConnectionClosed, Session
from .tidal import SessionInfo, TidalClient

TIDAL_CONNECT_PORT = 2019


class _WSConn:
    """Adapt a websockets connection to the recv()/send() Session expects."""

    def __init__(self, ws):
        self._ws = ws

    async def recv(self):
        try:
            return await self._ws.recv()
        except Exception as e:  # websockets.ConnectionClosed and friends
            raise ConnectionClosed from e

    async def send(self, raw: str):
        await self._ws.send(raw)


def _build_ssl(cert: str, key: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=cert, keyfile=key)
    return ctx


async def _serve(args) -> None:
    try:
        import websockets
    except ImportError:
        print(
            "The 'websockets' package is required to run the server "
            "(install: sudo apt install python3-websockets).",
            file=sys.stderr,
        )
        raise SystemExit(2)

    try:
        backend = MpvBackend(
            resolver=lambda media_id: None,  # replaced per session on loadCloudQueue
            ao=args.ao,
            audio_device=args.audio_device,
        )
    except MpvError as e:
        print(f"could not start mpv: {e}", file=sys.stderr)
        raise SystemExit(2)

    loop = asyncio.get_running_loop()

    def make_tidal(msg: dict):
        return TidalClient(SessionInfo.from_load_cloud_queue(msg, client_id=args.client_id))

    # audiocontrol bridge: report now-playing OUT, accept web-UI commands IN.
    # Best-effort — the player runs fine if audiocontrol is absent.
    acr = None
    command_server = None
    current = {"session": None}  # the session the web-UI buttons act on
    if not args.no_audiocontrol:
        acr = AcrReporter(base_url=args.audiocontrol_url, player_name=args.audiocontrol_name)
        acr.start()

        def on_command(cmd: str):
            sess = current["session"]
            if sess is not None:
                asyncio.run_coroutine_threadsafe(sess.inject_command(cmd), loop)

        command_server = CommandServer(on_command, port=args.command_port)
        if command_server.start():
            print(f"audiocontrol: reporting to {args.audiocontrol_url} as "
                  f"'{args.audiocontrol_name}', commands on :{args.command_port}")
        else:
            print(f"audiocontrol command port :{args.command_port} unavailable; "
                  "web-UI transport buttons will not work", file=sys.stderr)
            command_server = None

    async def handler(ws):
        session = Session(_WSConn(ws), backend, make_tidal=make_tidal, loop=loop, acr=acr)
        current["session"] = session
        try:
            await session.run()
        finally:
            if current["session"] is session:
                current["session"] = None

    ssl_ctx = None
    if args.cert and args.key:
        ssl_ctx = _build_ssl(args.cert, args.key)
    elif not args.no_tls:
        print(
            "No --cert/--key given. The real Tidal app needs TLS with the device "
            "certificate. Pass --cert/--key, or --no-tls for local testing only.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    advertiser = None
    if not args.no_advertise:
        advertiser = MdnsAdvertiser(
            port=args.port, model=args.model,
            device_id=args.mdns_id or None, friendly_name=args.name or None,
        )

    # host as a list binds both address families (dual-stack): fixes IPv4-only.
    async with websockets.serve(handler, ["0.0.0.0", "::"], args.port, ssl=ssl_ctx):
        scheme = "wss" if ssl_ctx else "ws (plaintext, testing)"
        print(f"tcplayer listening on {scheme}://[::]:{args.port} and 0.0.0.0:{args.port}")
        if advertiser is not None:
            if advertiser.start():
                print(f"advertising mDNS: {advertiser.argv[1]} (fn={advertiser.friendly_name})")
            else:
                print("avahi-publish-service not found; mDNS advertisement skipped",
                      file=sys.stderr)
        try:
            await asyncio.Future()  # run until cancelled
        finally:
            if advertiser is not None:
                advertiser.stop()
            if command_server is not None:
                command_server.close()
            if acr is not None:
                acr.close()
            backend.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tidal Connect device server")
    ap.add_argument("--port", type=int, default=TIDAL_CONNECT_PORT)
    ap.add_argument("--ao", default="alsa", help="mpv audio output (default: alsa)")
    ap.add_argument("--audio-device", default=None, help="mpv --audio-device value")
    ap.add_argument("--cert", default=None, help="TLS certificate file (operator-provided)")
    ap.add_argument("--key", default=None, help="TLS private key file (operator-provided)")
    ap.add_argument("--no-tls", action="store_true", help="serve plaintext (local testing only)")
    ap.add_argument("--client-id", default="", help="Tidal client id for switch_client (optional)")
    ap.add_argument("--name", default="", help="friendly name shown in the Tidal app (default: hostname)")
    ap.add_argument("--model", default="ZenStream", help="device model for the mDNS record")
    ap.add_argument("--mdns-id", default="", help="device id for the mDNS record (default: from /etc/uuid)")
    ap.add_argument("--no-advertise", action="store_true", help="do not publish the mDNS record")
    ap.add_argument("--audiocontrol-url", default="http://127.0.0.1:1080",
                    help="audiocontrol API base URL (default: http://127.0.0.1:1080)")
    ap.add_argument("--audiocontrol-name", default="tidalconnect",
                    help="player name registered with audiocontrol (default: tidalconnect)")
    ap.add_argument("--command-port", type=int, default=8090,
                    help="port to accept audiocontrol transport commands on (default: 8090)")
    ap.add_argument("--no-audiocontrol", action="store_true",
                    help="do not integrate with audiocontrol (no now-playing, no web-UI commands)")
    args = ap.parse_args(argv)
    try:
        asyncio.run(_serve(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
