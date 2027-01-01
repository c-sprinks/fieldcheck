"""Copying straight from Read a card."""

import dataclasses

import pytest

from fieldcheck.cards.app import K_C
from fieldcheck.cards.chips import Chip
from fieldcheck.cards.commands import can_copy
from fieldcheck.cards.copying import Source
from fieldcheck.keys import K_ENTER

from .fakes import PressingApp, RecordingApp
from .samples import ORIGINAL_SERIAL, iclass_card, prox

HID = dataclasses.replace(prox(7), key="hid2006ec0c86")
MIFARE = Chip("MIFARE Classic 1K", [("Serial", ORIGINAL_SERIAL)], [], "14a" + ORIGINAL_SERIAL, "")
SEOS = Chip("Seos", [("Serial", "08112233")], [], "14a08112233", "")
LOCKED_ICLASS = dataclasses.replace(iclass_card("A" * 16, 7), good=False)


@pytest.fixture
def app(app):
    app.copied = []
    app.lf_copy = lambda card, command: app.copied.append(command)
    app.mf_copy = lambda card: app.copied.append("mf")
    app.source_once = lambda: Source("mf", MIFARE)
    return app


@pytest.mark.parametrize(
    "card, able",
    [(HID, True), (MIFARE, True), (iclass_card("A" * 16, 7), True), (SEOS, False), (LOCKED_ICLASS, False)],
    ids=["HID Prox", "MIFARE Classic", "iCLASS", "Seos", "locked iCLASS"],
)
def test_only_cards_that_can_be_copied_offer_it(card, able):
    assert can_copy(card) is able


def test_prox_card_goes_straight_to_the_blank(app):
    app.copy_scanned([HID])
    assert app.copied == ["lf hid clone -r 2006ec0c86"]
    assert not app.questions and not app.choices


def test_mifare_card_is_read_out_first(app):
    app.copy_scanned([MIFARE])
    assert app.waits == ["Reading the rest of the card"]
    assert app.copied == ["mf"]


@pytest.mark.parametrize("pick, copied", [(0, ["mf"]), (1, ["lf hid clone -r 2006ec0c86"]), (None, [])])
def test_card_with_two_chips_asks_which(app, pick, copied):
    app.picks = [pick]
    app.copy_scanned([MIFARE, HID])
    assert app.choices == ["Two chips. Copy which one?"]
    assert app.copied == copied


def test_c_copies_and_the_reading_goes_on_after_it():
    app = PressingApp()
    paused = []
    app.copy_scanned = lambda chips: paused.append(app.sc.pause)
    app.sc.card, app.sc.path, app.sc.pause = [HID], "", False
    app.card_key(K_C)
    assert paused == [True]
    assert app.sc.pause is False


def test_c_does_nothing_on_a_card_that_cannot_be_copied():
    app = RecordingApp()
    app.copy_scanned = lambda chips: pytest.fail("copied")
    app.sc.card, app.sc.path, app.sc.rescan = [SEOS], "", False
    app.card_key(K_C)
    assert not app.sc.rescan


def test_enter_still_scans_again():
    app = RecordingApp()
    app.copy_scanned = lambda chips: pytest.fail("copied")
    app.sc.card, app.sc.path, app.sc.rescan = [HID], "", False
    app.card_key(K_ENTER)
    assert app.sc.rescan
