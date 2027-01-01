"""Find devices: what its result says."""

import pytest

from fieldcheck.network.find import add_device, find_full, find_quick, merge_unknown_macs
from fieldcheck.network.handoff import CAMS
from fieldcheck.network.report import HEARD_ONLY, NO_REPLIES, NOT_ASKED
from fieldcheck.screen import WARN

from .samples import (
    AXIS,
    CAMERA,
    CAMERA_2,
    HIKVISION_ANSWER,
    HONEYWELL_BOARD,
    RECORDER,
    SWITCH,
    SWITCH_TWIN,
    assert_uniform,
    heard,
    shown,
    texts,
)

SEVERAL = {
    "192.168.0.90": ("ac:cc:8e:01:02:03", AXIS),
    "192.168.0.91": ("ac:cc:8e:01:02:09", AXIS),
    "192.168.0.2": ("fc:ec:da:00:00:01", "Ubiquiti Inc"),
    "192.168.1.9": (HONEYWELL_BOARD, "Honeywell"),
    "192.168.1.77": ("99:99:99:00:00:01", ""),
}


@pytest.fixture
def switch_on_two_macs(zero):
    zero.heard = {
        SWITCH: heard("192.168.1.20"),
        SWITCH_TWIN: heard(passed_on=("192.168.1.20",), name="USW-Lite-8-PoE"),
    }


def test_full_counts_the_devices_by_kind(zero):
    zero.devices = SEVERAL
    zero.hikvision = [HIKVISION_ANSWER]
    result = find_full()
    assert_uniform(result)
    assert texts(result)[:5] == ["6 devices found", "3 cameras", "1 access control", "1 network gear", "1 other"]


def test_camera_without_a_password_is_pointed_out(zero):
    zero.hikvision = [HIKVISION_ANSWER]
    assert (WARN, "NOT ACTIVATED: no password set yet") in find_quick()


def test_result_looks_the_same_on_a_network_with_an_address(zero):
    zero.lease("10.0.0.5/24")
    zero.devices = {"10.0.0.9": (CAMERA, AXIS)}
    result = find_full()
    assert_uniform(result)
    assert "Searched: 10.0.0.x" in texts(result)


def test_quick_only_lists_what_names_itself(zero):
    zero.already_checked()
    zero.devices = SEVERAL
    zero.named = [("AXIS P3343 · web", CAMERA, ["192.168.0.90"])]
    result = find_quick()
    assert_uniform(result)
    assert texts(result)[0] == "1 device found"
    assert zero.searched == []


def test_quick_points_to_full(zero):
    assert any("Full" in line for line in texts(find_quick()))


def test_nothing_found_is_a_warning(zero):
    assert find_full()[0] == (WARN, "0 devices found")


def test_every_bacnet_panel_behind_one_address_is_listed(zero):
    zero.already_checked()
    zero.bacnet = [{"ip": "192.168.0.50", "instance": n, "vendor": 7, "routed": n != 1} for n in (1, 2, 3)]
    result = shown(find_quick())
    assert all(f"BACnet dev {n} · Siemens" in result for n in (1, 2, 3))
    assert result.count("Past router") == 2


def test_device_seen_only_over_ipv6_says_its_address_is_missing(zero):
    zero.lease("10.0.0.5/24")
    zero.replies["ip -6 addr show"] = "inet6 fe80::9/64 scope link"
    zero.replies["ip -6 neigh"] = f"fe80::1 lladdr {RECORDER} REACHABLE"
    result = shown(find_quick())
    assert "Answers on IPv6, IPv4 address not found" in result
    assert "IPv6 only" not in result


def test_switch_with_two_macs_counts_once(zero, switch_on_two_macs):
    zero.owners = {"192.168.1.20": [SWITCH]}
    result = find_full()
    assert texts(result)[:2] == ["1 device found", "1 network gear"]
    assert shown(result).count("USW-Lite-8-PoE") == 1


def test_switch_that_does_not_answer_counts_once_too(zero, switch_on_two_macs):
    assert texts(find_full())[:2] == ["1 device found", "1 network gear"]


@pytest.mark.parametrize("search", [find_quick, find_full])
def test_named_switch_with_two_macs_counts_once(zero, search):
    zero.already_checked()
    zero.devices = {"192.168.1.20": (SWITCH, "Ubiquiti Inc")}
    zero.named = [("USW · x", SWITCH_TWIN, ["192.168.1.20"])]
    zero.owners = {"192.168.1.20": [SWITCH]}
    assert texts(search())[0] == "1 device found"


def test_cameras_and_a_switch_in_two_ranges(zero, switch_on_two_macs):
    zero.named = [("axis-accc8e010203 · web", CAMERA, ["192.168.250.108", "169.254.215.3"])]
    zero.devices = {"192.168.250.77": ("ac:cc:8e:00:00:07", AXIS)}
    zero.owners = {"192.168.1.20": [SWITCH], "192.168.250.108": [CAMERA]}
    result = find_full()
    assert_uniform(result)
    assert texts(result)[:3] == ["3 devices found", "2 cameras", "1 network gear"]
    assert zero.searched == ["192.168.1", "192.168.250", "192.168.0"]
    assert "192.168.250.77 = only address found" in texts(result)


def test_neighbouring_macs_that_both_own_the_address_are_two_cameras(zero):
    neighbour = "ac:cc:8e:00:00:11"
    zero.heard = {neighbour: heard("192.168.0.90"), CAMERA_2: heard("192.168.0.90")}
    zero.owners = {"192.168.0.90": [neighbour, CAMERA_2]}
    result = find_full()
    assert texts(result)[:2] == ["2 devices found", "2 cameras"]
    assert (WARN, "2 devices share 192.168.0.90") in result


def test_neighbouring_macs_on_their_own_addresses_are_two_devices(zero):
    neighbour = "ac:cc:8e:00:00:11"
    zero.heard = {neighbour: heard("192.168.0.91"), CAMERA_2: heard("192.168.0.92")}
    zero.owners = {"192.168.0.91": [neighbour], "192.168.0.92": [CAMERA_2]}
    assert texts(find_full())[0] == "2 devices found"


def test_maker_from_an_answer_without_a_mac_is_kept():
    known, answer = {}, {}
    add_device(known, "192.168.1.9", "99:99:99:00:00:01", how="ARP")
    add_device(answer, "192.168.1.9", "", "HID Global", "HID reader", how="HID")
    devices = known | answer
    merge_unknown_macs(devices)
    assert [(device.vendor, device.name) for device in devices.values()] == [("HID Global", "HID reader")]


@pytest.mark.parametrize("search", [find_quick, find_full])
def test_port_that_gets_no_replies_is_a_warning(zero, search):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.3.118"), CAMERA_2: heard("192.168.3.119"), SWITCH: heard("192.168.2.253")}
    result = search()
    assert result[0] == (WARN, "3 devices heard, none answered")
    assert all(line in result for line in NO_REPLIES)
    assert result.count(HEARD_ONLY) == 3
    assert CAMS == []


@pytest.mark.parametrize("search", [find_quick, find_full])
def test_heard_device_that_answers_is_listed_as_usual(zero, search):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.3.118")}
    zero.owners = {"192.168.3.118": [CAMERA]}
    result = search()
    assert_uniform(result)
    assert "All answered" in texts(result)
    assert HEARD_ONLY not in result
    assert [cam["ips"] for cam in CAMS] == [["192.168.3.118"]]


def test_one_silent_device_among_others_is_marked(zero):
    zero.heard = {CAMERA: heard("192.168.3.118")}
    zero.devices = {"192.168.3.119": (CAMERA_2, AXIS)}
    result = find_full()
    assert_uniform(result)
    assert "1 answered, 1 heard only" in texts(result)
    assert result.count(HEARD_ONLY) == 1
    assert [cam["ips"] for cam in CAMS] == [["192.168.3.119"]]


def test_silent_switch_alone_does_not_blame_the_port(zero):
    zero.heard = {SWITCH: heard("192.168.2.253")}
    result = find_full()
    assert "0 answered, 1 heard only" in texts(result)
    assert not any(line in result for line in NO_REPLIES)


def test_device_outside_our_own_network_is_not_called_silent(zero, arp_wire):
    zero.lease("10.0.0.5/24")
    zero.heard = {CAMERA: heard("192.168.3.118")}
    result = find_full()
    assert NOT_ASKED in result
    assert not any(line in result for line in NO_REPLIES)


@pytest.mark.parametrize("search", [find_quick, find_full])
def test_devices_are_not_called_silent_when_they_could_not_be_asked(zero, broken_arp, search):
    zero.already_checked()
    zero.heard = {CAMERA: heard("192.168.3.118")}
    result = search()
    assert_uniform(result)
    assert (WARN, "Couldn't check the addresses: run it again") in result
    assert "Heard only: it could not be asked" in texts(result)
    assert "answer" not in shown(result)
    assert not any(line in result for line in NO_REPLIES)
    assert [cam["ips"] for cam in CAMS] == [["192.168.3.118"]]


def test_quick_does_not_listen_when_something_answered(zero):
    zero.already_checked()
    zero.named = [("AXIS P3343 · web", CAMERA, ["192.168.0.90"])]
    zero.while_listening = lambda: pytest.fail("it listened")
    assert texts(find_quick())[0] == "1 device found"


def test_named_camera_without_a_mac_counts_once(zero):
    """Looking up MACs stops after a while, so on a big network some cameras only bring a name and two addresses."""
    zero.lease("10.0.0.5/24")
    zero.devices = {"10.0.0.9": (CAMERA, AXIS)}
    zero.named = [("AXIS P3304 · Web page", "", ["10.0.0.9", "169.254.10.98"])]
    result = texts(find_full())
    assert result[:2] == ["1 device found", "1 camera"]
    assert "10.0.0.9 = main address" in result
    assert "169.254.10.98 = second address/Axis backup" in result


def test_named_camera_that_nothing_else_found_counts_once(zero):
    zero.already_checked()
    zero.named = [("AXIS P3304 · Web page", "", ["10.0.0.9", "169.254.10.98"])]
    zero.onvif = {"10.0.0.9": ("AXIS P3304", "")}
    assert texts(find_quick())[:2] == ["1 device found", "1 camera"]


def test_two_cameras_on_one_factory_address_without_macs_stay_two(zero):
    zero.already_checked()
    zero.named = [(f"AXIS P3304 · {n}", "", ["192.168.0.90", f"169.254.1.{n}"]) for n in (1, 2)]
    assert texts(find_quick())[:2] == ["2 devices found", "2 cameras"]


@pytest.mark.parametrize("search", [find_quick, find_full])
def test_every_device_shows_its_mac(zero, search):
    zero.lease("10.0.0.5/24")
    zero.replies["ip -6 addr show"] = "inet6 fe80::9/64 scope link"
    zero.replies["ip -6 neigh"] = f"fe80::1 lladdr {RECORDER} REACHABLE"
    zero.devices = {"10.0.0.9": (CAMERA, AXIS)}
    zero.named = [("AXIS P3343 · Web page", CAMERA, ["10.0.0.9"])]
    result = texts(search())
    assert result[0] == "2 devices found"
    assert f"MAC (hardware ID): {CAMERA}" in result
    assert f"MAC (hardware ID): {RECORDER}" in result


def test_honeywell_camera_is_not_an_access_panel(zero):
    zero.devices = {
        "192.168.1.8": ("00:0a:13:10:94:00", "Honeywell Video Systems"),
        "192.168.1.9": (HONEYWELL_BOARD, "Honeywell"),
    }
    assert texts(find_full())[:3] == ["2 devices found", "1 camera", "1 access control"]


DELL, HP = ("00:14:22:00:00:01", "Dell Inc."), ("00:17:a4:00:00:01", "Hewlett Packard")


def test_pc_is_listed_by_the_name_it_gives(zero):
    zero.lease("192.168.0.5/24")
    zero.devices = {"192.168.0.20": DELL, "192.168.0.21": HP}
    zero.computers = {"192.168.0.20": "FRONT-DESK", "192.168.0.21": "BADGING"}
    result = find_full()
    assert_uniform(result)
    assert texts(result)[:2] == ["2 devices found", "2 servers / PCs"]
    assert "— FRONT-DESK (server/PC) —" in texts(result)
    assert "Maker: Dell Inc." in texts(result)


def test_hp_device_that_gives_no_name_stays_network_gear(zero):
    zero.lease("192.168.0.5/24")
    zero.devices = {"192.168.0.21": HP}
    assert texts(find_full())[:2] == ["1 device found", "1 network gear"]


def test_only_what_may_be_a_pc_is_asked_for_its_name(zero):
    zero.lease("192.168.0.5/24")
    zero.devices = {
        "192.168.0.20": DELL,
        "192.168.0.22": ("99:99:99:00:00:01", ""),
        "192.168.0.90": (CAMERA, AXIS),
        "192.168.0.91": (HONEYWELL_BOARD, "Honeywell"),
        "192.168.0.92": ("00:24:a4:00:00:01", "Siklu Communication"),
    }
    find_full()
    assert sorted(zero.asked_for_name) == ["192.168.0.20", "192.168.0.22"]


def test_nothing_is_asked_for_its_name_without_an_address_from_the_network(zero):
    zero.devices = {"192.168.0.20": DELL}
    find_full()
    assert zero.asked_for_name == []


def test_device_of_an_unknown_maker_says_so(zero):
    zero.devices = {"192.168.0.22": ("99:99:99:00:00:01", "(Unknown)")}
    assert "— Unknown device —" in texts(find_full())
