"""Borrowing a free address the way RFC 5227 describes, and letting go of it."""

import socket
import struct

import pytest

from fieldcheck.network import loan
from fieldcheck.network.link import LINK_UP, NET, link_state
from fieldcheck.network.loan import LOAN, borrow, nobody_has, settle_net

from .samples import CAMERA_3, STP, shown
from .zero import ZERO_MAC, wait_until

OURS = "192.168.0.247"  # the first one the app tries
DEVICE = "192.168.0.90"
REQUEST, REPLY = 1, 2


def arp_packet(mac, sender, target, operation=REQUEST):
    source = bytes.fromhex(mac.replace(":", ""))
    header = b"\xff" * 6 + source + struct.pack("!HHHBBH", 0x0806, 1, 0x0800, 6, 4, operation)
    return header + source + socket.inet_aton(sender) + b"\0" * 6 + socket.inet_aton(target) + b"\0" * 18


def sender_and_target(frame):
    return socket.inet_ntoa(frame[28:32]), socket.inet_ntoa(frame[38:42])


def test_asks_three_times_and_then_waits_two_seconds(zero, arp_wire):
    assert nobody_has(OURS)
    times = [at for at, _ in arp_wire.sent]
    assert len(times) == 3
    assert all(1 <= later - earlier <= 2 for earlier, later in zip(times, times[1:], strict=False))
    assert zero.clock.now - times[-1] >= 2
    assert {sender_and_target(frame) for _, frame in arp_wire.sent} == {("0.0.0.0", OURS)}


@pytest.mark.parametrize(
    "packet, after, free",
    [
        pytest.param(arp_packet(CAMERA_3, OURS, "192.168.0.250", REPLY), 1, False, id="somebody has it"),
        pytest.param(arp_packet(CAMERA_3, "0.0.0.0", OURS), 1, False, id="somebody else is about to take it"),
        pytest.param(arp_packet(CAMERA_3, OURS, "0.0.0.0", REPLY), 4.8, False, id="a late answer"),
        pytest.param(arp_packet(ZERO_MAC, "0.0.0.0", OURS), 1, True, id="our own question"),
        pytest.param(arp_packet(CAMERA_3, DEVICE, OURS), 1, True, id="a device looking for it"),
    ],
)
def test_address_counts_as_free_unless_somebody_uses_it(arp_wire, packet, after, free):
    arp_wire.deliver(packet, after)
    assert nobody_has(OURS) is free


def test_address_is_not_free_when_we_cannot_ask(zero, arp_wire):
    def no_permission():
        raise PermissionError

    zero.replace(loan, "arp_socket", no_permission)
    assert not nobody_has(OURS)


def test_taken_addresses_are_skipped(zero):
    zero.already_checked()
    zero.is_free = lambda ip: ip.endswith(".238")
    assert LOAN.take(DEVICE, 24, {OURS}) == ("192.168.0.238", "")


def test_gives_up_after_three_addresses(zero):
    zero.already_checked()
    asked = []
    zero.is_free = lambda ip: asked.append(ip)
    assert LOAN.take(DEVICE) == ("", "no free address found to use there")
    assert len(asked) == 3
    assert not zero.borrowed


def test_one_address_serves_a_whole_range(zero):
    zero.already_checked()
    assert LOAN.take("192.168.0.90") == LOAN.take("192.168.0.91") == (OURS, "")
    assert zero.borrowed == [f"{OURS}/24"]


def test_given_back_address_is_gone(zero):
    zero.already_checked()
    LOAN.take(DEVICE)
    assert LOAN.give_back() == []
    assert not zero.still_borrowing


def test_nothing_is_borrowed_beside_an_address_from_the_network(zero):
    zero.lease("10.0.0.5/24")
    zero.already_checked()
    assert LOAN.take("10.0.0.9")[0] == ""


def test_nothing_is_borrowed_before_the_network_was_looked_at(zero):
    link_state()
    assert LOAN.take("10.0.0.9")[0] == ""


def test_nothing_is_borrowed_when_the_network_answers_meanwhile(zero):
    zero.already_checked()

    def lease_arrives(ip):
        zero.lease("192.168.0.9/24")
        return True

    zero.is_free = lease_arrives
    assert LOAN.take(DEVICE) == ("", "the network changed")
    assert not zero.borrowed


def test_nothing_is_borrowed_while_the_app_closes(zero):
    zero.already_checked()

    def app_closes(ip):
        LOAN.give_back(for_good=True)
        return True

    zero.is_free = app_closes
    assert LOAN.take(DEVICE) == ("", "closing")
    assert not zero.borrowed


def test_address_is_announced_and_given_up_when_somebody_else_uses_it(zero, arp_wire):
    zero.already_checked()
    zero.replace(loan, "nobody_has", lambda ip: True)
    LOAN.take(DEVICE)
    wait_until(lambda: len(arp_wire.sent) == 1)
    zero.clock.sleep(3)
    wait_until(lambda: len(arp_wire.sent) == 2)
    assert {sender_and_target(frame) for _, frame in arp_wire.sent} == {(OURS, OURS)}
    assert zero.still_borrowing

    arp_wire.deliver(arp_packet(CAMERA_3, OURS, "192.168.0.1"))
    wait_until(LOAN.gone.is_set)
    assert LOAN.lost == OURS
    assert not zero.still_borrowing


@pytest.fixture
def just_plugged_into_a_switch(zero):
    zero.traffic = STP
    settle_net()


def test_asks_for_a_dhcp_server_again_when_the_port_was_just_plugged_in(zero, just_plugged_into_a_switch):
    assert NET["early"]
    zero.dhcp_servers = ["10.0.0.1"]
    assert LOAN.take(DEVICE) == ("", "address server at 10.0.0.1")
    assert not zero.borrowed


def test_does_not_ask_again_when_the_port_was_up_for_a_while(zero):
    zero.traffic = STP
    link_state()
    zero.clock.sleep(60)
    settle_net()
    before = len(zero.commands)
    assert not NET["early"]
    assert LOAN.take(DEVICE) == (OURS, "")
    assert not any("broadcast-dhcp" in command for command in zero.commands[before:])


def test_result_is_dropped_when_the_address_was_lost_half_way(zero):
    zero.already_checked()

    def address_is_lost():
        LOAN.lost = OURS
        return "answers"

    result, notes = borrow(DEVICE, 24, address_is_lost)
    assert result is None
    assert f"another device started using {OURS}" in shown(notes)


def test_lost_address_is_reported_for_every_device(zero):
    """The second device of a range finds the address already borrowed, and must not be shown as silent."""
    zero.addresses = ["inet 192.168.0.250/24 scope link eth0:dc"]

    def address_is_lost():
        LOAN.lost = "192.168.0.250"
        return {"ping": 0}

    result, notes = borrow(DEVICE, 24, address_is_lost)
    assert result is None
    assert "Not tested" in shown(notes)


def test_link_that_changed_during_the_look_is_not_settled(zero):
    link_state()

    def cable_moves(command):
        zero.move_cable()
        return "Nmap done"

    zero.replies["broadcast-dhcp-discover"] = cable_moves
    settle_net()
    assert not NET["settled"]
    assert LINK_UP["changes"] == str(zero.link_changes)
