"""Tidal Connect controller<->device protocol: constants and message builders.

Everything here was derived from observing the traffic between the Android Tidal
app and a device, captured from our own account on our own hardware (see
docs/PROTOCOL.md). It is an observed description, not an official spec; fields
whose meaning is unconfirmed are marked in docs/PROTOCOL.md.
"""

from __future__ import annotations

import uuid


# --- Controller -> device command names (RX) -------------------------------
class Cmd:
    START_SESSION = "startSession"
    RESUME_SESSION = "resumeSession"
    END_SESSION = "endSession"
    LOAD_CLOUD_QUEUE = "loadCloudQueue"
    REFRESH_QUEUE = "refreshQueue"
    SELECT_QUEUE_ITEM = "selectQueueItem"
    PLAY = "play"
    PAUSE = "pause"
    STOP = "stop"
    NEXT = "next"
    PREVIOUS = "previous"
    SEEK = "seek"
    SET_VOLUME = "setVolume"
    SET_MUTE = "setMute"
    SET_SHUFFLE = "setShuffle"
    SET_REPEAT_MODE = "setRepeatMode"


# --- Device -> controller notification names (TX) --------------------------
class Notify:
    SESSION_STARTED = "notifySessionStarted"
    SESSION_ENDED = "notifySessionEnded"
    SESSION_ERROR = "notifySessionError"
    DEVICE_STATUS_CHANGED = "notifyDeviceStatusChanged"
    MEDIA_CHANGED = "notifyMediaChanged"
    PLAYER_STATUS_CHANGED = "notifyPlayerStatusChanged"
    QUEUE_CHANGED = "notifyQueueChanged"
    QUEUE_ITEMS_CHANGED = "notifyQueueItemsChanged"
    REQUEST_RESULT = "notifyRequestResult"


class PlayerState:
    IDLE = "IDLE"
    BUFFERING = "BUFFERING"
    PLAYING = "PLAYING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


class RepeatMode:
    # OFF was observed directly. ALL/SINGLE are the conventional Tidal values;
    # the exact SINGLE spelling is unconfirmed (the app greyed the control out).
    OFF = "OFF"
    ALL = "ALL"
    SINGLE = "SINGLE"


# resultCode values seen: 0 = OK. Non-zero presumed error; exact codes unknown.
RESULT_OK = 0
RESULT_ERROR = 1


def new_session_id() -> str:
    """32-char lowercase hex, matching the shape the device sends."""
    return uuid.uuid4().hex


# --- Builders for device -> controller messages ----------------------------


def session_started(session_id: str, joined: bool = False) -> dict:
    return {
        "command": Notify.SESSION_STARTED,
        "joined": joined,
        "sessionId": session_id,
    }


def session_ended(session_id: str, suspended: bool = False) -> dict:
    return {
        "command": Notify.SESSION_ENDED,
        "sessionId": session_id,
        "suspended": suspended,
    }


def request_result(request_id, code: int = RESULT_OK) -> dict:
    return {
        "command": Notify.REQUEST_RESULT,
        "requestId": request_id,
        "resultCode": code,
    }


def device_status_changed(level: float, mute: bool) -> dict:
    return {
        "command": Notify.DEVICE_STATUS_CHANGED,
        "volume": {"level": level, "mute": mute},
    }


def queue_changed(queue_info: dict) -> dict:
    return {"command": Notify.QUEUE_CHANGED, "queueInfo": queue_info}


def queue_items_changed(queue_info: dict, reason: str) -> dict:
    return {
        "command": Notify.QUEUE_ITEMS_CHANGED,
        "queueInfo": queue_info,
        "reason": reason,
    }


def media_changed(media_info: dict) -> dict:
    return {"command": Notify.MEDIA_CHANGED, "mediaInfo": media_info}


def player_status_changed(state: str, position_ms: int, duration_ms: int) -> dict:
    return {
        "command": Notify.PLAYER_STATUS_CHANGED,
        "playerState": state,
        "progress": position_ms,
        "duration": duration_ms,
    }
