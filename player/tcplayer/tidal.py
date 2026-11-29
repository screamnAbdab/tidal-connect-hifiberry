"""Tidal cloud client: queue window and playback info -> stream URL.

Scope and ethics (see README): this makes authenticated HTTPS calls to Tidal
using the tokens the controller (the user's own Tidal app) hands the device in
`loadCloudQueue`, to fetch the user's own queue and the playback info for tracks
the user is licensed to stream. It is the same set of calls the shipped tdcn
already makes. It does not touch the device TLS certificate (out of scope), and
no tokens or secrets are stored in this repo.

The HTTP layer is injectable (`opener`) so the whole client is unit-tested with
canned fixtures and no network (see tests/test_tidal.py). Response shapes are
based on the fields tdcn references and public Tidal API knowledge; anything not
yet confirmed against live traffic is marked UNVERIFIED and parsed defensively.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Optional

from .engine import Item

# An opener abstracts one HTTP round-trip so tests can stub it:
#   opener(method, url, headers, data_bytes_or_None) -> (status_int, body_bytes)
Opener = Callable[[str, str, dict, Optional[bytes]], "tuple[int, bytes]"]


def _urllib_opener(method: str, url: str, headers: dict, data: Optional[bytes]):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class TidalError(RuntimeError):
    pass


def _dash_codec(mpd: bytes) -> str:
    """Best-effort codec from a DASH MPD (the Representation @codecs). Optional."""
    try:
        root = ET.fromstring(mpd)
    except ET.ParseError:
        return ""
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "Representation" and el.get("codecs"):
            return el.get("codecs", "")
    return ""


@dataclass
class SessionInfo:
    """The server URLs and auth handed to the device in loadCloudQueue."""

    content_base: str  # e.g. https://api.tidal.com/v1
    content_auth: str  # "Bearer <jwt>" for the content API
    queue_base: str  # e.g. https://connectqueue.tidal.com/v1/queues
    queue_auth: str  # "Bearer <jwt>" for the queue API
    audio_quality: str = "LOSSLESS"
    # For the switch_client token exchange (used only if the headerAuth above is
    # not accepted). client_id comes from device config at runtime, never hardcoded.
    oauth_url: str = ""
    oauth_grant_type: str = ""
    oauth_scope: str = ""
    access_token: str = ""
    refresh_token: str = ""
    client_id: str = ""

    @classmethod
    def from_load_cloud_queue(cls, msg: dict, client_id: str = "") -> "SessionInfo":
        content = msg.get("contentServerInfo", {})
        queue = msg.get("queueServerInfo", {})
        c_auth = content.get("authInfo", {})
        oauth = c_auth.get("oauthServerInfo", {})
        form = oauth.get("formParameters", {})
        params = oauth.get("authInfo", {}).get("oauthParameters", {})
        return cls(
            content_base=content.get("serverUrl", "").rstrip("/"),
            content_auth=c_auth.get("headerAuth", ""),
            queue_base=queue.get("serverUrl", "").rstrip("/"),
            queue_auth=queue.get("authInfo", {}).get("headerAuth", ""),
            audio_quality=content.get("queryParameters", {}).get("audioquality", "LOSSLESS"),
            oauth_url=oauth.get("serverUrl", ""),
            oauth_grant_type=form.get("grant_type", ""),
            oauth_scope=form.get("scope", ""),
            access_token=params.get("accessToken", ""),
            refresh_token=params.get("refreshToken", ""),
            client_id=client_id,
        )


@dataclass
class StreamInfo:
    url: str
    codec: str = ""
    mime_type: str = ""
    quality: str = ""


class TidalClient:
    def __init__(self, session: SessionInfo, opener: Optional[Opener] = None):
        self.session = session
        self._opener = opener or _urllib_opener
        self._device_auth: Optional[str] = None  # set if switch_client is used
        self._tmpdir: Optional[str] = None
        self._mpd_files: list[str] = []  # temp .mpd files, newest last

    # -- low-level ----------------------------------------------------------
    def _get_json(self, url: str, auth: str) -> dict:
        status, body = self._opener("GET", url, {"Authorization": auth}, None)
        if status // 100 != 2:
            raise TidalError(f"GET {url.split('?')[0]} -> HTTP {status}")
        try:
            return json.loads(body)
        except json.JSONDecodeError as e:
            raise TidalError(f"GET {url.split('?')[0]} -> bad JSON: {e}") from e

    # -- optional token exchange (switch_client) ----------------------------
    def obtain_device_token(self) -> str:
        """Exchange the controller token for a device-scoped one.

        Only needed if the headerAuth from loadCloudQueue is not accepted for
        the content API. UNVERIFIED against live traffic.
        """
        s = self.session
        if not (s.oauth_url and s.client_id):
            raise TidalError("switch_client not configured (need oauth_url and client_id)")
        form = {
            "grant_type": s.oauth_grant_type or "switch_client",
            "scope": s.oauth_scope or "r_usr",
            "client_id": s.client_id,
            "access_token": s.access_token,
            "refresh_token": s.refresh_token,
        }
        data = urllib.parse.urlencode(form).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        status, body = self._opener("POST", s.oauth_url, headers, data)
        if status // 100 != 2:
            raise TidalError(f"token switch -> HTTP {status}")
        tok = json.loads(body).get("access_token")
        if not tok:
            raise TidalError("token switch returned no access_token")
        self._device_auth = f"Bearer {tok}"
        return self._device_auth

    def _content_auth(self) -> str:
        return self._device_auth or self.session.content_auth

    # -- queue --------------------------------------------------------------
    def queue_window(self, queue_id: str, before: int = 10, after: int = 10):
        """Fetch the item window around the queue cursor.

        Returns (items, cursor_index). Field names (items/currentItemId/…) are
        UNVERIFIED; parsed defensively and tolerant of absence.
        """
        # Tidal expects lowercase param names here (confirmed live).
        q = urllib.parse.urlencode({"beforesize": before, "aftersize": after})
        url = f"{self.session.queue_base}/{queue_id}/window?{q}"
        data = self._get_json(url, self.session.queue_auth)
        # Confirmed live shape: {"items":[{id, media_id, type, streamable,
        # properties:{active, source_id, source_type, original_order},
        # display_info:{title, duration_ms, artists[], images{low/medium/high},
        # album_title}}], includes_head, includes_tail}. The current item is the
        # one whose properties.active is true.
        raw = data.get("items") or []
        items: list[Item] = []
        cursor = 0
        for entry in raw:
            if entry.get("type") not in (None, "track"):
                continue
            media_id = str(entry.get("media_id") or entry.get("mediaId") or "")
            if not media_id:
                continue
            item_id = str(entry.get("id") or entry.get("itemId") or "")
            di = entry.get("display_info") or {}
            media_info = {
                "itemId": item_id,
                "mediaId": media_id,
                "mediaType": 0,
                "metadata": {
                    "title": di.get("title", ""),
                    "artists": di.get("artists", []),
                    "albumTitle": di.get("album_title", ""),
                    "duration": di.get("duration_ms", 0),
                    "images": di.get("images", {}),
                },
            }
            active = entry.get("properties", {}).get("active")
            if active in (True, "true"):
                cursor = len(items)
            items.append(Item(item_id=item_id, media_id=media_id, media_info=media_info))
        return items, cursor

    # -- playback -----------------------------------------------------------
    def playback_info(self, track_id: str) -> StreamInfo:
        q = urllib.parse.urlencode(
            {
                "audioquality": self.session.audio_quality,
                "playbackmode": "STREAM",
                "assetpresentation": "FULL",
            }
        )
        url = f"{self.session.content_base}/tracks/{track_id}/playbackinfopostpaywall?{q}"
        data = self._get_json(url, self._content_auth())
        return self._parse_manifest(data, track_id)

    def _parse_manifest(self, info: dict, track_id: str = "") -> StreamInfo:
        mime = info.get("manifestMimeType", "")
        raw = info.get("manifest")
        if not raw:
            raise TidalError("playback info carried no manifest")
        try:
            decoded = base64.b64decode(raw)
        except Exception as e:  # noqa: BLE001
            raise TidalError(f"manifest is not base64: {e}") from e

        quality = info.get("audioQuality", "")
        # BTS manifest: JSON with a direct list of stream URLs (lower tiers).
        if "vnd.tidal.bts" in mime or decoded[:1] == b"{":
            try:
                m = json.loads(decoded)
            except json.JSONDecodeError as e:
                raise TidalError(f"manifest is not JSON: {e}") from e
            urls = m.get("urls") or []
            if not urls:
                raise TidalError("manifest listed no stream URL")
            return StreamInfo(
                url=urls[0],
                codec=(m.get("codecs") or ""),
                mime_type=(m.get("mimeType") or ""),
                quality=quality,
            )
        # DASH manifest (application/dash+xml): an MPD with segmented FLAC, used
        # for the LOSSLESS/HI_RES tiers. We hand the MPD straight to mpv/ffmpeg
        # (whose DASH demuxer resolves the segments), by writing it to a small
        # temp .mpd file and returning that path. No MPD internals to parse.
        if "dash+xml" in mime or decoded.lstrip()[:5] == b"<?xml":
            path = self._write_mpd(decoded, track_id)
            return StreamInfo(
                url=path,
                codec=_dash_codec(decoded),
                mime_type="application/dash+xml",
                quality=quality,
            )
        raise TidalError(f"unknown manifestMimeType: {mime!r}")

    def _write_mpd(self, mpd: bytes, track_id: str) -> str:
        if self._tmpdir is None:
            self._tmpdir = tempfile.mkdtemp(prefix="tcplayer-mpd-")
        path = os.path.join(self._tmpdir, f"{track_id or 'track'}.mpd")
        with open(path, "wb") as fh:
            fh.write(mpd)
        self._mpd_files.append(path)
        # Keep only the few most recent MPDs; old ones are no longer needed.
        while len(self._mpd_files) > 3:
            old = self._mpd_files.pop(0)
            if old != path:
                try:
                    os.remove(old)
                except OSError:
                    pass
        return path

    def close(self) -> None:
        import shutil

        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None
            self._mpd_files = []

    # -- integration helpers ------------------------------------------------
    def resolver(self):
        """A media_id -> URL callable for the mpv backend."""
        def resolve(media_id: str) -> Optional[str]:
            try:
                return self.playback_info(media_id).url
            except TidalError:
                return None

        return resolve
