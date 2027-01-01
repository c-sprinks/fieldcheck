"""Full search: which ranges it asks, how fast, and when it stops."""

import time

import pytest

from fieldcheck.network import mdns
from fieldcheck.network.find import find_full
from fieldcheck.network.link import LINK_UP, link_state
from fieldcheck.network.progress import DIRECT_GO
from fieldcheck.network.sweep import likely_nets

from .samples import AXIS, CAMERA, CAMERA_2, CAMERA_3, ROUTER, STP, SWITCH, heard, shown, texts

MOST_COMMON = ["192.168.0", "192.168.1"]
THREE_CAMERAS = {CAMERA: heard("10.20.30.5"), CAMERA_2: heard("10.20.30.6"), CAMERA_3: heard("10.20.31.7")}


@pytest.mark.parametrize("lease", ["", "10.0.0.5/24"])
@pytest.mark.parametrize("traffic", ["", STP], ids=["one cable", "live switch"])
@pytest.mark.parametrize("dhcp_check_works", [True, False])
def test_every_network_is_searched_gently(zero, lease, traffic, dhcp_check_works):
    if lease:
        zero.lease(lease)
    zero.traffic, zero.dhcp_check_works, zero.heard = traffic, dhcp_check_works, THREE_CAMERAS
    find_full()
    assert zero.searched_gently
    assert all("--retry=1" in command for command in zero.range_searches)


def test_searching_borrows_nothing(zero):
    zero.heard = THREE_CAMERAS
    find_full()
    assert zero.searched
    assert not any("addr add" in command for command in zero.commands)


def test_ranges_in_use_come_first_then_the_two_most_common(zero):
    zero.heard = THREE_CAMERAS
    zero.devices = {"10.20.30.90": ("ac:cc:8e:00:00:09", AXIS)}
    lines = texts(find_full())
    assert zero.searched == ["10.20.30", "10.20.31", *MOST_COMMON]
    assert lines[0] == "4 devices found"
    assert "10.20.30.90 = only address found" in lines
    assert "Searched: 10.20.30.x" in lines


def test_nothing_heard_goes_on_to_the_factory_ranges(zero):
    lines = texts(find_full())
    assert zero.searched[:2] == MOST_COMMON
    assert sorted(zero.searched) == sorted(likely_nets())
    assert f"Searched {len(zero.searched)} address ranges" in lines


def test_stops_at_the_first_range_that_answers(zero):
    zero.devices = {"192.168.2.9": ("ac:cc:8e:00:00:09", AXIS)}
    assert texts(find_full())[0] == "1 device found"
    assert zero.searched == [*MOST_COMMON, "192.168.2"]


def test_a_switch_alone_does_not_end_the_search(zero):
    zero.heard = {SWITCH: heard("192.168.1.20")}
    find_full()
    assert sorted(zero.searched) == sorted(likely_nets())


def test_two_common_ranges_are_both_asked_even_after_a_find(zero):
    zero.devices = {"192.168.0.250": (CAMERA, AXIS), "192.168.1.250": (CAMERA_3, AXIS)}
    assert texts(find_full())[0] == "2 devices found"


def test_more_than_four_ranges_in_use_says_what_was_left_out(zero):
    zero.heard = {f"ac:cc:8e:00:01:0{n}": heard(f"10.1.{n}.5") for n in range(6)}
    lines = texts(find_full())
    assert len(zero.searched) == 4 + len(MOST_COMMON)
    assert [line for line in lines if line.startswith("Heard, not searched")] == [
        "Heard, not searched: 10.1.4.x",
        "Heard, not searched: 10.1.5.x",
    ]


def test_networks_behind_a_router_are_not_ranges_here(zero):
    zero.heard = {
        ROUTER: heard("10.20.30.1", passed_on=("8.8.8.8", "10.99.0.4")),
        "18:b1:69:00:00:02": heard(passed_on=("9.9.9.9", "7.7.7.7")),
    }
    result = shown(find_full())
    assert zero.searched == ["10.20.30", *MOST_COMMON]
    assert "8.8.8.8" not in result and "9.9.9.9" not in result


def test_answers_from_docker_and_past_a_router_are_not_ranges_here(zero):
    zero.heard = {CAMERA: heard("10.1.1.5")}
    zero.named = [("nvr · web", "00:09:5b:00:00:01", ["10.1.1.8", "172.17.0.1"])]
    zero.bacnet = [{"ip": "10.9.9.1", "instance": 5, "vendor": 1, "routed": True}]
    find_full()
    assert zero.searched == ["10.1.1", *MOST_COMMON]


def test_range_that_only_answered_by_name_is_searched_too(zero):
    zero.named = [("axis-accc8e010203 · web", CAMERA, ["192.168.250.108", "169.254.215.3"])]
    find_full()
    assert zero.searched == ["192.168.250", *MOST_COMMON]


def test_packets_show_the_range_when_arp_only_shows_a_self_assigned_address(zero):
    zero.heard = {CAMERA: heard("169.254.215.3", passed_on=("192.168.250.108",))}
    zero.owners = {"192.168.250.108": [CAMERA]}
    lines = texts(find_full())
    assert zero.searched == ["192.168.250", *MOST_COMMON]
    assert lines[0] == "1 device found"
    assert any(line.startswith("192.168.250.108") for line in lines)


def test_with_an_address_only_that_network_is_searched(zero):
    zero.lease("10.0.0.5/23")
    zero.heard = {**THREE_CAMERAS, "ac:cc:8e:00:00:05": heard("10.0.1.9")}
    lines = texts(find_full())
    assert zero.searched == ["10.0.0", "10.0.1"]
    assert all("--arpspa=10.0.0.5 " in command for command in zero.range_searches)
    assert "Heard, not searched: 10.20.30.x" in lines


def test_with_an_address_nothing_is_asked_from_any_other(zero):
    zero.lease("10.0.0.5/24")
    find_full()
    assert zero.searched == ["10.0.0"]
    assert not any("--arpspa=0.0.0.0" in command or "addr add" in command for command in zero.commands)


@pytest.mark.parametrize("lease, says_so", [("10.40.10.5/22", True), ("10.40.10.5/24", False)])
def test_says_so_when_the_network_is_bigger_than_what_was_searched(zero, lease, says_so):
    zero.lease(lease)
    link_state()
    assert ("Searched only 10.40.10.x of a /22" in texts(find_full())) is says_so


def test_names_are_asked_before_the_slow_search_starts(zero):
    order = []

    def ask_names(secs):
        time.sleep(0.1)
        order.append("names")
        return []

    zero.lease("10.0.0.5/24")
    zero.replace(mdns, "mdns_devices", ask_names)
    zero.on_command("arp-scan -I", lambda: order.append("search"))
    find_full()
    assert order[:2] == ["names", "search"]


def test_right_key_stops_the_search(zero):
    zero.on_command("/24", DIRECT_GO.set)
    lines = texts(find_full())
    assert len(zero.searched) == 1
    assert "You stopped the search early" in lines


@pytest.mark.parametrize("change", ["cable moved", "address arrived"])
def test_search_stops_when_the_network_changes(zero, change):
    def meanwhile(command):
        if change == "cable moved":
            zero.move_cable()
        else:
            zero.lease("10.20.30.44/24")
        return ""

    zero.heard = THREE_CAMERAS
    zero.replies["/24"] = meanwhile
    lines = texts(find_full())
    assert len(zero.searched) == 1
    assert "The network changed: run it again" in lines


def test_second_run_searches_the_same(zero):
    zero.traffic = STP
    find_full()
    first = zero.searched
    zero.commands.clear()
    find_full()
    assert zero.searched == first
    assert LINK_UP["changes"] == "1"
