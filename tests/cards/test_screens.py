"""What the 320 x 170 screen shows: everything has to fit, and nothing may be hidden."""

import dataclasses
import time
from types import SimpleNamespace

import pytest

from fieldcheck import keys
from fieldcheck.cards import copying
from fieldcheck.cards.copy_lf import EMPTY
from fieldcheck.cards.screens import WRAP_OVER, CardUI
from fieldcheck.keys import K_ENTER, K_ESC, Z_DOWN, Z_LEFT, Z_RIGHT
from fieldcheck.screen import OK, SEP, W

from .fakes import DrawingApp, FakeScanner, FakeScreen, PressingApp, RecordingApp, in_turn
from .questions import choices, yes_no_questions
from .samples import prox

QUESTIONS, CHOICES = list(yes_no_questions()), list(choices())
BUTTON_WIDTH, ROW_START, MARGIN = 128, 18, 4
SEVERAL_LINES = [(None, f"line {number}") for number in range(9)]


def width(font, text):
    return font.getlength(text)


@pytest.fixture
def screen():
    return FakeScreen()


def test_the_questions_are_found_in_the_source():
    assert len(QUESTIONS) >= 22
    assert len(CHOICES) >= 8


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda question: question.where)
def test_question_has_both_answers_and_they_fit_the_buttons(question, screen):
    headline = question.headline or "x"
    app = PressingApp()
    app.wait_enter("Title", headline, [(None, "a line")], question.yes, question.no)
    no, yes = app.shown[0].answers
    assert question.yes in yes and question.no in no
    assert max(width(screen.fb[10], no), width(screen.fb[10], yes)) <= BUTTON_WIDTH
    assert (no.startswith("NO") and yes.startswith("YES")) is headline.endswith("?")


@pytest.mark.parametrize("key, answer", [(Z_RIGHT, True), (K_ENTER, True), (Z_LEFT, False), (K_ESC, False)])
def test_right_is_yes_and_left_is_no(key, answer):
    assert PressingApp(key).wait_enter("Title", "Erase this card?", []) is answer


def test_long_text_above_the_buttons_scrolls_to_its_end():
    app = PressingApp(*[Z_DOWN] * 4)
    app.wait_enter("Title", "Headline", SEVERAL_LINES)
    assert max(shown.top for shown in app.shown) == len(SEVERAL_LINES) - 6
    assert app.shown[-1].right == "\u25b2\u25bc for more"


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda question: question.where)
def test_lines_of_a_question_fit(question, screen):
    assert [text for text in question.lines if ROW_START + width(screen.f[11], text) > W - MARGIN] == []


@pytest.mark.parametrize("choice", CHOICES, ids=lambda choice: choice.where)
def test_choices_fit(choice, screen):
    assert [name for name in choice.names if 12 + width(screen.fb[13], f"1  {name}") > W - 8] == []
    assert width(screen.fb[13], choice.title or "") <= W - 60


def test_longest_line_that_is_not_broken_up_fits(screen):
    [(_, row)] = CardUI(screen).wrapped([(None, "x" * WRAP_OVER)])
    assert ROW_START + width(screen.f[11], row) <= W - MARGIN


def test_longer_line_is_broken_up_without_losing_a_word(screen):
    text = "no messages for 120 s: panel off, or a wire came off somewhere between the reader and the panel"
    rows = CardUI(screen).wrapped([(OK, text)])
    assert [status for status, _ in rows] == [OK, None, None]
    assert max(ROW_START + width(screen.f[11], row) for _, row in rows) <= W - MARGIN
    assert " ".join(" ".join(row for _, row in rows).split()) == text


def test_command_that_takes_long_says_so_and_it_fits(monkeypatch):
    app = PressingApp()
    hints = []
    busy = app.busy
    monkeypatch.setattr(app, "busy", lambda text, hint, buttons: hints.append(hint) or busy(text, hint, buttons))
    monkeypatch.setattr(copying, "time", SimpleNamespace(monotonic=in_turn(0, 9999)))
    app.live("hf mf dump", "Done!", "Reading the whole card")
    assert hints == ["9999 s, still working. Don't move the card"]


@pytest.mark.parametrize("other_card", [True, False])
def test_question_about_a_wiped_card_fits(screen, other_card):
    app = RecordingApp()
    app.other_maker_data = lambda record: other_card
    app.ask_right_card({"old": "123-7", "new": EMPTY, "wiped": True}, None)
    assert width(screen.fb[13], app.choices[0]) <= W - 16


def test_buttons_under_a_card_fit(screen, monkeypatch):
    ui = CardUI(screen)
    ends = []
    monkeypatch.setattr(ui, "button", lambda d, x, y, width, *_, **__: ends.append(x + width))
    lines = [(None, str(number)) for number in range(9)]
    sc = FakeScanner()
    sc.card, sc.path, sc.state, sc.count, sc.when = (
        [dataclasses.replace(prox(7), key="hid2006ec0c86", lines=lines)],
        "",
        "on it",
        1,
        "",
    )
    ui.card(sc, 0)
    assert len(ends) == 6
    assert max(ends) <= W - MARGIN + 0.01


def test_line_between_two_parts_fits(screen):
    assert ROW_START + width(screen.f[11], SEP) <= W - MARGIN


def test_result_says_when_it_was_not_saved():
    app = PressingApp(K_ENTER)
    app.save = lambda *_: ""
    app.result("Copy a card", "copy", OK, "Copy is good", [])
    assert [shown.right for shown in app.shown] == ["NOT SAVED"]


def test_holding_an_arrow_scrolls_a_result(monkeypatch, replace):
    """Down is pressed and held for 1.4 s: one step at once, and after 0.4 s one every 0.08 s."""
    now, held_until = [1000.0], 1001.4
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(keys, "REPEAT", {"on": False, "at": 0.0})
    monkeypatch.setitem(keys.KEY_DOWN, Z_DOWN, now[0])
    presses = [[Z_DOWN]]

    def read_keys(fds, timeout=0.2):
        if presses:
            return presses.pop()
        now[0] += timeout
        if now[0] < held_until:
            return []
        keys.KEY_DOWN.pop(Z_DOWN, None)
        return [K_ESC]

    monkeypatch.setattr(keys, "read_keys", read_keys)
    app = DrawingApp()
    app.drop_keys = lambda: None
    app.save = lambda *_: "saved.txt"
    app.result("Title", "name", OK, "Headline", [(None, str(number)) for number in range(40)])
    assert 12 <= app.shown[-1].top <= 14


def test_trying_again_shows_that_it_is_working(monkeypatch):
    """A check for a card takes seconds, and the menu left on the screen looks like a dead button."""
    app = PressingApp(K_ENTER)
    waits = []
    monkeypatch.setattr(app, "busy", lambda text, *_: waits.append(text))
    monkeypatch.setattr(app.pm3, "run", lambda command, timeout=12: waits.append(command) or "")
    app.mf_blank()
    pressed = waits.index("Trying again")
    assert waits[:pressed] == ["hf 14a info"] * 6
    assert waits[pressed + 1] == "hf 14a info"
