"""The saved record of a card: one a day, with every scan in it."""

import dataclasses
import time
from itertools import pairwise
from pathlib import Path

import pytest

from fieldcheck.cards.app import K_S
from fieldcheck.cards.records import LOGS, log_scan, note_scan, split_log
from fieldcheck.keys import K_ESC
from fieldcheck.screen import SEP, WARN

from .fakes import RecordingApp, in_turn
from .samples import prox


def test_note_goes_on_the_scan_it_was_typed_for():
    path, _ = log_scan([prox(1)])
    log_scan([prox(1)])
    note_scan(path, "after panel reset", 1)
    first, second = split_log(path)[2]
    assert "after panel reset" in first and "after panel reset" not in second


@pytest.mark.parametrize("content", [b"\xff\xfe\x00", b""], ids=["not text", "empty"])
def test_damaged_file_does_not_stop_saving_or_listing(content):
    folder = Path(LOGS.folder)
    folder.mkdir()
    damaged = folder / time.strftime("%Y%m%d-000001-damaged.txt")
    damaged.write_bytes(content)
    path, _ = log_scan([prox(99)])
    assert Path(path).exists()
    assert path in [saved for saved, *_ in LOGS.list()]


def without_details(card):
    return dataclasses.replace(card, lines=[])


@pytest.mark.parametrize(
    "chips, headings",
    [
        ([prox(7)], ["— Details"]),
        ([prox(5), prox(6)], ["— Details", "— Also on this card"]),
        ([without_details(prox(5)), without_details(prox(6))], ["— Also on this card"]),
    ],
    ids=["one chip", "two chips", "two chips without details"],
)
def test_every_part_of_an_opened_record_has_one_line_above_it(chips, headings):
    path, _ = log_scan(chips)
    log_scan(chips)
    rows = [text for _, text in LOGS.read(path)]
    under_a_line = [below for text, below in pairwise(rows) if text == SEP]
    assert under_a_line == ["— 2 scans, newest first", *headings]


@pytest.mark.parametrize(
    "check, kind",
    [
        ("12-4567-hid-prox", "Cards"),
        ("0a1b2c3d-mifare-classic-1k", "Cards"),
        ("4567-copied-to-card", "Copies"),
        ("4567-put-back", "Copies"),
        ("card-wiped", "Copies"),
        ("undo-failed", "Copies"),
        ("same-number", "Compared"),
        ("can-t-tell-cards-apart", "Compared"),
        ("reader-signal", "Readers"),
        ("osdp-wires", "Readers"),
    ],
)
def test_kind_of_a_card_check(check, kind):
    assert LOGS.kind_of(f"/saved/20261226-140000-{check}.txt") == kind


@pytest.fixture
def full_card(replace):
    """Nothing can be written any more."""

    def write_log(*_):
        raise OSError("No space left on device")

    return lambda: replace("write_log", write_log)


def note_on_a_scan():
    app = RecordingApp()
    app.sc.path, app.sc.count = log_scan([prox(1)])
    app.sc.card = [prox(1)]
    app.ui.ask_text = in_turn("after panel reset")
    return app


def test_typed_note_that_could_not_be_saved_is_reported(full_card):
    app = note_on_a_scan()
    full_card()
    app.card_key(K_S)
    assert app.notices == ["Could not save the note"]


def test_typed_note_that_is_saved_needs_no_message():
    app = note_on_a_scan()
    app.card_key(K_S)
    assert not app.notices
    assert "after panel reset" in split_log(app.sc.path)[2][0]


def test_card_that_could_not_be_saved_is_reported_while_reading(app):
    app.sc.version = 0
    app.ui.ready = app.ui.card = lambda *_: 0

    def keys(**_):
        if app.sc.version:
            return [K_ESC]
        app.sc.card, app.sc.saved, app.sc.version = [prox(1)], False, 1
        return []

    app.keys = keys
    app.read_card()
    assert app.notices == ["Could not save this scan"]


def test_read_off_the_wires_that_could_not_be_saved_says_so(app, full_card):
    full_card()
    assert (WARN, "NOT SAVED") in app.heard(prox(1))
