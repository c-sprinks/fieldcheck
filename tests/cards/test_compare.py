"""Compare two cards: same card, same number, different, or no way to tell."""

import pytest

from fieldcheck.cards.chips import Chip
from fieldcheck.screen import SEP

from .fakes import in_turn
from .samples import iclass_card, prox

RANDOM_SERIAL = Chip("SEOS", [("", "no fixed serial")], [], "14a08SEOS", "changing serial seos")


@pytest.fixture
def compare(app):
    def compare(first, second):
        app.read_both_ends = in_turn(first, second)
        app.compare()
        return app.results[-1]

    return compare


def test_two_badges_with_random_serials_cannot_be_told_apart(compare):
    assert compare([RANDOM_SERIAL], [RANDOM_SERIAL]).headline == "Can't tell"


def test_random_serials_with_different_prox_numbers_are_different(compare):
    assert compare([RANDOM_SERIAL, prox(1)], [RANDOM_SERIAL, prox(2)]).headline == "Different"


def test_iclass_copy_with_its_own_serial_is_the_same_number(compare):
    result = compare([iclass_card("A" * 16, 5)], [iclass_card("B" * 16, 5)])
    assert result.headline == "Same number"
    assert result.lines[0][1] == "different serials, so one could be a copy"


def test_iclass_cards_with_other_numbers_are_different(compare):
    assert compare([iclass_card("A" * 16, 5)], [iclass_card("B" * 16, 6)]).headline == "Different"


def test_iclass_card_with_the_same_serial_is_the_same_card(compare):
    assert compare([iclass_card("A" * 16, 5)], [iclass_card("A" * 16, 5)]).headline == "Same card"


def test_each_card_has_its_own_heading_under_a_line(compare):
    rows = [text for _, text in compare([prox(1)], [prox(2)]).lines]
    for heading in ("— First card", "— Second card"):
        assert rows[rows.index(heading) - 1] == SEP
