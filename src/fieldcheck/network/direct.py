"""Direct device: one device plugged straight into the Zero. Find its address and say what it is."""

import re
from dataclasses import dataclass, field

from fieldcheck.network.arp import arp_owners, maker_of_mac
from fieldcheck.network.discovery import asked_devices
from fieldcheck.network.handoff import CAMS, as_cam
from fieldcheck.network.link import IFACE, LINK_UP, link_state, real_first, routable_ip4
from fieldcheck.network.loan import settle_net
from fieldcheck.network.makers import brand_for, clean_name, kind_for, kind_of
from fieldcheck.network.mdns import mdns_devices
from fieldcheck.network.probe import MAX_TESTED, look_at
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE, time_left
from fieldcheck.network.report import (
    LINE_CHARS,
    NOT_CHECKED,
    PLUG_IN,
    asked_blocks,
    device_head,
    device_lines,
    device_short,
    is_net_gear,
    mac_line,
    maker_line,
    quiet_lines,
    shared_warning,
    totals,
)
from fieldcheck.network.sweep import LISTEN_S, heard_nets, listen_for_devices, slow_sweep, wait_addr
from fieldcheck.screen import BAD, WARN
from fieldcheck.shell import sh

ANNOUNCED = "its own announcement"


@dataclass
class PluggedIn:
    """A device on the cable."""

    ip: str  # the one to test and to show first
    mac: str  # "" = not known
    found_by: str
    ips: set = field(default_factory=set)  # all of its addresses, ip too
    name: str = ""  # from mDNS
    host: str = ""  # from its DHCP question, LLDP or CDP
    hints: set = field(default_factory=set)
    about: list = field(default_factory=list)  # result lines from asked_devices()

    def __post_init__(self):
        self.ips.add(self.ip)


def check_direct():
    """Listen for the device to announce its address, search the likely ranges if it stays quiet, then test it."""
    up, status = link_state()
    if not up:
        return [(BAD, f"Link: {status}"), *PLUG_IN]
    DIRECT_GO.clear()
    DIRECT_STATE["note"] = ""
    time_left(LISTEN_S + 40)
    seen = listen_for_devices()
    DIRECT_STATE["phase"] = "check"
    time_left(40)

    found, notes = heard_or_searched(seen)
    time_left(35)
    add_named(found)
    shared, sharing_lines = sort_out_addresses(found)
    notes += sharing_lines
    for dev in found:
        add_heard(dev, seen.get(dev.mac, {}))
    found.sort(key=lambda dev: is_net_gear(dev.mac))

    known = {dev.mac for dev in found if dev.mac}
    asking = [mac for mac, heard in seen.items() if heard["dhcp"] and mac not in known]
    blocks = asking_blocks(asking, seen)
    known.update(asking)
    others = add_answers(found, known)
    known.update(dev.mac for dev in others)
    quiet = [mac for mac in seen if mac not in known]
    if quiet:
        notes.append((None, f"{len(quiet)} more heard with no address, see the end"))

    if not found:
        blocks += asked_blocks(others)
        if not any(dev.ip for dev in others):
            notes += [
                (BAD, "No device address found"),
                (None, "Power-cycle it while this is listening."),
                (None, "3 Find devices · Full looks at more."),
            ]
        return totals(blocks) + notes + blocks + quiet_lines(quiet, seen, {})

    found = merge_same_address(found, shared)
    tested, limit_lines = how_many_to_test(found)
    blocks = found_blocks(found, shared, tested) + blocks + asked_blocks(others)
    blocks += quiet_lines(quiet, seen, {dev.mac: device_name(dev) for dev in found})
    return totals(blocks) + notes + limit_lines + blocks


def sort_out_addresses(found):
    """Choose the address to test each device by, one that no other device has when there is one.

    -> ({ip: MACs} of the addresses that two devices have, lines about them)
    """
    shared = add_sharing(found)
    lines = []
    if shared is None:
        lines.append(NOT_CHECKED)
        shared = {}
    for ip, macs in shared.items():
        lines += shared_warning(ip, len(macs), [address for dev in found if dev.mac in macs for address in dev.ips])
    for dev in found:
        dev.ip = min(dev.ips, key=lambda ip: (ip in shared, real_first(ip)))
    return shared, lines


def how_many_to_test(found):
    """-> (the first how many devices to test, a line when that isn't all of them)

    This check is for one device. On a network that gave us an address, a crowd means the cable is in somebody's
    switch: list what is there, but don't test machines nobody asked about.
    """
    if routable_ip4() and sum(not is_net_gear(dev.mac) for dev in found) > MAX_TESTED:
        return 0, [(WARN, "Many devices here: listed, not tested")]
    if len(found) > MAX_TESTED:
        return MAX_TESTED, [(WARN, f"Only the first {MAX_TESTED} were tested")]
    return MAX_TESTED, []


def add_heard(dev, heard):
    """What it announced itself, also when its address was found another way. heard = {} when it said nothing."""
    dev.host = dev.host or heard.get("host", "")
    dev.hints.update(heard.get("hints", ()))
    if heard.get("dhcp"):
        dev.hints.add("asks for DHCP")


def heard_or_searched(seen):
    """The devices with an address -> (devices, lines about the search). Network gear goes last.

    A switch talks and a quiet device doesn't, so hearing only network gear doesn't end the search. Nor
    does a self-assigned 169.254 address: many devices have a fixed one too, and that is the one to find.
    """
    found = []
    for mac, heard in seen.items():
        if heard["ips"]:
            ips = set(heard["ips"])
            found.append(PluggedIn(min(ips, key=real_first), mac, ANNOUNCED, ips))
    route = re.search(r"default via (\S+)", sh(f"ip route show default dev {IFACE}"))
    gateway = route.group(1) if route else ""
    announced = any(
        not is_net_gear(dev.mac) and not dev.ip.startswith("169.254.") and gateway not in dev.ips for dev in found
    )
    notes = []
    if not announced:
        wait_addr()
    settle_net()
    if not announced:
        rows, notes = slow_sweep(
            heard_nets(seen)[1],
            LINK_UP["changes"],
            routable_ip4(),
            lambda got: any(not is_net_gear(row[1]) for row in got),
        )
        add_searched(found, rows)
    found.sort(key=lambda dev: is_net_gear(dev.mac))
    return found, notes


def add_searched(found, rows):
    """Add the search's (ip, mac, maker, name) rows."""
    by_mac = {dev.mac: dev for dev in found}
    for ip, mac in [(row[0], row[1].lower()) for row in rows]:
        dev = by_mac.get(mac)
        if not dev:
            by_mac[mac] = PluggedIn(ip, mac, "searching")
            found.append(by_mac[mac])
        elif ip not in dev.ips:
            dev.ips.add(ip)
            if dev.found_by == ANNOUNCED:
                dev.found_by = f"{ANNOUNCED} + searching"
    for dev in found:
        dev.ip = min(dev.ips, key=real_first)


def add_named(found):
    """Add what answers mDNS. It answers from its real address, even one outside every factory range."""
    for name, mac, ips in mdns_devices():
        dev = next((dev for dev in found if (dev.mac == mac if mac else dev.ip in ips)), None)
        if not dev:
            dev = PluggedIn(ips[0], mac, "asking for names", name=name)
            found.insert(0, dev)
        elif mac or not dev.name:
            dev.name = name
        dev.ips.update(ips)


def add_sharing(found):
    """Addresses that two devices have, {ip: MACs}, or None when we could not ask. A MAC not seen until now is added to
    found."""
    owners = arp_owners([ip for dev in found for ip in dev.ips])
    if owners is None:
        return None
    shared = {ip: macs for ip, macs in owners.items() if len(macs) > 1}
    for ip, macs in shared.items():
        for mac in macs - {dev.mac for dev in found}:
            found.append(PluggedIn(ip, mac, "searching"))
    return shared


def asking_blocks(macs, seen):
    """The devices that asked for DHCP and never showed an address."""
    blocks = []
    for mac in macs:
        maker = maker_of_mac(mac)
        name = seen[mac]["host"] or maker or "Unknown device"
        blocks += device_head(name, kind_of(f"{maker} {name}"))
        blocks += [(WARN, "No address yet: it is asking for DHCP"), (None, "5 Hand out IPs can give it one")]
        blocks += maker_line(maker, name) + mac_line(mac)
    return blocks


def add_answers(found, known):
    """Ask HID, Hikvision, BACnet and IPv6. An answer from a device in found is added to that device.

    Returns the answers from other devices, except those whose MAC is in known.
    """
    others = []
    for answer in asked_devices():
        dev = next((dev for dev in found if is_from(answer, dev)), None)
        if not dev:
            if answer.mac not in known:
                others.append(answer)
        elif answer.ip:
            dev.about += [(None, answer.name[:LINE_CHARS])] + answer.lines
    return others


def is_from(answer, dev):
    if answer.mac:
        return answer.mac == dev.mac
    return not answer.routed and answer.ip in dev.ips


def merge_same_address(found, shared):
    """One box may answer ARP from one MAC and announce itself from the next: join entries with the same address."""
    merged = []
    for dev in found:
        twin = next((other for other in merged if other.ip == dev.ip and dev.ip not in shared), None)
        if twin:
            twin.ips |= dev.ips
            twin.hints |= dev.hints
            twin.host = twin.host or dev.host
            twin.name = twin.name or dev.name
            twin.about += dev.about
        else:
            merged.append(dev)
    return merged


def device_name(dev):
    return clean_name(dev.name) or dev.host or maker_of_mac(dev.mac)


def found_blocks(found, shared, tested):
    """A block for each device; the first few (tested) are tested, the rest only listed."""
    blocks = []
    # Network gear is not what was plugged in, unless it is all there is: some of its makers sell cameras too.
    only_gear = not routable_ip4() and all(is_net_gear(dev.mac) for dev in found)
    for position, dev in enumerate(found):
        time_left(12 * max(1, min(MAX_TESTED, len(found)) - position))
        ip, ips, mac = dev.ip, dev.ips, dev.mac
        gear = is_net_gear(mac) and not only_gear
        maker = maker_of_mac(mac)
        name = device_name(dev) or "Unknown device"
        brand = brand_for(f"{maker} {name}", ips)
        kind = kind_of(maker) if gear else kind_for(brand, name if only_gear else f"{maker} {name}")
        if kind == "Cameras":
            CAMS.append(as_cam(name, mac, ips))
        if position >= tested:
            blocks += device_short(name, ips, mac, brand, shared, maker, dev.about, kind)
            continue
        web, more = ({}, []) if gear or ip in shared else look_at(ip, ips, brand)
        more = more + dev.about + maker_line(maker, name) + hint_lines(dev.hints)
        more.append((None, f"Found by: {dev.found_by}"))
        blocks += device_lines(name, ips, mac, brand, shared, web, more, kind)
    return blocks


def hint_lines(hints):
    """ "Heard: ..." with as many hints as fit on each line."""
    lines = []
    hints = sorted(hints)
    while hints:
        line = "Heard: " + hints.pop(0)
        while hints and len(line) + 2 + len(hints[0]) <= LINE_CHARS:
            line += ", " + hints.pop(0)
        lines.append((None, line))
    return lines
