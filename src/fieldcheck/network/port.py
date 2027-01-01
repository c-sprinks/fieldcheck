"""Quick check and Switch port: is this port live, what does it give, and which switch is it on."""

import re
import time

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import maker_of_mac
from fieldcheck.network.dhcp import dhcp_servers
from fieldcheck.network.link import IFACE, carrier_changes, ip4, link_state, routable_ip4
from fieldcheck.network.progress import collect, time_left
from fieldcheck.network.report import LINK_LOST
from fieldcheck.network.web_page import page_at
from fieldcheck.network.wire import PACKET, PORT_LISTEN_S, hear_switch, port_health, switch_lines, wire_listen
from fieldcheck.screen import BAD, OK, WARN
from fieldcheck.shell import sh

# tcpdump filters. CDP has no EtherType: it is an 802.3 frame with a SNAP header, protocol 0x2000.
LLDP = "ether proto 0x88cc"
CDP = "(ether[12:2] <= 1500 and ether[14:2]==0xaaaa and ether[20:2]==0x2000)"
SWITCH_LISTEN_S = 62  # most switches send LLDP every 30 s and CDP every 60 s
SECOND_LISTEN_S = 35  # one more round of LLDP


def check_quick():
    up, status = link_state()
    out = [(OK if up else BAD, f"Link: {status}")]
    if not up:
        return out
    changes_before = carrier_changes()
    time_left(PORT_LISTEN_S + 8)
    listener = Lookup("Listening", wire_listen)
    out += port_health()
    address_lines = _quick_ip()
    servers = dhcp_servers()
    heard = collect(listener, {}, "warnings may be missing", PORT_LISTEN_S + 10)
    changes = carrier_changes() - changes_before
    if not link_state()[0]:
        out += LINK_LOST
    elif changes > 0:
        out.append(_link_dropped(changes))
    return out + _heard_lines(heard, servers) + address_lines


def _link_dropped(changes):
    return WARN, f"Link dropped {changes // 2 or 1}x during test"  # each drop is two changes, down and up


def _heard_lines(heard, servers):
    """What the network says about this port by itself, from wire_listen()."""
    out = []
    if heard.get("eapol"):
        out += [(WARN, "802.1X login on this port"), (None, "  devices need IT's NAC OK")]
    if heard.get("vlans"):
        tags = ",".join(map(str, sorted(heard["vlans"])))
        out += [(WARN, "Tagged VLANs: " + tags[:24]), (None, "  this is a TRUNK port")]
    if len(servers) > 1:
        out += [(WARN, f"{len(servers)} DHCP servers answer:"), (None, "  " + " ".join(servers)[:28])]
    if heard.get("stp"):
        out.append((None, f"Spanning tree: on ({heard['stp']})"))
    elif heard.get("listened"):  # switches send it every 2 s, but a port can be set to hide it: say how we know
        out.append((None, "Spanning tree: off (none heard)"))
    if heard.get("igmp"):
        out.append((None, "Multicast filtered (IGMP)"))
    if heard.get("ra") and not routable_ip4():
        out.append((WARN, "IPv6 only? (RA, no DHCP)"))
    return out


def _quick_ip():
    """The address, gateway, DNS and internet lines."""
    self_assigned = ip4()
    addr = routable_ip4() or self_assigned
    if not addr:
        return [(BAD, "No IPv4 address")]
    if addr.startswith("169.254."):
        return [
            (WARN, "No DHCP here: nothing gave out an address"),
            (None, f"Zero gave itself {addr.split('/')[0]}"),
        ]
    settings = sh(f"nmcli -t -f IP4.GATEWAY,IP4.DNS,DHCP4.OPTION dev show {IFACE}")

    def setting(pattern):
        found = re.search(pattern, settings)
        return found.group(1) if found else ""

    gateway = setting(r"IP4.GATEWAY:(\S+)")
    dns = setting(r"IP4.DNS\[1\]:(\S+)")
    server = setting(r"dhcp_server_identifier = (\S+)")
    out = [(OK, f"IP {addr}"), (None, f"DHCP from {server or '?'}")]
    if gateway:
        ping = sh(f"ping -c 2 -W 2 -I {IFACE} {gateway}", 10)
        average = re.search(r"= [\d.]+/([\d.]+)/", ping)
        if average:
            out.append((OK, f"Gateway {gateway} {float(average.group(1)):.0f} ms"))
        else:
            out.append((BAD, f"Gateway {gateway} no reply"))
        out.extend(gateway_identity(gateway))
    else:
        out.append((WARN, "No gateway given"))
    out.append((None, f"DNS {dns or 'none'}"))
    code = sh(
        f"curl -q -s -m 6 --interface {IFACE} -o /dev/null -w '%{{http_code}}' https://www.google.com/generate_204", 10
    )
    if code in ("204", "200"):
        out.append((OK, "Internet: yes"))
    else:
        out.append((WARN, f"Internet: no ({code or 'fail'})"))
    return out


def gateway_identity(gateway):
    """Who hands out addresses here: the gateway's maker and its admin page. Ping it first, so its MAC is known."""
    out = []
    mac = re.search(r"lladdr (\S+)", sh(f"ip neigh show {gateway} dev {IFACE}"))
    if mac:
        out.append((None, f"Gateway maker: {(maker_of_mac(mac.group(1)) or '?')[:20]}"))
    for proto in ("http", "https"):
        status, title = page_at(f"{proto}://{gateway}/")
        if status:
            out.append((OK, f"Admin page {proto}: {status}"))
            if title:
                out.append((None, f"  '{title[:28]}'"))
            return out
    out.append((None, "Admin page: none on 80/443"))
    return out


def check_switch():
    up, status = link_state()
    if not up:
        return [(BAD, f"Link: {status}")]
    changes_before, started = carrier_changes(), time.monotonic()
    time_left(SWITCH_LISTEN_S)
    raw = hear_switch(f"{LLDP} or {CDP}", SWITCH_LISTEN_S)
    if not raw:
        return _nothing_heard(carrier_changes() - changes_before, time.monotonic() - started)
    # Other makers' switches pass on CDP from a Cisco further along, but none pass on LLDP. So after a CDP
    # message, listen one more round for what else is on this wire.
    other = ""
    if "CDPv" in raw:
        packet = PACKET.match(raw)
        if packet:
            other = hear_switch(f"({LLDP} or {CDP}) and not ether src {packet.group(1)}", SECOND_LISTEN_S)
    if other and "CDPv" not in other:  # LLDP can only come from the switch this cable is in
        raw, other = other, raw
    out, name = switch_lines(raw)
    if not other:
        return out
    other_name = switch_lines(other)[1]
    if other_name.split(".")[0].lower() == name.split(".")[0].lower():
        return out
    if "CDPv" not in raw:
        return out + [(None, f"Further on: {other_name or 'another switch'}"[:45])]
    return out + [
        (WARN, "More than one switch heard:"),
        (WARN, "  this port is not certain"),
        (None, f"Other switch: {other_name or '?'}"[:45]),
    ]


def _nothing_heard(changes, listened_s):
    """Why no switch was heard: the link dropped, tcpdump quit early, or nothing is sent here."""
    if not link_state()[0]:
        return list(LINK_LOST)
    if changes > 0:
        return [_link_dropped(changes), (None, "Run it again")]
    if listened_s < 55:
        return [(BAD, "Could not listen on this port"), (None, "Run it again")]
    return [(WARN, "Nothing heard in 60 s"), (None, "Switch may not send LLDP/CDP,"), (None, "or it is unmanaged.")]
