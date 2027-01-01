"""Unexpected errors, kept in a file that can go with a bug report."""

import errno
import os
import ssl
import traceback
from datetime import datetime

from fieldcheck.paths import LOG_DIR

ERRORS = f"{LOG_DIR}/errors.txt"
SAVED = set()  # errors that are in the file already


def kind_of(error):
    """The error's type, and for one from the system its name there: "OSError ENETUNREACH"."""
    kind = type(error).__name__
    if isinstance(error, OSError) and not isinstance(error, ssl.SSLError):  # OpenSSL counts its errors its own way
        kind += f" {errno.errorcode.get(error.errno, '')}"
    return kind.rstrip()


def save_error(where, error):
    """Add an error to errors.txt: what the app was doing, the kind of error and the lines of code it went through.

    The error's own message can hold a typed password or a card key, so it is left out. The same error is saved once:
    a loop can run into it every second.
    """
    code = "".join(traceback.format_tb(error.__traceback__))
    kind = kind_of(error)
    if (where, code, kind) in SAVED:
        return
    try:
        os.makedirs(os.path.dirname(ERRORS), exist_ok=True)
        with open(ERRORS, "a") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {where}\n{code}{kind}\n\n")
        SAVED.add((where, code, kind))
    except OSError:
        pass  # a full or read-only card must not turn one error into two
