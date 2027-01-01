"""The keypad: presses, holds and a keyboard that is pulled out."""

import os
import struct

import pytest

from fieldcheck import keys
from fieldcheck.ui import UI

F_KEY = keys.Z_UP  # the same key: up in a list, F when typing


@pytest.fixture
def moves_while_holding(keypad):
    """Hold the down arrow in a list for some seconds -> the moves it makes."""

    def hold(secs):
        keypad.hold(keys.Z_DOWN, secs)
        moves = []
        while keypad.busy:
            moves += keys.scroll_keys([keypad.fd], 0.5)
        return moves

    return hold


def test_tap_moves_one_row(moves_while_holding):
    assert moves_while_holding(0.2) == [keys.Z_DOWN]


def test_holding_keeps_scrolling(moves_while_holding):
    assert 15 <= len(moves_while_holding(2)) <= 25


def test_letting_go_stops_at_once(moves_while_holding, keypad):
    moves_while_holding(1)
    assert keys.KEY_DOWN == {}
    assert keys.scroll_keys([keypad.fd], 0.5) == []


@pytest.mark.parametrize("held, past_the_end, before_the_start", [(True, 9, 0), (False, 0, 9)])
def test_hold_stops_at_the_end_and_a_press_wraps(held, past_the_end, before_the_start):
    keys.REPEAT["on"] = held
    assert keys.step(9, 1, 10) == past_the_end
    assert keys.step(0, -1, 10) == before_the_start


def test_holding_a_letter_types_it_once(keypad, paper):
    keypad.hold(F_KEY, 2)
    keypad.tap(keys.K_ENTER)
    assert UI(paper).ask_text([keypad.fd], "Name this check") == "f"


def test_key_press_is_read():
    reader, writer = os.pipe()
    os.write(writer, struct.pack(keys.EV_FORMAT, 0, 0, keys.EV_KEY, 30, 1))
    assert keys.read_keys([reader], 0) == [30]
    os.close(reader)
    os.close(writer)


def test_unplugged_keyboard_is_dropped(monkeypatch):
    def unplugged(fd, size):
        raise OSError(19, "No such device")

    reader, writer = os.pipe()
    os.write(writer, b"x")
    monkeypatch.setattr(os, "read", unplugged)
    keys.KEY_DOWN[30] = 1.0
    keyboards = [reader]
    assert keys.read_keys(keyboards, 0) == []
    assert keyboards == [] and keys.KEY_DOWN == {}
    os.close(writer)
