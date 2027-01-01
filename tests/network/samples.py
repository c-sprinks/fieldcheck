"""Devices, packets and result lines the network tests share."""

import re

from fieldcheck.network.makers import BRANDS
from fieldcheck.network.report import NO_ADDR
from fieldcheck.screen import ACC_LINE, SEP

CAMERA = "ac:cc:8e:00:00:01"
CAMERA_2 = "ac:cc:8e:00:00:12"
CAMERA_3 = "ac:cc:8e:00:00:33"
AXIS = "Axis Communications AB"
SWITCH = "fc:ec:da:00:00:57"
SWITCH_TWIN = "fc:ec:da:00:00:58"  # the same box: it answers from one MAC and announces itself from the next
ROUTER = "18:b1:69:00:00:01"
HONEYWELL_BOARD = "00:40:84:00:00:01"
RECORDER = "00:09:5b:00:00:01"

HIKVISION_ANSWER = {
    "ip": "192.168.1.64",
    "mac": "aa:bb:cc:00:00:01",
    "model": "DS-2CD2143G2-I",
    "fw": "V5.7.1 bui",
    "activated": "false",
}

STP = "12:00:00.1 00:11:22:33:44:55 > 01:80:c2:00:00:00, 802.3, length 60: LLC, STP 802.1w, Rapid STP, length 43"
LLDP = """\
12:00:00.1 fc:ec:da:00:00:01 > 01:80:c2:00:00:0e, ethertype LLDP (0x88cc), length 200: LLDP, length 186
\tPort ID TLV (2), length 7
\t  Subtype Interface Name (5): Port 3
\tSystem Name TLV (5), length 14: USW-Lite-8-PoE
\tSystem Capabilities TLV (7), length 4
\t  System  Capabilities [Bridge] (0x0004)
\t  Enabled Capabilities [Bridge] (0x0004)"""


def cdp(mac, name, port):
    return f"""\
12:00:00.1 {mac} > 01:00:0c:cc:cc:cc, 802.3, length 300: LLC, dsap SNAP (0xaa), pid CDP (0x2000), length 300
\tCDPv2, ttl: 180s, checksum: 0x1 (unverified), length 278
\t  Device-ID (0x01), value length: 4 bytes: '{name}'
\t  Port-ID (0x03), value length: 4 bytes: '{port}'
\t  Capability (0x04), value length: 4 bytes: (0x00000028): L2 Switch, IGMP snooping
\t  VoIP VLAN Reply (0x0e), value length: 3 bytes: app 1, vlan 20
\t  Native VLAN ID (0x0a), value length: 2 bytes: 4"""


def heard(*addresses, passed_on=(), dhcp=False, name=""):
    """What listening learns about one device. addresses = its own, in ARP; passed_on = only seen in its packets."""
    return {
        "ips": {*addresses, *passed_on},
        "arp": set(addresses),
        "dhcp": dhcp,
        "host": name,
        "hints": set(),
    }


def brand(name):
    return next(b for b in BRANDS if b["name"] == name)


def texts(lines):
    return [text for _, text in lines]


def shown(lines):
    return "\n".join(texts(lines))


def assert_uniform(lines):
    """Totals on top that match the list below, a separator and a heading for every device, and every line fits."""
    text = texts(lines)
    headings = [n for n, (status, _) in enumerate(lines) if status == ACC_LINE]
    devices = [n for n in headings if NO_ADDR not in text[n]]
    assert text[0] == f"{len(devices)} device{'' if len(devices) == 1 else 's'} found"
    kinds = [
        re.match(r"(\d+) (camera|access|intercom|power|network|wireless|server|other)", t)
        for t in text[1 : headings[0] - 1]
    ]
    assert sum(int(kind[1]) for kind in kinds if kind) == len(devices)
    assert all(text[n - 1] == SEP for n in headings)
    assert max(map(len, text)) <= 47
