"""The time left on the "working" screen."""

import pytest

from fieldcheck.network.direct import check_direct
from fieldcheck.network.find import find_full, find_quick
from fieldcheck.network.maker import try_direct
from fieldcheck.network.port import check_quick, check_switch
from fieldcheck.network.progress import left_text, time_left

from .samples import brand


def test_counts_down(zero):
    time_left(100)
    assert left_text() == "about 1:40 left"
    zero.clock.sleep(40.5)
    assert left_text() == "about 1:00 left"
    zero.clock.sleep(70)
    assert left_text() == "almost done"


def test_exact_time(zero):
    time_left(5, exact=True)
    assert left_text() == "0:05 left"


def test_nothing_to_count():
    assert left_text() == "Working..."


@pytest.mark.parametrize(
    "check", [check_quick, check_switch, check_direct, find_quick, find_full, lambda: try_direct(brand("Axis"))]
)
def test_check_says_how_long_it_takes(zero, check):
    check()
    assert left_text() != "Working..."


def test_handing_out_addresses_says_how_long_it_takes(zero, technician):
    technician.answers = [True]
    technician.run("Hand out IPs")
    assert left_text() != "Working..."
