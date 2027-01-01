"""Copying the badge number of an iCLASS card onto a writable one. Its serial can't be changed."""

import pytest

from .fakes import RecordingApp, in_turn, save_undo, saved_reads
from .samples import iclass_image, iclass_info, iclass_source

ORIGINAL, BLANK = "A" * 16, "B" * 16


def lying_there(serial, *dumps):
    app = RecordingApp({"hf iclass info": iclass_info(serial)})
    app.iclass_dump = saved_reads(*dumps)
    return app


@pytest.fixture
def source():
    return iclass_source(ORIGINAL)


def test_copy_onto_the_original_itself_is_refused(source):
    app = lying_there(ORIGINAL, iclass_image())
    app.iclass_copy(source)
    assert app.choices == ["Same serial: is it the original?"]
    assert not app.pm3.sent("restore")


def test_number_is_copied_onto_a_blank(source):
    app = lying_there(BLANK, iclass_image(), iclass_image(b"c"))
    app.iclass_copy(source)
    assert app.pm3.sent("restore")
    assert app.headlines() == ["Credential copied"]


def test_undo_record_exists_before_the_number_is_written(source):
    app = lying_there(BLANK, iclass_image(), iclass_image(b"c"))
    app.iclass_copy(source)
    assert app.pm3.sent("restore")
    assert not [command for command in app.pm3.without_undo if "restore" in command]


def test_earlier_read_of_the_written_card_is_forgotten(source):
    app = lying_there(BLANK, iclass_image(), iclass_image(b"c"))
    app.iclass_copy(source)
    assert app.sc.forgotten == ["ic" + BLANK]


def test_card_swapped_just_before_the_write_is_not_written(source):
    app = lying_there(BLANK, iclass_image())
    app.pm3.answers = {"hf iclass info": in_turn(iclass_info(BLANK), iclass_info(BLANK), iclass_info("C" * 16))}
    app.iclass_copy(source)
    assert "Write the credential?" in [question.headline for question in app.questions]
    assert app.choices == ["Not the same card. Nothing changed"]
    assert not app.pm3.sent("restore")


def test_undo_on_another_card_writes_nothing():
    app = lying_there(BLANK, iclass_image())
    app.iclass_undo(save_undo(iclass_image(), iclass=True, old="the blank", new="123-7", csn=ORIGINAL))
    assert app.choices == ["Not the same card. Nothing changed"]
    assert not app.pm3.sent("restore")
