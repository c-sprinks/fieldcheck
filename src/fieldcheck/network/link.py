"""The wired port: its link, its address, and what we know about the network behind it."""

import ipaddress
import os
import re
import time

from fieldcheck.screen import WARN
from fieldcheck.shell import read, sh

IFACE = os.environ.get("FIELDCHECK_IFACE", "eth0")
ADDR_WAIT_S = 40  # a Cisco port without portfast passes nothing for about 30 s after link-up

# "at" = when this app first saw the current link (0 = no link). "changes" = the kernel's up/down count at that
# moment, so a cable moved while a result is on the screen is still noticed.
LINK_UP = {"at": 0.0, "changes": None}

NET = {
    "settled": False,  # we have asked who hands out addresses
    "hands_off": False,  # borrow no address here
    "why": "",  # the reason for hands_off
    "switch": False,  # heard a live switch or several devices
    "early": False,  # asked while the switch may still have been holding the port shut: ask again
}

# Addresses this app adds for a moment, known by their label. The one it hands out addresses from has no label, because
# dnsmasq stops with "unknown interface eth0" when it has one and there is no 169.254 address beside it. That one has a
# protocol number instead. The kernel keeps it with the address, so it outlives a killed app, and an address that
# somebody else set, even the same one, doesn't have it.
SERVE_PROTO = 250
OURS = re.compile(rf"\b{IFACE}:(dc|ll)$| proto {SERVE_PROTO:#x} {IFACE}$")


def link_state():
    """-> (link is up, speed and duplex or what is wrong)"""
    changes = read(f"/sys/class/net/{IFACE}/carrier_changes")
    if changes != LINK_UP["changes"]:  # another cable or port, maybe another network: ask everything again
        LINK_UP.update(at=0.0, changes=changes)
        NET.update(settled=False, hands_off=False, why="", switch=False, early=False)
    if not os.path.exists(f"/sys/class/net/{IFACE}"):
        LINK_UP["at"] = 0.0
        return False, "no Ethernet (USB switch on Slave?)"
    if read(f"/sys/class/net/{IFACE}/carrier", "0") != "1":
        LINK_UP["at"] = 0.0
        return False, "NO LINK"
    LINK_UP["at"] = LINK_UP["at"] or time.monotonic()
    speed = read(f"/sys/class/net/{IFACE}/speed", "?")
    duplex = read(f"/sys/class/net/{IFACE}/duplex", "?")
    return True, f"{speed} Mb {duplex}"


def carrier_changes():
    return int(read(f"/sys/class/net/{IFACE}/carrier_changes", "0") or 0)


def ip4(iface=IFACE):
    """The first address on the port, ours or not, as 10.0.0.5/24."""
    found = re.search(r"inet (\d+\.\d+\.\d+\.\d+/\d+)", sh(f"ip -4 addr show {iface}"))
    return found.group(1) if found else ""


def routable_ip4():
    """The address the network gave the port, as 10.0.0.5/24, never one this app borrowed for a moment.

    The kernel's "dynamic" flag can't tell them apart: a lease that never runs out and an address typed in by hand
    don't have it.
    """
    for line in sh(f"ip -4 addr show {IFACE}").splitlines():
        found = re.search(r"inet (\d+\.\d+\.\d+\.\d+/\d+)", line)
        if found and not found.group(1).startswith("169.254.") and not OURS.search(line.strip()):
            return found.group(1)
    return ""


def may_borrow():
    """No address was given and nobody here hands them out: a free one may be borrowed."""
    return link_state()[0] and NET["settled"] and not NET["hands_off"] and not routable_ip4()


def part_searched():
    """We search only the /24 around us; say so when the network is bigger."""
    address = routable_ip4()
    if not address or int(address.split("/")[1]) >= 24:
        return []
    return [(WARN, f"Searched only {address.rsplit('.', 1)[0]}.x of a /{address.split('/')[1]}")]


def on_leased_subnet(ip):
    address = routable_ip4()
    try:
        return bool(address) and ipaddress.ip_address(ip) in ipaddress.ip_interface(address).network
    except ValueError:
        return False


def real_first(ip):
    """Sort key: a normal address before a self-assigned 169.254 one, "Answers on IPv6" last."""
    return not ip[:1].isdigit(), ip.startswith("169.254."), ip
