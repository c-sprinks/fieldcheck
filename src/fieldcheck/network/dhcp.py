"""DHCP on the wired port: who hands out addresses, and handing them out ourselves."""

import os
import re
import subprocess

from fieldcheck.network.link import IFACE, OURS, SERVE_PROTO, ip4
from fieldcheck.shell import read, sh

LL_ME = "169.254.250.250"  # used for a moment when the port has no address at all
SERVE_NET = "192.168.250"  # private /24 the Zero hands out from: .1 = the Zero, .100-.199 = devices
POOL = [f"{SERVE_NET}.{last}" for last in range(100, 200)]
LEASES = "/tmp/fieldcheck-leases"
SERVER_ID = r"Server Identifier: (\d+\.\d+\.\d+\.\d+)"


def _ask_dhcp():
    """Broadcast one ordinary DISCOVER and return what nmap printed.

    With no address on the port, nmap's script crashes, sends nothing and still ends with "Nmap done", which reads as
    "no server here". So hold a self-assigned address while asking, and use -d, which makes nmap report the crash.
    """
    no_address = not ip4()
    if no_address:
        sh(f"ip addr add {LL_ME}/16 dev {IFACE} label {IFACE}:ll scope link 2>&1")
    try:
        return sh(f"nmap -e {IFACE} --script broadcast-dhcp-discover -d --script-args timeout=5s 2>/dev/null", 25)
    finally:
        if no_address:
            sh(f"ip addr del {LL_ME}/16 dev {IFACE} 2>&1")


def dhcp_servers():
    """Every DHCP server that answers."""
    return sorted(set(re.findall(SERVER_ID, _ask_dhcp())))


def other_dhcp_server():
    """The server that already answers here, "" when nobody does, None when the question could not be asked.

    Always ask before serve_start: a second DHCP server breaks a real network.
    """
    printed = _ask_dhcp()
    server = re.search(SERVER_ID, printed)
    if server:
        return server.group(1)
    asked = "Nmap done" in printed and "threw an error" not in printed
    return "" if asked else None


def has_serve_address():
    """Is the address we hand out from on the port, and put there by us?"""
    lines = [line.strip() for line in sh(f"ip -4 addr show {IFACE}").splitlines()]
    return any(line.startswith(f"inet {SERVE_NET}.1/") and OURS.search(line) for line in lines)


def take_serve_address():
    """Put the address we hand out from on the port. False = it didn't work, or somebody else set it there."""
    if not has_serve_address():
        sh(f"ip addr add {SERVE_NET}.1/24 dev {IFACE} proto {SERVE_PROTO} 2>&1")
    return has_serve_address()


def drop_serve_address():
    """Take it off again, but never one that somebody else set."""
    if has_serve_address():
        sh(f"ip addr del {SERVE_NET}.1/24 dev {IFACE} 2>&1")


def serve_start(secs, in_use=None):
    """Start dnsmasq on the address of take_serve_address(). `timeout` ends it even if this program is killed.

    in_use = {address: MAC} for devices that already have an address we could give out. Each is kept for its device.
    """
    me = read(f"/sys/class/net/{IFACE}/address").lower()
    return subprocess.Popen(
        [
            "timeout",
            str(secs),
            "/usr/sbin/dnsmasq",
            "--no-daemon",
            "--conf-file=/dev/null",
            "--port=0",
            f"--interface={IFACE}",
            "--bind-interfaces",
            f"--dhcp-range={POOL[0]},{POOL[-1]},255.255.255.0,5m",
            f"--dhcp-host={me},ignore",  # never lease to the Zero's own DHCP client
            *[f"--dhcp-host={mac},{ip}" for ip, mac in (in_use or {}).items()],
            f"--dhcp-leasefile={LEASES}",
            "--dhcp-authoritative",
            "--dhcp-option=3",  # offer no router
            "--dhcp-option=6",  # and no DNS server
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def serve_stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()  # timeout passes it on to dnsmasq
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, 9)
            proc.wait(3)
