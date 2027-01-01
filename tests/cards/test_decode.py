"""Turning the Proxmark's text into a card."""

import pytest

from fieldcheck.cards.commands import copy_command, sim_command
from fieldcheck.cards.decode import iclass_chip, parse_lf, parse_number, parse_piv
from fieldcheck.screen import BAD, OK, WARN

from .samples import WIEGAND_123_4567, iclass_info

FITS = "01"  # the parity bits that facility 12, card 3456 must have


def indala(facility, card, parity):
    return parse_lf(
        "[+] Indala (len 64)  Raw: a0000000c1234567\n"
        f"[+] Fmt 26 FC: {facility} Card: {card} Parity: {parity}\n"
        "[+]   Heden-2L...... 12345\n"
        "[+] Valid Indala ID found!\n"
    )


def test_indala_number_counts_when_its_parity_fits():
    assert indala(12, 3456, FITS).lines[0] == (OK, "26-bit, and its parity fits")


@pytest.mark.parametrize("parity", ["00", "10", "11"])
def test_indala_number_is_doubted_when_its_parity_does_not_fit(parity):
    status, text = indala(12, 3456, parity).lines[0]
    assert status == WARN and "does NOT fit" in text


def test_indala_lists_the_other_number_it_could_be():
    assert (None, "Heden-2L  12345") in indala(12, 3456, FITS).lines


def test_indala_card_is_the_same_card_whatever_the_parity_says():
    assert indala(12, 3456, FITS).key == indala(12, 3456, "10").key


RAW_HID = "[+] raw: 2006f623ae\n[+] Valid HID Prox ID found!\n"
AWID = (
    "[+] AWID - len: 26 FC: 123 Card: 4567 - Wiegand: 2f623ae, Raw: 01d8f11aa111111111111111\n"
    "[+] Valid AWID ID found!\n"
)
IO_PROX = "[+] IO Prox - XSF(02)7b:04567, Raw: 007859603e2f9c1f (ok)\n[+] Valid IO Prox ID found!\n"


@pytest.mark.parametrize(
    "answer, copy, act_like",
    [
        (WIEGAND_123_4567 + RAW_HID, "lf hid clone -r 2006f623ae", "lf hid sim -r 2006f623ae"),
        (AWID, "lf awid clone --fmt 26 --fc 123 --cn 4567", "lf awid sim --fmt 26 --fc 123 --cn 4567"),
        (AWID.replace("26", "40", 1), None, "lf awid sim --fmt 40 --fc 123 --cn 4567"),
        (IO_PROX, "lf io clone --vn 2 --fc 123 --cn 4567", None),
    ],
    ids=["HID Prox", "AWID", "AWID of a length that can't be copied", "ioProx"],
)
def test_commands_for_a_card_that_was_read(answer, copy, act_like):
    card = parse_lf(answer)
    assert (copy_command(card), sim_command(card)) == (copy, act_like)


def test_hid_number_proves_itself_only_with_parity():
    without_parity = "[+] [Kantech ] Indala/Kantech KFS 32-bit        FC: 123  CN: 4567\n"
    assert parse_lf(WIEGAND_123_4567 + RAW_HID).proven
    assert not parse_lf(without_parity + RAW_HID).proven


@pytest.mark.parametrize("text", ["123 4567", " 123-4567 ", "123/4567"])
def test_typed_number(text):
    assert parse_number(text) == (123, 4567)


@pytest.mark.parametrize("text", ["", None, "1234567", "256 1", "1 65536"])
def test_typed_number_that_does_not_fit_is_refused(text):
    with pytest.raises(ValueError):
        parse_number(text)


# iCLASS config cards: blocks 6 to 8 decide what they do to a reader
NO_SETTINGS = "F" * 16
CONFIG = "0000000000000018"


def config_card(*blocks):
    card = iclass_chip(iclass_info("A" * 16), dict(zip((6, 7, 8), blocks, strict=True)).get, decode=None)
    assert (WARN, "Changes the reader it touches") in card.lines
    return card


@pytest.mark.parametrize(
    "block_6, name, warning",
    [
        ("000000000000001C", "Reset Card", "Reader back to factory default"),
        ("28CB919D0000001C", "Key / reset", "Changes the reader's master key"),
        ("123456780000001C", "Key / reset", "Reset type, not known"),
        ("0C00000100000018", "Elite key", "Changes which card keys work"),
    ],
)
def test_config_card_that_resets_or_changes_keys(block_6, name, warning):
    card = config_card(block_6, NO_SETTINGS, NO_SETTINGS)
    assert card.big == [("", name)]
    assert card.lines[0] == (WARN, warning)


def test_config_card_with_a_label_is_named_and_explained():
    card = config_card(CONFIG, "AC00A780A89FA901", "AD15AE0BAFFFB301")
    texts = [text for _, text in card.lines]
    assert card.big == [("", "Keypad Output #2")]
    assert card.lines[0] == (OK, "Buffer 1 to 5 keys, std 26 bit")
    assert "part 2000-00-01-000014" in texts
    assert "keypad: 1-5 keys, 26 bit" in texts


def test_config_card_without_a_label_still_says_what_it_sets():
    card = config_card(CONFIG, "AC03A701A81FA901", NO_SETTINGS)
    assert card.lines[0] == (WARN, "Not one of the HID cards on file")
    assert [text for _, text in card.lines[2:5]] == [
        "beep on read: off",
        "light: red idle, off on read",
        "MIFARE serial: 34 bit",
    ]


def test_iclass_card_that_does_not_open_is_locked():
    card = iclass_chip(iclass_info("A" * 16), lambda block: None, decode=None)
    assert card.locked and not card.good


# CAC / PIV: the record says who the badge belongs to and until when
AGENCY_BADGE = "S1341F0001F987654F1F1F1234567890113411E"
NOT_FEDERAL = "S9999F9999F999999F0F1F0000000000300001E"
SIGNS = {"S": 11, "F": 13, "E": 15}


def fasc_n(signs):
    """25 bytes in hex: each sign is 4 bits, lowest first, with an odd parity bit; the last 5 bits are a check sum."""
    bits = ""
    for sign in signs:
        four = f"{SIGNS.get(sign) or int(sign):04b}"[::-1]
        bits += four + str(1 - four.count("1") % 2)
    return f"{int(bits.ljust(200, '0'), 2):050X}"


def piv(number, expiry="20991231", guid="00000000-0000-0000-0000-000000000000"):
    return parse_piv(
        f"[+] {{\n    'FASC-N': '{number}',\n    'GUID': {{{guid}}},\n    'Expiry Date': '{expiry}',\n}}\n"
    )


def test_piv_badge_gives_its_number_and_date():
    card = piv(fasc_n(AGENCY_BADGE))
    assert card.good
    assert card.big == [("", "1341-0001-987654")]
    assert (None, "person ID 1234567890") in card.lines
    assert (None, "good until 12-31-2099") in card.lines


def test_expired_piv_badge_is_marked():
    assert (BAD, "EXPIRED 12-31-2019") in piv(fasc_n(AGENCY_BADGE), "20191231").lines


def test_piv_number_with_a_wrong_check_bit_is_not_used():
    number = fasc_n(AGENCY_BADGE)
    card = piv(f"{int(number, 16) ^ 1 << 150:050X}")
    assert not card.good
    assert card.big == [("", "number not readable")]


def test_badges_that_are_not_federal_are_told_apart_by_their_guid():
    first, second = "11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-666666666666"
    one, other = (piv(fasc_n(NOT_FEDERAL), guid=guid) for guid in (first, second))
    assert (None, "GUID " + first) in one.lines
    assert one.big == other.big and one.key != other.key


def test_answer_without_a_piv_record_is_no_badge():
    assert parse_piv("[-] Applet selection failed. Card is not a PIV card.\n") is None
