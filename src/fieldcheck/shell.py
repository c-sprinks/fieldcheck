"""Running system commands and reading small files."""

import os
import signal
import subprocess
import threading
import time

os.environ["NMAPDIR"] = "/usr/share/nmap"  # otherwise nmap first runs scripts from ~/.nmap, with our permissions
os.environ["NMAP_PRIVILEGED"] = "1"  # nmap looks for root, not for the permission, and would refuse its raw scans

KIDS = set()  # process groups of the commands running right now, so a kill can take them along
KIDS_LOCK = threading.RLock()
DYING = threading.Event()


def sh(cmd, timeout=30):
    """Run a shell command and return what it printed.

    On a timeout the whole process group is killed. Killing only the shell would leave a timed-out
    arp-scan sending while the next one starts, which doubles the ARP rate on the customer's switch.
    """
    while DYING.is_set() and threading.current_thread() is not threading.main_thread():
        time.sleep(1)  # the app is being killed: a check in the background starts nothing more
    with KIDS_LOCK:
        process = subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        KIDS.add(process.pid)
    try:
        out, _ = process.communicate(timeout=timeout)
        return out.strip()
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        out, _ = process.communicate()
        return (out or "").strip()
    finally:
        KIDS.discard(process.pid)


def run(*words, timeout=15):
    """Run a program without a shell -> its CompletedProcess. One that is missing or hangs counts as failed."""
    try:
        return subprocess.run(words, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(words, 1, "", type(error).__name__)


def stop_all():
    """The app is closing: end the commands that are running, which would outlive it, and start no more."""
    DYING.set()
    with KIDS_LOCK:
        for group in list(KIDS):
            try:
                os.killpg(group, signal.SIGKILL)
            except OSError:
                pass


def read(path, default=""):
    """A small text file's content, or default when it can't be read."""
    try:
        with open(path, errors="replace") as f:  # a log cut off mid-character must not close the app
            return f.read().strip()
    except OSError:
        return default
