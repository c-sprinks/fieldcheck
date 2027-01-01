"""A background lookup that crashes is not the same as nothing answering: the result says so, and keeps the rest."""

import pytest

from fieldcheck.network import dhcp, discovery, mdns, wire
from fieldcheck.screen import WARN

from .samples import AXIS, CAMERA, CAMERA_2, assert_uniform, brand, shown, texts


def crash(*args):
    raise IndexError("list index out of range")


@pytest.fixture
def one_camera(zero):
    zero.devices = {"192.168.0.90": (CAMERA, AXIS)}


@pytest.mark.parametrize(
    "home, search, warning",
    [
        (mdns, "mdns_devices", "Name search broke, so devices may be missing"),
        (discovery, "sadp_probe", "SADP search broke, so cameras may be missing"),
        (discovery, "bacnet_whois", "BACnet search broke, so panels may be missing"),
        (discovery, "ipv6_neighbours", "IPv6 search broke, so devices may be missing"),
    ],
)
def test_find_devices_keeps_what_the_others_found(zero, technician, errors_file, one_camera, home, search, warning):
    zero.replace(home, search, crash)
    result = technician.run("Find devices")
    assert_uniform(result)
    assert result.count((WARN, warning)) == 1
    assert "192.168.0.90 = only address found" in shown(result)
    assert "IndexError" in errors_file.read_text()


def test_listening_for_a_switch_that_breaks_is_reported(zero, technician):
    zero.replies["tcpdump"] = crash
    assert "Listening broke, so a switch may be missed" in texts(technician.run("Find devices"))


def test_direct_device_says_so_too(zero, technician):
    zero.replace(discovery, "sadp_probe", crash)
    assert "SADP search broke, so cameras may be missing" in texts(technician.run("Direct device"))


def test_search_from_one_address_that_breaks_keeps_the_answers_to_the_other(zero, technician):
    def answers_the_leased_address(source, timeout):
        return {"10.0.0.9": ("AXIS P3343", "")} if source == "10.0.0.5" else crash()

    zero.lease("10.0.0.5/24")
    zero.use_real(discovery, "onvif_probe")
    zero.replace(discovery, "onvif_ask", answers_the_leased_address)
    result = texts(technician.run("Find devices"))
    assert "ONVIF search broke, so cameras may be missing" in result
    assert "— AXIS P3343 (camera) —" in result


def test_quick_check_still_shows_the_address(zero, technician):
    zero.lease("10.0.0.5/24")
    zero.replace(wire, "wire_listen", crash)
    result = texts(technician.run("Quick check"))
    assert result[-1] == "Listening broke, so warnings may be missing"
    assert "IP 10.0.0.5/24" in result


def test_maker_search_still_shows_what_was_named(zero, technician):
    zero.lease("10.0.0.5/24")
    zero.named = [("AXIS P3343", CAMERA_2, ["10.0.0.9"])]
    zero.replace(discovery, "onvif_probe", crash)
    result = texts(technician.find_maker(brand("Axis")))
    assert "ONVIF search broke, so cameras may be missing" in result
    assert "1 camera" in result


def test_handing_out_addresses_says_that_it_could_not_look_for_another_server(zero, technician):
    technician.answers = [True]
    zero.leases = f"1 {CAMERA} 192.168.250.108 axis *"
    zero.replace(dhcp, "dhcp_servers", crash)
    result = texts(technician.run("Hand out IPs"))
    assert "DHCP search broke, so a server may be missed" in result
    assert "1 device found" in result


def test_next_run_starts_without_the_warning(zero, technician):
    works = mdns.mdns_devices
    zero.replace(mdns, "mdns_devices", crash)
    technician.run("Find devices")
    zero.replace(mdns, "mdns_devices", works)
    assert "broke" not in shown(technician.run("Find devices"))
