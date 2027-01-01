"""Putting back what was on a card before it was copied onto or wiped."""

import os

import pytest

from fieldcheck.cards import records
from fieldcheck.cards.copy_mifare import Blank
from fieldcheck.cards.copying import Source

from .fakes import RecordingApp, in_turn, save_undo, saved_reads, undo_file
from .samples import BLANK, BLANK_SERIAL, ORIGINAL_SERIAL, T5577_ANSWERS, prox

PAGE_0, MAKER, OTHER_MAKER = b"\1" * 32, b"\2" * 16, b"\3" * 16
BACKUP = PAGE_0 + MAKER
BACK = "Back to how it was"
IT_IS_THE_ONE = 1  # the second answer to "is this the right card?"

COPIED = {"old": "123-1", "new": "123-7", "old_key": "hid1", "new_key": "hid7"}
COPIED_OVER_NOTHING = {"old": "no number", "new": "123-7", "old_key": "", "new_key": "hid7"}
WIPED = {"old": "123-7", "new": "empty (blank T5577)", "old_key": "hid7", "new_key": ""}


def undo(record, *reads, picks=(), dumps=(None,), answers=T5577_ANSWERS):
    """Undo a T5577 copy or wipe. reads = what the coil shows, dumps = what the card's blocks read as."""
    app = RecordingApp({"lf t55xx detect": answers}, picks=picks, dumps=dumps)
    app.on_coil = in_turn(*reads)
    app.undo(save_undo(BACKUP, **record))
    return app


def wrote(app):
    return bool(app.pm3.sent("restore"))


def test_copied_card_gets_its_old_number_back():
    app = undo(COPIED, prox(7), prox(1))
    assert wrote(app) and app.headlines() == [BACK]
    assert not undo_file().exists()


def test_record_without_card_keys_still_works():
    app = undo({"old": "123-1", "new": "123-7"}, prox(7), prox(1))
    assert wrote(app) and app.headlines() == [BACK]


@pytest.mark.parametrize("new_key, number", [("hid7", 555), ("hid-other", 7)], ids=["other number", "other data"])
def test_different_card_is_refused(new_key, number):
    app = undo(dict(COPIED, new_key=new_key), prox(number))
    assert not wrote(app)
    assert app.choices == ["Not the same card. Nothing changed"]


def test_unreadable_card_is_asked_about_and_not_written():
    app = undo(COPIED_OVER_NOTHING, None)
    assert app.choices == ["This card shows no number"]
    assert not wrote(app)


def test_card_that_had_no_number_is_back_when_it_matches_its_backup():
    app = undo(COPIED_OVER_NOTHING, prox(7), None, dumps=[BACKUP])
    assert app.headlines() == [BACK]
    assert not undo_file().exists()


def test_card_that_slid_off_is_not_called_back_to_how_it_was():
    app = undo(COPIED_OVER_NOTHING, prox(7), None, answers=in_turn(T5577_ANSWERS, ""))
    assert wrote(app) and app.headlines() == ["It did NOT go back"]
    assert undo_file().exists()


def test_undo_of_an_unread_number_compares_the_blocks_even_when_a_number_shows():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[BACKUP])
    app.on_coil = in_turn(prox(1))
    assert app.lf_restored(save_undo(BACKUP, old="no number", new="123-7")) == (True, prox(1))


def test_half_taken_copy_can_be_undone():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[BACKUP])
    app.source = lambda: Source("lf", prox(7), "lf hid clone")
    app.on_coil = in_turn(prox(1), prox(999))
    app.copy()
    assert app.headlines() == ["Copy did NOT take"]
    record = app.last_copy()
    assert record["half"] == "123-999"
    app.on_coil = in_turn(prox(999), prox(1))
    app.undo(record)
    assert wrote(app) and app.headlines()[-1] == BACK


def test_half_written_card_that_reads_something_else_is_asked_about():
    app = undo(dict(COPIED, half="123-999"), prox(555))
    assert app.choices == ["This card shows 123-555"]
    assert not wrote(app)


# An empty card can't say which one it is.
@pytest.mark.parametrize(
    "maker, question",
    [(MAKER, "Is this the card you wiped?"), (OTHER_MAKER, "Looks like ANOTHER card")],
    ids=["same maker data", "other maker data"],
)
def test_wiped_card_is_asked_about_and_not_written(maker, question):
    app = undo(WIPED, None, dumps=[bytes(32) + maker])
    assert app.choices == [question]
    assert not wrote(app) and undo_file().exists()


def test_wiped_card_goes_back_when_told_it_is_the_right_one():
    app = undo(WIPED, None, prox(7), picks=[IT_IS_THE_ONE], dumps=[bytes(32) + MAKER])
    assert wrote(app) and app.headlines() == [BACK]
    assert not undo_file().exists()


# Every wiped IC-UID has the same serial.
WIPED_IC_UID = "005678BB"


def undo_mifare(serial, picks=()):
    """Undo on an IC-UID that has this serial since the copy or wipe. Returns the app and the images it wrote."""
    app = RecordingApp(picks=picks)
    app.mf_blank = in_turn(Blank("1a", serial, "1k"))
    app.mf_read = saved_reads(BLANK)
    written = []
    app.mf_write = lambda job: written.append(job.img)
    app.mf_undo(save_undo(BLANK, mf="1a", size="1k", keys="", old=BLANK_SERIAL, new=serial))
    return app, written


def test_wiped_ic_uid_is_asked_about_and_not_written():
    app, written = undo_mifare(WIPED_IC_UID)
    assert app.choices == ["Is this the card you wiped?"]
    assert not written and undo_file().exists()


def test_wiped_ic_uid_goes_back_when_told_it_is_the_right_one():
    app, written = undo_mifare(WIPED_IC_UID, picks=[IT_IS_THE_ONE])
    assert app.choices == ["Is this the card you wiped?"]
    assert written == [BLANK] and not undo_file().exists()


def test_copied_ic_uid_goes_back_without_a_question():
    app, written = undo_mifare(ORIGINAL_SERIAL)
    assert not app.choices
    assert written == [BLANK] and not undo_file().exists()


# A later write without a backup must not leave the undo of an earlier card behind.
@pytest.fixture
def earlier_undo():
    return save_undo(BACKUP, old="123-9", new="123-7", old_key="hid9", new_key="hid7")


def copy_without_backup(declined=()):
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS})
    app.source = lambda: Source("lf", prox(7), "lf hid clone")
    app.on_coil = in_turn(None, None, prox(7))
    app.declined = declined
    app.copy()
    return app


def test_copy_without_a_backup_drops_the_undo_of_the_card_before(earlier_undo, blanks):
    app = copy_without_backup()
    assert app.pm3.sent("clone")
    assert app.last_copy() is None
    assert (blanks / "backup.bin").exists()


def test_cancelled_copy_keeps_the_undo_of_the_card_before(earlier_undo):
    app = copy_without_backup(declined=["Erase this card?"])
    assert not app.pm3.sent("clone")
    assert app.last_copy() == earlier_undo


@pytest.fixture
def umask():
    before = os.umask(0o002)
    yield
    os.umask(before)


def test_backups_are_for_the_owner_only(umask, blanks):
    blanks.chmod(0o775)
    records.keep_private()
    (blanks / "keys.bin").write_bytes(b"keys")
    assert blanks.stat().st_mode & 0o077 == 0
    assert (blanks / "keys.bin").stat().st_mode & 0o077 == 0


def test_backup_is_on_the_storage_before_the_undo_record(monkeypatch, blanks):
    for name in ("card.bin", "keys.bin"):
        (blanks / name).write_bytes(b"x")
    synced = []
    plain_fsync = os.fsync

    def fsync(handle):
        synced.append((os.path.basename(os.readlink(f"/proc/self/fd/{handle}")), undo_file().exists()))
        plain_fsync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    RecordingApp().remember(bin=str(blanks / "card.bin"), keys=str(blanks / "keys.bin"))
    assert synced == [("card.bin", False), ("keys.bin", False), ("last.json.tmp", False), ("blanks", True)]
