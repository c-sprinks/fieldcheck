"""The thread that keeps looking for cards on the Proxmark."""

from types import SimpleNamespace

import pytest

from fieldcheck.cards.chips import Chip
from fieldcheck.cards.scanner import Scanner
from fieldcheck.cards.screens import CardUI

from .fakes import FakeProxmark, FakeScreen, in_turn
from .samples import WIEGAND_123_4567, iclass_card, iclass_info, prox

SERIAL = "A" * 16
SMART_CARD = "[+]  UID: 04 11 22 33 44 55 66 \n[+] ATQA: 03 44\n[+]  SAK: 20 [1]\n"
MIFARE_FOB = "[+]  UID: 11 22 33 44 \n[+] ATQA: 00 04\n[+]  SAK: 08 [2]\n[+]    MIFARE Classic 1K\n"
NOT_A_PIV = "[-] Applet selection failed. Card is not a PIV card.\n"


@pytest.fixture
def iclass_scanner():
    return Scanner(FakeProxmark({"hf iclass info": iclass_info(SERIAL)}))


def take_card_away(scanner):
    card_there, scanner.pm3.answers = scanner.pm3.answers, {}
    for _ in range(2):
        scanner.on_at = 0
        scanner.step()
    assert not scanner.here
    scanner.pm3.answers = card_there
    scanner.full_at = 0


def test_iclass_card_read_badly_once_is_read_again(iclass_scanner):
    locked = Chip("iCLASS", [("", "Number locked")], [], "ic" + SERIAL, "iclass locked", False, locked=True)
    iclass_scanner.iclass = in_turn(locked, iclass_card(SERIAL, 2))
    iclass_scanner.step()
    assert not iclass_scanner.card[0].good
    take_card_away(iclass_scanner)
    iclass_scanner.step()
    assert iclass_scanner.card[0].good


def test_forced_rescan_reads_an_iclass_card_fresh(iclass_scanner):
    iclass_scanner.iclass = in_turn(iclass_card(SERIAL, 1), iclass_card(SERIAL, 2))
    iclass_scanner.step()
    iclass_scanner.rescan = True
    iclass_scanner.step()
    assert iclass_scanner.card[0].big[-1] == ("Card", "2")


def test_badge_is_written_off_as_not_a_piv_only_after_the_second_time():
    scanner = Scanner(FakeProxmark({"hf 14a info": SMART_CARD, "piv getdata": NOT_A_PIV}))
    asked = []
    for _ in range(3):
        scanner.look()
        asked.append(len(scanner.pm3.sent("piv getdata")))
    assert asked[0] < asked[1] == asked[2]


@pytest.mark.parametrize(
    "chipset, rewritable",
    [("T55xx", True), ("EM4x05 / EM4x69", True), ("Hitag 1/S / 82xx", True), ("EM410x", False)],
)
def test_rewritable_chips_are_flagged(chipset, rewritable):
    answer = f"{WIEGAND_123_4567}[+] raw: 2006f623ae\n[+] Valid HID Prox ID found!\n[+] Chipset... {chipset}\n"
    [card] = Scanner(FakeProxmark({"lf search": answer})).look()
    assert card.rewrites is rewritable


@pytest.mark.parametrize("lost_at", ["hf iclass info", "lf search"])
def test_card_that_was_read_counts_when_a_later_step_gets_no_answer(lost_at):
    scanner = Scanner(FakeProxmark({"hf 14a info": MIFARE_FOB, lost_at: lambda command: None}))
    scanner.step()
    assert [chip.big for chip in scanner.card] == [[("Serial", "11223344")]]


def test_no_answer_and_no_card_means_no_proxmark():
    scanner = Scanner(FakeProxmark({"lf search": lambda command: None}))
    assert scanner.look() is None


@pytest.fixture
def failing_scanner(replace):
    """failing_scanner(*errors): run the thread's loop until each of these errors was raised by a look."""

    def run(*errors):
        scanner = Scanner(FakeProxmark())
        waiting = list(errors)

        def step():
            scanner.stop = len(waiting) == 1
            raise waiting.pop(0)

        scanner.step = step
        replace("time", SimpleNamespace(sleep=lambda seconds: None))
        scanner.run()
        return scanner

    return run


def test_error_while_reading_is_saved_once_however_often_it_comes(failing_scanner, errors_file):
    failing_scanner(KeyError("x"), KeyError("x"), KeyError("x"))
    assert errors_file.read_text().count("card reader") == 1


def test_another_error_while_reading_is_saved_too(failing_scanner, errors_file):
    failing_scanner(KeyError("x"), ValueError("x"))
    assert errors_file.read_text().count("card reader") == 2


def test_error_while_reading_is_not_blamed_on_the_proxmark(failing_scanner, monkeypatch):
    scanner = failing_scanner(KeyError("x"))
    drawn = []
    ui = CardUI(FakeScreen())
    monkeypatch.setattr(ui, "center", lambda d, y, text, *_: drawn.append(text))
    ui.ready(scanner, 0)
    assert drawn[0] == "Reading went wrong"
    assert "fieldcheck-logs/errors.txt" in drawn


def test_scan_that_could_not_be_saved_is_marked(replace):
    replace("write_log", lambda *_: (_ for _ in ()).throw(OSError))
    scanner = Scanner(FakeProxmark({"hf 14a info": MIFARE_FOB}))
    scanner.step()
    assert scanner.card and not scanner.saved


def test_second_chip_that_could_not_be_added_to_the_record_is_marked(replace):
    scanner = Scanner(FakeProxmark())
    fob, tag = Scanner(FakeProxmark({"hf 14a info": MIFARE_FOB})).look()[0], prox(7)
    scanner.new_chips([fob, tag])
    scanner.here = {fob.key}
    replace("write_log", lambda *_: (_ for _ in ()).throw(OSError))
    scanner.new_chips([tag])
    assert not scanner.saved
