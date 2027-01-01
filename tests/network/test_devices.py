"""The devices in a finished result, and finding one of them."""

import pytest

from fieldcheck.network.devices import matches, split_result
from fieldcheck.network.report import HEARD_ONLY, device_short, totals
from fieldcheck.screen import SEP, WARN

NO_BRAND = {"name": "", "group": "", "try": ""}
WARNING = (WARN, "Heard, not searched: 192.168.1.x")


def block(name, ips, mac, kind="Cameras", maker="", more=()):
    return device_short(name, set(ips), mac, NO_BRAND, (), maker, more, kind)


PTZ = block("XNP-6400", ["10.40.9.241"], "e4:30:22:00:12:34", maker="Hanwha Vision VietNam")
DOME = block("AXIS P3304", ["10.40.8.20", "169.254.10.98"], "ac:cc:8e:01:02:03")
PANEL = block("MSC Servers (MAC004084", ["10.40.9.106"], "00:40:84:00:00:01", "Access control")
SILENT = block("Hanwha Vision VietNam", ["Answers on IPv6"], "e4:30:22:ab:cd:ef", more=[HEARD_ONLY])
BLOCKS = PTZ + DOME + PANEL + SILENT
RESULT = [*totals(BLOCKS), WARNING, *BLOCKS, (None, SEP), (None, "Full finds more. 4 Direct device = details")]


def find(query):
    return [device.name for device in split_result(RESULT)[0] if matches(device, query)]


def test_devices_are_sorted_by_the_numbers_in_their_address():
    addresses = {"silent": "Answers on IPv6", "own": "169.254.1.1", "far": "192.168.0.100", "near": "192.168.0.20"}
    lines = [line for name, ip in addresses.items() for line in block(name, [ip], "")]
    assert [device.name for device in split_result(lines)[0]] == ["near", "far", "own", "silent"]


def test_a_device_keeps_what_was_said_about_it():
    dome, panel, ptz, silent = split_result(RESULT)[0]
    assert (dome.kind, dome.ips, dome.mac) == ("Cameras", ["10.40.8.20", "169.254.10.98"], "ac:cc:8e:01:02:03")
    assert (panel.name, panel.kind) == ("MSC Servers (MAC004084", "Access control")
    assert not ptz.warned
    assert silent.warned and silent.ips == []


def test_lines_about_the_whole_search_stay_together():
    others = split_result(RESULT)[1]
    assert others == [*totals(BLOCKS), WARNING, (None, "Full finds more. 4 Direct device = details")]


@pytest.mark.parametrize(
    "query, names",
    [
        ("xnp", ["XNP-6400"]),
        ("AXIS 3304", ["AXIS P3304"]),
        ("hanwha", ["XNP-6400", "Hanwha Vision VietNam"]),
        ("10.40.9.241", ["XNP-6400"]),
        ("9.241", ["XNP-6400"]),
        ("9 241", ["XNP-6400"]),
        ("9 24", ["XNP-6400"]),
        ("10.98", ["AXIS P3304"]),
        ("e4:30:22:00:12:34", ["XNP-6400"]),
        ("e430.2200.1234", ["XNP-6400"]),
        ("abcdef", ["Hanwha Vision VietNam"]),
        ("cd:ef", ["Hanwha Vision VietNam"]),
        ("00 40 84", ["MSC Servers (MAC004084"]),
        ("hanwha 241", ["XNP-6400"]),
        ("heard only", ["Hanwha Vision VietNam"]),
        ("mobotix", []),
        ("", ["AXIS P3304", "MSC Servers (MAC004084", "XNP-6400", "Hanwha Vision VietNam"]),
    ],
)
def test_search(query, names):
    assert find(query) == names


def test_words_that_only_explain_a_number_are_not_found():
    assert find("main address") == []
    assert find("hardware") == []


def test_end_of_one_number_is_not_the_start_of_another():
    assert find("0 9 241") == []
    assert find("40 9 241") == ["XNP-6400"]
    assert find("0.40.9") == []


@pytest.mark.parametrize(
    "name, kind",
    [
        ("Siklu Communication", "Wireless links"),
        ("Dell Inc.", "Servers / PCs"),
        ("Unknown device", "Other"),
        ("Honeywell", "Other"),
    ],
)
def test_maker_that_an_older_run_did_not_know_gets_its_kind(name, kind):
    assert split_result(block(name, ["10.0.0.1"], "", "Other"))[0][0].kind == kind
