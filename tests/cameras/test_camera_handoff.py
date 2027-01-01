"""What Cameras does with the cameras Network hands over."""

import json
import time

import pytest

from fieldcheck.cameras import finder, handoff
from fieldcheck.cameras import worker as worker_module
from fieldcheck.cameras.finder import SearchResult
from fieldcheck.cameras.status import Stage
from fieldcheck.network.link import NET

OPEN = {"settled": True, "hands_off": False, "why": "", "switch": True, "early": False}
GAVE_NO_ADDRESS = {**OPEN, "hands_off": True, "why": "address server at 10.1.1.1"}


def camera(number):
    return {"name": f"AXIS {number}", "mac": f"00:40:8c:00:00:0{number}", "ips": [f"192.168.0.9{number}"]}


@pytest.fixture
def handoff_file(tmp_path, monkeypatch):
    path = tmp_path / "cameras.json"
    monkeypatch.setattr(handoff, "HANDOFF", str(path))
    return path


@pytest.fixture
def hand_over(handoff_file):
    """Leave the file Network writes. age = seconds ago, link = the cable count at that time."""

    def write(*cameras, net=OPEN, link="7", age=0):
        content = {"at": time.monotonic() - age, "link": link, "net": net, "cams": cameras}
        handoff_file.write_text(json.dumps(content))

    return write


@pytest.fixture
def first_look(handoff_file, monkeypatch, cable, lease, owners):
    """Start Cameras, let it look at the cable once -> (the camera thread, what it did)."""

    def start():
        did = []
        monkeypatch.setattr(finder, "maker_of_mac", lambda mac: "Axis Communications AB")
        monkeypatch.setattr(worker_module, "find_out_net", lambda: did.append("asked for an address"))
        monkeypatch.setattr(worker_module, "find", lambda: did.append("searched") or SearchResult([], True))
        worker = worker_module.CameraWorker(lambda *words: None)
        monkeypatch.setattr(worker.port, "take", lambda: True)
        monkeypatch.setattr(worker, "start_search", lambda sweep: did.append(f"background search: {sweep.name}"))
        monkeypatch.setattr(worker, "open", lambda camera_id: did.append("opened"))
        worker.check_cable()
        return worker, did

    return start


def assert_normal_search(worker, did):
    assert did == ["asked for an address", "searched", "background search: COMMON"]
    assert worker.cameras == []
    assert worker.stage == Stage.NO_CAMERA
    assert not NET["switch"]
    assert not NET["hands_off"]


def test_one_camera_opens_without_a_search(hand_over, first_look):
    hand_over(camera(1))
    worker, did = first_look()
    assert did == ["opened"]
    [found] = worker.cameras
    assert (found.name, found.mac, found.ip) == ("AXIS 1", "00:40:8c:00:00:01", "192.168.0.91")
    assert found.maker == "Axis Communications AB"
    assert worker.stage == Stage.LOOKING


def test_what_network_knew_of_the_link_is_kept(hand_over, first_look):
    hand_over(camera(1))
    first_look()
    assert NET["switch"]
    assert not NET["hands_off"]


def test_several_cameras_show_the_grid(hand_over, first_look):
    hand_over(camera(1), camera(2), camera(3))
    worker, did = first_look()
    assert did == []
    assert len(worker.cameras) == 3
    assert worker.stage == Stage.GRID


def test_network_that_gave_no_address_stays_that_way(hand_over, first_look):
    hand_over(camera(1), net=GAVE_NO_ADDRESS)
    _, did = first_look()
    assert did == ["opened"]
    assert NET["switch"]
    assert NET["hands_off"]


def test_file_is_used_once(hand_over, handoff_file, first_look):
    hand_over(camera(1))
    first_look()
    assert not handoff_file.exists()


def test_ignored_when_the_cable_moved_since(hand_over, first_look):
    hand_over(camera(1), link="5")
    assert_normal_search(*first_look())


def test_ignored_when_an_hour_old(hand_over, handoff_file, first_look):
    hand_over(camera(1), age=3600)
    assert_normal_search(*first_look())
    assert not handoff_file.exists()


def test_normal_search_without_a_file(first_look):
    assert_normal_search(*first_look())


@pytest.mark.parametrize("content", ['{"at": 1, "li', "[1]"], ids=["half written", "not what we expect"])
def test_unreadable_file_is_ignored(handoff_file, first_look, content):
    handoff_file.write_text(content)
    assert_normal_search(*first_look())
    assert not handoff_file.exists()
