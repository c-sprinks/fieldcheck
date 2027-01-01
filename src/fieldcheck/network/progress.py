"""What a running check and the screen tell each other.

A check runs in a thread. It leaves its state here for the screen to draw, and the screen leaves
key presses and answers here for the check.
"""

import threading
import time

from fieldcheck.screen import WARN

ASK = {"question": None, "answer": None}  # a yes/no question from the running check

DIRECT_GO = threading.Event()  # right or Enter was pressed: go on without waiting any longer

# phase = "listen", "address", "search" or "check"; end = when the check should be done, 0 = not known
DIRECT_STATE = {"phase": "", "heard": 0, "note": "", "end": 0.0, "exact": False}

BROKEN = []  # result lines about the background lookups that crashed in this check

BUSY = [(WARN, "Another check is using the cable"), (None, "Wait for it to finish, then run this again.")]


def ask(title, lines, no, yes):
    """Ask a yes/no question from inside a running check, and wait for the answer."""
    ASK["answer"] = None
    ASK["question"] = (title, lines, no, yes)
    while ASK["answer"] is None:
        time.sleep(0.1)
    return ASK["answer"]


def collect(lookup, default, lost, timeout=None):
    """A Lookup's result(). One that crashed gets a line in the check's result; lost = what may be wrong without it."""
    found = lookup.result(default, timeout)
    line = (WARN, f"{lookup.name} broke, so {lost}")
    if lookup.failed and line not in BROKEN:
        BROKEN.append(line)
    return found


def time_left(secs, exact=False):
    """Tell the screen this check is done in about this long."""
    DIRECT_STATE.update(end=time.monotonic() + secs, exact=exact)


def left_text():
    """The countdown for the screen."""
    left = DIRECT_STATE["end"] - time.monotonic()
    if not DIRECT_STATE["end"]:
        return "Working..."
    if left < 1:
        return "almost done"
    left = int(left + 0.999)
    return ("" if DIRECT_STATE["exact"] else "about ") + f"{left // 60}:{left % 60:02d} left"
