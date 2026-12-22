"""An mpv-based audio backend for the engine's audio actions.

The engine emits backend-agnostic actions (Play, Pause, Resume, Seek,
SetVolume, Stop, LoadTrack). This backend carries them out by driving a headless
mpv process over its JSON IPC socket. mpv handles HTTP streaming, FLAC/AAC
decoding, gapless playback and output, so we don't reimplement any of that.

A `resolver` callable maps a Tidal media id (numeric track id as a string) to a
playable URL or file path. In production that resolver is the Tidal API client
(playbackinfopostpaywall -> stream URL). In tests it maps to local files, so the
whole control path can be exercised with no network and no Tidal tokens.

When a track reaches its end, mpv emits an `end-file` event; the backend calls
the supplied `on_track_end` callback (wired to Engine.track_ended) so playback
auto-advances.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from typing import Callable, Optional

from .actions import (
    Action,
    LoadTrack,
    Pause,
    Play,
    Resume,
    Seek,
    SetVolume,
    Stop,
)

Resolver = Callable[[str], Optional[str]]


class MpvError(RuntimeError):
    pass


class MpvBackend:
    def __init__(
        self,
        resolver: Resolver,
        on_track_end: Optional[Callable[[], None]] = None,
        ao: str = "alsa",
        audio_device: Optional[str] = None,
        mpv_path: str = "mpv",
        socket_path: Optional[str] = None,
    ):
        if shutil.which(mpv_path) is None:
            raise MpvError(f"mpv not found ({mpv_path})")
        self.resolver = resolver
        self.on_track_end = on_track_end
        self._req_id = 0
        self._lock = threading.Lock()
        self._current_url: Optional[str] = None
        self._closed = False

        self._tmp = tempfile.mkdtemp(prefix="tcplayer-mpv-")
        self.socket_path = socket_path or os.path.join(self._tmp, "ipc.sock")

        args = [
            mpv_path,
            "--idle=yes",
            "--no-video",
            "--no-terminal",
            f"--ao={ao}",
            f"--input-ipc-server={self.socket_path}",
            # Don't let one unreachable URL kill the player.
            "--keep-open=no",
            # DASH tracks are a local .mpd file, so mpv's cache=auto thinks they
            # aren't network streams and reads only ~1s ahead: a short network
            # stall then drops the audio. Force the cache on to read well ahead
            # (bounded by mpv's default demuxer-max-bytes, 150 MiB).
            "--cache=yes",
            # Tidal HI_RES/LOSSLESS streams are DASH: a local .mpd whose segments
            # are fetched over https. ffmpeg restricts nested protocols for local
            # files to file,crypto,data, so allow the ones DASH needs.
            "--demuxer-lavf-o=protocol_whitelist=[file,crypto,data,https,tls,tcp]",
        ]
        if audio_device:
            args.append(f"--audio-device={audio_device}")
        self._proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        self._conn = self._connect()
        self._reader = threading.Thread(target=self._read_events, daemon=True)
        self._reader.start()

    # -- connection ---------------------------------------------------------
    def _connect(self, timeout: float = 5.0) -> socket.socket:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise MpvError("mpv exited during startup")
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.socket_path)
                return s
            except OSError:
                time.sleep(0.05)
        raise MpvError("timed out connecting to mpv IPC socket")

    def _read_events(self) -> None:
        buf = b""
        while not self._closed:
            try:
                data = self._conn.recv(65536)
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._on_event(msg)

    def _on_event(self, msg: dict) -> None:
        if msg.get("event") == "end-file" and msg.get("reason") == "eof":
            cb = self.on_track_end
            if cb is not None:
                # Run outside the reader thread's recv loop to avoid reentrancy.
                threading.Thread(target=cb, daemon=True).start()

    # -- IPC command --------------------------------------------------------
    # The persistent connection (self._conn) is owned by the event reader
    # thread. Commands use a fresh short-lived connection each time so a reply
    # can be read cleanly without racing the event stream.
    def _sync_command(self, parts: list) -> dict:
        """One-shot command on a fresh connection, for a clean reply read."""
        if self._closed:
            raise MpvError("backend is closed")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.socket_path)
        try:
            with self._lock:
                self._req_id += 1
                rid = self._req_id
            s.sendall((json.dumps({"command": parts, "request_id": rid}) + "\n").encode())
            s.settimeout(5.0)
            buf = b""
            while b"\n" in buf or True:
                data = s.recv(65536)
                if not data:
                    break
                buf += data
                for line in buf.split(b"\n"):
                    if not line.strip():
                        continue
                    try:
                        m = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if m.get("request_id") == rid and "error" in m:
                        return m
        finally:
            s.close()
        return {"error": "no-reply"}

    def get_property(self, name: str):
        m = self._sync_command(["get_property", name])
        return m.get("data") if m.get("error") == "success" else None

    # -- apply engine actions ----------------------------------------------
    def apply(self, actions: list[Action]) -> None:
        for a in actions:
            self._apply_one(a)

    def _apply_one(self, a: Action) -> None:
        if isinstance(a, (Play, LoadTrack)):
            url = self.resolver(a.media_id)
            if not url:
                return
            self._current_url = url
            start = max(0, a.position_ms) / 1000.0
            # mpv loadfile: url, flags, index(-1), options-string. The start
            # position goes in the options string (the dict form is rejected by
            # mpv 0.40).
            self._sync_command(["loadfile", url, "replace", -1, f"start={start}"])
            paused = isinstance(a, LoadTrack)
            self._sync_command(["set_property", "pause", paused])
        elif isinstance(a, Resume):
            self._sync_command(["set_property", "pause", False])
        elif isinstance(a, Pause):
            self._sync_command(["set_property", "pause", True])
        elif isinstance(a, Stop):
            self._sync_command(["stop"])
            self._current_url = None
        elif isinstance(a, Seek):
            self._sync_command(["seek", a.position_ms / 1000.0, "absolute"])
        elif isinstance(a, SetVolume):
            self._sync_command(["set_property", "volume", round(a.level * 100)])
            self._sync_command(["set_property", "mute", bool(a.mute)])
        # Send actions are not for this backend; ignored here.

    @property
    def current_url(self) -> Optional[str]:
        return self._current_url

    def close(self) -> None:
        try:
            self._sync_command(["quit"])
        except Exception:
            pass
        self._closed = True
        try:
            self._conn.close()
        except Exception:
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        shutil.rmtree(self._tmp, ignore_errors=True)
