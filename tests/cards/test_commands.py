"""Which Proxmark command copies a card or acts like it."""

import pytest

from fieldcheck.cards.chips import Chip
from fieldcheck.cards.commands import sim_command


@pytest.mark.parametrize("key", ["AWIDunknown", "Pyramidnot-hex"])
def test_unknown_format_cannot_be_simulated(key):
    assert sim_command(Chip("AWID  (125 kHz)", [("", "50 bits")], [(None, "-unknown-")], key, "")) is None
