"""The Zero's own screen in Cameras, drawn on a pretend one."""

from types import SimpleNamespace

import pytest

from fieldcheck import ui as shared_ui
from fieldcheck.cameras import app
from fieldcheck.cameras.camera import Camera
from fieldcheck.cameras.status import Stage
from fieldcheck.cameras.web import Door
from fieldcheck.screen import H, W, load_fonts


class PretendScreen:
    def __init__(self):
        load_fonts(self)
        self.shown = []

    def show(self, image):
        self.shown.append(image)


@pytest.fixture
def net():
    camera = Camera(name="AXIS P3343")
    worker = SimpleNamespace(stage=Stage.LIVE, cameras=[camera], current=camera, search=SimpleNamespace(silent_count=0))
    return SimpleNamespace(
        door=Door(),
        worker=worker,
        wifi="Home",
        addr={"wlan0": "192.168.1.20"},
        cable_short="no address given",
        cable_ok=True,
        problem="",
    )


@pytest.fixture
def titles(monkeypatch):
    """The title of every screen drawn."""
    titles = []
    draw_frame = shared_ui.UI.frame

    def frame(self, title, *args, **kwargs):
        titles.append(title)
        return draw_frame(self, title, *args, **kwargs)

    monkeypatch.setattr(shared_ui.UI, "frame", frame)
    return titles


def test_home_screen_opens(net):
    screen = PretendScreen()
    app.CamUI(screen).home(net)
    assert [image.size for image in screen.shown] == [(W, H)]


def test_notice_is_titled_cameras(monkeypatch, titles):
    monkeypatch.setattr(shared_ui, "read_keys", lambda keys, timeout: [1])
    app.CamUI(PretendScreen()).notice([], "No Wi-Fi is saved on the Zero yet.")
    assert titles == ["Cameras"]
