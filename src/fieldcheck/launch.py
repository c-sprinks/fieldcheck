"""Switching between the front page and the three parts.

Each switch is an exec in the same process, so the Zero's launcher still sees the app it started.
"""

import ctypes
import os
import sys

START = "/usr/lib/fieldcheck/start"

# From <linux/prctl.h> and <linux/capability.h>
PR_CAP_AMBIENT = 47
PR_CAP_AMBIENT_CLEAR_ALL = 4
CAPABILITY_VERSION_3 = 0x20080522


def become(*words):
    """Replace this process with `fieldcheck <words>`."""
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.execv(sys.executable, ["python3", "-I", "-B", package_root, *words])


def open_part(name):
    """Open Network or Cameras through the starter, which hands them their network permissions."""
    os.execv(START, ["start", name])


def go_front(tile):
    """Go back to the front page, with this tile (1 to 3) selected."""
    become("front", "--tile", str(tile))


def keep_from_children(libc):
    """Programs started from here on get none of the network permissions."""
    libc.prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0)


def drop_permissions():
    """Give up everything the starter handed over; it hands it out again when a part is opened."""
    libc = ctypes.CDLL(None, use_errno=True)
    keep_from_children(libc)
    this_process = (ctypes.c_uint32 * 2)(CAPABILITY_VERSION_3, 0)
    no_capabilities = (ctypes.c_uint32 * 6)()
    if libc.capset(this_process, no_capabilities):
        raise OSError(ctypes.get_errno(), "couldn't drop the network permissions")
