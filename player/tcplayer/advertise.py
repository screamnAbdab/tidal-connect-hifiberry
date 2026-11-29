"""mDNS advertisement for the device, via avahi-publish-service.

The controller (phone) discovers the device over mDNS: a `_tidalconnect._tcp`
record on port 2019 whose TXT fields the Tidal app reads (ve/fn/id/ca/mn). The
player must publish this or it never appears in the app's device list.

We publish it exactly like the existing tdcn-advertise helper does, by running
`avahi-publish-service` as a child process (so there's no extra Python
dependency; avahi-utils is already present). The TXT values are resolved the way
a real device resolves them, so the record matches what the app expects:

    <model>-<id>._tidalconnect._tcp   port <port>
    TXT ve=1 fn=<friendly_name> id=<id> ca=0 mn=<model>

The record-building logic is a pure function (build_avahi_args) so it can be
tested without spawning anything. Only one advertiser (and one listener) for
port 2019 should run at a time: run this instead of tdcn's advertiser, not
alongside it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Optional

SERVICE_TYPE = "_tidalconnect._tcp"
DEFAULT_MODEL = "ZenStream"
DEFAULT_PORT = 2019


def resolve_device_id(uuid_path: str = "/etc/uuid") -> str:
    """tdcn's rule: /etc/uuid lower-cased, dashes removed; '0' if missing."""
    try:
        with open(uuid_path) as f:
            uuid = f.readline().strip()
    except OSError:
        uuid = ""
    uuid = uuid.lower().replace("-", "")
    return uuid or "0"


def resolve_friendly_name(
    machine_info_path: str = "/etc/machine-info",
    hostname_path: str = "/etc/hostname",
) -> str:
    """PRETTY_HOSTNAME if set, else the short system hostname, else HiFiBerry."""
    try:
        with open(machine_info_path) as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key == "PRETTY_HOSTNAME":
                    value = value.strip().strip("\"'")
                    if value:
                        return value
    except OSError:
        pass
    try:
        with open(hostname_path) as f:
            host = f.readline().strip()
    except OSError:
        host = os.uname().nodename
    return host.split(".")[0] or "HiFiBerry"


def build_avahi_args(
    model: str,
    device_id: str,
    friendly_name: str,
    port: int = DEFAULT_PORT,
    ca: int = 0,
) -> list[str]:
    """The exact avahi-publish-service argv for this device's record."""
    return [
        "avahi-publish-service",
        f"{model}-{device_id}",
        SERVICE_TYPE,
        str(port),
        "ve=1",
        f"fn={friendly_name}",
        f"id={device_id}",
        f"ca={ca}",
        f"mn={model}",
    ]


class MdnsAdvertiser:
    """Publishes the device's _tidalconnect._tcp record while running."""

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        model: str = DEFAULT_MODEL,
        device_id: Optional[str] = None,
        friendly_name: Optional[str] = None,
    ):
        self.model = model
        self.port = port
        self.device_id = device_id or resolve_device_id()
        self.friendly_name = friendly_name or resolve_friendly_name()
        self.argv = build_avahi_args(self.model, self.device_id, self.friendly_name, port)
        self._proc: Optional[subprocess.Popen] = None

    def start(self) -> bool:
        """Launch avahi-publish-service. Returns False if unavailable."""
        if shutil.which(self.argv[0]) is None:
            return False
        self._proc = subprocess.Popen(
            self.argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return True

    def stop(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                self._proc.kill()
            except Exception:  # noqa: BLE001
                pass
        self._proc = None

    def __enter__(self) -> "MdnsAdvertiser":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
