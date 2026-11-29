"""The Tidal Connect device state machine.

This is the heart of the player and the part that fixes tdcn's bugs. It is a
pure function of (current state, incoming message) -> (new state, actions). It
does no network or audio I/O, so it can be driven entirely from recorded
captures (see tests/replay.py).

Bugs in tdcn that this engine is written to fix (see docs/PROTOCOL.md):
  1. `next`/`previous` move the queue cursor but never load the new track, so
     the old audio keeps playing. Here, navigation emits a Play/LoadTrack.
  2. `loadCloudQueue` and `refreshQueue` never get a notifyRequestResult, and
     `refreshQueue` is treated as unknown. Here, both are handled and acked.
  3. The device listens on IPv4 only. That's a transport concern, handled in
     the (future) server layer, not here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from . import protocol as P
from .actions import (
    Action,
    FetchQueueWindow,
    LoadTrack,
    Pause,
    Play,
    Resume,
    Seek,
    Send,
    SetVolume,
    Stop,
)


@dataclass
class Item:
    """One entry in the play queue."""

    item_id: str  # queue item uuid (position identity)
    media_id: str  # Tidal numeric track id as a string
    media_info: dict = field(default_factory=dict)  # full mediaInfo, if known

    @classmethod
    def from_media_info(cls, mi: dict) -> "Item":
        return cls(
            item_id=mi.get("itemId", ""),
            media_id=str(mi.get("mediaId", "")),
            media_info=mi,
        )


@dataclass
class Queue:
    queue_id: str
    items: list[Item] = field(default_factory=list)
    cursor: int = 0
    repeat: str = P.RepeatMode.OFF
    shuffled: bool = False
    max_before: int = 10
    max_after: int = 10

    def current(self) -> Optional[Item]:
        if 0 <= self.cursor < len(self.items):
            return self.items[self.cursor]
        return None

    def info(self) -> dict:
        return {
            "queueId": self.queue_id,
            "repeatMode": self.repeat,
            "shuffled": self.shuffled,
            "maxBeforeSize": self.max_before,
            "maxAfterSize": self.max_after,
        }

    def has_next(self) -> bool:
        if self.repeat == P.RepeatMode.ALL and self.items:
            return True
        return self.cursor + 1 < len(self.items)

    def has_prev(self) -> bool:
        if self.repeat == P.RepeatMode.ALL and self.items:
            return True
        return self.cursor > 0


class Engine:
    """Holds device state and turns controller messages into actions."""

    def __init__(self, volume: float = 1.0):
        self.session_id: Optional[str] = None
        self.queue: Optional[Queue] = None
        self.player_state: str = P.PlayerState.IDLE
        self.position_ms: int = 0
        self.duration_ms: int = 0
        self.volume: float = volume
        self.mute: bool = False
        # Server info handed to us in loadCloudQueue; the Tidal-API layer uses
        # it. The engine only stores it (never logs the tokens).
        self.server_info: dict = {}
        # Count of requests we failed to handle, for tests/diagnostics.
        self.unhandled: list[str] = []

    # -- dispatch -----------------------------------------------------------
    def handle(self, msg: dict) -> list[Action]:
        cmd = msg.get("command")
        handler = self._DISPATCH.get(cmd)
        if handler is None:
            # Unknown command: unlike tdcn, acknowledge it if it expects a
            # reply, so the controller is never left waiting.
            self.unhandled.append(cmd)
            rid = msg.get("requestId")
            return [Send(P.request_result(rid, P.RESULT_ERROR))] if rid is not None else []
        return handler(self, msg)

    # -- session ------------------------------------------------------------
    def _on_start_session(self, msg: dict) -> list[Action]:
        self.session_id = P.new_session_id()
        return [Send(P.session_started(self.session_id, joined=False))]

    def _on_end_session(self, msg: dict) -> list[Action]:
        sid = msg.get("sessionId", self.session_id)
        actions: list[Action] = [Stop()] if self.player_state in (
            P.PlayerState.PLAYING,
            P.PlayerState.BUFFERING,
        ) else []
        self.player_state = P.PlayerState.IDLE
        actions.append(Send(P.session_ended(sid, suspended=False)))
        self.session_id = None
        return actions

    # -- queue --------------------------------------------------------------
    def _on_load_cloud_queue(self, msg: dict) -> list[Action]:
        qinfo = msg.get("queueInfo", {})
        self.queue = Queue(
            queue_id=qinfo.get("queueId", ""),
            repeat=qinfo.get("repeatMode", P.RepeatMode.OFF),
            shuffled=qinfo.get("shuffled", False),
            max_before=qinfo.get("maxBeforeSize", 10),
            max_after=qinfo.get("maxAfterSize", 10),
        )
        cur = msg.get("currentMediaInfo")
        if cur:
            item = Item.from_media_info(cur)
            self.queue.items = [item]
            self.queue.cursor = 0
            self.duration_ms = int(cur.get("metadata", {}).get("duration", 0))
        self.position_ms = int(msg.get("position", 0) or 0)
        self.server_info = {
            "content": msg.get("contentServerInfo", {}),
            "queue": msg.get("queueServerInfo", {}),
        }
        autoplay = bool(msg.get("autoplay", False))
        rid = msg.get("requestId")

        actions: list[Action] = [
            # Fetch the real window of items around the cursor (async; result
            # comes back via queue_window_loaded).
            FetchQueueWindow(self.queue.queue_id, reason="load"),
            Send(P.device_status_changed(self.volume, self.mute)),
            Send(P.queue_changed(self.queue.info())),
        ]
        if cur:
            actions.append(Send(P.media_changed(self.queue.current().media_info)))
        if autoplay and cur:
            actions += self._begin_playback(self.queue.current(), self.position_ms)
        else:
            self.player_state = P.PlayerState.PAUSED
            actions.append(self._status())
        # FIX #2: always acknowledge loadCloudQueue (tdcn never does).
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_refresh_queue(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        qid = msg.get("queueId", self.queue.queue_id if self.queue else "")
        # FIX #2: refreshQueue is a real command (sent on every queue edit).
        # Refetch the window and acknowledge, instead of "ignoring an
        # unrecognised command".
        actions: list[Action] = [FetchQueueWindow(qid, reason="refresh")]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_select_queue_item(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        mi = msg.get("mediaInfo", {})
        item = Item.from_media_info(mi)
        actions: list[Action] = []
        if self.queue is not None:
            idx = self._index_of(item.item_id)
            if idx is None:
                self.queue.items.append(item)
                idx = len(self.queue.items) - 1
            self.queue.cursor = idx
        self.duration_ms = int(mi.get("metadata", {}).get("duration", 0))
        actions.append(Send(P.media_changed(mi)))
        # The app follows selectQueueItem with an explicit `play`, so we only
        # select here; playback starts on that play. Ack the selection.
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    # -- transport ----------------------------------------------------------
    def _on_play(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        item = self.queue.current() if self.queue else None
        actions: list[Action] = []
        if item is not None:
            actions.append(Send(P.media_changed(item.media_info)))
            actions += self._begin_playback(item, self.position_ms)
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_pause(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        self.player_state = P.PlayerState.PAUSED
        actions: list[Action] = [Pause(), self._status()]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_stop(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        self.player_state = P.PlayerState.STOPPED
        actions: list[Action] = [Stop(), self._status()]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_next(self, msg: dict) -> list[Action]:
        return self._navigate(+1, msg)

    def _on_previous(self, msg: dict) -> list[Action]:
        return self._navigate(-1, msg)

    def _on_seek(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        pos = int(msg.get("position", 0))
        self.position_ms = pos
        actions: list[Action] = [Seek(pos), self._status()]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_set_volume(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        self.volume = float(msg.get("level", self.volume))
        actions: list[Action] = [
            SetVolume(self.volume, self.mute),
            Send(P.device_status_changed(self.volume, self.mute)),
        ]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_set_mute(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        self.mute = bool(msg.get("mute", not self.mute))
        actions: list[Action] = [
            SetVolume(self.volume, self.mute),
            Send(P.device_status_changed(self.volume, self.mute)),
        ]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_set_shuffle(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        if self.queue is not None:
            self.queue.shuffled = bool(msg.get("shuffle", False))
            info = self.queue.info()
        else:
            info = {"shuffled": bool(msg.get("shuffle", False))}
        actions: list[Action] = [
            Send(P.queue_items_changed(info, reason="SHUFFLE_CHANGED"))
        ]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    def _on_set_repeat_mode(self, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        mode = msg.get("repeatMode", msg.get("mode", P.RepeatMode.OFF))
        if self.queue is not None:
            self.queue.repeat = mode
            info = self.queue.info()
        else:
            info = {"repeatMode": mode}
        actions: list[Action] = [
            Send(P.queue_items_changed(info, reason="REPEAT_MODE_CHANGED"))
        ]
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    # -- navigation helper (the skip fix) -----------------------------------
    def _navigate(self, direction: int, msg: dict) -> list[Action]:
        rid = msg.get("requestId")
        if self.queue is None or not self.queue.items:
            return [Send(P.request_result(rid, P.RESULT_ERROR))] if rid is not None else []

        was_playing = self.player_state in (P.PlayerState.PLAYING, P.PlayerState.BUFFERING)
        new_cursor = self.queue.cursor + direction
        actions: list[Action] = []

        if new_cursor < 0:
            if self.queue.repeat == P.RepeatMode.ALL:
                new_cursor = len(self.queue.items) - 1
            else:
                new_cursor = 0  # clamp at start
        elif new_cursor >= len(self.queue.items):
            if self.queue.repeat == P.RepeatMode.ALL:
                new_cursor = 0
            else:
                # Past the known window: ask for more and stay put for now.
                actions.append(FetchQueueWindow(self.queue.queue_id, reason="edge"))
                new_cursor = len(self.queue.items) - 1

        self.queue.cursor = new_cursor
        item = self.queue.current()
        self.position_ms = 0
        self.duration_ms = int(item.media_info.get("metadata", {}).get("duration", 0))

        actions.append(Send(P.media_changed(item.media_info)))
        # FIX #1: actually (re)start audio for the new item. tdcn omitted this,
        # which is why the speaker kept playing the previous track.
        if was_playing:
            actions += self._begin_playback(item, 0)
        else:
            actions.append(LoadTrack(item.media_id, 0))
            self.player_state = P.PlayerState.PAUSED
            actions.append(self._status())
        if rid is not None:
            actions.append(Send(P.request_result(rid, P.RESULT_OK)))
        return actions

    # -- shared helpers -----------------------------------------------------
    def _begin_playback(self, item: Item, position_ms: int) -> list[Action]:
        self.player_state = P.PlayerState.PLAYING
        self.position_ms = position_ms
        return [Play(item.media_id, position_ms), self._status()]

    def _status(self) -> Send:
        return Send(
            P.player_status_changed(self.player_state, self.position_ms, self.duration_ms)
        )

    def _index_of(self, item_id: str) -> Optional[int]:
        if not self.queue:
            return None
        for i, it in enumerate(self.queue.items):
            if it.item_id == item_id:
                return i
        return None

    # -- async results from the Tidal-API / queue layer ---------------------
    def queue_window_loaded(self, items: list[Item], cursor: int) -> list[Action]:
        """Called when FetchQueueWindow completes. Replaces the known items."""
        if self.queue is None:
            self.queue = Queue(queue_id="", items=items, cursor=cursor)
        else:
            self.queue.items = items
            self.queue.cursor = max(0, min(cursor, len(items) - 1))
        return []

    def track_ended(self) -> list[Action]:
        """Called by the backend when the current track reaches its end."""
        if self.queue and self.queue.has_next():
            fake = {"command": P.Cmd.NEXT, "requestId": None}
            return self._navigate(+1, fake)
        # End of queue: go idle, matching observed device behaviour.
        self.player_state = P.PlayerState.IDLE
        return [self._status()]


# Dispatch table (defined after the methods exist).
Engine._DISPATCH = {
    P.Cmd.START_SESSION: Engine._on_start_session,
    P.Cmd.END_SESSION: Engine._on_end_session,
    P.Cmd.LOAD_CLOUD_QUEUE: Engine._on_load_cloud_queue,
    P.Cmd.REFRESH_QUEUE: Engine._on_refresh_queue,
    P.Cmd.SELECT_QUEUE_ITEM: Engine._on_select_queue_item,
    P.Cmd.PLAY: Engine._on_play,
    P.Cmd.PAUSE: Engine._on_pause,
    P.Cmd.STOP: Engine._on_stop,
    P.Cmd.NEXT: Engine._on_next,
    P.Cmd.PREVIOUS: Engine._on_previous,
    P.Cmd.SEEK: Engine._on_seek,
    P.Cmd.SET_VOLUME: Engine._on_set_volume,
    P.Cmd.SET_MUTE: Engine._on_set_mute,
    P.Cmd.SET_SHUFFLE: Engine._on_set_shuffle,
    P.Cmd.SET_REPEAT_MODE: Engine._on_set_repeat_mode,
}
