"""Finding devices that don't answer a search: listen to the wire, then ask whole address ranges, slowly."""

import ipaddress
import os
import re
import select
import subprocess
import time
from typing import NamedTuple, TypedDict

from fieldcheck.network.arp import ARP_LAST, ARP_TURN, arp_rows, next_to
from fieldcheck.network.link import (
    ADDR_WAIT_S,
    IFACE,
    LINK_UP,
    link_state,
    on_leased_subnet,
    part_searched,
    routable_ip4,
)
from fieldcheck.network.makers import COMMON_NETS, camera_subnets
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE, time_left
from fieldcheck.network.wire import PACKET
from fieldcheck.screen import WARN
from fieldcheck.shell import read


class Pace(NamedTuple):
    """How gently a search asks. net_s = seconds for one range of 254 addresses, late answers included."""

    arp_args: str
    net_s: int
    listen_s: int


class Heard(TypedDict):
    """What listening told about one device."""

    ips: set  # every address it sent from or called its own
    arp: set  # the ones it called its own in ARP
    dhcp: bool  # it asks for an address
    host: str
    hints: set  # how it announces itself


# 10 requests a second: Cisco's ARP inspection shuts a port at 15.
NETWORK_PACE = Pace("--interval=100 --retry=1", net_s=27, listen_s=60)
SLOW_NETS = 4  # at most this many of the ranges we heard are asked in one search
LISTEN_S = 120  # a camera can take over 45 s to boot and say something

# Devices that announce themselves, by UDP destination port and by multicast group.
ANNOUNCE_HINTS = {6524: "DoorBird broadcast", 35344: "DoorBird broadcast", 514: "boot syslog (Barix?)"}
ANNOUNCE_GROUPS = {"239.255.255.253": "InformaCast (IP speaker)"}

NOT_A_DEVICE_NET = ("169.254.", "172.17.", "127.")  # 172.17 = Docker inside the device itself


def likely_nets():
    """The factory ranges, the ones most gear comes in first."""
    return list(dict.fromkeys(COMMON_NETS + tuple(camera_subnets())))


def net_of(ip):
    """192.168.0.90 -> 192.168.0"""
    return ip.rsplit(".", 1)[0]


def slow_search(others=(), answered=lambda: (), enough=lambda heard, asked: False, heard=None, pace=NETWORK_PACE):
    """Listen for a minute to learn which /24s are in use (sends nothing), then ask those.

    others = lookups still running: they cost ARP too, so they finish first. answered() = the addresses that answered
    them: their ranges are in use too, even when nothing there was heard. enough(heard, asked) = we have what we came
    for. heard = what listen_for_devices() brought, when the caller has listened already.
    -> (the devices heard, the ones that answered, lines for the top), a device being (ip, mac, maker, name)
    """
    link, lease = LINK_UP["changes"], routable_ip4()
    DIRECT_GO.clear()
    if heard is None:
        time_left(pace.listen_s + (1 if lease else 3) * pace.net_s)
        heard = listen_for_devices(pace.listen_s)
    DIRECT_STATE.update(phase="search", note="")
    for thread in others:
        thread.join(20)
    rows, nets = heard_nets(heard)
    for net in sorted({net_of(ip) for ip in answered() if re.match(r"\d+\.\d+\.\d+\.\d+$", ip)}):
        if net not in nets and not net.startswith(NOT_A_DEVICE_NET):
            nets.append(net)
    asked, notes = slow_sweep(nets, link, lease, lambda got: enough(rows, got), pace)
    return rows, asked, notes


def heard_nets(heard):
    """What we heard -> ([(ip, mac, maker, name)], the /24s in use, busiest first)."""
    rows, count = [], {}
    for mac, device in heard.items():
        # What it says about itself in ARP counts. Its packets count too, unless they come from several ranges:
        # that is a router passing them on.
        ips = set(device["arp"])
        sent_from = {ip for ip in device["ips"] if not ip.startswith("169.254.")}
        if not ips & sent_from and len({net_of(ip) for ip in sent_from}) <= 1:
            ips |= device["ips"]
        rows += [(ip, mac, "", device["host"]) for ip in ips]
        for net in {net_of(ip) for ip in ips if not ip.startswith("169.254.")}:
            count[net] = count.get(net, 0) + 1
    return rows, sorted(count, key=lambda net: (-count[net], net))


def slow_sweep(nets, link, lease, enough=lambda rows: False, pace=NETWORK_PACE):
    """Ask those /24s, one after the other. With no address from the network, also the 2 most common ones, and then the
    other factory ranges until enough(rows) says so. DIRECT_GO stops it. -> (rows, lines for the top)"""
    nets, extra, skipped = _ranges_to_ask(nets, lease)
    notes = [(None, f"This network gave the Zero {lease}")] if lease else []
    rows, done = [], []
    DIRECT_GO.clear()
    for i, net in enumerate(nets + extra):
        if i >= len(nets) and enough(rows):
            break
        if DIRECT_GO.is_set():
            notes.append((WARN, "You stopped the search early"))
            break
        if not link_state()[0] or LINK_UP["changes"] != link or routable_ip4() != lease:
            notes.append((WARN, "The network changed: run it again"))
            break
        total = len(nets) if i < len(nets) else len(nets + extra)
        time_left((total - i) * pace.net_s + 5)
        DIRECT_STATE["note"] = f"searching {net}.x   {i + 1} of {total}"
        rows += _ask_range(net, lease, pace)
        done.append(net)
    DIRECT_STATE["note"] = ""
    return rows, notes + _searched_lines(done) + [(WARN, f"Heard, not searched: {net}.x") for net in skipped[:3]]


def _ranges_to_ask(nets, lease):
    """-> (the ranges to ask, the ones to add while nothing useful is found, the ones we heard but don't ask)"""
    if lease:  # ARP inspection drops anything outside the network that gave us the address
        own = net_of(lease)
        outside = [net for net in nets if not on_leased_subnet(net + ".1") and net != own]
        nets = [own] + [net for net in nets if net not in outside and net != own]
        return nets[:SLOW_NETS], [], nets[SLOW_NETS:] + outside
    nets, skipped = nets[:SLOW_NETS], nets[SLOW_NETS:]
    nets += [net for net in COMMON_NETS[:2] if net not in nets]
    return nets, [net for net in likely_nets() if net not in nets], skipped


def _ask_range(net, lease, pace):
    """One arp-scan of a /24, or of the network we have an address on when that is smaller."""
    target = f"{net}.0/24"
    if lease:
        leased = ipaddress.ip_interface(lease).network
        if leased.prefixlen > 24:
            target = leased
    sender = lease.split("/")[0] if lease else "0.0.0.0"
    with ARP_TURN:
        rows = [(*row, "") for row in arp_rows(f"--arpspa={sender} {pace.arp_args} {target}", 60)]
        ARP_LAST["at"] = time.monotonic()
    return rows


def _searched_lines(done):
    if len(done) > 6:
        return [(None, f"Searched {len(done)} address ranges")]
    lines = [(None, f"{'         ' if i else 'Searched:'} {net}.x") for i, net in enumerate(done)]
    if len(done) == 1:
        lines += part_searched()
    return lines


def listen_for_devices(secs=LISTEN_S):
    """Watch the port for anything sent by somebody else, until secs have passed or DIRECT_GO is set. Sends nothing.

    A device announces its own address when its link comes up (gratuitous ARP, ARP for its gateway, DHCP request),
    whatever address it was set to, so a hand-set one outside every common range is still heard. Many PoE devices also
    say their address and model in LLDP or CDP.
    -> {mac: Heard}
    """
    me = read(f"/sys/class/net/{IFACE}/address").lower()
    flt = f"not ether src {me} and (arp or ip or ip6 or ether proto 0x88cc or ether dst 01:00:0c:cc:cc:cc)"
    tcpdump = subprocess.Popen(
        ["tcpdump", "-l", "-n", "-e", "-v", "-i", IFACE, flt], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    end = time.monotonic() + secs
    seen, device, to_us = {}, None, False
    DIRECT_STATE.update(phase="listen", heard=0)
    try:
        for line in _lines_until(tcpdump.stdout, end):
            packet = PACKET.match(line)
            if packet:
                to_us = packet.group(2) == me
                nothing_yet = Heard(ips=set(), arp=set(), dhcp=False, host="", hints=set())
                device = seen.setdefault(packet.group(1), nothing_yet)
            if device is None:
                continue
            known = len(device["ips"])
            _read_addresses(line, device, to_us)
            _read_identity(line, device)
            if len(device["ips"]) > known:
                DIRECT_STATE["heard"] = talkers(seen)
    finally:
        _end(tcpdump)
    return seen


def _lines_until(pipe, end):
    """Every line from tcpdump until `end` or DIRECT_GO.

    We split the lines ourselves: select() with readline() leaves the rest of a packet (its address) unread until the
    next packet, so a device that speaks once and goes quiet would be missed.
    """
    part = b""
    while time.monotonic() < end and not DIRECT_GO.is_set():
        link_state()  # so a device that power-cycles restarts the address wait when its link does
        if not select.select([pipe], [], [], 0.5)[0]:
            continue
        chunk = os.read(pipe.fileno(), 65536)
        if not chunk:
            return
        *lines, part = (part + chunk).split(b"\n")
        for line in lines:
            yield line.decode(errors="replace")


def _read_addresses(line, device, to_us):
    """Add the addresses a tcpdump line shows this device using. to_us = the packet was sent to the Zero."""
    ips = re.findall(r"(?:tell|Announcement|Reply) (\d+\.\d+\.\d+\.\d+)", line)
    device["arp"].update(ip for ip in ips if ip != "0.0.0.0")
    if not to_us:  # answers to the Zero's own internet traffic come through the router, not from it
        ips += re.findall(r"(?:^|\s)(\d+\.\d+\.\d+\.\d+)(?:\.\d+)? > \d", line)
    device["ips"].update(ip for ip in ips if ip != "0.0.0.0" and not ip.startswith(("224.", "239.", "255.")))
    management = re.search(r"AFI IPv4 \(1\): (\d+\.\d+\.\d+\.\d+)", line)
    if management:
        device["ips"].add(management.group(1))


def _read_identity(line, device):
    """Add what a tcpdump line says this device is: its name, whether it asks for DHCP, how it announces itself."""
    sent_to = re.search(r"> (\d+\.\d+\.\d+\.\d+)\.(\d+): (?:UDP|\[udp)", line)
    if sent_to:
        group, port = sent_to.group(1), int(sent_to.group(2))
        if port in ANNOUNCE_HINTS:
            device["hints"].add(ANNOUNCE_HINTS[port])
        if group in ANNOUNCE_GROUPS:
            device["hints"].add(ANNOUNCE_GROUPS[group])
    if "BOOTP/DHCP, Request" in line:  # a Reply comes from the server
        device["dhcp"] = True
    dhcp_name = re.search(r"Hostname[^\"]*\"([^\"]+)\"", line)
    if dhcp_name:
        device["host"] = dhcp_name.group(1)
    lldp_name = re.search(r"System Name TLV \(5\), length \d+: (.+)", line)
    announced = lldp_name or re.search(r"Device-ID \(0x01\).*?'([^']+)'", line)
    if announced:
        device["host"] = device["host"] or announced.group(1).strip()
        device["hints"].add("LLDP/CDP")
    if " IP6 " in line or "ethertype IPv6" in line:
        device["hints"].add("IPv6 on")


def _end(process):
    process.terminate()
    try:
        process.wait(2)
    except subprocess.TimeoutExpired:
        process.kill()
    process.stdout.close()


def wait_addr():
    """Give the network its time to hand out an address before anything is swept (DIRECT_GO = skip)."""
    DIRECT_GO.clear()
    DIRECT_STATE["phase"] = "address"
    while (
        link_state()[0]
        and not routable_ip4()
        and not DIRECT_GO.is_set()
        and time.monotonic() - LINK_UP["at"] < ADDR_WAIT_S
    ):
        time.sleep(0.5)
    DIRECT_STATE["phase"] = "check"


def talkers(seen):
    """How many devices showed an address so far; one box on two MACs (a UniFi switch) counts once."""
    shown = [(mac, device["ips"]) for mac, device in seen.items() if device["ips"]]
    return sum(
        not any(next_to(mac, other) and ips & other_ips for other, other_ips in shown[:i])
        for i, (mac, ips) in enumerate(shown)
    )
