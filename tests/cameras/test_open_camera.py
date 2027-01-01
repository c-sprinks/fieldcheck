"""Opening a camera, and what happens when the cable, the camera or the video changes meanwhile."""

import pytest

from fieldcheck.cameras import cable, facts_lookup, finder, login_guard
from fieldcheck.cameras import worker as worker_module
from fieldcheck.cameras.camera import CameraState
from fieldcheck.cameras.status import Stage, page_status

from .samples import NOT_SENT, STILL, WORKS, found, queued

SHARED = "Another camera also uses 192.168.0.1. Unplug one of them."


@pytest.fixture(autouse=True)
def every_login_works(monkeypatch):
    monkeypatch.setattr(login_guard, "try_login", lambda *args, **options: WORKS)


def open_camera(worker, **known):
    worker.add_cameras(worker.cable, [found(1, name="AXIS P3343", **known)])
    worker.open(worker.cameras[0].id)


def log_in(worker):
    worker.log_in(worker.current.id, "u", "p")


def test_camera_opens_on_its_login_form(worker):
    open_camera(worker)
    assert (worker.stage, worker.current.ip) == (Stage.LOGIN, "192.168.0.1")


def test_working_login_starts_the_video(worker):
    open_camera(worker)
    log_in(worker)
    assert worker.stage == Stage.LIVE


def test_login_for_a_camera_that_is_no_longer_open_is_ignored(worker):
    open_camera(worker)
    worker.log_in(worker.current.id + 1, "u", "p")
    assert worker.stage == Stage.LOGIN


def test_new_axis_without_a_password_says_so(worker, monkeypatch):
    monkeypatch.setattr(worker_module, "axis_login", lambda url: "new, needs setup")
    open_camera(worker)
    assert worker.message.startswith("New, needs setup")


def test_camera_that_cannot_be_reached_says_why(worker, monkeypatch):
    monkeypatch.setattr(worker.way, "open", lambda ip, taken: "no way there")
    open_camera(worker)
    assert (worker.stage, worker.message) == (Stage.STUCK, "no way there")


@pytest.fixture
def shared_address(worker):
    """A camera that was found on one address with another one, and opened."""
    camera = found(1)
    camera.set_shares_address(True)
    worker.add_cameras(worker.cable, [camera])
    worker.open(camera.id)
    assert (worker.stage, worker.message) == (Stage.STUCK, SHARED)
    return camera


def test_camera_opens_once_the_other_one_on_its_address_is_gone(worker, owners, shared_address):
    owners["192.168.0.1"] = {"mac1"}
    worker.open(shared_address.id)
    assert (worker.stage, worker.message) == (Stage.LOGIN, "")


def test_camera_that_still_shares_its_address_stays_shut(worker, owners, shared_address):
    owners["192.168.0.1"] = {"mac1", "mac2"}
    worker.open(shared_address.id)
    assert (worker.stage, worker.message) == (Stage.STUCK, SHARED)


def test_shared_address_that_could_not_be_checked_stays_shut(worker, monkeypatch, shared_address):
    """Otherwise the login could go to the other camera."""
    monkeypatch.setattr(finder, "arp_owners", lambda ips, now: None)
    worker.open(shared_address.id)
    assert (worker.stage, worker.message) == (Stage.STUCK, SHARED)


def test_facts_are_asked_after_the_video_started(worker, monkeypatch):
    monkeypatch.setattr(facts_lookup, "camera_info", lambda *args: {"model": "P3343"})
    open_camera(worker)
    log_in(worker)
    [(camera,)] = queued(worker, worker.facts.ask)
    worker.facts.fetch(camera, worker.cable, worker.video.process)
    assert page_status(worker)["info"] == {"model": "P3343"}


def test_facts_of_a_camera_that_was_left_are_dropped(worker, monkeypatch):
    open_camera(worker)
    log_in(worker)
    camera = worker.current

    def leave_meanwhile(*args):
        worker.stage = Stage.GRID
        return {"model": "P3343"}

    monkeypatch.setattr(facts_lookup, "camera_info", leave_meanwhile)
    worker.facts.fetch(camera, worker.cable, worker.video.process)
    assert camera.facts is None


def test_unplugging_forgets_the_camera_and_its_login(worker, monkeypatch):
    open_camera(worker)
    log_in(worker)
    monkeypatch.setattr(cable, "link_state", lambda: (False, "NO LINK"))
    worker.check_cable()
    assert (worker.stage, worker.cameras, worker.current) == (Stage.NO_CABLE, [], None)


def test_login_that_was_not_sent_can_be_sent_after_a_tap_in_the_grid(worker, monkeypatch):
    """The note tells to tick the box at the login, so a tap has to lead there."""
    monkeypatch.setattr(login_guard, "try_login", lambda *args, **options: NOT_SENT)
    worker.add_cameras(worker.cable, [found(1), found(2)])
    camera = worker.cameras[1]
    worker.try_shared_login(camera, "u", "p")
    worker.open(camera.id)
    assert (worker.stage, worker.message) == (Stage.LOGIN, "only unencrypted")
    assert page_status(worker)["clear_text_only"] is True


@pytest.mark.parametrize("name", ["open", "log_in", "forget_login"])
def test_failed_order_is_shown_and_saved_without_what_was_typed(worker, monkeypatch, errors_file, name):
    open_camera(worker)
    typed = "hunter2"

    def fail(*_):
        raise ValueError(typed)

    fail.__name__ = name
    monkeypatch.setattr(worker, name, fail)
    worker.jobs.later(getattr(worker, name))
    worker.run_job(worker.jobs.next(timeout=1))
    assert (worker.stage, worker.message) == (Stage.LOGIN, "Something went wrong. Try again.")
    saved = errors_file.read_text()
    assert name in saved
    assert "ValueError" in saved
    assert typed not in saved


@pytest.fixture
def grid(worker):
    """Two cameras in the grid, the first one logged in."""
    worker.add_cameras(worker.cable, [found(1), found(2)])
    worker.guard.try_on(worker.cameras[0], "u", "p")
    worker.show(Stage.GRID)
    return worker


def test_page_gets_the_grid_as_plain_values(grid):
    first, second = page_status(grid)["cams"]
    assert first == {"id": 1, "name": "cam1", "ip": "192.168.0.1", "state": "ok", "note": "", "still": True}
    assert (second["state"], second["still"]) == ("new", False)
    assert grid.cameras[0].state == CameraState.OK


def test_picture_for_the_grid(grid, monkeypatch):
    monkeypatch.setattr(worker_module, "fetch", lambda url, login, raw: (200, b"\xff\xd8jpeg", {}))
    assert grid.still_picture(grid.cameras[0].id) == b"\xff\xd8jpeg"


def test_answer_that_is_no_picture_is_not_passed_on(grid, monkeypatch):
    monkeypatch.setattr(worker_module, "fetch", lambda url, login, raw: (200, b"<html>", {}))
    assert grid.still_picture(grid.cameras[0].id) is None


def test_camera_that_refuses_a_picture_is_not_asked_again(grid, monkeypatch):
    asked = []
    monkeypatch.setattr(worker_module, "fetch", lambda url, login, raw: asked.append(url) or (401, b"", {}))
    for _ in range(2):
        assert grid.still_picture(grid.cameras[0].id) is None
    assert asked == [STILL]
