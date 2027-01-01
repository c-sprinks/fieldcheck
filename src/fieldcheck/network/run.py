"""Running one check at a time, and cleaning up after a check that failed or was killed."""

import fcntl
import os
import re
import sys

from fieldcheck.errors import save_error
from fieldcheck.network.dhcp import LEASES
from fieldcheck.network.link import IFACE, OURS
from fieldcheck.network.loan import LOAN
from fieldcheck.network.progress import BUSY
from fieldcheck.paths import RUN_DIR
from fieldcheck.screen import BAD
from fieldcheck.shell import sh, stop_all

LOCK = f"{RUN_DIR}/fieldcheck.lock"
RUNNING = {"on": False}  # this copy has a check going, so a kill has something to take back


def clean_up():
    """Take back what a killed run left behind: our DHCP server, our scans and our borrowed addresses."""
    # [d], [a] and [n] keep pkill from matching the shell that runs it.
    sh("pkill -f '[d]hcp-leasefile=" + LEASES + "'")
    our_scans = (
        f"[a]rp-scan -I {IFACE} --arpspa=",
        "[n]map -Pn -n -T3 --max-rate 20 ",
        f"[n]map -e {IFACE} --script broadcast-dhcp",
    )
    sh(f"pkill -f '{'|'.join(our_scans)}'")
    for line in sh(f"ip -4 addr show {IFACE}").splitlines():
        address = re.search(r"inet (\S+)", line)
        if address and OURS.search(line.strip()):
            sh(f"ip addr del {address.group(1)} dev {IFACE} 2>&1")


def run_alone(check):
    """Run one check, or return BUSY if another copy of the app is running one: two at once would double
    the ARP rate and take each other's borrowed address away. Without the lock nobody knows, so nothing is run.
    """
    try:
        lock = open(LOCK, "w")
    except OSError as error:
        save_error("network lock", error)
        return [(BAD, "Can't reserve the cable for this check"), (None, "Nothing was sent. Restart the Zero.")]
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return list(BUSY)
        RUNNING["on"] = True
        try:
            return _safe(check)
        finally:
            RUNNING["on"] = False


def killed(num, _):
    """Signal handler: stop our running scans first, which would outlive us, then take our addresses back."""
    stop_all()
    if RUNNING["on"]:
        clean_up()
    os._exit(128 + num)


def _safe(check):
    """Run a check; an unexpected error becomes its result, so the screen never freezes."""
    try:
        return check()
    except Exception as e:
        save_error("network check", e)
        return [(BAD, f"Error: {type(e).__name__}"), (None, str(e)[:40])]
    finally:
        for address in LOAN.give_back():
            print(f"still on the port: {address}", file=sys.stderr)
