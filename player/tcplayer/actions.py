"""Actions the engine emits in response to controller messages.

The engine (engine.py) is a pure state machine: it never does I/O. For every
message it receives it returns a list of Action objects describing what should
happen. A transport layer turns `Send` into a WebSocket frame; a player backend
(e.g. mpv) carries out the audio actions. This split is what lets the whole
protocol be tested by replaying captured messages and inspecting the actions,
with no network and no audio hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class Action:
    """Base class for everything the engine can ask the outside world to do."""


@dataclass
class Send(Action):
    """Send one JSON message to the controller (phone)."""

    message: dict


# --- Audio backend actions -------------------------------------------------
# The engine speaks in terms of these; the backend maps them to mpv (or ALSA,
# or a test double). media_id is Tidal's numeric track id as a string.


@dataclass
class LoadTrack(Action):
    """Prepare a track but do not start it (used when skipping while paused)."""

    media_id: str
    position_ms: int = 0


@dataclass
class Play(Action):
    """Start (or replace) playback of a track at a position, playing."""

    media_id: str
    position_ms: int = 0


@dataclass
class Resume(Action):
    """Resume the currently loaded track."""


@dataclass
class Pause(Action):
    """Pause the currently loaded track."""


@dataclass
class Stop(Action):
    """Stop playback and release the device."""


@dataclass
class Seek(Action):
    """Seek the current track to an absolute position."""

    position_ms: int


@dataclass
class SetVolume(Action):
    """Set the output volume (0.0–1.0) and/or mute."""

    level: float
    mute: bool = False


@dataclass
class FetchQueueWindow(Action):
    """Ask the queue service for the window of items around the cursor.

    The result is fed back into the engine via Engine.queue_window_loaded().
    """

    queue_id: str
    reason: str = ""  # free-text, for logs/tests ("load", "refresh", "edge")


def describe(actions: list[Action]) -> list[str]:
    """Short human/test-friendly summary of an action list."""
    out = []
    for a in actions:
        if isinstance(a, Send):
            out.append(f"Send:{a.message.get('command')}")
        else:
            out.append(type(a).__name__)
    return out
