"""Bridge to HiFiBerry's audiocontrol (ACR).

audiocontrol is the HiFiBerry hub that drives the web UI's "now playing" card and
transport buttons. It knows every player on the box through the drop-in it ships
for each (``/etc/audiocontrol/players.d/tidalconnect.json`` for us). The bridge is
one-way in each direction and never sits in the audio path:

  * :class:`AcrReporter` POSTs now-playing/state events OUT to
    ``http://<base>/api/player/<name>/update`` so the UI reflects what's playing.
  * :class:`CommandServer` listens on ``127.0.0.1:<port>`` for ``POST /command``
    and calls a callback with the command string, so the UI's buttons reach us.

Both are best-effort: audiocontrol being down or slow must never block playback or
crash the player (unlike tdcn, which refuses to start without it). The verified
wire format is documented in ``docs/audiocontrol-bridge.md``.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

from . import protocol as P

log = logging.getLogger("tcplayer.audiocontrol")

# Transport commands audiocontrol may POST to /command. These map straight onto
# the engine's command names, so they can be fed through the normal dispatch
# path. seek/shuffle/loop are in our advertised capabilities but their payload
# shapes are not yet verified (see docs/audiocontrol-bridge.md); accept them
# without erroring so the UI isn't given a 400, and act on them later.
CORE_COMMANDS = frozenset({"play", "pause", "stop", "next", "previous"})
DEFERRED_COMMANDS = frozenset({"seek", "shuffle", "loop"})


# --- player-state mapping --------------------------------------------------

def acr_state(player_state: str) -> str:
    """Map an engine PlayerState to the three states ACR stores."""
    if player_state in (P.PlayerState.PLAYING, P.PlayerState.BUFFERING):
        return "playing"
    if player_state == P.PlayerState.PAUSED:
        return "paused"
    return "stopped"  # STOPPED, IDLE


def _artist_str(artists) -> str:
    """Flatten the mediaInfo artists list (strings or {name:...} dicts)."""
    names = []
    for a in artists or []:
        if isinstance(a, dict):
            n = a.get("name") or a.get("title")
            if n:
                names.append(str(n))
        elif a:
            names.append(str(a))
    return ", ".join(names)


def _best_image(images: dict) -> str:
    """Pick the best cover-art URL from the mediaInfo images map."""
    if not isinstance(images, dict):
        return ""
    for size in ("high", "medium", "low"):
        entry = images.get(size)
        if isinstance(entry, dict) and entry.get("url"):
            return str(entry["url"])
        if isinstance(entry, str) and entry:
            return entry
    return ""


def song_from_media_info(media_info: dict) -> dict:
    """Build an ACR ``song`` object from a Tidal mediaInfo dict.

    mediaInfo.metadata = {title, artists[], albumTitle, duration(ms), images{}}.
    ACR wants seconds for duration and the key ``artwork_url`` (which it maps to
    cover_art_url). Fields are omitted when empty, matching sendspin.
    """
    md = (media_info or {}).get("metadata", {}) or {}
    song: dict = {}
    if md.get("title"):
        song["title"] = md["title"]
    artist = _artist_str(md.get("artists"))
    if artist:
        song["artist"] = artist
    if md.get("albumTitle"):
        song["album"] = md["albumTitle"]
    dur_ms = md.get("duration") or 0
    try:
        if int(dur_ms) > 0:
            song["duration"] = int(dur_ms) / 1000.0
    except (TypeError, ValueError):
        pass
    art = _best_image(md.get("images", {}))
    if art:
        song["artwork_url"] = art
    return song


# --- OUT: event reporter ---------------------------------------------------

class AcrReporter:
    """POSTs events to audiocontrol on a background worker thread.

    Posting is fire-and-forget: events are queued and sent by one worker so the
    asyncio loop and the mpv backend never block on HTTP. Failures are logged at
    debug and dropped; a full queue drops the oldest event rather than grow.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:1080",
        player_name: str = "tidalconnect",
        timeout: float = 2.0,
        max_queue: int = 64,
    ):
        self.url = f"{base_url.rstrip('/')}/api/player/{player_name}/update"
        self.timeout = timeout
        self._q: "queue.Queue[Optional[dict]]" = queue.Queue(maxsize=max_queue)
        self._thread = threading.Thread(
            target=self._worker, name="acr-reporter", daemon=True
        )
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    # -- event builders (each enqueues one POST) ------------------------------
    def song_changed(self, media_info: dict) -> None:
        song = song_from_media_info(media_info)
        if song:
            self._enqueue({"type": "song_changed", "song": song})

    def state_changed(self, player_state: str) -> None:
        self._enqueue({"type": "state_changed", "state": acr_state(player_state)})

    def position_changed(self, position_ms: int) -> None:
        self._enqueue(
            {"type": "position_changed", "position": max(0, int(position_ms)) / 1000.0}
        )

    def shuffle_changed(self, shuffled: bool) -> None:
        self._enqueue(
            {"type": "shuffle_changed", "shuffle": bool(shuffled), "enabled": bool(shuffled)}
        )

    def loop_mode_changed(self, repeat_mode: str) -> None:
        # Engine RepeatMode -> ACR loop_mode vocabulary (no|song|playlist).
        mode = {
            P.RepeatMode.OFF: "no",
            P.RepeatMode.ALL: "playlist",
            P.RepeatMode.SINGLE: "song",
        }.get(repeat_mode, "no")
        self._enqueue({"type": "loop_mode_changed", "loop_mode": mode})

    # -- plumbing -------------------------------------------------------------
    def _enqueue(self, event: dict) -> None:
        if not self._started:
            return
        try:
            self._q.put_nowait(event)
        except queue.Full:
            try:
                self._q.get_nowait()  # drop oldest, keep newest
                self._q.put_nowait(event)
            except queue.Empty:
                pass

    def _worker(self) -> None:
        while True:
            event = self._q.get()
            if event is None:
                return
            self._post(event)

    def _post(self, event: dict) -> None:
        body = json.dumps(event).encode("utf-8")
        req = urllib.request.Request(
            self.url, data=body, method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                pass
        except (urllib.error.URLError, OSError) as e:
            log.debug("audiocontrol POST failed (%s): %s", event.get("type"), e)

    def close(self) -> None:
        if self._started:
            try:
                self._q.put_nowait(None)
            except queue.Full:
                pass


# --- IN: command listener --------------------------------------------------

class CommandServer:
    """HTTP listener on 127.0.0.1:<port> for audiocontrol's POST /command.

    Body is ``{"command": "<cmd>"}``. For a core transport command the callback
    is invoked with the command string and we reply 200; a deferred command
    (seek/shuffle/loop) is accepted (200) but not yet acted on; anything else is
    400, and any other path 404. The callback must be thread-safe (it runs on an
    HTTP worker thread, not the event loop).
    """

    def __init__(
        self,
        on_command: Callable[[str], None],
        host: str = "127.0.0.1",
        port: int = 8090,
    ):
        self.on_command = on_command
        self.host = host
        self.port = port
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        """Bind and serve on a daemon thread. Returns False if the port is taken."""
        handler = self._make_handler()
        try:
            self._server = ThreadingHTTPServer((self.host, self.port), handler)
        except OSError as e:
            log.warning("command server could not bind %s:%d: %s", self.host, self.port, e)
            return False
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="acr-command", daemon=True
        )
        self._thread.start()
        return True

    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence default stderr logging
                pass

            def _reply(self, code: int):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                if self.path.rstrip("/") != "/command":
                    self._reply(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    raw = self.rfile.read(length) if length else b""
                    cmd = str(json.loads(raw or b"{}").get("command", "")).lower()
                except (ValueError, json.JSONDecodeError):
                    self._reply(400)
                    return
                if cmd in CORE_COMMANDS:
                    try:
                        server.on_command(cmd)
                    except Exception:  # noqa: BLE001 - never 500 the UI
                        log.exception("command handler error")
                    self._reply(200)
                elif cmd in DEFERRED_COMMANDS:
                    log.debug("deferred audiocontrol command ignored: %s", cmd)
                    self._reply(200)
                else:
                    self._reply(400)

        return Handler

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
