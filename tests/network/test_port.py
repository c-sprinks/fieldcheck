"""Quick check and Switch port: what the wire says about this port."""

import pytest

from fieldcheck.network.port import check_quick, check_switch, gateway_identity
from fieldcheck.network.wire import wire_facts, wire_listen

from .samples import LLDP, STP, cdp, shown, texts

CORE = cdp("00:11:11:00:00:01", "CORE-SW", "Gi1/0/48")
DISTRIBUTION = cdp("00:11:11:00:00:02", "DIST", "Gi2")
TAGGED = (
    "12:00:00.1 00:11:11:00:00:01 > ff:ff:ff:ff:ff:ff, "
    "ethertype 802.1Q (0x8100), length 64: vlan {}, p 5, ethertype ARP"
)


@pytest.fixture
def switch_port(zero):
    """Run Switch port with these messages on the wire, one for each time it listens."""

    def run(*messages):
        waiting = list(messages)

        def capture(command):
            zero.clock.advance(30)
            return waiting.pop(0) if waiting else ""

        zero.replies["tcpdump"] = capture
        return texts(check_switch())

    return run


def test_phone_vlan_in_a_cdp_message_is_not_a_trunk(zero):
    zero.traffic = CORE
    assert wire_listen(5)["vlans"] == set()


@pytest.mark.parametrize("vlan, trunk", [(30, {30}), (0, set())])
def test_tagged_packets_mean_a_trunk_unless_the_tag_is_only_a_priority(vlan, trunk):
    assert wire_facts(TAGGED.format(vlan))["vlans"] == trunk


def test_quick_check_warns_about_a_trunk(zero):
    zero.traffic = TAGGED.format(30)
    assert "Tagged VLANs: 30" in texts(check_quick())


def test_quick_check_shows_spanning_tree(zero):
    zero.traffic = STP
    assert "Spanning tree: on (RSTP)" in texts(check_quick())


def test_quick_check_warns_when_only_ipv6_is_routed(zero):
    zero.traffic = (
        "12:00:00.1 00:11:11:00:00:01 > 33:33:00:00:00:01, ethertype IPv6 (0x86dd): ICMP6, router advertisement"
    )
    assert "IPv6 only? (RA, no DHCP)" in texts(check_quick())


def test_port_that_shuts_while_listening_is_reported(zero):
    zero.on_command("tcpdump", zero.unplug)
    assert "LINK WENT DOWN" in shown(check_switch())


def test_listening_that_ends_at_once_is_not_silence(zero):
    zero.replies["tcpdump"] = ""
    assert "Could not listen on this port" in texts(check_switch())


def test_silent_port(zero):
    assert "Nothing heard in 60 s" in texts(check_switch())


def test_lldp_names_the_switch_and_its_port(switch_port):
    lines = switch_port(LLDP)
    assert "Switch: USW-Lite-8-PoE" in lines
    assert "Port ID: Port 3" in lines


def test_single_cisco_switch(switch_port):
    lines = switch_port(CORE)
    assert "Switch: CORE-SW" in lines
    assert "VLAN: 4" in lines
    assert not any("certain" in line for line in lines)


def test_cisco_further_on_is_not_shown_as_this_switch(switch_port):
    """Other makers' switches pass CDP along, but never LLDP."""
    lines = switch_port(CORE, LLDP)
    assert "Switch: USW-Lite-8-PoE" in lines
    assert "Further on: CORE-SW" in lines
    assert "Port: Gi1/0/48" not in lines


def test_two_cisco_switches_leave_the_port_uncertain(switch_port):
    lines = switch_port(CORE, DISTRIBUTION)
    assert "  this port is not certain" in lines
    assert "Other switch: DIST" in lines


def test_gateways_admin_page_is_its_own(zero):
    zero.replies["http://10.0.0.1/"] = "HTTP/1.1 302 Found\nLocation: http://192.168.1.1/\n\n"
    zero.replies["192.168.1.1"] = "HTTP/1.1 200 OK\n\n<title>Another router"
    assert texts(gateway_identity("10.0.0.1")) == ["Admin page http: 302"]
