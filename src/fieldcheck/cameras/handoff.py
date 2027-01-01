"""What Network found, when Cameras was opened from there."""

import json
import os
import time
from typing import NamedTuple

from fieldcheck.cameras.camera import Camera
from fieldcheck.network.handoff import HANDOFF

MAX_AGE_S = 60  # older = left over from a start that failed


class Handoff(NamedTuple):
    link_changes: str  # the kernel's count at that time
    net: dict  # what Network knew about it
    cameras: list


def take_handoff():
    """-> Handoff, or None when there is none. The file is used once."""
    try:
        with open(HANDOFF) as f:
            text = f.read()
        os.remove(HANDOFF)
        found = json.loads(text)
        if not 0 <= time.monotonic() - found["at"] < MAX_AGE_S:
            return None
        cameras = [Camera(name=camera["name"], mac=camera["mac"] or "", ips=camera["ips"]) for camera in found["cams"]]
        return Handoff(found["link"], dict(found["net"]), cameras)
    except (OSError, ValueError, KeyError, TypeError):
        return None
