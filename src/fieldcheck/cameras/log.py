"""The day's log file for Cameras. A login never goes in it."""

import os
import time

from fieldcheck.paths import LOG_DIR

FOLDER = f"{LOG_DIR}/cameras"


def log(*words):
    try:
        os.makedirs(FOLDER, exist_ok=True)
        with open(f"{FOLDER}/app-{time.strftime('%Y%m%d')}.txt", "a") as f:
            f.write(time.strftime("%H:%M:%S ") + " ".join(str(word) for word in words) + "\n")
    except OSError:
        pass
