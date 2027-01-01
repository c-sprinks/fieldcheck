"""Made-up cards, and what the Proxmark client prints about them."""

from fieldcheck.cards.chips import Chip
from fieldcheck.cards.copy_iclass import IclassOriginal
from fieldcheck.cards.copy_mifare import MifareOriginal
from fieldcheck.screen import OK

FACTORY_KEY = b"\xff" * 6
FACTORY_TRAILER = FACTORY_KEY + bytes.fromhex("FF078069") + FACTORY_KEY
EMPTY_SECTORS = b"".join(FACTORY_TRAILER if block % 4 == 3 else bytes(16) for block in range(1, 64))
WIPED_SERIAL_BLOCK = bytes.fromhex("005678BB9508040002B21E2423271E1D")  # what `hf mf cwipe` leaves in block 0

T5577_ANSWERS = (
    "[=]  Chip type......... T55x7\n"
    "[=]  Modulation........ FSK2a\n"
    "[=]  Block0............ 00107060\n"
    "[=]  Password set...... No\n"
)
T5577_WITH_PASSWORD = T5577_ANSWERS.replace("No\n", "Yes\n")
WIEGAND_123_4567 = "[+] [H10301  ] HID H10301 26-bit                FC: 123  CN: 4567  parity ( ok )\n"


def prox(number):
    """An HID Prox badge, facility 123."""
    big = [("Facility", "123"), ("Card", str(number))]
    return Chip("HID Prox  (125 kHz)", big, [(OK, "H10301, 26-bit")], f"hid{number}", f"123-{number}")


def wiegand_26(facility, card):
    """The 26 bits a reader sends for a card, with a parity bit at each end."""
    data = f"{facility:08b}{card:016b}"
    return f"{data[:12].count('1') % 2}{data}{1 - data[12:].count('1') % 2}"


def flip(bits, position):
    return bits[:position] + "10"[int(bits[position])] + bits[position + 1 :]


BLANK_SERIAL, ORIGINAL_SERIAL = "11223344", "DEADBEEF"


def mifare_image(serial, sectors=EMPTY_SECTORS):
    """All 1024 bytes of a card. A 4-byte serial is followed by its check byte."""
    start = bytes.fromhex(serial)
    if len(start) == 4:
        start += bytes([start[0] ^ start[1] ^ start[2] ^ start[3]])
    return start + bytes.fromhex("080400").ljust(16 - len(start), b"\0") + sectors


BLANK, ORIGINAL = mifare_image(BLANK_SERIAL), mifare_image(ORIGINAL_SERIAL)


def mifare_source(key_file, image=ORIGINAL, serial=ORIGINAL_SERIAL):
    """A card that was read and is about to be copied."""
    return MifareOriginal(serial, "1k", image, key_file)


def spaced(serial):
    return " ".join(serial[i : i + 2] for i in range(0, len(serial), 2))


def iclass_info(serial):
    return f"CSN: {spaced(serial)} \n"


def iclass_image(number=b"a"):
    """20 blocks of 8 bytes; the badge number is in blocks 6 to 9."""
    return b"a" * 48 + number * 32 + b"a" * 80


def iclass_source(serial="A" * 16):
    """A card with the badge number c that was read and is about to be copied."""
    return IclassOriginal(serial, iclass_image(b"c"))


def iclass_card(serial, number):
    big = [("Facility", "1"), ("Card", str(number))]
    return Chip(
        "iCLASS", big, [(OK, "HID H10301 26-bit")], "ic" + serial, f"1-{number} iclass", format="HID H10301 26-bit"
    )
