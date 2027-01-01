"""A camera that gets another address while it stays on the cable."""

import pytest

from fieldcheck.cameras import facts_lookup, finder
from fieldcheck.cameras.camera import CameraState
from fieldcheck.cameras.status import Stage

from .samples import ON_THIS_CABLE, STILL, found, queued


def camera_at(number, mac):
    return found(number, name=mac, mac=mac)


@pytest.fixture
def grid(worker):
    """Two cameras, both logged in, with the grid open."""
    worker.add_cameras(ON_THIS_CABLE, [camera_at(1, "lobby"), camera_at(2, "gate")])
    for camera in worker.cameras:
        camera.state, camera.login = CameraState.OK, ("u", "p")
        camera.video, camera.still = f"rtsp://{camera.ip}/", STILL
    worker.stage = Stage.GRID
    return worker


def test_moved_camera_is_listed_once_at_its_new_address(grid):
    grid.add_cameras(ON_THIS_CABLE, [camera_at(7, "lobby")])
    assert [(camera.mac, camera.ip) for camera in grid.cameras] == [("lobby", "192.168.0.7"), ("gate", "192.168.0.2")]


def test_moved_camera_asks_for_its_login_again(grid):
    grid.add_cameras(ON_THIS_CABLE, [camera_at(7, "lobby")])
    lobby, gate = grid.cameras
    assert lobby.state == CameraState.NEW
    assert (lobby.login, lobby.video, lobby.still) == (None, "", "")
    assert gate.state == CameraState.OK


def test_open_camera_goes_back_to_its_login_page(grid):
    grid.current, grid.stage = grid.cameras[0], Stage.LIVE
    grid.add_cameras(ON_THIS_CABLE, [camera_at(7, "lobby")])
    assert (grid.stage, grid.current.ip) == (Stage.LOGIN, "192.168.0.7")


def assert_lobby_stayed(grid):
    lobby = grid.cameras[0]
    assert (lobby.ip, lobby.state) == ("192.168.0.1", CameraState.OK)


def test_second_address_of_a_camera_is_not_a_move(grid, owners):
    owners["192.168.0.1"] = {"lobby"}
    grid.add_cameras(ON_THIS_CABLE, [camera_at(7, "lobby")])
    assert_lobby_stayed(grid)


def test_camera_has_not_moved_when_its_old_address_could_not_be_asked(grid, monkeypatch):
    monkeypatch.setattr(finder, "arp_owners", lambda ips, now: None)
    grid.add_cameras(ON_THIS_CABLE, [camera_at(7, "lobby")])
    assert_lobby_stayed(grid)


@pytest.mark.parametrize("newcomer_first", [True, False])
def test_newcomer_on_the_old_address_does_not_share_it(grid, newcomer_first):
    cameras = [camera_at(1, "newcomer"), camera_at(7, "lobby")]
    grid.add_cameras(ON_THIS_CABLE, cameras if newcomer_first else cameras[::-1])
    newcomer = next(camera for camera in grid.cameras if camera.mac == "newcomer")
    assert not newcomer.shares_address


@pytest.mark.parametrize("answer, searches", [({}, 1), ({"model": "P3343"}, 0)])
def test_camera_that_goes_quiet_is_looked_for_once(grid, monkeypatch, answer, searches):
    monkeypatch.setattr(facts_lookup, "camera_info", lambda *args: answer)
    camera = grid.cameras[0]
    camera.facts = {"model": "P3343"}
    grid.current, grid.stage = camera, Stage.LIVE
    grid.facts.fetch(camera, grid.cable, grid.video.process)
    assert len(queued(grid, grid.start_search)) == searches
