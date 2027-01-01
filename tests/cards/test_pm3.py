"""Talking to the proxmark3 program, with a pretend one that runs as a real process."""

import threading
import time

import pytest

from fieldcheck.cards.app import App
from fieldcheck.cards.pm3 import PM3

from .fakes import RecordingApp


class ClientApp(RecordingApp):
    """RecordingApp on a proxmark3 process instead of a FakeProxmark."""

    live = App.live

    def __init__(self, **options):
        super().__init__(**options)
        self.pm3 = PM3()


@pytest.fixture
def app(client):
    app = ClientApp()
    yield app
    app.pm3.close()


def test_command_past_its_time_limit_is_left_to_finish(app, client):
    printed = app.live("hf mf dump 7", r"Done!", "Reading", limit=0.5)
    assert "Done!" in printed
    assert not client.happened("disturbed")
    assert app.pm3.run("rem") is not None


def test_command_ends_right_after_its_last_line(app):
    started = time.monotonic()
    assert "Done!" in app.live("hf mf dump 2", r"Done!", "Reading", limit=60, still=60)
    assert time.monotonic() - started < 30


def test_pulled_proxmark_ends_a_command(app, client):
    threading.Timer(0.8, client.port.unlink).start()
    started = time.monotonic()
    assert app.live("hf mf dump 300", r"Done!", "Reading", limit=0.5) is None
    assert time.monotonic() - started < 30


def test_pulled_proxmark_is_gone_even_though_its_program_still_runs(app, client):
    assert app.pm3.run("rem") is not None
    client.port.unlink()
    assert app.pm3.feed(0.01) is None


def test_common_passwords_are_really_tried(app):
    app.detect = lambda pwd="": "locked"
    app.picks = [2]
    assert app.unlock() == "51243648"


def test_missing_program_is_named(app, monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert app.pm3.run("rem") is None
    app.no_reader()
    assert app.notices == ["The proxmark3 program isn't installed"]


def test_search_of_an_empty_coil_ends_without_a_new_client(app):
    app.pm3.run("rem")
    client = app.pm3.p
    started = time.monotonic()
    assert "Couldn't identify a chipset" in app.pm3.run("lf search", timeout=60)
    assert time.monotonic() - started < 15
    assert app.pm3.run("rem") is not None
    assert app.pm3.p is client
