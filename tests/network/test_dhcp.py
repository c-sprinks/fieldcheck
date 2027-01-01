"""Asking whether somebody already hands out addresses."""

from fieldcheck.network.dhcp import dhcp_servers, other_dhcp_server


def test_every_server_is_listed_once(zero):
    zero.dhcp_servers = ["10.0.0.9", "10.0.0.1", "10.0.0.9"]
    assert dhcp_servers() == ["10.0.0.1", "10.0.0.9"]


def test_nobody_answered(zero):
    assert other_dhcp_server() == ""


def test_question_that_could_not_be_asked_is_not_nobody(zero):
    zero.dhcp_check_works = False
    assert other_dhcp_server() is None


def test_question_that_crashed_is_not_nobody(zero):
    zero.replies["broadcast-dhcp"] = "NSE: broadcast-dhcp-discover threw an error!\nNmap done: 0 IP addresses"
    assert other_dhcp_server() is None


def test_port_without_an_address_gets_one_for_the_question(zero):
    addresses_while_asking = []

    def answer(command):
        addresses_while_asking.extend(zero.addresses)
        return "Server Identifier: 10.0.0.1\nNmap done"

    zero.addresses = []
    zero.replies["broadcast-dhcp"] = answer
    assert other_dhcp_server() == "10.0.0.1"
    assert addresses_while_asking == ["inet 169.254.250.250/16 scope link eth0:ll"]
    assert zero.addresses == []
