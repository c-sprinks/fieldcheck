"""Find devices: everything on this network that answers, by any way we know to ask."""

from dataclasses import dataclass, field

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import ARP_INTERVAL_S, KNOWN_AS, arp_owners, mac_of, maker_of_mac, next_to
from fieldcheck.network.discovery import (
    HID_FIXED,
    PAST_ROUTER,
    activation_lines,
    bacnet_name,
    extra_finders,
    hid_fixed_macs,
    hid_probe,
    netbios_names,
    onvif_probe,
)
from fieldcheck.network.handoff import CAMS, as_cam
from fieldcheck.network.link import ip4, link_state, on_leased_subnet, real_first
from fieldcheck.network.loan import settle_net
from fieldcheck.network.makers import KINDS, brand_for, clean_name, kind_of
from fieldcheck.network.mdns import mdns_devices
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE, collect, time_left
from fieldcheck.network.report import (
    COULD_NOT_ASK,
    HEARD_ONLY,
    NO_REPLIES,
    NOT_ASKED,
    NOT_CHECKED,
    device_short,
    is_net_gear,
    shared_warning,
    totals,
)
from fieldcheck.network.sweep import NETWORK_PACE, heard_nets, listen_for_devices, slow_search
from fieldcheck.screen import BAD, SEP, WARN

MAY_BE_A_PC = ("Servers / PCs", "Network gear", "Other")  # HP makes both PCs and switches
NOBODY_ANSWERED_LISTEN_S = 15  # a camera that can't reach its server repeats itself every few seconds
NOTHING_EXTRA = [], [], {}  # extra_finders() without an answer


@dataclass
class FoundDevice:
    """What the searches together know about one device."""

    mac: str = ""  # "" = not known
    ips: set = field(default_factory=set)
    vendor: str = ""  # who made it, as the search that found it said
    name: str = ""
    how: set = field(default_factory=set)  # the searches it answered; "heard" = it sent something by itself
    notes: list = field(default_factory=list)  # result lines
    heard_only: bool = False  # it never answered
    silent: bool = False  # it never answered although we asked it

    @property
    def maker(self):
        known_as = KNOWN_AS.get(self.mac.replace(":", "")[:6], "")
        maker = known_as or self.vendor or (maker_of_mac(self.mac) if self.mac else "")
        return maker.replace("(Unknown)", "")

    @property
    def kind(self):
        """The kind of device, by how it answered or else by its maker and name."""
        if self.how & {"ONVIF", "SADP"}:
            return "Cameras"
        if "BACnet" in self.how:
            return "Power / fire / intrusion"
        if "NetBIOS" in self.how:
            return "Servers / PCs"
        return kind_of(f"{self.maker} {self.name}")

    def absorb(self, other):
        """Add what is known about other, the same device."""
        self.ips |= other.ips
        self.vendor = self.vendor or other.vendor
        self.name = self.name or other.name
        self.how |= other.how
        self.notes += other.notes


class NameSearches:
    """The searches that ask devices to name themselves. All but ONVIF and HID run beside the check, from the start."""

    def __init__(self, names_s):
        self.names = Lookup("Name search", mdns_devices, names_s)
        self.extra = Lookup("Device search", extra_finders)
        self.onvif = self.hid = None  # not asked yet

    def ask_cameras_and_hid(self):
        if self.onvif is None:
            self.onvif, self.hid = onvif_probe(), hid_probe()

    def addresses(self):
        """Every address that answered so far."""
        self.ask_cameras_and_hid()
        sadp, bacnet, _ = self.extra.found or NOTHING_EXTRA
        return (
            [ip for _, _, ips in self.names.found or [] for ip in ips]
            + list(self.onvif)
            + [device["ip"] for device in self.hid + sadp]
            + [panel["ip"] for panel in bacnet if not panel["routed"]]
        )

    def enough(self, heard, asked):
        """Something other than network gear has turned up, here or among the rows of the address search."""
        named = [mac for _, mac, _ in self.names.found or [] if mac]
        if any(not is_net_gear(mac) for mac in named) or self.onvif or self.hid:
            return True
        return any(not is_net_gear(row[1]) for row in heard + asked)


def find_quick():
    return find_devices(False)


def find_full():
    return find_devices(True)


def find_devices(full):
    """Ask by name (mDNS, ONVIF, HID, SADP, BACnet, IPv6); full = also listen, then search address by address.

    Quick listens too when nobody answers, to tell an empty network from a port that gets no replies.
    """
    up, status = link_state()
    if not up:
        return [(BAD, f"Link: {status}")]
    DIRECT_STATE.update(phase="search", note="")
    searches = NameSearches(8 if full else 6)
    time_left(NETWORK_PACE.listen_s + 3 * NETWORK_PACE.net_s + 15 if full else 22)
    settle_net()
    devices, search_lines = gather(searches, full)
    owners, shared = sort_out_addresses(devices)
    add_computer_names(devices)
    replies = [NOT_CHECKED] if owners is None else answered_lines(devices)
    return result_lines(devices, shared, replies + search_lines, full)


def gather(searches, full):
    """Collect what every search found -> ({key: device} as add_device() makes it, lines about the address search)"""
    devices, macs, search_lines = {}, {}, []
    if full:
        lookups = (searches.names, searches.extra)
        heard, asked, search_lines = slow_search(lookups, searches.addresses, searches.enough)
        add_rows(devices, macs, heard, "heard")
        add_rows(devices, macs, asked, "ARP")
    time_left(15)
    searches.ask_cameras_and_hid()
    add_cameras_and_hid(devices, searches.onvif, searches.hid, macs)
    for name, mac, ips in collect(searches.names, [], "devices may be missing", 15):
        # Without a MAC it goes under its last address: that is the self-assigned one, which no other device has.
        add_device(devices, ips[-1], mac, name=name, how="mDNS").ips.update(ips)
    add_extras(devices, *collect(searches.extra, NOTHING_EXTRA, "devices may be missing", 20), macs)
    if not full and not devices:
        DIRECT_GO.clear()
        time_left(NOBODY_ANSWERED_LISTEN_S + 5)
        heard, _ = heard_nets(listen_for_devices(NOBODY_ANSWERED_LISTEN_S))
        add_rows(devices, macs, heard, "heard")
    return devices, search_lines


def sort_out_addresses(devices):
    """Ask who has each address, and join the entries that are one device.

    -> (what arp_owners() returned, {ip: MACs} of the addresses that more than one device has)
    """
    merge_unknown_macs(devices)
    addresses = {ip for device in devices.values() for ip in device.ips}
    time_left(5 + len(addresses) * ARP_INTERVAL_S)
    owners = arp_owners(addresses)
    shared = {ip: macs for ip, macs in (owners or {}).items() if len(macs) > 1}
    for ip, macs in shared.items():
        for mac in macs:
            add_device(devices, ip, mac)
    merge_same_box(devices, owners or {}, shared)
    mark_heard_only(devices, owners)
    return owners, shared


def add_device(devices, ip, mac, vendor="", name="", how=""):
    """Add an answer to devices, {mac: device}, or {"?ip": device} when the MAC isn't known. Returns the device."""
    device = devices.setdefault(mac or f"?{ip}", FoundDevice(mac))
    device.ips.add(ip)
    device.vendor = device.vendor or vendor
    device.name = device.name or name
    if how:
        device.how.add(how)
    return device


def add_rows(devices, macs, rows, how):
    """Add the (ip, mac, maker, name) rows of an address search. macs = {ip: mac}, filled in here for mac_of()."""
    for ip, mac, vendor, name in rows:
        add_device(devices, ip, mac.lower(), vendor, name, how)
        macs[ip] = mac.lower()


def mark_heard_only(devices, owners):
    """Set heard_only and silent, and say so in the notes. owners = arp_owners() for every address."""
    for device in devices.values():
        asked = [ip for ip in device.ips if ip in (owners or {})]
        device.heard_only = device.how == {"heard"} and not any(owners[ip] for ip in asked)
        device.silent = device.heard_only and bool(asked)
        if device.silent:
            device.notes.append(HEARD_ONLY)
        elif device.heard_only:
            device.notes.append(COULD_NOT_ASK if owners is None else NOT_ASKED)


def add_computer_names(devices):
    """Ask what may be a PC for its name. Cameras, panels and the like are left alone."""
    maybe = {}
    for device in devices.values():
        ips = sorted(ip for ip in device.ips if on_leased_subnet(ip))
        if ips and not device.heard_only and device.kind in MAY_BE_A_PC:
            maybe[ips[0]] = device
    if not maybe:
        return
    time_left(5 + len(maybe) * ARP_INTERVAL_S)
    for ip, name in netbios_names(list(maybe)).items():
        maybe[ip].name = maybe[ip].name or name
        maybe[ip].how.add("NetBIOS")


def add_cameras_and_hid(devices, onvif, hid, macs):
    for ip, (name, hardware) in onvif.items():
        add_device(devices, ip, mac_of(ip, macs), name=name or hardware, how="ONVIF")
    for reader in hid:
        name = f"HID {reader['model']} fw {reader['fw']}"
        add_device(devices, reader["ip"], reader["mac"], "HID Global", name, how="HID")
    for mac in hid_fixed_macs():
        add_device(devices, HID_FIXED, mac, "HID Global", how="HID")


def add_extras(devices, sadp, bacnet, ipv6, macs):
    """Add what extra_finders() returned."""
    for camera in sadp:
        name = f"{camera['model'][:14]} fw {camera['fw'][:8]}"
        device = add_device(devices, camera["ip"], camera["mac"], "Hikvision", name, how="SADP")
        device.notes += activation_lines(camera)
    for panel in bacnet:
        name = bacnet_name(panel)
        if panel["routed"]:  # several panels answer through one router: a line each, never merged by address
            devices[f"bacnet {panel['instance']}"] = FoundDevice(
                ips={panel["ip"]}, name=name, how={"BACnet"}, notes=[PAST_ROUTER]
            )
        else:
            add_device(devices, panel["ip"], mac_of(panel["ip"], macs), "", name, how="BACnet")
    known = {device.mac for device in devices.values() if device.mac}
    for mac in ipv6:
        if mac not in known:
            add_device(devices, "Answers on IPv6", mac, how="IPv6")


def merge_unknown_macs(devices):
    """Join each "?ip" entry to the device that has one of its addresses.

    Two entries without a MAC are only joined when they answered different questions: two cameras on one factory
    address both answer the same one.
    """
    for key in [key for key in devices if key.startswith("?")]:
        entry = devices[key]
        same_address = [device for device in devices.values() if device is not entry and device.ips & entry.ips]
        owner = next((device for device in same_address if device.mac), None) or next(
            (device for device in same_address if not device.how & (entry.how | {"BACnet"})), None
        )
        if owner:
            owner.absorb(devices.pop(key))


def merge_same_box(devices, owners, shared):
    """Join two neighbouring MACs with one address: a switch may answer from one and announce itself from the next.

    Two cameras from one batch also have neighbouring MACs, but on one address both of them own it (shared).
    owners = {ip: the MACs that said they have it}.
    """
    for mac in sorted(key for key, device in devices.items() if device.mac):
        device = devices[mac]
        for other_mac, other in list(devices.items()):
            if not other.mac or not next_to(mac, other_mac):
                continue
            both = device.ips & other.ips
            if not both or any(ip in shared for ip in both):
                continue
            if any(owners.get(ip) for ip in both) or is_net_gear(mac):
                other.absorb(device)
                del devices[mac]
                break


def result_lines(devices, shared, search_lines, full):
    """The totals, warnings, then every device by kind. Also keeps the cameras for Cameras."""
    groups = {}
    for device in devices.values():
        groups.setdefault(device.kind, []).append(device)
    CAMS[:] = [
        as_cam(clean_name(device.name) or device.maker, device.mac, device.ips)
        for device in groups.get("Cameras", [])
        if not device.silent
    ]
    notes = list(search_lines)
    for ip, macs in shared.items():
        their_ips = [address for mac in macs if mac in devices for address in devices[mac].ips]
        notes += shared_warning(ip, len(macs), their_ips)
    blocks = []
    for kind in [kind for kind, _ in KINDS] + ["Other"]:
        for device in sorted(groups.get(kind, []), key=lambda device: min(map(real_first, device.ips))):
            blocks += device_block(device, kind, shared)
    out = (totals(blocks) or [(WARN, "0 devices found")]) + notes + blocks
    if gets_no_replies(devices):
        out[0] = (WARN, f"{len(devices)} device{'' if len(devices) == 1 else 's'} heard, none answered")
    if not devices:
        out += nothing_found_lines(full)
    elif not full:
        out += [(None, SEP), (None, "Full finds more. 4 Direct device = details")]
    return out


def device_block(device, kind, shared):
    name = clean_name(device.name) or device.maker or "Unknown device"
    brand = brand_for(f"{device.maker} {device.name}", device.ips, kind == "Cameras")
    return device_short(name, device.ips, device.mac, brand, shared, device.maker, device.notes, kind)


def nothing_found_lines(full):
    lines = []
    if not ip4():
        lines += [(WARN, "The Zero has no address on this port,"), (None, "  so nothing could be asked by name")]
    return lines + [
        (None, "Nothing answered."),
        (None, "Try 4 Direct device" if full else "Try Full, or 4 Direct device"),
        (None, "  and power-cycle the device."),
    ]


def gets_no_replies(devices):
    """Devices were heard and not one answered. A switch alone doesn't count: its address is often on another VLAN."""
    return all(device.heard_only for device in devices.values()) and any(
        device.silent and not is_net_gear(device.mac) for device in devices.values()
    )


def answered_lines(devices):
    """How many answered and how many were only heard, or what to do when the port gets no replies at all."""
    if not devices:
        return []
    if gets_no_replies(devices):
        return NO_REPLIES
    heard_only = sum(device.heard_only for device in devices.values())
    if not heard_only:
        return [(None, "All answered")]
    return [(None, f"{len(devices) - heard_only} answered, {heard_only} heard only")]
