"""ARP: who uses which address, how often we may ask, and who made a device."""

import functools
import ipaddress
import itertools
import re
import select
import socket
import struct
import threading
import time

from fieldcheck.network.link import IFACE, on_leased_subnet, routable_ip4
from fieldcheck.shell import read, sh

OUI_FILE = "/usr/share/arp-scan/ieee-oui.txt"  # arp-scan's copy of the IEEE list

ARP_INTERVAL_S = 0.1  # 10 requests a second: Cisco's ARP inspection shuts a port at 15
ARP_TURN = threading.Lock()  # held for a whole slow scan, so nothing else asks beside it
ARP_LAST = {"at": 0.0}
OWNERS_BATCH = 64  # listen after this many, before the replies fill up the socket
OWNERS_LISTEN_S = 0.4

# Ethernet header plus ARP packet (RFC 826)
ETH_P_ARP = 0x0806
ARP_FRAME_LEN = 42
OPERATION = slice(20, 22)
SENDER_MAC = slice(22, 28)
SENDER_IP = slice(28, 32)
TARGET_IP = slice(38, 42)

# A MAC's registered owner is sometimes the chip or board maker, not the product: say what it really is.
# Only entries seen on real units belong here.
KNOWN_AS = {
    "68e74a": "TI chip (Cheetah SE rdr?)",  # Innometriks Cheetah SE readers
    "004084": "Honeywell (PW6K/7K Mercury)",  # Pro-Watch PW6K1IC
    "004048": "Hikvision",  # DS-2CD752MF-FB; the IEEE owner is SMD Informatica
    "00075f": "Bosch Security Systems",  # the IEEE owner is VCS Video Communication Systems, which Bosch bought
    "00c0f2": "Transition Networks",  # SISPM1040 switches; the IEEE owner is Lantronix, which bought them
    "003018": "Jetway board (Bogen Nyquist?)",  # printed on Bogen controllers; the IEEE owner is Jetway
}


def arp_turn():
    """Wait for this app's next ARP request. One pace for all lookups: two with a pace of their own would double it."""
    with ARP_TURN:
        time.sleep(max(0.0, ARP_LAST["at"] + ARP_INTERVAL_S - time.monotonic()))
        ARP_LAST["at"] = time.monotonic()


def arp_frame(ip, sender="0.0.0.0"):
    """A broadcast ARP request for ip. From 0.0.0.0 it is an RFC 5227 probe, which claims no address."""
    me = bytes.fromhex(read(f"/sys/class/net/{IFACE}/address").replace(":", ""))
    return (
        b"\xff" * 6
        + me
        + struct.pack("!HHHBBH", ETH_P_ARP, 1, 0x0800, 6, 4, 1)
        + me
        + socket.inet_aton(sender)
        + b"\0" * 6
        + socket.inet_aton(ip)
        + b"\0" * 18
    )


def arp_socket():
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ARP))
    sock.bind((IFACE, ETH_P_ARP))
    return sock


def wants(frame, ips):
    """Which of ips this ARP packet from somebody else shows in use ("" = none): it says "that's mine", or it is asking
    for it from no address, which a device does just before it takes one."""
    if len(frame) < ARP_FRAME_LEN or frame[SENDER_MAC].hex(":") == read(f"/sys/class/net/{IFACE}/address").lower():
        return ""
    sender = socket.inet_ntoa(frame[SENDER_IP])
    target = socket.inet_ntoa(frame[TARGET_IP])
    if sender in ips:
        return sender
    return target if sender == "0.0.0.0" and target in ips else ""


def arp_rows(args, timeout):
    """One arp-scan -> [(ip, mac, maker)]."""
    printed = sh(f"cd /tmp && arp-scan -I {IFACE} {args} -x -g --ouifile={OUI_FILE} 2>/dev/null", timeout)
    rows = []
    for line in printed.splitlines():
        fields = line.split("\t")
        if len(fields) >= 2 and re.match(r"\d+\.\d+\.\d+\.\d+$", fields[0]):
            rows.append((fields[0], fields[1], fields[2] if len(fields) > 2 else ""))
    return rows


def valid_mac(text):
    """A MAC a device reported about itself, as aa:bb:cc:dd:ee:ff, or "" if it isn't one."""
    mac = text.strip().replace("-", ":").lower()
    return mac if re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac) else ""


def valid_ip4(text):
    """An IPv4 address a device reported about itself, or "" if it isn't one."""
    try:
        return str(ipaddress.IPv4Address(text.strip()))
    except ValueError:
        return ""


def mac_of(ip, known=None):
    """MAC for an address: from arp-scan rows if we have them, else the kernel's neighbour table
    (one ping first fills it in for an address on a subnet the port is on, e.g. 169.254.x.x)."""
    if known and ip in known:
        return known[ip]
    for attempt in (0, 1):
        found = re.search(r"lladdr (\S+)", sh(f"ip neigh show {ip} dev {IFACE}"))
        if found:
            return found.group(1).lower()
        if attempt == 0:
            arp_turn()  # each new address costs an ARP request
            sh(f"ping -c 1 -W 1 -I {IFACE} {ip}", 4)
    return ""


def arp_owners(ips, now=False):
    """{ip: set of MACs that say "that's me"}, or None when it could not ask. Two MACs = two devices on one address.

    Needed because arp-scan runs with -g, which hides the second answer. With an address of our own, only its subnet is
    asked. now = somebody tapped and is waiting: ask beside a running search (two requests for one address).
    """
    lease = routable_ip4()
    ips = [ip for ip in dict.fromkeys(ips) if ip[:1].isdigit() and (not lease or on_leased_subnet(ip))]
    owners = {ip: set() for ip in ips}
    if not ips:
        return owners
    try:
        sock = arp_socket()
    except OSError:
        return None
    try:
        for _ in range(2 if len(ips) <= 8 else 1):  # asked twice, so one lost reply can't hide a clash
            for batch in itertools.batched(ips, OWNERS_BATCH, strict=False):
                for ip in batch:
                    if not now:
                        arp_turn()
                    sock.send(arp_frame(ip, lease.split("/")[0] if lease else "0.0.0.0"))
                _hear_owners(sock, owners, OWNERS_LISTEN_S)
    except OSError:  # the link dropped
        return None
    finally:
        sock.close()
    return owners


def _hear_owners(sock, owners, secs):
    """Add every ARP reply for one of the addresses in owners."""
    end = time.monotonic() + secs
    while (left := end - time.monotonic()) > 0:
        if not select.select([sock], [], [], left)[0]:
            return
        frame = sock.recv(100)
        if len(frame) >= ARP_FRAME_LEN and frame[OPERATION] == b"\0\x02":
            ip = socket.inet_ntoa(frame[SENDER_IP])
            if ip in owners:
                owners[ip].add(frame[SENDER_MAC].hex(":"))


@functools.lru_cache(maxsize=1)
def oui_table():
    """{hex prefix: maker} from the IEEE list."""
    table = {}
    try:
        with open(OUI_FILE, encoding="utf-8", errors="replace") as f:
            for line in f:
                prefix, tab, maker = line.partition("\t")
                if tab and not prefix.startswith("#"):
                    table[prefix.upper()] = maker.strip()
    except OSError:
        pass
    return table


def maker_of_mac(mac):
    """Who made it, "" if unknown."""
    digits = mac.replace(":", "").upper()
    if digits[:6].lower() in KNOWN_AS:
        return KNOWN_AS[digits[:6].lower()]
    # Small makers own only part of a block (Altronix has 7 of the 12 digits), so the longest match is the owner.
    return next((oui_table()[digits[:length]] for length in (9, 7, 6) if digits[:length] in oui_table()), "")


def next_to(mac, other):
    """Two MACs a few numbers apart: usually one box with several network chips."""
    try:
        return mac != other and abs(int(mac.replace(":", ""), 16) - int(other.replace(":", ""), 16)) < 16
    except ValueError:
        return False
