"""The cameras a check found, kept so Cameras can start without searching again."""

import re

from fieldcheck.network.link import real_first
from fieldcheck.paths import RUN_DIR

HANDOFF = f"{RUN_DIR}/fieldcheck-cameras.json"  # addresses and names only, never a login
CAMS = []  # the cameras in the last result


def as_cam(name, mac, ips):
    return {
        "name": name or "Camera",
        "mac": mac,
        "ips": sorted((ip for ip in ips if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip)), key=real_first),
    }
