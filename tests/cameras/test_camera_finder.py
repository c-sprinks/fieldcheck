"""Which cameras the finder lists, from made-up answers, and how many addresses it asks for them."""

import pytest

from fieldcheck.cameras import finder
from fieldcheck.cameras.finder import Sweep
from fieldcheck.network import sweep

CAMERA_A = "00:40:8c:00:00:01"
CAMERA_B = "00:40:8c:00:00:02"
AXIS = ("AXIS P3343", "P3343")
AXIS_MAKER = "Axis Communications AB"
QUIET_CAMERA = ("192.168.0.90", CAMERA_A, "")


class Network:
    """The answers a search gets. asked = the arp-scan arguments it used."""

    def __init__(self):
        self.onvif = {}
        self.mdns = []
        self.owners = {}
        self.quiet = []
        self.heard = {}
        self.listened = []
        self.asked = []

    def listen(self, seconds):
        self.listened.append(seconds)
        return self.heard

    def arp_rows(self, args, timeout):
        """The first range asked holds the quiet devices, the others nobody."""
        self.asked.append(args)
        return self.quiet if len(self.asked) == 1 else []


@pytest.fixture
def network(monkeypatch, cable, lease):
    network = Network()
    monkeypatch.setattr(finder, "maker_of_mac", lambda mac: AXIS_MAKER if mac.startswith("00:40") else "Dell Inc.")
    monkeypatch.setattr(finder, "onvif_probe", lambda seconds: network.onvif)
    monkeypatch.setattr(finder, "mdns_devices", lambda seconds: network.mdns)
    monkeypatch.setattr(finder, "arp_owners", lambda ips, **options: network.owners)
    monkeypatch.setattr(sweep, "arp_rows", network.arp_rows)
    monkeypatch.setattr(finder, "listen_for_devices", network.listen)
    return network


def found(*args, **kwargs):
    """What the finder lists, as (address, name, is it marked as sharing its address)."""
    result = finder.find(*args, **kwargs)
    assert result.is_complete
    return [(camera.ip, camera.name, camera.shares_address) for camera in result.cameras]


def test_onvif_answer_and_announced_name_are_one_camera(network):
    network.onvif = {"192.168.0.90": AXIS}
    network.mdns = [("AXIS P3343 · camera", CAMERA_A, ["192.168.0.90", "169.254.5.5"])]
    network.owners = {"192.168.0.90": {CAMERA_A}}
    assert found() == [("192.168.0.90", "AXIS P3343", False)]


def test_answers_on_two_addresses_are_one_camera(network):
    network.onvif = {"192.168.0.90": AXIS, "169.254.5.5": AXIS}
    network.owners = {"192.168.0.90": {CAMERA_A}, "169.254.5.5": {CAMERA_A}}
    assert found() == [("192.168.0.90", "AXIS P3343", False)]


def test_two_cameras_on_one_address_are_reached_by_their_own_second_one(network):
    network.mdns = [
        ("AXIS a · camera", CAMERA_A, ["192.168.0.90", "169.254.5.5"]),
        ("AXIS b · camera", CAMERA_B, ["192.168.0.90", "169.254.6.6"]),
    ]
    assert found() == [("169.254.5.5", "AXIS a", False), ("169.254.6.6", "AXIS b", False)]


def test_two_cameras_with_only_one_shared_address_are_both_marked(network):
    network.onvif = {"192.168.0.90": AXIS}
    network.owners = {"192.168.0.90": {CAMERA_A, CAMERA_B}}
    assert found() == [("192.168.0.90", "AXIS P3343", True)] * 2


def test_printer_and_computer_are_not_cameras(network):
    network.mdns = [("Office printer · printer", "aa:bb:cc:00:00:01", ["192.168.0.20"])]
    network.quiet = [("192.168.0.30", "aa:bb:cc:00:00:02", "Dell")]
    assert found() == []


def test_onvif_answer_and_address_search_are_one_camera(network):
    network.onvif = {"192.168.0.90": AXIS}
    network.quiet = [QUIET_CAMERA]
    assert found(Sweep.COMMON) == [("192.168.0.90", "AXIS P3343", False)]
    assert len(network.asked) == 2


def test_with_an_address_from_the_network_only_its_own_range_is_asked(network, lease):
    lease("10.1.1.20/24")
    network.quiet = [("10.1.1.60", CAMERA_A, "")]
    assert found(Sweep.COMMON) == [("10.1.1.60", AXIS_MAKER, False)]
    assert len(network.asked) == 1


def test_no_address_is_asked_without_a_search(network):
    network.quiet = [QUIET_CAMERA]
    assert found() == []
    assert network.asked == []


def test_when_nothing_answers_every_factory_range_is_asked(network):
    assert found(Sweep.COMMON) == []
    assert len(network.asked) == len(sweep.likely_nets())


def test_with_a_camera_already_only_its_range_and_the_common_ones_are_asked(network):
    network.quiet = [QUIET_CAMERA]
    assert found(Sweep.COMMON, known_ips=["10.7.7.5"]) == [("192.168.0.90", AXIS_MAKER, False)]
    assert len(network.asked) == 3


def test_look_for_more_asks_every_factory_range_even_with_a_camera_already(network):
    network.quiet = [QUIET_CAMERA]
    assert found(Sweep.FULL, known_ips=["10.7.7.5"]) == [("192.168.0.90", AXIS_MAKER, False)]
    assert len(network.asked) == len(sweep.likely_nets()) + 1


def test_search_does_not_go_on_after_the_cable_moved(network):
    assert found(Sweep.COMMON, is_wanted=lambda: False) == []
    assert network.asked == []


def test_address_on_our_own_network_comes_first(network, lease):
    lease("10.1.1.20/24")
    network.mdns = [("AXIS P3343 · camera", CAMERA_A, ["192.168.0.90", "10.1.1.50"])]
    assert found() == [("10.1.1.50", "AXIS P3343", False)]


@pytest.mark.parametrize("sweep_range", [Sweep.COMMON, Sweep.FULL])
def test_every_address_question_goes_out_slowly(network, sweep_range):
    found(sweep_range)
    assert network.asked
    assert all("--interval=143" in args for args in network.asked)


def heard(ip):
    return {"ips": {ip}, "arp": {ip}, "dhcp": False, "host": "", "hints": set()}


def test_range_in_use_is_heard_and_asked_before_the_factory_ranges(network):
    network.heard = {CAMERA_A: heard("192.168.3.118")}
    network.owners = {"192.168.3.118": {CAMERA_A}}
    assert found(Sweep.COMMON) == [("192.168.3.118", AXIS_MAKER, False)]
    assert "192.168.3.0/24" in network.asked[0]
    assert len(network.asked) == 3
    assert network.listened == [finder.FIRST_LISTEN_S]


def test_heard_camera_is_shown_before_the_search_ends(network):
    network.heard = {CAMERA_A: heard("192.168.3.118")}
    network.owners = {"192.168.3.118": {CAMERA_A}}
    reports = []
    finder.find(Sweep.COMMON, on_cameras=lambda cams: reports.append((len(cams), len(network.asked))))
    assert reports[-1] == (1, 0)


@pytest.mark.parametrize("sweep_range", [Sweep.COMMON, Sweep.FULL])
def test_heard_cameras_that_do_not_answer_are_counted_not_listed(network, sweep_range):
    network.heard = {CAMERA_A: heard("192.168.3.118"), CAMERA_B: heard("192.168.3.119")}
    network.owners = {"192.168.3.118": set(), "192.168.3.119": set()}
    counts = []
    assert found(sweep_range, on_silent=counts.append) == []
    assert counts == [2]


def test_heard_camera_is_listed_when_nothing_could_be_asked(network):
    network.heard = {CAMERA_A: heard("192.168.3.118")}
    network.owners = None
    counts = []
    assert found(Sweep.COMMON, on_silent=counts.append) == [("192.168.3.118", AXIS_MAKER, False)]
    assert counts == [0]


def test_camera_that_answered_is_listed_when_its_owner_could_not_be_asked(network):
    network.onvif = {"192.168.0.90": AXIS}
    network.owners = None
    assert found() == [("192.168.0.90", "AXIS P3343", False)]


def test_nothing_is_listened_for_when_a_camera_answered_already(network):
    found(Sweep.COMMON, known_ips=["10.7.7.5"])
    assert network.listened == []
