"""Hand out IPs: never beside another DHCP server, and only after a yes."""

import re

import pytest

from fieldcheck.network import link, run
from fieldcheck.network.progress import DIRECT_GO
from fieldcheck.network.serve import serve_question
from fieldcheck.screen import BAD, SEP

from .samples import CAMERA, STP, SWITCH, assert_uniform, shown, texts
from .zero import wait_until

ONE_LEASE = f"1 {CAMERA} 192.168.250.108 axis *"
TYPED_IN = "inet 192.168.250.1/24 scope global eth0"  # as `ip addr add` leaves it, without a mark


@pytest.fixture
def hand_out(technician):
    """Open Hand out IPs and say yes."""
    technician.answers = [True]
    return lambda: technician.run("Hand out IPs")


# When it starts


@pytest.mark.parametrize("traffic", ["", STP], ids=["one cable", "live switch"])
def test_asks_first_and_no_starts_nothing(zero, technician, traffic):
    zero.traffic = traffic
    result = technician.run("Hand out IPs")
    assert [title for title, *_ in technician.questions] == ["Hand out addresses here?"]
    assert texts(result) == ["Not started: you picked No", "Nothing was handed out."]
    assert not zero.servers


def test_answers_do_not_repeat_yes_or_no(zero, technician):
    """The boxes already say NO and YES."""
    zero.traffic = STP
    technician.run("Hand out IPs")
    _, _, no, yes = technician.questions[0]
    assert not any(re.match(r"(no|yes)\b", row, re.I) for row in (*no, *yes))


@pytest.mark.parametrize("switch", [True, False])
def test_question_fits_the_screen(switch):
    link.NET["switch"] = switch
    title, lines, *answers = serve_question()
    assert len(title) <= 26
    assert len(lines) <= 2 and max(map(len, lines)) <= 40
    for rows in answers:
        assert len(rows) <= 3 and max(map(len, rows)) <= 23


def test_refuses_where_the_network_gave_the_zero_an_address(zero, hand_out):
    zero.lease("10.0.0.5/24")
    assert hand_out()[0] == (BAD, "Not handing out IPs: this network has DHCP")
    assert not zero.servers


def test_refuses_where_a_server_answers(zero, hand_out):
    zero.dhcp_servers = ["10.0.0.1"]
    assert "server at 10.0.0.1" in shown(hand_out())
    assert not zero.servers


@pytest.mark.parametrize("nmap_prints", ["", "broadcast-dhcp-discover threw an error!\nNmap done"])
def test_refuses_when_it_could_not_check(zero, hand_out, nmap_prints):
    zero.replies["broadcast-dhcp"] = nmap_prints
    assert hand_out()[0][0] == BAD
    assert not zero.servers


def test_refuses_when_a_device_has_the_address_the_zero_needs(zero, technician):
    zero.is_free = lambda ip: ip != "192.168.250.1"
    assert "192.168.250.1" in shown(technician.run("Hand out IPs"))
    assert not technician.questions
    assert not zero.servers


def test_address_in_use_is_kept_for_the_device_that_has_it(zero, hand_out):
    zero.owners = {"192.168.250.150": [SWITCH]}
    hand_out()
    assert f"--dhcp-host={SWITCH},192.168.250.150" in zero.servers[0].command


def test_refuses_when_it_could_not_check_which_addresses_are_in_use(zero, technician, broken_arp):
    """An address that a device already has could be given to another one."""
    technician.answers = [True]
    result = technician.run("Hand out IPs")
    assert result[0] == (BAD, "Not handing out IPs")
    assert not technician.questions
    assert not zero.servers


def test_server_ends_by_itself_if_the_app_is_killed(zero, hand_out):
    hand_out()
    timeout, secs, *_ = zero.servers[0].command
    assert timeout == "timeout"
    assert 0 < int(secs) <= 130


# When it stops


def test_stops_when_the_network_gives_the_zero_an_address(zero, hand_out):
    arrived = []

    def lease_arrives():
        arrived.append(zero.clock.now)
        zero.lease("10.20.30.44/24")

    zero.while_serving(5, lease_arrives)
    result = shown(hand_out())
    assert zero.servers[0].stopped_at - arrived[0] < 10
    assert "10.20.30.44" in result


def test_stops_when_another_server_turns_up(zero, hand_out):
    zero.while_serving(1, lambda: zero.dhcp_servers.extend(["192.168.250.1", "10.0.0.9"]))
    result = shown(hand_out())
    assert zero.servers[0].stopped_at - zero.servers[0].started_at < 60
    assert "server at 10.0.0.9" in result


def test_server_that_came_while_the_question_was_open_is_noticed_at_once(zero, technician):
    def patched_in_then_yes(*question):
        zero.dhcp_servers.append("10.0.0.9")
        return True

    technician.confirm = patched_in_then_yes
    assert "server at 10.0.0.9" in shown(technician.run("Hand out IPs"))
    assert zero.servers[0].stopped_at - zero.servers[0].started_at < 10


@pytest.mark.parametrize("answered, live_network", [("10.0.0.9", True), ("192.168.250.1", False)])
def test_waits_for_the_last_look_when_told_to_go_on(zero, hand_out, answered, live_network):
    """Right is pressed while a look for another server still runs: serving stops at once, the answer still counts."""
    looks = []

    def look(command):
        looks.append(command)
        if len(looks) < 3:  # the two before serving
            zero.clock.advance(5)
            return "Nmap done"
        DIRECT_GO.set()
        wait_until(lambda: not zero.serving)
        return f"Server Identifier: {answered}\nNmap done"

    zero.leases = ONE_LEASE
    zero.replies["broadcast-dhcp-discover"] = look
    result = shown(hand_out())
    assert len(looks) >= 3
    assert ("live network" in result) is live_network
    if live_network:
        assert f"server at {answered}" in result
        assert "1 took an address: power-cycle it" in result
    else:
        assert "1 device found" in result


def test_pauses_while_the_device_restarts(zero, hand_out):
    zero.replies["broadcast-dhcp-discover"] = "Nmap done"  # takes no time: a look beside the server moves the clock
    serving_while_down = []
    zero.while_serving(5, zero.unplug)
    zero.while_serving(8, lambda: serving_while_down.append(zero.serving))
    zero.while_serving(10, zero.plug_in)
    hand_out()
    assert serving_while_down == [False]
    assert len(zero.servers) == 2
    assert not zero.serving


def test_does_not_go_on_when_the_cable_moved_to_a_live_switch(zero, hand_out):
    def into_a_switch():
        zero.traffic = STP
        zero.plug_in()

    zero.while_serving(5, zero.unplug)
    zero.while_serving(8, into_a_switch)
    result = shown(hand_out())
    assert "the cable moved to a live switch" in result
    assert len(zero.servers) == 1
    assert not zero.serving


# What it shows


def test_devices_that_took_an_address_are_listed(zero, hand_out):
    zero.leases = f"{ONE_LEASE}\n1 {SWITCH} 192.168.250.109 USW *"
    result = hand_out()
    assert_uniform(result)
    assert texts(result)[:3] == ["2 devices found", "1 camera", "1 network gear"]
    assert texts(result)[-2:] == [SEP, "Power-cycle to clear these addresses"]


def test_device_is_tested_from_our_serving_address(zero, hand_out):
    zero.leases = ONE_LEASE
    result = shown(hand_out())
    assert "Open ports" in result
    assert "Not tested" not in result
    assert not any("192.168.250" in line for line in zero.addresses)


def test_address_that_stays_behind_is_reported(zero, hand_out):
    zero.replies["ip addr del"] = "Error"
    assert hand_out()[-1] == (BAD, "Zero still has test address 192.168.250.1")


# The address it hands out from


def serving_address(zero):
    return [line for line in zero.addresses if "192.168.250.1/" in line]


def test_address_is_marked_while_serving_and_gone_after(zero, hand_out):
    seen = []
    zero.while_serving(5, lambda: seen.extend(serving_address(zero)))
    hand_out()
    assert len(seen) == 1 and link.OURS.search(seen[0])
    assert not serving_address(zero)


def test_address_that_was_there_before_is_kept(zero, hand_out):
    zero.addresses.append(TYPED_IN)
    assert "still has test address" not in shown(hand_out())
    assert not zero.servers
    assert serving_address(zero) == [TYPED_IN]


def test_address_typed_in_at_the_last_moment_is_kept(zero, hand_out):
    def typed_in(command):
        zero.addresses.append(TYPED_IN)
        return "Error: ipv4: Address already assigned."

    zero.replies["ip addr add 192.168.250.1/"] = typed_in
    assert hand_out()[0] == (BAD, "Not handing out IPs")
    assert not zero.servers
    assert serving_address(zero) == [TYPED_IN]


def test_no_server_without_the_address(zero, hand_out):
    zero.replies["ip addr add 192.168.250.1/"] = "RTNETLINK answers: Operation not permitted"
    assert hand_out()[0] == (BAD, "Not handing out IPs")
    assert not zero.servers


def test_address_goes_when_the_server_does_not_start(zero, hand_out):
    zero.server_starts = False
    assert texts(hand_out()) == ["DHCP server didn't start"]
    assert not serving_address(zero)


def test_address_somebody_replaced_while_serving_is_kept(zero, hand_out):
    def replaced():
        zero.addresses = [line for line in zero.addresses if line not in serving_address(zero)] + [TYPED_IN]

    zero.while_serving(5, replaced)
    assert "live network" in shown(hand_out())
    assert not zero.serving
    assert serving_address(zero) == [TYPED_IN]


def test_next_start_takes_back_what_a_killed_run_left(zero, hand_out):
    left = []
    zero.while_serving(5, lambda: left.extend(serving_address(zero)))
    hand_out()
    zero.addresses += left
    run.clean_up()
    assert left and not serving_address(zero)
    assert any("pkill" in command and "hcp-leasefile" in command for command in zero.commands)


def test_address_is_taken_again_when_the_restart_of_the_device_dropped_it(zero, hand_out):
    def unplugged():
        zero.unplug()
        zero.addresses = [line for line in zero.addresses if line not in serving_address(zero)]

    seen = []
    zero.while_serving(5, unplugged)
    zero.while_serving(10, zero.plug_in)
    zero.while_serving(40, lambda: seen.extend(serving_address(zero)))
    hand_out()
    assert len(zero.servers) == 2
    assert len(seen) == 1 and not serving_address(zero)
