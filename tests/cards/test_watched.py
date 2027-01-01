"""What a watched scan says about the badge and the reader. The rows look like those of `hf 14a list`."""

import pytest

from fieldcheck.cards.watched import scan_story
from fieldcheck.screen import BAD, OK, WARN

HEAD = """
[+] Recorded activity ( 214 bytes )
[=] start = start of start frame. end = end of frame. src = source of transfer.

      Start |        End | Src | Data (! denotes parity error)            | CRC | Annotation
------------+------------+-----+------------------------------------------+-----+--------------------
"""
WAKE_UP, TYPE = ("Rdr", "26(7)", "REQA"), ("Tag", "04  00", "")
ASK_SERIAL, SERIAL = ("Rdr", "93  20", "ANTICOLL"), ("Tag", "DE  AD  BE  EF  22", "")
SELECT, SELECTED = ("Rdr", "93  70  DE  AD  BE  EF  22  B5  C3", "SELECT_UID"), ("Tag", "20  FC  70", "")
ASK_PROTOCOL, PROTOCOL = ("Rdr", "E0  80  31  73", "RATS"), ("Tag", "05  78  77  80  02  9C  3A", "")
ASK_SEOS = ("Rdr", "02  00  A4  04  00  0A  A0  00  00  04  40  00  01  01  00  01  00  5B  2C", "")
PRIVATE, ANSWER = ("Rdr", "03  80  A5  04  00  2D  06  7C", ""), ("Tag", "03  90  00  2D  53", "")
FOUND = (WAKE_UP, TYPE, ASK_SERIAL, SERIAL, SELECT, SELECTED)

ICLASS_FOUND = (("Rdr", "0A", "ACTALL"), ("Tag", "", ""), ("Rdr", "0C", "IDENTIFY"), ("Tag", "9B  2E  F8  12", ""))
ICLASS_KEY = ("Rdr", "05  00  00  00  00  8D  42  7E  11", "CHECK")


def listed(*messages):
    rows = [
        f"{i * 2000:11} | {i * 2000 + 1056:10} | {side} |{data:<42}|     | {note}"
        for i, (side, data, note) in enumerate(messages)
    ]
    return HEAD + "\n".join(rows) + "\n"


@pytest.mark.parametrize(
    "messages, status, headline",
    [
        ((), WARN, "Heard nothing"),
        ((WAKE_UP, WAKE_UP, WAKE_UP), BAD, "Badge never answered"),
        ((TYPE, SERIAL), WARN, "Only heard the badge"),
        (FOUND, WARN, "Reader stopped early"),
        ((*ICLASS_FOUND, ICLASS_KEY, ICLASS_KEY), BAD, "Reader and badge keys differ"),
        ((*FOUND, ASK_PROTOCOL, PROTOCOL, ASK_SEOS), WARN, "Badge stopped answering"),
        ((*ICLASS_FOUND, ICLASS_KEY, ("Tag", "4D  B9  2A  7F", "")), OK, "Badge and reader talked"),
        ((*FOUND, ASK_PROTOCOL, PROTOCOL, ASK_SEOS, ANSWER, WAKE_UP), OK, "Badge and reader talked"),
    ],
)
def test_headline_says_how_far_they_got(messages, status, headline):
    assert scan_story(listed(*messages))[:2] == (status, headline)


def test_steps_are_told_in_order_without_repeats():
    talk = (*FOUND, ASK_PROTOCOL, PROTOCOL, ASK_SEOS, ANSWER, PRIVATE, ANSWER, PRIVATE, ANSWER)
    _, _, lines = scan_story(listed(*talk))
    texts = [text for _, text in lines]
    assert texts[0] == "reader sent 7, badge sent 7"
    assert texts[texts.index("— In order") + 1 :] == [
        "reader looks for a badge",
        "badge found",
        "they agree how to talk",
        "reader asked for: HID Seos",
        "private messages",
    ]


def test_serial_of_the_badge_is_not_repeated():
    _, _, lines = scan_story(listed(*FOUND))
    assert "DEADBEEF" not in "".join(text for _, text in lines).replace(" ", "").upper()
