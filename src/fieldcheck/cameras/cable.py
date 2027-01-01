"""The wired port the cameras are on: which cable is in it, and keeping Network off it meanwhile."""

import fcntl
from typing import NamedTuple

from fieldcheck.cameras.way import MARK
from fieldcheck.network.link import IFACE, LINK_UP, link_state, routable_ip4
from fieldcheck.network.run import LOCK, clean_up
from fieldcheck.shell import sh


class Cable(NamedTuple):
    """Which cable and network this is. Another value means that everything known about the old one is worthless."""

    is_up: bool
    link_changes: str  # the kernel's count, so a cable that was moved quickly is noticed too
    address: str  # the one the network gave, or ""


def cable_now():
    is_up = link_state()[0]
    return Cable(is_up, LINK_UP["changes"], routable_ip4() if is_up else "")


class PortLock:
    """The lock Network uses too, so only one of them is ever on the port."""

    def __init__(self):
        self.file = None  # open while the port is ours

    def take(self):
        """-> we have it"""
        if self.file:
            return True
        file = open(LOCK, "w")
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        self.file = file
        clean_up()
        sh(f"ip route flush dev {IFACE} {MARK} 2>&1")  # what a killed run left on the port
        return True

    def release(self):
        if self.file:
            self.file.close()
            self.file = None
