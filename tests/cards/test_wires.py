"""Wiegand: bits off the D0 and D1 wires, and what they are worth."""

import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace

import pytest

from fieldcheck.cards import wires
from fieldcheck.cards.wires import D0, D1, Wiegand, key_press
from fieldcheck.keys import Z_LEFT
from fieldcheck.screen import OK, WARN

from .fakes import RecordingApp
from .samples import flip, prox, wiegand_26

SECOND = 1_000_000_000
BIT_GAP = SECOND // 1000
BADGE = wiegand_26(123, 4567)
UNKNOWN_FORMAT = "1" + "0110" * 13


def edges(bits, start):
    """(line, time in ns) for every bit of one read."""
    return [(D1 if bit == "1" else D0, start + i * BIT_GAP) for i, bit in enumerate(bits)]


def dorado_key(number):
    """An 8-bit key press: the first half is the second half flipped."""
    return f"{number ^ 15:04b}{number:04b}"


def rosslare_key(number):
    """A 6-bit key press: 4 bits with a parity bit at each end."""
    bits = f"{number:04b}"
    return f"{bits[:2].count('1') % 2}{bits}{1 - bits[2:].count('1') % 2}"


def test_two_reads_waiting_in_the_queue_stay_two_reads():
    wiegand = Wiegand()
    for line, when in edges("10" * 13, SECOND) + edges("0101", 2 * SECOND):
        wiegand.edge(line, when)
    long_after = 1000 * SECOND
    assert [bits for bits, _ in iter(lambda: wiegand.done(long_after), None)] == ["10" * 13, "0101"]


@pytest.mark.parametrize("number, key", [(1, "1"), (5, "5"), (9, "9"), (0, "?"), (11, "?")])
def test_6_bit_key_press(number, key):
    assert key_press(rosslare_key(number)) == key


def test_6_bit_key_press_with_wrong_parity_is_no_key():
    assert key_press(flip(rosslare_key(5), 5)) is None


@pytest.mark.parametrize("bits", ["0101", dorado_key(5)])
def test_4_and_8_bit_key_press(bits):
    assert key_press(bits) == "5"


# The card formats come from the proxmark3 program.
@pytest.fixture
def wired(client):
    return RecordingApp()


def test_26_bit_read_gives_the_number(wired):
    card = wired.bits_chip(BADGE)
    assert card.good and card.big == [("Facility", "123"), ("Card", "4567")]


def test_26_bit_read_with_a_flipped_bit_is_broken(wired):
    assert wired.bits_chip(flip(BADGE, 5)).broken


def test_format_without_parity_is_not_called_broken_or_sure(wired):
    card = wired.bits_chip(f"{0xDEADBEEF:032b}")
    assert card.good
    assert not card.broken and not card.sure


def test_read_in_an_unknown_format_shows_its_bits(wired):
    card = wired.bits_chip(UNKNOWN_FORMAT)
    assert not card.broken
    assert "".join(text for _, text in card.lines[2:]) == UNKNOWN_FORMAT


def test_same_unknown_bits_twice_means_the_wires_are_clean(wired):
    first, second = wired.bits_chip(UNKNOWN_FORMAT), wired.bits_chip(UNKNOWN_FORMAT)
    assert first.note[0] == WARN
    assert second.note == (OK, "same bits twice: the wires are clean")


def test_bits_from_osdp_are_never_called_broken(wired):
    assert not wired.bits_chip(flip(BADGE, 5), wire=False).broken


def test_read_is_compared_with_a_card_already_cleared_from_the_screen(wired):
    wired.sc.last_card = [prox(4567)]
    assert wired.against_card(wired.bits_chip(BADGE)) == (OK, "same as the card: 123-4567")


class Wires:
    """Stands in for a gpiod request: edges that are waiting, handed over 64 at a time, and the level of each wire."""

    def __init__(self, waiting, levels):
        self.waiting, self.levels = waiting, levels

    def wait_edge_events(self, timeout=None):
        return bool(self.waiting)

    def read_edge_events(self):
        now, self.waiting = self.waiting[:64], self.waiting[64:]
        return [SimpleNamespace(line_offset=line, timestamp_ns=when) for line, when in now]

    def get_values(self, lines):
        return [SimpleNamespace(value=level) for level in self.levels]

    def release(self):
        pass


@pytest.fixture
def listen(wired, monkeypatch, replace):
    """listen(reads, levels): the reads came in one second apart before the first look. Returns the last screen."""

    def listen(reads, levels=(1, 1)):
        start = time.clock_gettime_ns(time.CLOCK_MONOTONIC) - 20 * SECOND
        waiting = [edge for i, bits in enumerate(reads) for edge in edges(bits, start + i * SECOND)]
        gpiod, line = ModuleType("gpiod"), ModuleType("gpiod.line")
        gpiod.request_lines = lambda *_, **__: Wires(waiting, levels)
        gpiod.LineSettings = lambda **_: None
        line.Bias = SimpleNamespace(PULL_DOWN=0)
        line.Direction = SimpleNamespace(INPUT=0)
        line.Edge = SimpleNamespace(FALLING=0)
        monkeypatch.setitem(sys.modules, "gpiod", gpiod)
        monkeypatch.setitem(sys.modules, "gpiod.line", line)
        replace("grove_5v", lambda on: True)
        replace("serial_pins", lambda: True)
        wired.keys = lambda *_: [Z_LEFT] if len(wired.shown) > 3 else []
        wired.wiegand()
        return wired.shown[-1]

    return listen


def test_pin_and_badge_waiting_together_come_through_whole(listen):
    pin = [dorado_key(number) for number in (1, 2, 3, 4, 5, 6)]
    assert sum(len(bits) for bits in [*pin, BADGE]) > 64
    screen = listen([*pin, BADGE])
    assert screen.headline == "123-4567"
    assert "keypad: 123456" in screen.lines
    assert not [text for text in screen.lines if "noise" in text]


def test_noise_and_keys_stay_on_the_screen_while_a_wire_is_low(listen):
    text = " | ".join(listen([dorado_key(5), "101"], levels=(0, 1)).lines)
    assert "keypad: 5" in text
    assert "noise: 1 blips" in text
    assert "near 5 V" in text


def test_pins_are_switched_without_sudo(monkeypatch):
    commands = []

    def run(command, **_):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert wires.serial_pins()
    assert commands[0][0] == "pinctrl"
