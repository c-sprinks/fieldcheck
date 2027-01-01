"""How fast we ask, what we accept from a device, and who made it."""

import threading
import time

import pytest

from fieldcheck.network import arp, link

CISCO_LIMIT = 15  # a port with ARP inspection shuts above this many requests a second
PACE = 11  # 10 a second, plus the one that starts the next second


def busiest_second(times):
    return max(sum(start <= t < start + 1 for t in times) for start in times)


@pytest.mark.parametrize("network_known", [False, True])
@pytest.mark.parametrize("count, requests", [(200, 200), (30, 30), (3, 6)])
def test_asking_who_owns_an_address_keeps_the_pace(zero, arp_wire, network_known, count, requests):
    if network_known:
        zero.already_checked()
    arp.arp_owners([f"192.168.0.{n}" for n in range(1, count + 1)])
    assert len(arp_wire.sent) == requests
    assert busiest_second([at for at, _ in arp_wire.sent]) <= PACE < CISCO_LIMIT


def test_not_being_able_to_ask_is_not_nobody_answering(zero, broken_arp):
    assert arp.arp_owners(["192.168.0.90"]) is None


def test_link_that_drops_while_asking_is_not_nobody_answering(arp_wire):
    def link_down(frame):
        raise OSError(100, "Network is down")

    arp_wire.send = link_down
    assert arp.arp_owners(["192.168.0.90"]) is None


def test_nothing_to_ask_is_an_answer(zero, broken_arp):
    assert arp.arp_owners([]) == {}


def test_looking_up_macs_keeps_the_pace(zero):
    pings = []
    zero.on_command("ping -c 1", lambda: pings.append(zero.clock.now))
    for n in range(1, 21):
        arp.mac_of(f"169.254.1.{n}")
    assert len(pings) == 20
    assert busiest_second(pings) <= PACE


def test_lookups_side_by_side_share_one_pace(zero):
    """In real time: on the pretend clock two threads can't wait at the same moment."""
    zero.replace(link, "time", time)
    pings = []
    zero.on_command("ping -c 1", lambda: pings.append(time.monotonic()))
    lookups = [
        threading.Thread(target=lambda net=net: [arp.mac_of(f"10.0.{net}.{n}") for n in range(1, 9)]) for net in (0, 1)
    ]
    for thread in lookups:
        thread.start()
    for thread in lookups:
        thread.join()
    assert len(pings) == 16
    assert busiest_second(pings) <= PACE


@pytest.mark.parametrize(
    "mac, maker",
    [
        ("bc:34:00:3a:bb:cc", "Altronix , Corp"),
        ("bc:34:00:0a:bb:cc", "Q-PRODUCTS a. s."),
        ("ac:cc:8e:00:00:00", "Axis Communications AB"),
        ("99:99:99:00:00:00", ""),
    ],
)
def test_maker_is_the_owner_of_the_smallest_block(zero, mac, maker):
    assert arp.maker_of_mac(mac) == maker


@pytest.mark.parametrize("mac", ["';id;'", "$(id)", "", "zz:zz:zz:00:00:00"])
def test_maker_lookup_runs_no_command(zero, mac):
    assert arp.maker_of_mac(mac) == ""
    assert zero.commands == []


@pytest.mark.parametrize(
    "reported, mac",
    [
        ("AC-CC-8E-00-00-01", "ac:cc:8e:00:00:01"),
        (" ac:cc:8e:00:00:01 ", "ac:cc:8e:00:00:01"),
        ("';id;'", ""),
        ("", ""),
    ],
)
def test_reported_mac_is_checked(reported, mac):
    assert arp.valid_mac(reported) == mac


@pytest.mark.parametrize(
    "reported, ip", [("192.168.0.64", "192.168.0.64"), ("1.2.3.4;id", ""), ("300.1.1.1", ""), ("", "")]
)
def test_reported_address_is_checked(reported, ip):
    assert arp.valid_ip4(reported) == ip
