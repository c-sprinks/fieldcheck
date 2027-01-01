"""Devices that name themselves on the wire: mDNS (RFC 6762) and DNS-SD (RFC 6763)."""

import re
import socket
import struct
import time

from fieldcheck.network.arp import mac_of
from fieldcheck.network.link import IFACE, ip4, real_first, routable_ip4
from fieldcheck.shell import sh

MDNS = ("224.0.0.251", 5353)
TYPE_A, TYPE_PTR, TYPE_SRV = 1, 12, 33
ALL_SERVICES = ("_services", "_dns-sd", "_udp", "local")
MAX_ASKS = 3  # a lost packet gets two more tries
QUIET_S = 2  # nothing new for this long: done

ETH_P_IP = 0x0800
UDP = 17

SVC_WORDS = {"http": "Web page", "https": "Web page", "rtsp": "RTSP video"}
MAC_LOOKUP_S = 8  # one that doesn't answer takes a second, so many of them would hold up the whole list


def _dns_name(packet, at):
    """One DNS name at offset i -> (tuple of labels, offset after it). Follows compression pointers."""
    labels, end, hops = [], None, 0
    while True:
        length = packet[at]
        if length & 0xC0 == 0xC0:
            end = at + 2 if end is None else end
            at = (length & 0x3F) << 8 | packet[at + 1]
            hops += 1
            if hops > 32:
                raise ValueError("pointer loop")
        elif length == 0:
            return tuple(labels), (at + 1 if end is None else end)
        else:
            labels.append(packet[at + 1 : at + 1 + length].decode("utf-8", "replace"))
            at += 1 + length


def _dns_records(packet):
    """Every (name, type, value) in an mDNS reply, for PTR, SRV and A, up to where it is cut off or damaged."""
    _, flags, questions, answers, authorities, additionals = struct.unpack("!6H", packet[:12])
    if not flags & 0x8000:
        return []
    at, out = 12, []
    for _ in range(questions):
        at = _dns_name(packet, at)[1] + 4
    try:
        for _ in range(answers + authorities + additionals):
            name, at = _dns_name(packet, at)
            rtype, _, _, size = struct.unpack("!HHIH", packet[at : at + 10])
            at += 10
            if at + size > len(packet):
                break
            if rtype == TYPE_PTR:
                out.append((name, TYPE_PTR, _dns_name(packet, at)[0]))
            elif rtype == TYPE_SRV:
                out.append((name, TYPE_SRV, _dns_name(packet, at + 6)[0]))
            elif rtype == TYPE_A and size == 4:
                out.append((name, TYPE_A, socket.inet_ntoa(packet[at : at + 4])))
            at += size
    except (ValueError, IndexError, struct.error):
        pass
    return out


def _fold(name):
    """DNS names don't care about upper and lower case."""
    return tuple(label.lower() for label in name)


class _Browse:
    """What one search has asked and heard. Names are tuples of labels; the keys are folded."""

    def __init__(self):
        self.todo = [(ALL_SERVICES, TYPE_PTR)]
        self.asked = {}  # {(name, type): (times, when last)}
        self.found = {}  # {service type: {instance: its name as sent}}
        self.hosts = {}  # {instance: host name}
        self.addresses = {}  # {host: [ip]}

    def ask(self, sock):
        """Send every question the answers so far still leave open."""
        for service, instances in self.found.items():
            if service[0] == "_services":
                self.todo += [(name, TYPE_PTR) for name in instances.values()]
            else:
                self.todo += [(name, TYPE_SRV) for key, name in instances.items() if key not in self.hosts]
        self.todo += [(host, TYPE_A) for host in self.hosts.values() if _fold(host) not in self.addresses]
        self.todo = [(name, rtype) for name, rtype in self.todo if all(0 < len(label.encode()) < 64 for label in name)]
        for name, rtype in self.todo:
            key = (_fold(name), rtype)
            times, last = self.asked.get(key, (0, 0))
            if times < MAX_ASKS and time.monotonic() - last > 1:
                self.asked[key] = (times + 1, time.monotonic())
                sock.sendto(_question(name, rtype), MDNS)
        self.todo = [
            (name, rtype)
            for name, rtype in self.todo
            if rtype == TYPE_PTR and self.asked[_fold(name), rtype][0] < MAX_ASKS
        ]

    def keep(self, records):
        """-> True if any of it was new"""
        new = False
        for name, rtype, value in records:
            key = _fold(name)
            if rtype == TYPE_PTR and key[-1:] == ("local",) and _fold(value) not in self.found.setdefault(key, {}):
                self.found[key][_fold(value)] = value
                new = True
            elif rtype == TYPE_SRV and key not in self.hosts:
                self.hosts[key] = value
                new = True
            elif rtype == TYPE_A and value not in self.addresses.setdefault(key, []):
                self.addresses[key].append(value)
                new = True
        return new

    def devices(self):
        """[(name, service, [ips])], one per host that gave an address."""
        out = {}
        for service, instances in self.found.items():
            if service[0] == "_services":
                continue
            for key, instance in instances.items():
                host = _fold(self.hosts.get(key, ()))
                if instance and self.addresses.get(host):
                    ips = sorted(self.addresses[host], key=real_first)
                    out.setdefault(host, (instance[0], service[0].lstrip("_"), ips))
        return list(out.values())


def _question(name, rtype):
    labels = [label.encode() for label in name]
    header = struct.pack("!6H", 0, 0, 1, 0, 0, 0)
    return header + b"".join(bytes([len(label)]) + label for label in labels) + b"\0" + struct.pack("!HH", rtype, 1)


def _join_group(sock):
    """Set up sock to ask from port 5353 on the wired port only."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # shares 5353 with avahi
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode())
    sock.bind(("", MDNS[1]))
    membership = struct.pack("4s4si", socket.inet_aton(MDNS[0]), b"\0" * 4, socket.if_nametoindex(IFACE))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, membership)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)


def _receive(wire):
    """The records in the next IP packet, [] when it isn't mDNS, is damaged, or none comes in time."""
    try:
        packet = wire.recv(9000)
        udp = (packet[0] & 15) * 4
        if packet[9] != UDP or packet[udp + 2 : udp + 4] != struct.pack("!H", MDNS[1]):
            return []
        return _dns_records(packet[udp + 8 :])
    except (TimeoutError, ValueError, IndexError, struct.error):
        return []


def dnssd(secs):
    """Ask 'what services are here' on the wired port only -> [(name, service, [ips])], one per device, its real address
    before a self-assigned one. Stops early once nothing new has come in for 2 s.

    Our own query, not avahi-browse: avahi is kept off the port (deny-interfaces in avahi-daemon.conf) so it can't
    announce cardzero.local on a customer's wire or rename itself there.
    """
    if not ip4():
        return []
    browse = _Browse()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    # Answers are read straight off the wire: with no default route the kernel throws away a reply from a subnet we're
    # not on, and that is exactly the hand-set camera we want to find.
    wire = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(ETH_P_IP))
    try:
        wire.bind((IFACE, ETH_P_IP))
        wire.settimeout(0.3)
        _join_group(sock)
        end = time.monotonic() + secs
        last_new = time.monotonic()
        while time.monotonic() < end and time.monotonic() - last_new < QUIET_S:
            browse.ask(sock)
            if browse.keep(_receive(wire)):
                last_new = time.monotonic()
    except OSError:
        pass  # link dropped mid-search: give back what was heard
    finally:
        sock.close()
        wire.close()
    return browse.devices()


def mdns_devices(secs=8):
    """Every device that names itself over mDNS -> [("name · service", mac or "", [ips])]."""
    mine = set(re.findall(r"inet (\d+\.\d+\.\d+\.\d+)/", sh("ip -4 addr")))  # never list the Zero itself
    found = dnssd(secs)
    until = time.monotonic() + MAC_LOOKUP_S
    out = []
    for name, service, ips in found:
        ips = [ip for ip in ips if ip not in mine]
        if not ips:
            continue
        # Two factory-default cameras share one address but never a 169.254 one: get the MAC from that. Where the
        # network gave us an address, that range comes first (no 169.254 ARP unless it's all there is).
        ask = ips[0] if routable_ip4() else ips[-1]
        name = re.sub(r"[ -]+[0-9A-Fa-f]{12}\b.*$", "", name) or name
        mac = mac_of(ask) if time.monotonic() < until else ""
        out.append((f"{name[:22]} · {SVC_WORDS.get(service, service)}", mac, ips))
    return out
