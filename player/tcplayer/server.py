"""Session orchestration: pump controller messages through engine/backend/Tidal.

This is the async glue that ties the pieces together, kept independent of the
actual WebSocket/TLS transport so it can be unit-tested with fakes (see
tests/test_server.py). A `Session`:

  * reads JSON messages from a connection,
  * feeds each to the Engine,
  * sends the Engine's Send actions back over the connection,
  * runs the Engine's audio actions on the (blocking) mpv backend in an executor,
  * on loadCloudQueue, builds a Tidal client and points the backend's resolver
    at it, and services FetchQueueWindow by fetching the real window,
  * wires mpv's end-of-track back into Engine.track_ended for auto-advance,
  * (optionally) emits periodic notifyPlayerStatusChanged while playing.

The real transport (run_server.py) supplies a connection whose `recv()` yields
text frames and `send()` writes them, plus an operator-provided SSL context.
"""

from __future__ import annotations

import asyncio
import json
from typing import Callable, Optional

from . import protocol as P
from .actions import FetchQueueWindow, Send
from .engine import Engine


class ConnectionClosed(Exception):
    """Raised by a connection's recv() when the peer has gone."""


class Session:
    def __init__(
        self,
        conn,
        backend,
        make_tidal: Optional[Callable[[dict], object]] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        enable_progress: bool = True,
        progress_interval: float = 0.5,
        acr=None,
    ):
        self.conn = conn
        self.backend = backend
        self.make_tidal = make_tidal
        self.engine = Engine()
        self.tidal = None
        self.loop = loop or asyncio.get_event_loop()
        self.enable_progress = enable_progress
        self.progress_interval = progress_interval
        self._progress_task: Optional[asyncio.Task] = None
        # Optional audiocontrol reporter (drives the HiFiBerry web UI). Its state
        # is mirrored from the engine after each dispatch; see _acr_sync.
        self.acr = acr
        self._acr_last_state = None
        self._acr_last_item = None
        self._acr_last_shuffle = None
        self._acr_last_repeat = None
        # mpv end-of-track fires on a backend thread; marshal it onto the loop.
        backend.on_track_end = self._on_track_end_threadsafe

    # -- main loop ----------------------------------------------------------
    async def run(self) -> None:
        try:
            while True:
                raw = await self.conn.recv()
                if raw is None:
                    break
                await self.handle(raw)
        except ConnectionClosed:
            pass
        finally:
            await self._stop_progress()
            # The controller is gone: tell the web UI the player stopped.
            if self.acr is not None:
                self.acr.state_changed(P.PlayerState.STOPPED)

    async def inject_command(self, command: str) -> None:
        """Run a transport command that arrived from audiocontrol (web UI buttons).

        audiocontrol's command names (play/pause/stop/next/previous) match the
        engine's, so feed one through the normal dispatch path: it drives mpv,
        notifies the phone, and re-syncs the web UI. No requestId, so no ack is
        sent back to the controller. Safe to call with no active queue (no-op)."""
        actions = self.engine.handle({"command": command})
        await self.dispatch(actions)

    async def handle(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return
        # loadCloudQueue carries the tokens/urls: build the Tidal client and
        # point the backend at it before the engine produces its actions.
        if msg.get("command") == P.Cmd.LOAD_CLOUD_QUEUE and self.make_tidal:
            self.tidal = self.make_tidal(msg)
            if self.tidal is not None:
                self.backend.resolver = self.tidal.resolver()
        actions = self.engine.handle(msg)
        await self.dispatch(actions)

    # -- action dispatch ----------------------------------------------------
    async def dispatch(self, actions) -> None:
        for a in actions:
            if isinstance(a, Send):
                await self.conn.send(json.dumps(a.message))
            elif isinstance(a, FetchQueueWindow):
                await self._fetch_queue(a.queue_id)
            else:
                # audio action: the mpv backend is blocking -> executor
                await self.loop.run_in_executor(None, self.backend.apply, [a])
        self._acr_sync()
        self._ensure_progress()

    # -- audiocontrol mirroring --------------------------------------------
    def _acr_sync(self) -> None:
        """Push any engine state/song/shuffle/repeat change to audiocontrol.

        Diffs the engine's current state against what was last reported, so this
        is independent of the exact controller-message shapes and never pushes a
        redundant event. Position is pushed separately from the progress loop."""
        if self.acr is None:
            return
        if self.engine.player_state != self._acr_last_state:
            self._acr_last_state = self.engine.player_state
            self.acr.state_changed(self.engine.player_state)
        item = self.engine.queue.current() if self.engine.queue else None
        item_key = item.item_id if item else None
        if item is not None and item_key != self._acr_last_item:
            self._acr_last_item = item_key
            self.acr.song_changed(item.media_info)
        if self.engine.queue is not None:
            if self.engine.queue.shuffled != self._acr_last_shuffle:
                self._acr_last_shuffle = self.engine.queue.shuffled
                self.acr.shuffle_changed(self.engine.queue.shuffled)
            if self.engine.queue.repeat != self._acr_last_repeat:
                self._acr_last_repeat = self.engine.queue.repeat
                self.acr.loop_mode_changed(self.engine.queue.repeat)

    async def _fetch_queue(self, queue_id: str) -> None:
        if self.tidal is None:
            return
        try:
            items, cursor = await self.loop.run_in_executor(
                None, self.tidal.queue_window, queue_id
            )
        except Exception:  # noqa: BLE001 - a failed fetch shouldn't kill the session
            return
        self.engine.queue_window_loaded(items, cursor)

    # -- track end (auto-advance) ------------------------------------------
    async def _on_track_end(self) -> None:
        await self.dispatch(self.engine.track_ended())

    def _on_track_end_threadsafe(self) -> None:
        try:
            asyncio.run_coroutine_threadsafe(self._on_track_end(), self.loop)
        except RuntimeError:
            pass  # loop gone (shutting down)

    # -- progress ticker ----------------------------------------------------
    def _ensure_progress(self) -> None:
        if not self.enable_progress:
            return
        playing = self.engine.player_state == P.PlayerState.PLAYING
        if playing and (self._progress_task is None or self._progress_task.done()):
            self._progress_task = self.loop.create_task(self._progress_loop())

    async def _progress_loop(self) -> None:
        try:
            while self.engine.player_state == P.PlayerState.PLAYING:
                await asyncio.sleep(self.progress_interval)
                if self.engine.player_state != P.PlayerState.PLAYING:
                    break
                pos = await self.loop.run_in_executor(
                    None, self.backend.get_property, "time-pos"
                )
                if pos is None:
                    continue
                self.engine.position_ms = int(pos * 1000)
                await self.conn.send(
                    json.dumps(
                        P.player_status_changed(
                            self.engine.player_state,
                            self.engine.position_ms,
                            self.engine.duration_ms,
                        )
                    )
                )
                if self.acr is not None:
                    self.acr.position_changed(self.engine.position_ms)
        except (ConnectionClosed, asyncio.CancelledError):
            pass
        except Exception:  # noqa: BLE001
            pass

    async def _stop_progress(self) -> None:
        if self._progress_task and not self._progress_task.done():
            self._progress_task.cancel()
            try:
                await self._progress_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
