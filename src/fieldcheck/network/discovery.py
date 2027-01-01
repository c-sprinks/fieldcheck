"""Searches that ask devices to name themselves: ONVIF, HID, Hikvision, BACnet and IPv6.

Not here on purpose: Dahua (UDP 37810), Hanwha (7701/7711, where a malformed packet can crash the camera,
CVE-2023-31994) and Bosch RCP+ (1800). Their messages aren't published: they need a capture of the maker's tool first.
"""

import re
import socket
import time
import uuid
from dataclasses import dataclass, field

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import ARP_LAST, ARP_TURN, arp_turn, maker_of_mac, valid_ip4, valid_mac
from fieldcheck.network.link import IFACE, OURS, ip4, routable_ip4
from fieldcheck.network.makers import kind_of
from fieldcheck.network.progress import collect
from fieldcheck.screen import WARN
from fieldcheck.shell import sh

BROADCAST = "255.255.255.255"

# WS-Discovery Probe for a video device, as the ONVIF Core Specification describes it.
ONVIF_GROUP = ("239.255.255.250", 3702)
ONVIF_PROBE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"'
    ' xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"'
    ' xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"'
    ' xmlns:dn="http://www.onvif.org/ver10/network/wsdl">\n'
    "<e:Header><w:MessageID>uuid:{message_id}</w:MessageID>"
    '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
    '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>\n'
    "<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>"
)

HID_PORT = 4070
HID_FIXED = "169.254.242.121"  # every HID VertX/Edge answers here, even when configured

SADP_GROUP = ("239.255.255.250", 37020)
SADP_PROBE = '<?xml version="1.0" encoding="utf-8"?><Probe><Uuid>{message_id}</Uuid><Types>inquiry</Types></Probe>'

BACNET_PORT = 47808
BACNET_WHOIS = bytes.fromhex("810b000c0120ffff00ff1008")  # BVLC Original-Broadcast, NPDU to all networks, Who-Is
BACNET_VENDORS = {7: "Siemens", 5: "Johnson Controls", 8: "Delta Controls", 17: "Honeywell"}  # others show as a number

# A NetBIOS node status request for the name "*" (RFC 1002, 4.2.17), and where its answer lists the names.
NETBIOS_PORT = 137
NETBIOS_ASK = bytes.fromhex("000100000001000000000000") + b"\x20CK" + b"A" * 30 + bytes.fromhex("0000210001")
NETBIOS_COUNT_AT = 56
NETBIOS_ROW_LEN = 18

PAST_ROUTER = (None, "Past router: this is the router's address")
NOT_ACTIVATED = (WARN, "NOT ACTIVATED: no password set yet")


def probe_sources():
    """The port's addresses to search from: the network's own, then a self-assigned one."""
    lines = [line for line in sh(f"ip -4 addr show {IFACE}").splitlines() if not OURS.search(line.strip())]
    self_assigned = re.search(r"inet (169\.254\.\d+\.\d+)/", "\n".join(lines))
    sources = [routable_ip4().split("/")[0], self_assigned.group(1) if self_assigned else ""]
    if not any(sources):
        sources = [ip4().split("/")[0]]
    return [address for address in sources if address]


def ask_from_each_address(name, lost, ask):
    """Run ask(source) from every address at once and merge the answers. name and lost are for collect().

    A device usually can't answer an address outside its own range, so one source would miss some.
    """
    merged = {}
    for lookup in [Lookup(name, ask, source) for source in probe_sources()]:
        merged.update(collect(lookup, {}, lost))
    return merged


def _replies(sock, timeout, size):
    """Every (message, sender's address) that comes in until the time is up."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            data, (addr, _) = sock.recvfrom(size)
        except TimeoutError:
            continue
        yield data, addr


def onvif_probe(timeout=4):
    """{ip: (name, hardware)} of the cameras that answer an ONVIF search."""
    return ask_from_each_address("ONVIF search", "cameras may be missing", lambda source: onvif_ask(source, timeout))


def onvif_ask(src, timeout):
    message = ONVIF_PROBE.format(message_id=uuid.uuid4()).encode()
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(src))
        sock.bind((src, 0))
        sock.settimeout(0.5)
        sock.sendto(message, ONVIF_GROUP)
        end = time.monotonic() + timeout
        sent_twice = False
        while time.monotonic() < end:
            # The same message once more, as the standard says: one can get lost.
            if not sent_twice and end - time.monotonic() < timeout - 0.4:
                sock.sendto(message, ONVIF_GROUP)
                sent_twice = True
            try:
                data, (addr, _) = sock.recvfrom(65535)
            except TimeoutError:
                continue
            found[addr] = _onvif_names(data.decode(errors="replace"))
    except OSError:
        pass  # the link dropped: keep what has answered
    finally:
        sock.close()
    return found


def _onvif_names(reply):
    """(name, hardware) from the scopes in a ProbeMatch, "" for what isn't there."""
    scopes = " ".join(re.findall(r"Scopes[^>]*>([^<]*)<", reply))
    name = re.search(r"onvif://www\.onvif\.org/name/(\S+)", scopes)
    hardware = re.search(r"onvif://www\.onvif\.org/hardware/(\S+)", scopes)
    return (
        name.group(1).replace("%20", " ") if name else "",
        hardware.group(1).replace("%20", " ") if hardware else "",
    )


def hid_probe(timeout=4):
    """HID VertX/Edge controllers -> [{"mac", "name", "ip", "model", "fw"}].

    HID never published the format. This is the one Nmap's broadcast-hid-discoveryd uses: send `discover;013;`, read
    `discovered;<len>;<MAC>;<name>;<IP>;<?>;<model>;<fw>;<fw date>;`. Never send any other string to this port: the
    same service had an unauthenticated root-command bug (ZDI-16-223).
    """
    found = ask_from_each_address("HID search", "panels may be missing", lambda source: hid_ask(source, timeout))
    return list(found.values())


def hid_ask(src, timeout):
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode())
        sock.bind((src, 0))
        sock.settimeout(0.5)
        for _ in range(2):
            sock.sendto(b"discover;013;", (BROADCAST, HID_PORT))
            time.sleep(0.2)
        for data, addr in _replies(sock, timeout, 2048):
            fields = data.decode(errors="replace").split(";")
            if len(fields) < 9 or fields[0] != "discovered":
                continue
            mac = valid_mac(fields[2])
            found[mac or addr] = {
                "mac": mac,
                "name": fields[3],
                "ip": valid_ip4(fields[4]) or addr,
                "model": fields[6],
                "fw": fields[7],
            }
    except OSError:
        pass
    finally:
        sock.close()
    return found


def hid_fixed_macs():
    """Who answers ARP for HID's fixed address? Every MAC is a separate HID controller. Not where the network gave us an
    address: ARP inspection logs a question from any other one."""
    if routable_ip4():
        return []
    with ARP_TURN:  # its two questions count toward the 10 a second too
        raw = sh(
            f"cd /tmp && arp-scan -I {IFACE} --arpspa=0.0.0.0 --interval=100 --retry=2 -x {HID_FIXED} 2>/dev/null", 15
        )
        ARP_LAST["at"] = time.monotonic()
    return sorted({line.split("\t")[1].lower() for line in raw.splitlines() if line.startswith(HID_FIXED + "\t")})


def sadp_probe(timeout=4):
    """Hikvision devices -> [{"ip", "mac", "model", "fw", "activated"}].

    They answer SADP whatever address they hold, a wrong subnet included, and say if a password was ever set
    (activated). Hikvision doesn't publish the format; two independent open-source libraries agree on it.
    """
    found = ask_from_each_address("SADP search", "cameras may be missing", lambda source: sadp_ask(source, timeout))
    return list(found.values())


def sadp_ask(src, timeout):
    group, port = SADP_GROUP
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode())
        sock.bind(("", port))
        membership = socket.inet_aton(group) + socket.inet_aton(src)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(src))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.settimeout(0.5)
        sock.sendto(SADP_PROBE.format(message_id=str(uuid.uuid4()).upper()).encode(), SADP_GROUP)
        for data, addr in _replies(sock, timeout, 8192):
            reply = data.decode(errors="replace")
            if "<ProbeMatch" not in reply:
                continue  # our own probe looped back, or something else sent to this group
            device = _sadp_device(reply, addr)
            found[device["mac"] or addr] = device
    except OSError:
        pass
    finally:
        sock.close()
    return found


def activation_lines(camera):
    """A warning when a camera from sadp_probe() never got a password."""
    return [NOT_ACTIVATED] if camera["activated"].lower() == "false" else []


def _sadp_device(reply, addr):
    def field(tag):
        value = re.search(rf"<{tag}>([^<]*)</{tag}>", reply)
        return value[1] if value else ""

    return {
        "ip": valid_ip4(field("IPv4Address")) or addr,
        "mac": valid_mac(field("MAC")),
        "model": field("DeviceDescription") or field("DeviceType"),
        "fw": field("SoftwareVersion"),
        "activated": field("Activated"),
    }


def parse_iam(data):
    """BACnet/IP I-Am (ASHRAE 135) -> {"instance", "vendor", "routed"} or None.
    routed = it names a source network: the panel is behind this address."""
    if len(data) < 12 or data[0] != 0x81:
        return None
    start = data.find(b"\x10\x00\xc4")  # unconfirmed request, I-Am, then the object-id tag
    if start < 0 or len(data) < start + 7:
        return None
    instance = int.from_bytes(data[start + 3 : start + 7], "big") & 0x3FFFFF
    # Three tagged values follow: max APDU, segmentation, vendor id.
    tail, i, values = data[start + 7 :], 0, []
    while i < len(tail) and len(values) < 3:
        length = tail[i] & 0x07
        values.append(int.from_bytes(tail[i + 1 : i + 1 + length], "big"))
        i += 1 + length
    npdu = 10 if data[1] == 0x04 else 4  # a forwarded message carries the sender's address first
    return {
        "instance": instance,
        "vendor": values[2] if len(values) == 3 else None,
        "routed": bool(data[npdu + 1] & 0x08),
    }


def bacnet_whois(timeout=4):
    """Broadcast one BACnet/IP Who-Is -> [{"ip", "instance", "vendor", "routed"}].
    Fire panels' BACnet cards and building gateways answer it."""
    src = ip4().split("/")[0]
    if not src:
        return []
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode())
        sock.bind(("", BACNET_PORT))
        sock.settimeout(0.5)
        sock.sendto(BACNET_WHOIS, (BROADCAST, BACNET_PORT))
        for data, addr in _replies(sock, timeout, 1500):
            iam = parse_iam(data) if addr != src else None
            if iam:
                found[addr, iam["instance"]] = {"ip": addr, **iam}
    except OSError:
        pass
    finally:
        sock.close()
    return list(found.values())


def bacnet_name(panel):
    """What to call a panel from bacnet_whois(), which doesn't give its name."""
    vendor = BACNET_VENDORS.get(panel["vendor"], f"vendor {panel['vendor']}")
    return f"BACnet dev {panel['instance']} · {vendor}"


def netbios_names(ips, timeout=2):
    """{ip: computer name} of the Windows PCs among ips. Each is asked by itself, nothing is broadcast."""
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((routable_ip4().split("/")[0], 0))
        sock.settimeout(0.5)
        for ip in ips:
            arp_turn()  # the kernel may have to look the address up first
            sock.sendto(NETBIOS_ASK, (ip, NETBIOS_PORT))
        for data, addr in _replies(sock, timeout, 1500):
            name = parse_netbios(data)
            if name and addr in ips:
                found[addr] = name
    except OSError:
        pass  # the link dropped: keep what has answered
    finally:
        sock.close()
    return found


def parse_netbios(data):
    """The computer's own name in a node status answer, "" if there is none."""
    count = data[NETBIOS_COUNT_AT] if len(data) > NETBIOS_COUNT_AT else 0
    for i in range(count):
        start = NETBIOS_COUNT_AT + 1 + i * NETBIOS_ROW_LEN
        row = data[start : start + NETBIOS_ROW_LEN]
        if len(row) < NETBIOS_ROW_LEN:
            break
        is_group = bool(row[16] & 0x80)
        if row[15] == 0 and not is_group:
            return re.sub(r"[^ -~]", "", row[:15].decode("ascii", "replace")).strip()
    return ""


def ipv6_neighbours():
    """{mac: fe80 address}: every device with IPv6 on answers an "all nodes" ping, whatever its IPv4 address is."""
    if "inet6 fe80" not in sh(f"ip -6 addr show {IFACE}"):
        return {}
    sh(f"ping -6 -c 2 -w 3 ff02::1%{IFACE}", 6)
    out = {}
    for line in sh(f"ip -6 neigh show dev {IFACE}").splitlines():
        neighbour = re.match(r"(fe80::\S+) lladdr (\S+)", line)
        if neighbour:
            out[neighbour.group(2).lower()] = neighbour.group(1)
    return out


def extra_finders():
    """SADP, BACnet and IPv6 at the same time -> their three results."""
    sadp = Lookup("SADP search", sadp_probe)
    bacnet = Lookup("BACnet search", bacnet_whois)
    ipv6 = Lookup("IPv6 search", ipv6_neighbours)
    return (
        collect(sadp, [], "cameras may be missing", 15),
        collect(bacnet, [], "panels may be missing", 15),
        collect(ipv6, {}, "devices may be missing", 15),
    )


@dataclass
class AskedDevice:
    """A device that answered one of the searches below."""

    ip: str  # "" = none seen
    mac: str  # "" = not known
    kind: str
    name: str
    lines: list = field(default_factory=list)  # more result lines about it
    routed: bool = False  # it is behind a router, and ip is the router's


def asked_devices():
    """The devices that answer HID, Hikvision, BACnet or IPv6."""
    devices = [_hid_device(answer) for answer in hid_probe()]
    known = {device.mac for device in devices}
    devices += [
        AskedDevice(HID_FIXED, mac, "Access control", "HID controller") for mac in hid_fixed_macs() if mac not in known
    ]
    sadp, bacnet, ipv6 = extra_finders()
    devices += [_hikvision_device(answer) for answer in sadp]
    devices += [_bacnet_device(answer) for answer in bacnet]
    known = {device.mac for device in devices}
    for mac in ipv6:
        if mac not in known:
            maker = maker_of_mac(mac)
            devices.append(AskedDevice("", mac, kind_of(maker), maker or "Unknown device"))
    return devices


def _hid_device(answer):
    lines = [(None, f"Name: {answer['name'][:18]}  fw {answer['fw'][:12]}")]
    return AskedDevice(answer["ip"], answer["mac"], "Access control", f"HID {answer['model'][:14]}", lines)


def _hikvision_device(answer):
    lines = [(None, f"Firmware: {answer['fw'][:20]}"), *activation_lines(answer)]
    return AskedDevice(answer["ip"], answer["mac"], "Cameras", f"Hikvision {answer['model'][:18]}", lines)


def _bacnet_device(answer):
    lines = [PAST_ROUTER] if answer["routed"] else []
    return AskedDevice(
        answer["ip"], "", "Power / fire / intrusion", bacnet_name(answer), lines, routed=answer["routed"]
    )
