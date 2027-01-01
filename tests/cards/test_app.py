"""Starting the app, its menu, and the keys that work on every screen."""

import pytest

from fieldcheck.cards.app import MENU, App, Leave
from fieldcheck.cards.scanner import Scanner
from fieldcheck.keys import K_ENTER, Z_LEFT
from fieldcheck.screen import WHITE

from .fakes import DrawingApp, FakeProxmark, FakeScreen


@pytest.fixture
def started_app(monkeypatch):
    """The app as `main` starts it, with its reader thread."""
    monkeypatch.setattr("fieldcheck.cards.app.Scanner", Scanner)
    app = App(FakeScreen(), [], FakeProxmark())
    yield app
    app.sc.stop = True
    app.sc.join(3)


def test_started_app_draws_its_menu_and_messages_under_the_title_cards(started_app, monkeypatch, keypad):
    titles = []
    frame = started_app.ui.frame

    def record_title(title, *rest):
        titles.append(title)
        return frame(title, *rest)

    monkeypatch.setattr(started_app.ui, "frame", record_title)
    started_app.menu(0)
    keypad([K_ENTER])
    started_app.ui.notice([], "Proxmark not answering")
    assert titles == ["Cards", "Cards"]
    assert started_app.scr.picture is not None


@pytest.mark.parametrize("tile", range(len(MENU)))
def test_only_the_picked_tile_has_a_white_edge(tile):
    app = DrawingApp()
    app.menu(tile)
    top_edges = [(55 + i % 3 * 105, 26 + i // 3 * 64) for i in range(len(MENU))]
    assert [i for i, edge in enumerate(top_edges) if app.scr.picture.getpixel(edge) == WHITE] == [tile]


def test_started_app_leaves_the_proxmark_alone_until_a_tool_is_opened(started_app):
    assert started_app.sc.pause
    assert started_app.pm3 is started_app.sc.pm3
    assert started_app.pm3.commands == []


def test_key_pressed_while_busy_does_not_answer_the_next_question(keypad):
    keypad([K_ENTER], [], [], [Z_LEFT])
    assert DrawingApp().wait_enter("Wipe", "Erase this card?", [(None, "x")]) is False


def test_closing_leaves_at_the_next_look_at_the_keys(keypad):
    keypad([])
    app = DrawingApp()
    app.closing = True
    with pytest.raises(Leave):
        app.keys(0)
