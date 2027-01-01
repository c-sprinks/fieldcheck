"""Copying a MIFARE Classic card onto an IC-UID or IC-CUID blank."""

import pytest

from fieldcheck.cards.copy_mifare import Blank, Keys

from .fakes import RecordingApp, in_turn, save_undo, saved_reads
from .samples import (
    BLANK,
    BLANK_SERIAL,
    FACTORY_KEY,
    ORIGINAL,
    mifare_image,
    mifare_source,
)

IC_UID, IC_CUID = Blank("1a", BLANK_SERIAL, "1k"), Blank("cuid", BLANK_SERIAL, "1k")
FOREVER = bytes([0x77, 0x8F, 0x08])  # access rights that never let the keys or rights of a sector change again


def with_trailer(image, sector, *, key=FACTORY_KEY, rights=None):
    """The image with another first key or other access rights in one sector."""
    start = sector * 64 + 48
    rights = rights or image[start + 6 : start + 9]
    return image[:start] + key + rights + image[start + 9 :]


def test_card_with_a_7_byte_serial_is_refused_on_a_4_byte_blank(key_file):
    app = RecordingApp()
    app.mf_blank = in_turn(IC_UID)
    app.mf_read = saved_reads(BLANK)
    app.mf_write = lambda *_: pytest.fail("wrote to the blank")
    serial = "04112233445566"
    app.mf_copy(mifare_source(key_file(), mifare_image(serial), serial))
    assert "7-byte serial" in app.notices[-1]


def copy_onto_ic_uid(key_file):
    app = RecordingApp({"hf mf cload": "Done!"})
    app.mf_blank = in_turn(IC_UID)
    app.mf_read = saved_reads(BLANK, ORIGINAL)
    app.mf_copy(mifare_source(key_file()))
    return app


def test_card_is_copied_onto_an_ic_uid(key_file):
    app = copy_onto_ic_uid(key_file)
    assert app.pm3.sent("cload")
    assert app.headlines() == ["Copy is good"]


def test_undo_record_exists_before_the_blank_is_written(key_file):
    app = copy_onto_ic_uid(key_file)
    assert app.pm3.sent("cload")
    assert not [command for command in app.pm3.without_undo if "cload" in command]


@pytest.mark.parametrize(
    "image, warned",
    [(with_trailer(ORIGINAL, 0, rights=FOREVER), True), (ORIGINAL, False)],
    ids=["locks a sector", "plain card"],
)
def test_warns_when_a_copy_would_lock_an_ic_cuid_for_good(key_file, image, warned):
    app = RecordingApp({"hf mf wrbl": "Write ( ok )"})
    app.mf_blank = in_turn(IC_CUID)
    app.mf_keys = lambda name, size="1k": Keys(key_file(name), 0)
    app.mf_read = saved_reads(BLANK, image)
    app.mf_copy(mifare_source(key_file(), image))
    warning = "LOCKS 1 sectors for good: undo won't work"
    assert (warning in app.question("Erase this card?")) is warned


def test_ultralight_cards_are_not_copied():
    answer = "[+]  UID: 04 11 22 33 44 55 66\n[+]    MIFARE Ultralight\n"
    app = RecordingApp({"hf 14a info": answer}, picks=[0])
    assert app.source() is None
    assert app.notices == ["Can't copy that type yet"]


READ_ALL = "[+] Succeeded in dumping all blocks\n"


def read_card(key_file, *answers, image=ORIGINAL):
    app = RecordingApp({"hf mf dump": in_turn(*answers)}, dumps=[image])
    return app, app.mf_read(False, key_file(), "card")


def test_blocks_that_nobody_can_read_are_named(key_file):
    skipped = "[!] Access rights prevent reading sector...  1 block...   2 ( skip )\n"
    app, image = read_card(key_file, READ_ALL + skipped)
    assert image == ORIGINAL
    assert app.unread == [(1, 2)]


def test_card_is_read_again_after_a_block_timed_out(key_file):
    app, image = read_card(key_file, READ_ALL + "[!] Timeout reading sector...  1  block...  2\n", READ_ALL)
    assert image == ORIGINAL
    assert len(app.pm3.sent("hf mf dump")) == 2


def test_read_with_a_key_blanked_out_is_rejected(key_file):
    _, image = read_card(key_file, READ_ALL, image=with_trailer(ORIGINAL, 0, key=bytes(6)))
    assert image is None


def test_many_unusual_keys_go_through_a_file(app, blanks):
    keys = [bytes([number]) * 6 for number in range(1, 33)]
    (blanks / "badge-key.bin").write_bytes(b"".join(keys))
    save_undo(bytes(1024), mf="cuid", keys=str(blanks / "badge-key.bin"))
    app.mf_keys("blank")
    assert (blanks / "own.dic").read_text().split() == [key.hex().upper() for key in keys]
    assert max(len(command) for command in app.pm3.commands) < 255
    assert app.pm3.commands[-1].endswith("-f mfc_default_keys")
