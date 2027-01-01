"""Maker defaults: look for one maker's device on this wire."""

import re
from dataclasses import dataclass, field

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import arp_owners, mac_of, maker_of_mac
from fieldcheck.network.discovery import onvif_probe
from fieldcheck.network.link import IFACE, link_state, on_leased_subnet, real_first, routable_ip4
from fieldcheck.network.loan import settle_net
from fieldcheck.network.makers import kind_for, maker_words
from fieldcheck.network.mdns import mdns_devices
from fieldcheck.network.probe import answers_at, poke
from fieldcheck.network.progress import collect, time_left
from fieldcheck.network.report import device_lines, test_lines, totals
from fieldcheck.screen import BAD, SEP, WARN
from fieldcheck.shell import sh


@dataclass
class MakerDevice:
    """A device that answered while we looked for one maker's."""

    mac: str  # "" = not known
    ips: set = field(default_factory=set)
    name: str = ""
    unsure: bool = False  # a Honeywell that may be a camera or a Pro-Watch board

    @property
    def maker(self):
        return maker_of_mac(self.mac)


def try_direct(brand):
    """Ask who has the maker's factory address and test it, and ask the wire for anything else by that maker."""
    up, status = link_state()
    if not up:
        return [(BAD, f"Link: {status}")]
    time_left(25)
    settle_net()
    factory_ip = brand["try"]
    names_lookup = Lookup("Name search", mdns_devices, 6)
    onvif_lookup = None
    if brand["group"] == "Camera" or brand["name"] == "Mercury / Pro-Watch":  # there: to tell a camera from a board
        onvif_lookup = Lookup("ONVIF search", onvif_probe)
    tested, notes = None, []
    asked = arp_owners([factory_ip])
    owners = (asked or {}).get(factory_ip, set())
    if len(owners) == 1:  # with two on it there is no telling which one would answer
        tested, notes = poke(brand)
    named = collect(names_lookup, [], "devices may be missing", 20)
    onvif = collect(onvif_lookup, {}, "cameras may be missing", 20) if onvif_lookup else {}
    devs = devices_by_mac(named, onvif, owners, factory_ip)
    cameras = set(onvif)
    if tested and tested.video:
        cameras.add(factory_ip)
    mine, other = sort_by_maker(devs, brand, cameras)
    web = {factory_ip: tested} if tested else {}
    if not routable_ip4() and "inet 169.254." in sh(f"ip -4 addr show {IFACE}"):
        self_assigned = {ip for dev in mine for ip in dev.ips if ip.startswith("169.254.") and ip not in web}
        for ip in self_assigned:
            web[ip] = answers_at(ip, brand)
    not_asked = ""
    if routable_ip4() and not on_leased_subnet(factory_ip):
        not_asked = "not in this network's range"
    elif asked is None:
        not_asked = "the port could not send. Run it again"
    stranger = next((dev for dev in other if factory_ip in dev.ips), None)
    return maker_result(brand, not_asked, len(owners), mine, stranger, web) + notes


def devices_by_mac(mdns, onvif, owners, factory_ip):
    """Everything that answered, one entry per MAC."""
    devs = {}  # the key is "?ip" when the MAC isn't known

    def add(mac, ips, name=""):
        dev = devs.setdefault(mac or f"?{ips[0]}", MakerDevice(mac))
        dev.ips.update(ips)
        dev.name = dev.name or name

    for name, mac, ips in mdns:
        add(mac, ips, name.split(" · ")[0])
    for ip, (name, hardware) in onvif.items():
        key = next((key for key, dev in devs.items() if ip in dev.ips), "") or mac_of(ip)
        add("" if key.startswith("?") else key, [ip], name or hardware)
    for mac in owners:
        add(mac, [factory_ip])
    return list(devs.values())


def sort_by_maker(devs, brand, cameras):
    """(this maker's devices, the others). cameras = the addresses that answered as a camera."""
    words = re.compile(r"\b(" + "|".join(map(re.escape, maker_words(brand))) + r")\b", re.I)
    mine, other = [], []
    for dev in devs:
        text = f"{dev.maker} {dev.name}"
        if not words.search(text):
            other.append(dev)
            continue
        # Honeywell is both a camera maker and the name on Pro-Watch boards, so go by what else is known.
        if brand["name"] in ("Honeywell", "Mercury / Pro-Watch"):
            is_board = bool(re.search(r"mercury|pw-?[67]k|pro-?watch", text, re.I))
            is_camera = bool(dev.ips & cameras)
            fits, fits_other = (is_camera, is_board) if brand["group"] == "Camera" else (is_board, is_camera)
            if fits_other and not fits:
                other.append(dev)
                continue
            dev.unsure = not fits
        mine.append(dev)
    return mine, other


def maker_result(brand, not_asked, sharing, mine, stranger, web):
    """The result lines.

    not_asked = why nobody was asked for the factory address, or "".
    sharing = how many devices are on it. stranger = another maker's device on it.
    web = {ip: answers_at()} for each address tested.
    """
    factory_ip = brand["try"]
    what = "camera" if brand["group"] == "Camera" else "device"
    kind = kind_for(brand, " ".join(maker_words(brand)))
    notes = []
    if any(dev.unsure for dev in mine):
        notes.append((WARN, "Honeywell device, type unknown"))
    if sharing > 1:
        all_of_them = "both" if sharing == 2 else "all"
        notes += [
            (WARN, f"{sharing} {what}s are {all_of_them} on {factory_ip}"),
            (WARN, "  so use their other addresses"),
        ]
    blocks = []
    for dev in sorted(mine, key=lambda dev: sorted(map(real_first, dev.ips))):
        blocks += device_lines(
            dev.name or dev.maker or brand["name"],
            dev.ips,
            dev.mac,
            brand,
            {factory_ip} if sharing > 1 else (),
            web,
            kind="Other" if dev.unsure else kind,
        )
    out = totals(blocks) + notes + blocks
    if not mine:
        out.append((BAD, f"No {brand['name']} {what} found"))
    if stranger or (not_asked and mine):
        out.append((None, SEP))
    if stranger:
        name = stranger.name or stranger.maker or "unknown"
        out += [(WARN, f"{factory_ip} is another maker:"), (None, f"  {name[:38]}")]
        out += test_lines([factory_ip], web, what) + [(None, f"  MAC (hardware ID): {stranger.mac}")]
    if not mine:
        out += [(None, "It may be on an address I didn't try."), (None, "3 Find devices · Full looks at more.")]
    if not_asked:
        out += [(None, f"Did not ask {factory_ip}:"), (None, f"  {not_asked}")]
    return out
