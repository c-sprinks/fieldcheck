"""What the wire says by itself: switch announcements, VLAN tags, spanning tree, and the port's own health."""

import re
import time

from fieldcheck.network.link import IFACE
from fieldcheck.screen import OK, WARN
from fieldcheck.shell import read, sh

RAW = []  # the switch's own messages from the current run; keep_log keeps them

PORT_LISTEN_S = 20
# The first line of a packet in tcpdump -e: the sender's MAC, and the receiver's when there is one.
PACKET = re.compile(r"\S+ ([0-9a-f]{2}(?::[0-9a-f]{2}){5}) > ([0-9a-f:]{17})?")
CONTROL_KINDS = ("LLDP", "CDPv", "STP", "EAPOL", "igmp query")

# (label, where tcpdump -v prints it), the first match for a label wins. LLDP prints System Name and Port Description on
# the TLV's own line, but System Description on the next one. CDP prints "value length: 2 bytes: 4": match past the
# length, or it is taken for the VLAN.
SWITCH_FIELDS = [
    ("Switch", r"System Name TLV \(5\), length \d+: *([^\n]*\S)"),
    ("Switch", r"Device-ID \(0x01\).*?'([^'\n]+)'"),
    ("Port", r"Port Description TLV \(4\), length \d+: *([^\n]*\S)"),
    ("Port", r"Port-ID \(0x03\).*?'([^'\n]+)'"),
    ("Port ID", r"Port ID TLV.*?\n\s*Subtype [^:\n]+:\s*([^\n]+)"),
    ("VLAN", r"port vlan id \(PVID\): (\d+)"),
    ("VLAN", r"Native VLAN ID \(0x0a\), value length: \d+ bytes?: (\d+)"),
    ("Mgmt IP", r"Management Address TLV.*?\n\s*Management Address length \d+, AFI IPv4 \(\d+\): (\S+)"),
    ("Mgmt IP", r"Address \(0x02\).*?IPv4 \(\d+\) (\S+)"),
    ("Model", r"Platform \(0x06\).*?'([^'\n]+)'"),
    ("Model", r"System Description TLV \(6\), length \d+\s*\n\s*([^\n]+)"),
]


def wire_listen(secs=PORT_LISTEN_S):
    """What the network itself says about this port, as wire_facts plus "listened". Sends nothing."""
    me = read(f"/sys/class/net/{IFACE}/address").lower()
    started = time.monotonic()
    raw = sh(f"timeout {secs} tcpdump -l -n -e -v -i {IFACE} not ether src {me} 2>/dev/null", secs + 5)
    keep_control_frames(raw)
    return {**wire_facts(raw), "listened": time.monotonic() - started > secs - 2}  # False = tcpdump quit early


def wire_facts(raw):
    """What tcpdump -e -v printed -> which kinds of message were in it, the VLAN tags and the senders' MACs."""
    facts = {
        "eapol": False,
        "vlans": set(),
        "stp": "",
        "igmp": False,
        "ra": False,
        "bridge": False,
        "macs": set(),
    }
    for line in raw.splitlines():
        packet = PACKET.match(line)
        if packet:
            facts["macs"].add(packet.group(1))
            # Only the packet's own tag counts: a Cisco CDP message also prints "vlan 20" for a phone VLAN.
            if "802.1Q" in line:
                tags = [int(tag) for tag in re.findall(r"\bvlan (\d+)", line)]
                facts["vlans"].update(tag for tag in tags if tag)  # 0 only carries a priority
        if re.search(r"Enabled Capabilities \[[^\]]*Bridge|Capability \(0x04\).*Switch", line):
            facts["bridge"] = True
        if "EAPOL" in line or "0x888e" in line:
            facts["eapol"] = True
        if re.search(r"\bSTP\b|802\.1d|802\.1w|Rapid STP|PVST", line):
            facts["stp"] = facts["stp"] or ("RSTP" if "802.1w" in line or "Rapid" in line else "STP")
        if re.search(r"igmp query", line, re.I):
            facts["igmp"] = True
        if "router advertisement" in line:
            facts["ra"] = True
    return facts


def keep_control_frames(raw):
    """Keep the first of each kind of switch message for the log, never ordinary traffic."""
    kept = {}
    for packet in re.split(r"\n(?=\S)", raw):  # a packet = one flush-left line + its indented lines
        for kind in CONTROL_KINDS:
            if kind in packet:
                kept.setdefault(kind, packet)
                break
    RAW.extend(kept.values())


def port_health():
    """Result lines for what is wrong with the port's speed, duplex or autonegotiation."""
    settings = sh(f"ethtool {IFACE} 2>/dev/null")

    def setting(pattern):
        found = re.search(pattern, settings)
        return found[1] if found else ""

    out = []
    if setting(r"Duplex: (\w+)").lower() == "half":
        out.append((WARN, "HALF duplex: forced or"))
        out.append((None, "  mismatched switch port"))
    if setting(r"Speed: (\d+)") == "10":
        out.append((WARN, "Only 10 Mb: bad pair/cable?"))
    if setting(r"Link partner advertised auto-negotiation: (\w+)") == "No":
        out.append((WARN, "Switch port speed is FORCED"))
        out.append((None, "  (no autoneg): mismatch risk"))
    return out


def hear_switch(flt, secs):
    """The first LLDP/CDP message that passes flt, as tcpdump prints it, or ""."""
    raw = sh(f"timeout {secs} tcpdump -i {IFACE} -nn -e -v -xx -s 1500 -c 1 '{flt}' 2>/dev/null", secs + 8)
    if raw:
        RAW.append(raw)
    return re.sub(r"\n\s*0x[0-9a-f]{4}:[^\n]*", "", raw)  # the hex is for the saved copy only


def switch_lines(raw):
    """One LLDP/CDP message -> (result lines, the switch's name)."""
    out = [(OK, "CDP heard" if "CDP" in raw else "LLDP heard")]
    found = {}
    for label, pattern in SWITCH_FIELDS:
        value = re.search(pattern, raw, re.S)
        if value and label not in found:
            found[label] = value.group(1).strip()[:34]
            out.append((None, f"{label}: {found[label]}"))
    if not found:
        out.append((None, "No names in the frame"))
    return out, found.get("Switch", "")
