"""Copying a 125 kHz card onto a T5577 blank, and the backup and password steps around it."""

import pytest

from fieldcheck.cards.copying import Source

from .fakes import RecordingApp, in_turn, undo_file
from .samples import T5577_ANSWERS, T5577_WITH_PASSWORD, prox

CLONE = "lf hid clone"
MOVE_IT, COMMON_PASSWORDS = 0, 2
PAGE_0 = b"\1" * 32


def ready_to_copy(app, *reads):
    """The badge 123-7 was chosen. reads = what the coil shows, starting with the blank."""
    app.source = lambda: Source("lf", prox(7), CLONE)
    app.on_coil = in_turn(*reads)
    return app


def test_good_copy_is_read_back_and_can_be_undone():
    app = ready_to_copy(RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[b"\1" * 48]), prox(1), prox(7))
    app.copy()
    assert app.headlines() == ["Copy is good"]
    assert app.last_copy()["old"] == "123-1"


def test_undo_record_exists_before_the_copy_is_written():
    app = ready_to_copy(RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[b"\1" * 48]), None, None, prox(7))
    app.copy()
    assert CLONE in app.pm3.commands
    assert CLONE not in app.pm3.without_undo


def test_half_taken_copy_can_be_retried():
    app = RecordingApp({"lf t55xx detect": T5577_ANSWERS}, picks=[MOVE_IT], dumps=[b"\1" * 48])
    ready_to_copy(app, prox(1), prox(999), prox(999), prox(7))
    app.copy()
    assert len(app.pm3.sent(CLONE)) == 2
    assert app.headlines() == ["Copy did NOT take", "Copy is good"]


def test_nothing_is_written_when_the_question_is_answered_no():
    app = ready_to_copy(RecordingApp({"lf t55xx detect": T5577_ANSWERS}, dumps=[b"\1" * 48]), prox(1))
    app.declined = ["Erase this card?"]
    app.copy()
    assert not app.pm3.sent(CLONE) and not undo_file().exists()


# A password sent to a card that has none can ruin it.
class LockedCard:
    """A T5577 with a password. A wipe clears it; after that it lies badly, so only a password gets an answer,
    until it has been asked eight times without one."""

    def __init__(self):
        self.locked = True
        self.asked_without_password = 0

    def wipe(self, command):
        self.locked = False
        return ""

    def detect(self, command):
        if " -p " in command:
            return T5577_WITH_PASSWORD if self.locked else T5577_ANSWERS
        self.asked_without_password += 1
        return T5577_ANSWERS if not self.locked and self.asked_without_password > 8 else ""


@pytest.fixture(params=["copy", "wipe_lf"])
def after_password(request):
    """A locked card is copied onto or wiped, that doesn't take, and it is tried again.
    Returns the commands sent after the password was cleared."""
    card = LockedCard()
    app = RecordingApp({"lf t55xx detect": card.detect, "lf t55xx wipe": card.wipe})
    app.unlock = in_turn("00000000", "")
    app.again = in_turn(True, True, True, False)
    if request.param == "copy":
        ready_to_copy(app, None)
    else:
        app.on_coil = in_turn(prox(7))
    getattr(app, request.param)()
    commands = app.pm3.commands
    return commands[commands.index("lf t55xx wipe -p 00000000") + 1 :]


def test_retry_never_sends_the_old_password_by_itself(after_password):
    assert not [command for command in after_password if " -p " in command]


@pytest.mark.parametrize("after_password", ["copy"], indirect=True)
def test_retry_goes_on_without_a_password_once_the_card_answers(after_password):
    assert after_password.count(CLONE) >= 2


def test_card_that_turns_out_to_have_no_password_is_never_sent_one():
    app = RecordingApp({"lf t55xx detect -p": T5577_ANSWERS})
    app.unlock = lambda: "00000000"
    ready_to_copy(app, None, None, prox(7)).copy()
    assert CLONE in app.pm3.commands
    assert not app.pm3.sent("wipe -p")


def test_warns_before_trying_passwords():
    app = RecordingApp(picks=[COMMON_PASSWORDS])
    app.declined = ["This can ruin a blank"]
    assert app.unlock() is None
    assert [question.headline for question in app.questions] == ["This can ruin a blank"]
    assert not app.pm3.sent("chk")


# The chip has no checksum, so two reads must agree.
@pytest.mark.parametrize(
    "dumps, good",
    [
        pytest.param([b"\1" * 48], True, id="two equal reads"),
        pytest.param([b""], False, id="empty file"),
        pytest.param([None], False, id="no file"),
        pytest.param([b"\1" * 20], False, id="too short"),
        pytest.param([b"\1" * 48, b"\2" * 48], False, id="reads differ"),
        pytest.param([PAGE_0 + b"\0" * 16, PAGE_0 + b"\5" * 16], True, id="only the maker's page differs"),
    ],
)
def test_backup_counts_only_when_two_reads_agree(blanks, dumps, good):
    app = RecordingApp(dumps=dumps)
    assert app.backup_t5577(str(blanks / "card")) is good
    assert not (blanks / "check.bin").exists()
