"""A card of the wrong kind is named, instead of saying that there is no card."""

import json

import pytest

from fieldcheck.cards.chips import NAMELESS, Chip
from fieldcheck.cards.commands import quick_for
from fieldcheck.cards.copy_mifare import Blank
from fieldcheck.cards.scanner import Scanner
from fieldcheck.screen import W

from .fakes import DrawingApp, RecordingApp, in_turn, save_undo, saved_reads, undo_file
from .samples import BLANK, BLANK_SERIAL, ORIGINAL_SERIAL, T5577_ANSWERS, iclass_image, prox

MIFARE = Chip("MIFARE Classic 1K", [("Serial", ORIGINAL_SERIAL)], [], "14a" + ORIGINAL_SERIAL, "")
ICLASS = Chip("iCLASS legacy", [], [], "ic" + "B" * 16, "")
EMPTY_T5577 = Scanner.t5577_no_number("[=]  Chip type......... T55x7\n[=]  Block0............ 000880E0\n")
TRY_AGAIN = 0


def lying_there(app, **cards):
    """cards = {kind Scanner.look() is asked for: the card it finds}. Returns the kinds that were asked for."""
    asked = []

    def look(only, *_, **__):
        asked.extend(only)
        return [cards[kind] for kind in only if kind in cards]

    app.sc.look = look
    return asked


def undo_mifare(app):
    app.mf_undo(save_undo(BLANK, mf="1a", size="1k", keys="", old=BLANK_SERIAL, new=ORIGINAL_SERIAL))


def undo_iclass(app):
    app.iclass_undo(save_undo(iclass_image(), iclass=True, old="the blank", new="123-7", csn="B" * 16))


def undo_t5577(app):
    app.undo(save_undo(b"\1" * 48, old="123-1", new="123-7", old_key="hid1", new_key="hid7"))


@pytest.mark.parametrize(
    "undo, cards, title",
    [
        (undo_mifare, {"lf": prox(7)}, "Needs IC / MIFARE, found HID Prox"),
        (undo_mifare, {"lf": EMPTY_T5577}, "Needs IC / MIFARE, found T5577 rewritable card"),
        (undo_mifare, {"ic": ICLASS}, "Needs IC / MIFARE, found iCLASS legacy"),
        (undo_mifare, {}, "No card found"),
        (undo_iclass, {"14a": MIFARE}, "Needs iCLASS, found MIFARE"),
        (undo_iclass, {}, "No iCLASS card seen"),
        (undo_t5577, {"14a": MIFARE}, "Needs ID / 125 kHz, found MIFARE"),
        (undo_t5577, {}, "The card isn't answering"),
    ],
)
def test_undo_names_the_wrong_card_and_writes_nothing(undo, cards, title):
    app = RecordingApp()
    lying_there(app, **cards)
    undo(app)
    assert app.choices == [title]
    assert not any(app.pm3.sent(write) for write in ("cload", "restore", "wrbl"))
    assert undo_file().exists()


def test_blank_for_a_125_khz_copy_that_is_a_mifare_card_is_named():
    app = RecordingApp()
    lying_there(app, **{"14a": MIFARE})
    assert app.open_t5577("Checking the blank") is None
    assert app.choices == ["Needs ID / 125 kHz, found MIFARE"]


def test_other_antenna_is_only_asked_when_the_right_card_is_missing():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS})
    asked = lying_there(app, **{"14a": MIFARE})
    app.on_coil = in_turn(prox(7), prox(1))
    undo_t5577(app)
    assert not asked
    assert app.headlines() == ["Back to how it was"]


def test_undo_goes_on_once_the_right_card_is_there():
    app = RecordingApp({"lf t55xx detect": in_turn("", "", T5577_ANSWERS)}, picks=[TRY_AGAIN])
    lying_there(app, **{"14a": MIFARE})
    app.on_coil = in_turn(None, prox(7), prox(1))
    undo_t5577(app)
    assert app.headlines() == ["Back to how it was"]


@pytest.mark.parametrize("needs, kind, card", [("14a", "lf", prox(7)), ("ic", "14a", MIFARE), ("lf", "14a", MIFARE)])
def test_both_cards_fit_in_the_title(needs, kind, card):
    app = DrawingApp()
    lying_there(app, **{kind: card})
    assert app.scr.fb[13].getlength(app.wrong_card(needs)) <= W - 16


def test_record_is_finished_before_the_result_is_shown():
    """The result stays on the screen until a key is pressed, and the battery may go before that."""
    app = RecordingApp()
    app.mf_blank = in_turn(Blank("1a", ORIGINAL_SERIAL, "1k"))
    app.mf_read = saved_reads(BLANK)
    app.mf_write = lambda *_: None
    records = []
    app.result = lambda *_: records.append(json.loads(undo_file().read_text()))
    undo_mifare(app)
    assert "unfinished" not in records[0]


def test_empty_t5577_is_never_taken_for_the_type_of_the_next_card():
    """Its key has to start like that of every card without a number, or the reader would look for a numbered one."""
    assert EMPTY_T5577.key.startswith(NAMELESS)
    assert Scanner.kinds([EMPTY_T5577.key]) == {"lf"}
    assert quick_for([EMPTY_T5577.key]) is None
