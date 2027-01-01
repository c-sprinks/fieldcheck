"""The state of the cable, and which of the port's addresses belong to the network."""

from fieldcheck.network import link, run
from fieldcheck.network.loan import settle_net


def test_moved_cable_restarts_the_address_wait(zero):
    link.link_state()
    zero.clock.sleep(300)
    zero.move_cable()
    link.link_state()
    assert zero.clock.now - link.LINK_UP["at"] < link.ADDR_WAIT_S


def test_moved_cable_forgets_the_old_network(zero):
    zero.dhcp_servers = ["10.0.0.1"]
    settle_net()
    assert link.NET["hands_off"]
    zero.move_cable()
    link.link_state()
    assert not link.NET["settled"] and not link.NET["hands_off"]


def test_address_typed_in_on_the_network_counts(zero):
    zero.lease("10.0.0.5/24", flags="")
    settle_net()
    assert link.routable_ip4() == "10.0.0.5/24"
    assert not link.may_borrow()


def test_borrowed_address_is_not_from_the_network(zero):
    zero.already_checked()
    zero.addresses.append("inet 192.168.0.247/24 scope link eth0:dc")
    assert link.routable_ip4() == ""
    assert link.may_borrow()


def test_network_address_is_found_behind_a_borrowed_one(zero):
    zero.addresses.append("inet 192.168.0.247/24 scope link eth0:dc")
    zero.lease("10.0.0.5/24")
    assert link.routable_ip4() == "10.0.0.5/24"


def test_our_own_serving_address_is_not_from_the_network(zero):
    zero.addresses.append("inet 192.168.250.1/24 scope global proto 0xfa eth0")
    assert link.routable_ip4() == ""
    run.clean_up()
    assert not any("192.168.250.1" in line for line in zero.addresses)


def test_serving_address_that_somebody_typed_in_is_kept(zero):
    zero.addresses.append("inet 192.168.250.1/24 scope global eth0")
    run.clean_up()
    assert link.routable_ip4() == "192.168.250.1/24"


def test_same_address_given_by_the_network_is_kept(zero):
    zero.lease("192.168.250.1/24")
    run.clean_up()
    assert link.routable_ip4() == "192.168.250.1/24"
