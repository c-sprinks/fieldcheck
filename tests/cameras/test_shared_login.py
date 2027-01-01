"""Which cameras get a login, and which never do."""

import json

import pytest

from fieldcheck.cameras import login_guard, video
from fieldcheck.cameras.camera import CameraState
from fieldcheck.cameras.status import Stage, page_status

from .samples import NOT_SENT, ON_THIS_CABLE, REFUSED, WORKS, found, queued


@pytest.fixture
def tried(monkeypatch):
    """The logins that were sent, as (address, allowed to send it readable). They all work."""
    tried = []

    def try_login(ip, *args, clear_text):
        tried.append((ip, clear_text))
        return WORKS

    monkeypatch.setattr(login_guard, "try_login", try_login)
    return tried


@pytest.fixture
def login_form(worker, tried):
    """Three cameras on the page, the first one's login form open."""
    worker.add_cameras(ON_THIS_CABLE, [found(1), found(2), found(3)])
    worker.current, worker.stage = worker.cameras[0], Stage.LOGIN
    return worker


def waiting(worker):
    """The cameras that wait for their one try with the shared login."""
    return [camera.ip for camera, _, _ in queued(worker, worker.try_shared_login)]


def share_login(worker):
    worker.log_in(worker.current.id, "u", "p", on_every_camera=True)


def test_shared_login_goes_to_the_cameras_on_the_page(login_form):
    share_login(login_form)
    assert waiting(login_form) == ["192.168.0.2", "192.168.0.3"]


def test_shared_login_never_goes_to_a_later_arrival(login_form):
    share_login(login_form)
    login_form.add_cameras(ON_THIS_CABLE, [found(9)])
    assert "192.168.0.9" not in waiting(login_form)


def test_forgotten_login_is_not_sent_again(login_form):
    share_login(login_form)
    login_form.current = login_form.cameras[0]
    login_form.forget_login()
    login_form.add_cameras(ON_THIS_CABLE, [])
    assert waiting(login_form) == ["192.168.0.2", "192.168.0.3"]


def test_shared_login_is_never_sent_readable(login_form, tried):
    login_form.try_shared_login(login_form.cameras[1], "u", "p")
    assert tried == [("192.168.0.2", False)]


def test_password_goes_unencrypted_only_after_a_yes(login_form, monkeypatch):
    allowed = []

    def basic_only(*args, clear_text):
        allowed.append(clear_text)
        return WORKS if clear_text else NOT_SENT

    monkeypatch.setattr(login_guard, "try_login", basic_only)
    camera = login_form.current
    login_form.log_in(camera.id, "u", "p")
    assert login_form.stage == Stage.LOGIN
    assert page_status(login_form)["clear_text_only"] is True
    login_form.log_in(camera.id, "u", "p", clear_text=True)
    assert allowed == [False, True]
    assert camera.state == CameraState.OK


def test_refused_password_keeps_the_box_for_sending_it_readable(login_form, monkeypatch):
    """After a typo the right password has to go the same way, so the page still has to offer it."""
    answers = [NOT_SENT, REFUSED]
    monkeypatch.setattr(login_guard, "try_login", lambda *args, **options: answers.pop(0))
    camera = login_form.current
    login_form.log_in(camera.id, "u", "typo")
    login_form.log_in(camera.id, "u", "typo", clear_text=True)
    assert camera.state == CameraState.REFUSED
    assert page_status(login_form)["clear_text_only"] is True


def test_camera_that_needs_a_readable_password_can_still_be_opened(login_form, monkeypatch):
    monkeypatch.setattr(login_guard, "try_login", lambda *args, **options: NOT_SENT)
    camera = login_form.cameras[1]
    assert login_form.guard.try_on(camera, "u", "p", clear_text=False) is False
    assert camera.state == CameraState.NEW
    assert login_form.guard.refused == set()


@pytest.fixture
def refusing(login_form, monkeypatch):
    """Every camera refuses. -> the addresses a login was sent to"""
    sent = []
    monkeypatch.setattr(login_guard, "try_login", lambda ip, *args, **options: sent.append(ip) or REFUSED)
    return sent


def test_refused_login_is_not_sent_to_that_camera_again(login_form, refusing):
    camera = login_form.cameras[0]
    for _ in range(2):
        assert login_form.guard.try_on(camera, "u", "p") is False
    assert refusing == ["192.168.0.1"]
    assert "It wasn't sent again" in camera.note


def test_refused_login_is_remembered_when_another_one_was_tried_since(login_form, refusing):
    camera = login_form.current
    for password in ("p", "other", "p"):
        login_form.log_in(camera.id, "u", password)
        login_form.forget_login()
    assert refusing == ["192.168.0.1"] * 2


def test_another_camera_still_gets_a_login_that_one_refused(login_form, refusing):
    for camera in login_form.cameras[:2]:
        login_form.guard.try_on(camera, "u", "p")
    assert refusing == ["192.168.0.1", "192.168.0.2"]


def test_video_tool_gets_the_login_only_through_its_environment(monkeypatch, tmp_path):
    started = {}

    class StoppedAtOnce:
        def __init__(self, command, env, **options):
            started.update(command=command, env=env)

        def poll(self):
            return 1

    monkeypatch.setattr(video, "RUN", str(tmp_path))
    monkeypatch.setattr(video.subprocess, "Popen", StoppedAtOnce)
    assert video.Video().start("rtsp://192.168.0.1/live?a=1", "u", "p@ss/word") is False
    config = (tmp_path / f"go2rtc-{video.GO_PORT}.json").read_text()
    assert started["env"]["CAM"] == "u:p%40ss%2Fword@192.168.0.1"
    assert json.loads(config)["streams"] == {"cam": "rtsp://${CAM}/live?a=1#media=video#backchannel=0"}
    assert "ss%2Fword" not in config + " ".join(started["command"])
