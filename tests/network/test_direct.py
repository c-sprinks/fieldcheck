"""Direct device: plug one thing in and see what it is."""

import pytest

from fieldcheck.network.direct import (
    PluggedIn,
    add_heard,
    add_named,
    add_searched,
    check_direct,
    device_name,
    merge_same_address,
)
from fieldcheck.network.link import ADDR_WAIT_S, link_state
from fieldcheck.network.sweep import talkers
from fieldcheck.screen import ACC_LINE, SEP, WARN

from .samples import (
    AXIS,
    CAMERA,
    CAMERA_2,
    HIKVISION_ANSWER,
    ROUTER,
    SWITCH,
    SWITCH_TWIN,
    assert_uniform,
    heard,
    shown,
    texts,
)

LEASE = "10.1.2.3/24"


def cameras(count, network):
    return {f"ac:cc:8e:0{n}:00:01": heard(f"{network}.{n}") for n in range(1, count + 1)}


@pytest.fixture
def late_lease(zero):
    """The network hands the Zero an address while it listens."""
    zero.while_listening = lambda: zero.lease(LEASE)


# Which addresses it asks, and when


def test_waits_for_an_address_before_it_searches(zero):
    link_state()
    plugged_in = zero.clock.now
    searches = []
    zero.on_command("/24", lambda: searches.append(zero.clock.now))
    check_direct()
    assert searches[0] - plugged_in >= ADDR_WAIT_S


def test_late_address_is_the_one_it_asks_from(zero, late_lease):
    check_direct()
    assert zero.searched == ["10.1.2"]
    assert all("--arpspa=10.1.2.3 " in command for command in zero.range_searches)
    assert zero.searched_gently
    assert not zero.borrowed


def test_nothing_heard_tries_every_common_range_gently(zero):
    check_direct()
    assert len(zero.searched) > 5
    assert zero.searched_gently


def test_device_that_was_heard_needs_no_search(zero):
    zero.heard = {CAMERA: heard("192.168.0.90")}
    result = check_direct()
    assert_uniform(result)
    assert zero.searched == []


def test_range_of_a_switch_that_was_heard_is_searched_first(zero, technician):
    zero.heard = {SWITCH: heard("10.20.30.2")}
    zero.devices = {"10.20.30.90": ("ac:cc:8e:00:00:09", AXIS)}
    result = technician.run("Direct device")
    assert_uniform(result)
    assert zero.searched == ["10.20.30", "192.168.0", "192.168.1"]
    assert zero.searched_gently
    assert texts(result)[0] == "2 devices found"
    assert "Searched: 10.20.30.x" in texts(result)
    assert zero.borrowed == ["10.20.30.247/24"]
    assert not zero.still_borrowing


def test_router_that_was_heard_is_not_the_device(zero):
    zero.lease("10.0.0.5/24")
    zero.replies["ip route"] = "default via 10.0.0.1 proto dhcp"
    zero.heard = {ROUTER: heard("10.0.0.1")}
    zero.devices = {"10.0.0.77": (CAMERA, AXIS)}
    assert "10.0.0.77" in shown(check_direct())


# What it tests


def test_device_is_tested_from_a_borrowed_address_that_is_given_back(zero, technician):
    zero.heard = {CAMERA: heard("192.168.0.90")}
    result = technician.run("Direct device")
    assert any(line.startswith("Ping") for line in texts(result))
    assert zero.tested_a_device
    assert zero.borrowed == ["192.168.0.247/24"]
    assert not zero.still_borrowing


def test_one_device_on_a_network_is_tested_gently(zero, late_lease):
    zero.heard = {CAMERA: heard("10.1.2.9")}
    check_direct()
    assert zero.owner_questions == ["10.1.2.9"]
    assert zero.tested_a_device
    assert all("--max-rate 20" in command for command in zero.commands if "nmap -Pn" in command)


def test_device_that_only_gave_its_name_is_tested_too(zero, late_lease):
    zero.named = [("cam · Axis", CAMERA, ["10.1.2.9"])]
    check_direct()
    assert zero.owner_questions == ["10.1.2.9"]
    assert zero.tested_a_device


def test_crowd_on_a_network_is_listed_but_not_tested(zero, late_lease):
    zero.heard = cameras(5, "10.1.2")
    result = shown(check_direct())
    assert not zero.tested_a_device
    assert not any("curl" in command for command in zero.commands)
    assert "Many devices here: listed, not tested" in result
    assert "Only the first 3" not in result
    assert all(f"10.1.2.{n}" in result for n in range(1, 6))


def test_only_the_first_three_are_tested_without_a_network(zero):
    zero.already_checked()
    zero.heard = cameras(5, "192.168.0")
    result = check_direct()
    assert_uniform(result)
    assert texts(result)[0] == "5 devices found"
    assert "Only the first 3 were tested" in texts(result)
    assert sum(line.startswith("Open ports") for line in texts(result)) == 3


@pytest.mark.parametrize("lease, tested", [("", True), ("192.168.1.9/24", False)])
def test_network_gear_is_tested_only_when_it_is_all_there_is(zero, lease, tested):
    """Alone on the cable it may be a camera from a maker of switches."""
    if lease:
        zero.lease(lease)
    zero.heard = {SWITCH: heard("192.168.1.20", name="G4-Bullet")}
    result = shown(check_direct())
    assert ("Open ports" in result) is tested
    assert ("network gear" in result) is not tested


def test_says_so_when_addresses_could_not_be_checked(zero, broken_arp):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.0.90")}
    result = check_direct()
    assert_uniform(result)
    assert (WARN, "Couldn't check the addresses: run it again") in result


# What it shows


def test_totals_come_first(zero):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.0.90")}
    assert texts(check_direct())[:3] == ["1 device found", "1 camera", SEP]


def test_every_device_starts_with_a_separator(zero):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.0.90"), SWITCH: heard("192.168.1.20")}
    result = check_direct()
    headings = [n for n, (status, _) in enumerate(result) if status == ACC_LINE]
    assert len(headings) == 2
    assert all(result[n - 1] == (None, SEP) for n in headings)


def test_switch_on_two_macs_counts_once(zero):
    zero.already_checked()
    zero.heard = {
        CAMERA: heard("192.168.0.90"),
        SWITCH: heard("192.168.1.20"),
        SWITCH_TWIN: heard("192.168.1.20", name="USW"),
    }
    lines = texts(check_direct())
    assert lines[:3] == ["2 devices found", "1 camera", "1 network gear"]
    assert lines.count(SEP) == 2
    assert talkers(zero.heard) == 2


def test_two_cameras_on_one_address_count_as_two():
    assert talkers({CAMERA: heard("192.168.0.90"), "ac:cc:8e:77:00:01": heard("192.168.0.90")}) == 2


def test_heard_without_an_address_is_listed_at_the_end(zero):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.0.90"), SWITCH: heard("192.168.1.20", name="USW"), SWITCH_TWIN: heard()}
    lines = texts(check_direct())
    assert lines[0] == "2 devices found"
    assert lines[3] == "1 more heard with no address, see the end"
    assert f"MAC (hardware ID): {SWITCH_TWIN}" in lines
    assert "Same box as USW? MACs match up" in lines


def test_device_that_only_asks_for_dhcp_is_shown(zero):
    zero.already_checked()
    zero.heard = {CAMERA: heard(dhcp=True), SWITCH: heard()}
    lines = texts(check_direct())
    assert lines[0] == "1 device found"
    assert "No address yet: it is asking for DHCP" in lines
    assert f"MAC (hardware ID): {SWITCH}" in lines


def test_second_mac_on_an_address_is_not_a_device_of_its_own(zero):
    zero.replies["ip -6 addr show"] = "inet6 fe80::9/64 scope link"
    zero.replies["ip -6 neigh"] = f"fe80::2 lladdr {SWITCH_TWIN} REACHABLE"
    zero.heard = {SWITCH: heard("192.168.1.20"), SWITCH_TWIN: heard("192.168.1.20")}
    assert SWITCH_TWIN not in shown(check_direct())


def test_hikvision_details_go_with_the_device_that_was_heard(zero):
    zero.already_checked()
    zero.heard = {HIKVISION_ANSWER["mac"]: heard("192.168.1.64")}
    zero.hikvision = [HIKVISION_ANSWER]
    result = check_direct()
    assert_uniform(result)
    assert texts(result)[0] == "1 device found"
    assert "NOT ACTIVATED: no password set yet" in texts(result)


def test_device_that_only_answers_the_makers_own_search_is_shown(zero):
    zero.already_checked()
    zero.hikvision = [{**HIKVISION_ANSWER, "ip": "10.55.3.20"}]
    result = check_direct()
    assert_uniform(result)
    assert texts(result)[1] == "1 camera"
    assert "10.55.3.20" in shown(result)
    assert "No device address" not in shown(result)


def test_two_cameras_side_by_side_keep_their_own_addresses(zero):
    zero.already_checked()
    zero.heard = {"ac:cc:8e:00:00:11": heard("192.168.0.91"), CAMERA_2: heard("192.168.0.92")}
    assert texts(check_direct())[:2] == ["2 devices found", "2 cameras"]


# What is known about a device survives, however it was found


def test_name_heard_before_the_address_was_found_is_kept():
    dev = PluggedIn("192.168.0.90", CAMERA, "searching")
    add_heard(dev, {"host": "lobby-cam", "hints": {"camera"}, "dhcp": True})
    assert device_name(dev) == "lobby-cam"
    assert dev.hints == {"camera", "asks for DHCP"}


def test_announced_name_without_a_mac_is_kept(zero):
    zero.named = [("Lobby panel", "", ["192.168.0.90"])]
    dev = PluggedIn("192.168.0.90", CAMERA, "searching")
    add_named([dev])
    assert dev.name == "Lobby panel"


def test_device_found_only_by_searching_did_not_announce_itself():
    found = []
    add_searched(found, [("192.168.0.90", CAMERA, "", ""), ("192.168.0.91", CAMERA, "", "")])
    assert [dev.found_by for dev in found] == ["searching"]


def test_joining_two_macs_keeps_the_second_ones_name_and_details():
    first = PluggedIn("192.168.1.20", SWITCH, "searching")
    second = PluggedIn("192.168.1.20", SWITCH_TWIN, "searching")
    second.name = "USW-Lite"
    second.about = [(None, "fw 7.1")]
    (joined,) = merge_same_address([first, second], {})
    assert joined.name == "USW-Lite"
    assert joined.about == [(None, "fw 7.1")]
