"""Act like a badge and Watch a scan: commands that run until they are stopped."""

import dataclasses
import os
import signal
import time
from pathlib import Path

import pytest

from fieldcheck.cards.app import App, Leave
from fieldcheck.cards.pm3 import PM3
from fieldcheck.keys import K_NUM

from .fakes import RecordingApp, in_turn
from .samples import iclass_card, prox

WATCH_TILE = next(code for code, number in K_NUM.items() if number == 4)
ICLASS = 1
SCAN_THE_BADGE, TYPE_A_NUMBER = 0, 1  # with no earlier card in the list


def test_button_on_the_proxmark_is_reported_as_stopped_sending():
    app = RecordingApp(lines=[["[=] Press pm3 button to abort simulation"], ["[=] Done!"]])
    app.ui.choose = in_turn(TYPE_A_NUMBER)
    app.ui.ask_text = in_turn("123 4567")
    app.keys = in_turn([])
    app.declined = ["It stopped sending"]
    app.act_like()
    assert [question.headline for question in app.questions] == ["It stopped sending"]
    assert app.shown[-1].headline == "123-4567"


@pytest.fixture
def badge_app():
    app = RecordingApp()
    app.ui.choose = in_turn(SCAN_THE_BADGE)
    return app


def test_scanned_badge_is_the_one_that_gets_sent(badge_app):
    badge_app.on_coil = in_turn(None, dataclasses.replace(prox(7), key="hid2006ec0c86"))
    badge_app.picks = [0]
    assert badge_app.badge_to_send() == ("lf hid sim -r 2006ec0c86", "123-7", "HID Prox")
    assert badge_app.choices == ["No 125 kHz badge read"]
    assert "Take the badge OFF the coil." in badge_app.question("123-7")


def test_badge_of_the_other_kind_is_named(badge_app):
    badge_app.on_coil = in_turn(None)
    badge_app.sc.sees = [iclass_card("A" * 16, 7)]
    assert badge_app.badge_to_send() is None
    assert badge_app.choices == ["That's 13.56 MHz, can't send it"]


def test_leaving_an_iclass_watch_waits_for_the_button_on_the_proxmark():
    app = RecordingApp(picks=[ICLASS], lines=[[], [], [], ["[=] Hint: Try `hf iclass list`"]])
    held_escape = [Leave]

    def keys(wait=0.25, hold=False):
        if held_escape:
            raise held_escape.pop()
        return []

    app.keys = keys
    with pytest.raises(Leave):
        app.watch()
    assert app.pm3.lines == []
    assert app.shown[-1].headline == "Press the Proxmark's button first"


class MainApp(RecordingApp):
    """Runs the real main loop. `press` = what the keypad gives."""

    live = App.live

    def __init__(self, press, **options):
        super().__init__(**options)
        self.pm3 = PM3()
        self.press = press

    def menu(self, sel):
        pass

    def free(self):
        pass

    def keys(self, wait=0.25, hold=False):
        return self.press()


def is_running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0] != "Z"
    except OSError:
        return False


def wait_for_text(path):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if path.exists() and path.read_text():
            return path.read_text()
        time.sleep(0.05)
    raise AssertionError(f"{path.name} never came")


def test_closing_during_an_iclass_sniff_leaves_the_client_running(client):
    def presses():
        yield [WATCH_TILE]
        wait_for_text(client.folder / "sniffing")
        app.closing = True
        raise Leave

    app = MainApp(presses().__next__, picks=[ICLASS])
    assert app.main() == 0
    pid = int(wait_for_text(client.folder / "sniffing"))
    try:
        assert is_running(pid)
    finally:
        os.kill(pid, signal.SIGKILL)
        app.pm3.p.wait()


def test_leaving_from_anywhere_else_closes_the_client(client):
    def leave():
        raise Leave

    app = MainApp(leave)
    app.pm3.run("rem")
    process = app.pm3.p
    assert app.main() == 0
    assert process.poll() is not None
