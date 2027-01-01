"""Maker defaults: finding one maker's device on this wire."""

import pytest

from fieldcheck.network import arp
from fieldcheck.network.maker import try_direct

from .samples import CAMERA, HONEYWELL_BOARD, assert_uniform, brand, shown, texts

AXIS_DEFAULT = "192.168.0.90"


def test_device_on_its_factory_address_is_tested(zero, technician):
    zero.owners = {AXIS_DEFAULT: [CAMERA]}
    result = technician.find_maker(brand("Axis"))
    assert_uniform(result)
    assert texts(result)[1] == "1 camera"
    assert zero.borrowed == ["192.168.0.247/24"]
    assert not zero.still_borrowing


def test_named_device_is_found_on_any_address(zero):
    zero.lease("10.0.0.5/24")
    zero.named = [("AXIS P3343", CAMERA, ["10.0.0.9"])]
    result = try_direct(brand("Axis"))
    assert_uniform(result)
    assert texts(result)[1] == "1 camera"


def test_two_on_the_factory_address_are_both_listed_and_neither_tested(zero):
    zero.owners = {AXIS_DEFAULT: [CAMERA, "ac:cc:8e:00:00:77"]}
    result = try_direct(brand("Axis"))
    assert texts(result)[:2] == ["2 devices found", "2 cameras"]
    assert not zero.borrowed


def test_says_so_when_the_factory_address_could_not_be_asked(zero, broken_arp):
    result = texts(try_direct(brand("Axis")))
    assert result[-2:] == ["Did not ask 192.168.0.90:", "  the port could not send. Run it again"]
    assert not zero.borrowed


@pytest.mark.parametrize(
    "dhcp_servers, check_works, reason",
    [(["10.0.0.1"], True, "address server at 10.0.0.1"), ([], False, "couldn't check for an address server")],
)
def test_borrows_nothing_where_addresses_may_be_handed_out(zero, dhcp_servers, check_works, reason):
    """The server gave the Zero nothing: that network decides who gets on."""
    zero.dhcp_servers, zero.dhcp_check_works = dhcp_servers, check_works
    zero.owners = {AXIS_DEFAULT: [CAMERA]}
    result = shown(try_direct(brand("Axis")))
    assert not zero.borrowed
    assert reason in result


def test_address_that_arrives_while_asking_ends_the_factory_test(zero):
    def lease_arrives(ips):
        zero.lease("10.1.2.3/24")
        return {}  # the factory address is not on that network, so nobody was asked

    zero.already_checked()
    zero.replace(arp, "arp_owners", lease_arrives)
    zero.named = [("AXIS P3343", CAMERA, ["10.1.2.9"])]
    result = shown(try_direct(brand("Axis")))
    assert "10.1.2.9" in result
    assert "Did not ask 192.168.0.90:" in result
    assert not any("ping" in command or "curl" in command for command in zero.commands)


@pytest.mark.parametrize(
    "maker, mac, name, answers_onvif, expected",
    [
        ("Honeywell", HONEYWELL_BOARD, "PW6K1IC", False, "No Honeywell camera found"),
        ("Mercury / Pro-Watch", "00:11:22:01:02:03", "HC30W", True, "No Mercury / Pro-Watch device found"),
        ("Honeywell", "00:11:22:01:02:03", "HC30W", True, "1 camera"),
        ("Mercury / Pro-Watch", HONEYWELL_BOARD, "PW6K1IC", False, "1 access control"),
        ("Honeywell", "00:11:22:01:02:03", "thing", False, "Honeywell device, type unknown"),
    ],
)
def test_honeywell_cameras_and_boards_are_told_apart(zero, maker, mac, name, answers_onvif, expected):
    zero.lease("10.0.0.5/24")
    zero.named = [(name, mac, ["10.0.0.9"])]
    zero.onvif = {"10.0.0.9": ("HC30", "")} if answers_onvif else {}
    lines = texts(try_direct(brand(maker)))
    assert expected in lines
    assert any(line.startswith("10.0.0.9") for line in lines) is not expected.startswith("No ")
