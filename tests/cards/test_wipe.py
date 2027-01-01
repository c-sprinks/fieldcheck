"""Wiping a rewritable card."""

from fieldcheck.cards.copy_mifare import Blank

from .fakes import RecordingApp, in_turn, save_undo, saved_reads, undo_file
from .samples import (
    BLANK,
    BLANK_SERIAL,
    EMPTY_SECTORS,
    T5577_ANSWERS,
    WIPED_SERIAL_BLOCK,
    mifare_image,
    prox,
)

WIPED = WIPED_SERIAL_BLOCK + EMPTY_SECTORS
FULL_SECTORS = b"\5" * len(EMPTY_SECTORS)
WIPE_WORKED, WIPE_FAILED = "[+] Card wiped successfully", "[!!] Can't wipe card. error -1"


def wipe_ic_uid(answer, after):
    """Wipe an IC-UID that has data on it. after = what the card holds when it is read back."""
    app = RecordingApp({"hf mf cwipe": answer})
    app.mf_blank = in_turn(Blank("1a", BLANK_SERIAL, "1k"), Blank("1a", "00000000", "1k"))
    app.mf_read = saved_reads(BLANK[:16] + FULL_SECTORS, after)
    app.wipe_mf()
    return app


def test_ic_uid_wipe_that_stopped_halfway_is_not_called_blank():
    app = wipe_ic_uid(WIPE_FAILED, WIPED_SERIAL_BLOCK + FULL_SECTORS)
    assert app.headlines() == ["Wipe did NOT take"]


def test_ic_uid_wipe_that_worked_is_called_blank_and_can_be_undone():
    app = wipe_ic_uid(WIPE_WORKED, WIPED)
    assert app.headlines() == ["Blank now"]
    assert undo_file().exists()


def test_undo_record_exists_before_an_ic_uid_is_wiped():
    app = wipe_ic_uid(WIPE_WORKED, WIPED)
    assert app.pm3.sent("cwipe") and "hf mf cwipe" not in app.pm3.without_undo


def test_failed_wipe_of_a_blank_with_a_7_byte_serial_can_be_tried_again(blanks):
    serial = "04112233445566"
    full = mifare_image(serial)
    app = RecordingApp(picks=[0, 0, 0], dumps=[full])
    app.mf_blank = in_turn(Blank("1a", serial, "1k"))
    app.mf_read = saved_reads(full, full, WIPED)
    app.wipe_mf()
    assert app.headlines() == ["Wipe did NOT take", "Blank now"]
    assert not app.notices
    assert f'"old": "{serial}"' in undo_file().read_text()


def test_undo_record_exists_before_a_t5577_is_wiped():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[b"\1" * 48])
    app.on_coil = in_turn(prox(1), None)
    app.wipe_lf()
    assert app.headlines() == ["Blank now"]
    assert app.pm3.sent("wipe") and "lf t55xx wipe" not in app.pm3.without_undo


def test_wipe_without_a_backup_drops_the_undo_of_the_card_before():
    save_undo(b"\1" * 48, old="123-9", new="123-7", old_key="hid9", new_key="hid7")
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS})
    app.on_coil = in_turn(prox(1), None)
    app.wipe_lf()
    assert app.pm3.sent("wipe")
    assert app.last_copy() is None


def test_wiped_t5577_is_asked_about_before_its_undo():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[b"\1" * 48])
    app.on_coil = in_turn(prox(1), None)
    app.wipe_lf()
    app.undo_record(app.last_copy())
    assert app.choices == ["Is this the card you wiped?"]
    assert not app.pm3.sent("restore")


def test_t5577_that_had_no_number_is_compared_with_its_backup():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, picks=[1], dumps=[b"\1" * 48])
    app.on_coil = in_turn(None)
    app.wipe_lf()
    app.undo_record(app.last_copy())
    assert app.pm3.sent("restore")
    assert app.headlines() == ["Blank now", "Back to how it was"]
    assert not undo_file().exists()
