"""go2rtc, the program that passes a camera's video on to the phone."""

import ctypes
import json
import os
import re
import signal
import socket
import subprocess
import time
import urllib.parse

from fieldcheck.launch import keep_from_children
from fieldcheck.paths import GO2RTC, RUN_DIR

RUN = f"{RUN_DIR}/fieldcheck-video"
GO_PORT = 1984  # on 127.0.0.1 only
# Everything else in a video address is escaped: "#" would start go2rtc's own options, "$" one of its variables.
UNSAFE_IN_PATH = r"[^!%&-;=?-Z_a-z~]"

# From <linux/prctl.h>
PR_SET_PDEATHSIG = 1


def _die_with_parent():
    """Runs in the new process: it gets none of our network permissions, and is killed when the app dies."""
    libc = ctypes.CDLL(None)
    keep_from_children(libc)
    libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL)


def quote(text):
    return urllib.parse.quote(text, safe="")


def config(uri):
    """go2rtc's settings for one camera. ${CAM} is filled in from the environment, so the login is in no file."""
    address = urllib.parse.urlsplit(uri)
    path = (address.path or "/") + (f"?{address.query}" if address.query else "")
    path = re.sub(UNSAFE_IN_PATH, lambda match: quote(match.group(0)), path)
    return {
        "app": {"modules": ["api", "ws", "rtsp", "mp4", "webrtc"]},
        "rtsp": {"listen": ""},
        "log": {"level": "error"},
        "api": {"listen": f"127.0.0.1:{GO_PORT}", "allow_paths": ["/api/ws"]},
        "webrtc": {
            "listen": "",
            "ice_servers": [],
            "filters": {"interfaces": ["wlan0", "tailscale0"], "networks": ["udp4"]},
        },
        "streams": {"cam": "rtsp://${CAM}" + path + "#media=video#backchannel=0"},
    }


def launch(uri, user, password):
    """Start go2rtc for one camera -> its process, not answering yet"""
    os.makedirs(RUN, exist_ok=True)
    path = f"{RUN}/go2rtc-{GO_PORT}.json"
    with open(path, "w") as f:
        json.dump(config(uri), f)
    login = f"{quote(user)}:{quote(password)}@{urllib.parse.urlsplit(uri).netloc}"
    return subprocess.Popen(
        [GO2RTC, "-c", path],
        cwd="/",
        preexec_fn=_die_with_parent,
        env={"PATH": "/usr/bin:/bin", "HOME": "/", "CAM": login},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_until_ready(process):
    """-> it takes connections. False when it quit, or after some 4 seconds."""
    for _ in range(40):
        if process.poll() is not None:
            return False
        try:
            socket.create_connection(("127.0.0.1", GO_PORT), 0.5).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def end(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(1)


class Video:
    """The video of one camera at a time. stop() may be called from any thread."""

    def __init__(self):
        self.process = None  # the running go2rtc

    def start(self, uri, user, password):
        """-> it is running"""
        self.stop()
        process = self.process = launch(uri, user, password)
        return wait_until_ready(process)

    def stop(self):
        process, self.process = self.process, None
        if process:
            end(process)

    def has_quit(self):
        """Did it end by itself?"""
        process = self.process
        return bool(process) and process.poll() is not None
