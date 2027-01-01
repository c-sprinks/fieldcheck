"""What is known about a card that was read.

A read is a list of chips, because one card can hold two (125 kHz and 13.56 MHz). A line for the screen or a record is
(status, text), with status OK / WARN / BAD, None for plain text or ACC_LINE for a heading.
"""

from dataclasses import dataclass

from fieldcheck.screen import ACC_LINE, OK, SEP, WARN

NAMELESS = "lfchip"  # start of the key of a 125 kHz card that answers but has no number
TYPED = "hid00000000"  # key of a card that was typed in, not read


@dataclass
class Chip:
    kind: str
    big: list  # [(label, value)] shown large
    lines: list  # the details
    key: str  # tells this chip from any other
    slug: str  # words for the file name
    good: bool = True  # False = there is no usable number
    bits: int = 0  # length of the number, where a command or a note needs it
    format: str = ""  # name of the card format
    version: int | None = None  # the version code of an ioProx
    proven: bool = False  # the number has a check of its own that fits; other 125 kHz answers can be noise
    locked: bool = False  # an iCLASS card that didn't open
    rewrites: bool = False  # the chip can be rewritten, so it could be a copy
    weak: bool = False  # the read was garbled, which hides whether it can be rewritten
    # a read off the wires
    sure: bool = True  # the bits are known to be right
    broken: bool = False  # bits were lost or added
    note: tuple | None = None  # a line about this one scan

    @property
    def name(self):
        """The kind without its frequency."""
        return self.kind.split("  ")[0]


def same_card(a, b):
    if not a or not b:
        return False
    if a.key == b.key:
        return True
    return TYPED in (a.key, b.key) and a.kind == b.kind and a.big == b.big


def who(chip):
    """The chip's number as one word, or its kind when it has none."""
    return "-".join(value for _, value in chip.big) or chip.name


def card_lines(chips):
    """The detail lines of a whole card; a second chip gets its own heading."""
    out = []
    for i, chip in enumerate(chips):
        if i:
            number = " ".join(value for _, value in chip.big)
            out += [(None, SEP), (ACC_LINE, "— Also on this card")]
            out.append((OK if chip.good else WARN, chip.kind + " " + number))
        out += chip.lines
    return out
