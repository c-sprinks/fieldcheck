"""A card write that is cut off, because the Proxmark or the battery went away halfway."""

import os

import pytest

from fieldcheck.cards import records
from fieldcheck.cards.copy_mifare import Blank, Keys
from fieldcheck.cards.copying import Source

from .fakes import RecordingApp, in_turn, save_undo, saved_reads, undo_file
from .samples import (
    BLANK,
    BLANK_SERIAL,
    ORIGINAL_SERIAL,
    T5577_ANSWERS,
    iclass_image,
    iclass_info,
    iclass_source,
    mifare_source,
    prox,
)

T5577_BACKUP = b"\1" * 48
CLONE = "lf hid clone"
COPIED = {"old": "123-1", "new": "123-7", "old_key": "hid1", "new_key": "hid7"}
CUT_OFF = dict(COPIED, unfinished=True)
MOVE_IT, IT_IS_THE_ONE = 0, 1
UNDO_IT, GO_ON = 0, 1
ICLASS_SERIAL = "B" * 16


def gone(command):
    """The Proxmark doesn't answer this command any more."""
    return None


def copy_onto_t5577(app, *reads):
    app.source = lambda: Source("lf", prox(7), CLONE)
    app.on_coil = in_turn(*reads)
    app.copy()
    return app


def undo_t5577(record, *reads, picks=(), answers=T5577_ANSWERS, **commands):
    app = RecordingApp({"lf t55xx detect": answers, **commands}, picks=picks, dumps=[T5577_BACKUP])
    app.on_coil = in_turn(*reads)
    app.undo(save_undo(T5577_BACKUP, **record))
    return app


def test_write_is_unfinished_until_it_was_read_back():
    seen = []
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[T5577_BACKUP])
    app.pm3.answers[CLONE] = lambda command: seen.append(app.last_copy()["unfinished"]) or ""
    copy_onto_t5577(app, prox(1), prox(7))
    assert seen == [True]
    assert "unfinished" not in app.last_copy()


def test_key_file_of_the_backup_is_on_the_storage_too(monkeypatch, blanks):
    for name in ("card.bin", "card-key.bin", "now-key.bin"):
        (blanks / name).write_bytes(b"x")
    synced = []
    monkeypatch.setattr(os, "fsync", lambda handle: synced.append(os.readlink(f"/proc/self/fd/{handle}")))
    RecordingApp().remember(bin=str(blanks / "card.bin"), keys=str(blanks / "now-key.bin"))
    assert str(blanks / "card-key.bin") in synced


def test_cut_off_writes_are_listed_with_the_copies():
    app = RecordingApp()
    path = app.save("Card write cut off", [(None, "x")])
    assert records.re.search(records.KINDS["Copies"], os.path.basename(path))


def test_copy_that_loses_the_proxmark_says_the_card_may_be_half_written():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS, CLONE: gone}, dumps=[T5577_BACKUP])
    copy_onto_t5577(app, prox(1))
    assert app.headlines() == ["Copy did NOT take"]
    assert "the card may be half written" in app.results[0].lines[1]
    assert app.last_copy()["unfinished"]


@pytest.mark.parametrize("answers", [T5577_ANSWERS, ""], ids=["mixed number", "card stopped answering"])
def test_half_written_t5577_goes_back_when_told_it_is_the_right_one(answers):
    app = undo_t5577(CUT_OFF, prox(999), prox(1), picks=[IT_IS_THE_ONE], answers=answers)
    assert app.pm3.sent("restore")
    assert app.headlines() == ["Back to how it was"]
    assert not undo_file().exists()


def test_half_written_t5577_is_not_written_without_an_answer():
    app = undo_t5577(CUT_OFF, prox(999))
    assert app.choices == ["This card shows 123-999"]
    assert not app.pm3.sent("restore")


def test_undo_that_is_cut_off_can_be_undone_again():
    app = undo_t5577(COPIED, prox(7), **{"lf t55xx restore": gone})
    assert app.headlines() == ["It did NOT go back"]
    assert app.last_copy()["unfinished"]


@pytest.mark.parametrize("tool", ["copy", "wipe"])
def test_undo_of_a_cut_off_write_is_offered_before_the_next_one(tool):
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, picks=[UNDO_IT])
    app.on_coil = in_turn(prox(7), prox(1))
    save_undo(T5577_BACKUP, **CUT_OFF)
    getattr(app, tool)()
    assert app.choices == ["The last write didn't finish"]
    assert app.headlines() == ["Back to how it was"]


def test_cancel_at_a_cut_off_write_keeps_its_undo():
    app = RecordingApp()
    record = save_undo(T5577_BACKUP, **CUT_OFF)
    app.source = lambda: pytest.fail("went on")
    app.copy()
    assert app.last_copy() == record


def test_next_copy_can_go_on_after_a_cut_off_write():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, picks=[GO_ON], dumps=[T5577_BACKUP])
    save_undo(T5577_BACKUP, **CUT_OFF)
    copy_onto_t5577(app, prox(5), prox(7))
    assert app.headlines() == ["Copy is good"]
    assert app.last_copy()["old"] == "123-5"


def test_mifare_copy_that_loses_the_proxmark_is_not_read_back(key_file):
    app = RecordingApp({"hf mf cload": gone, "rem": gone})
    app.mf_blank = in_turn(Blank("1a", BLANK_SERIAL, "1k"))
    app.mf_read = saved_reads(BLANK)
    app.mf_copy(mifare_source(key_file()))
    assert "the Proxmark stopped answering" in app.results[0].lines[0]
    assert app.last_copy()["unfinished"]


def undo_cuid(key_file, serial=ORIGINAL_SERIAL, picks=(), **record):
    app = RecordingApp(picks=picks)
    app.mf_blank = in_turn(Blank("cuid", serial, "1k"))
    app.mf_read = saved_reads(BLANK)
    app.mf_keys = lambda name, size="1k": Keys(key_file(name), 0)
    app.used = []
    app.mf_write = lambda job: app.used.append(os.path.basename(job.keys))
    app.mf_undo(save_undo(BLANK, mf="cuid", keys=key_file("now"), old=BLANK_SERIAL, new=ORIGINAL_SERIAL, **record))
    return app


def test_undo_of_a_half_written_cuid_looks_for_the_keys_it_has_now(key_file):
    assert undo_cuid(key_file, unfinished=True).used == ["again-key.bin"]


def test_undo_of_a_finished_cuid_uses_the_keys_of_the_copy(key_file):
    assert undo_cuid(key_file).used == ["now-key.bin"]


@pytest.mark.parametrize(
    "serial, picks, written",
    [("99999999", [IT_IS_THE_ONE], True), ("99999999", [], False), ("04112233445566", [IT_IS_THE_ONE], False)],
    ids=["right one", "no answer", "longer serial"],
)
def test_cuid_with_another_serial_after_a_cut_off_write(key_file, serial, picks, written):
    assert bool(undo_cuid(key_file, serial, picks, unfinished=True).used) is written


def iclass_app(info, picks=()):
    app = RecordingApp({"hf iclass info": info}, picks=picks)
    app.iclass_dump = saved_reads(iclass_image())
    return app


def test_iclass_copy_that_loses_the_proxmark_says_so():
    app = iclass_app(iclass_info(ICLASS_SERIAL))
    app.pm3.answers |= {"hf iclass restore": gone, "rem": gone}
    app.iclass_dump = saved_reads(iclass_image(), None)
    app.iclass_copy(iclass_source())
    assert app.results[-1].headline == "Copy did NOT take"
    assert "the card may be half written" in app.results[-1].lines[1]
    assert app.last_copy()["unfinished"]


def test_iclass_copy_that_never_writes_keeps_the_undo_of_the_card_before():
    app = iclass_app(in_turn(iclass_info(ICLASS_SERIAL), iclass_info(ICLASS_SERIAL), ""))
    earlier = save_undo(T5577_BACKUP, **COPIED)
    app.iclass_copy(iclass_source())
    assert app.choices == ["No iCLASS card seen"]
    assert not app.pm3.sent("restore")
    assert app.last_copy() == earlier


def test_iclass_undo_that_never_writes_is_not_called_cut_off():
    app = iclass_app(in_turn(iclass_info(ICLASS_SERIAL), ""))
    app.iclass_undo(save_undo(iclass_image(), iclass=True, old="the blank", new="123-7", csn=ICLASS_SERIAL))
    assert not app.pm3.sent("restore")
    assert "unfinished" not in app.last_copy()


def test_undo_record_exists_before_an_iclass_write():
    app = iclass_app(iclass_info(ICLASS_SERIAL))
    app.iclass_copy(iclass_source())
    assert app.pm3.sent("restore")
    assert not [command for command in app.pm3.without_undo if "restore" in command]


def test_missing_iclass_card_is_not_called_another_card():
    app = iclass_app(in_turn(iclass_info(ICLASS_SERIAL), ""))
    app.iclass_undo(save_undo(iclass_image(), iclass=True, old="the blank", new="123-7", csn=ICLASS_SERIAL))
    assert app.choices == ["No iCLASS card seen"]
    assert not app.pm3.sent("restore")
