"""How a device's name is shown above its details."""

import pytest

from fieldcheck.network.report import device_head
from fieldcheck.screen import SEP

from .samples import texts


@pytest.mark.parametrize(
    "name, kind, heading",
    [
        ("Honeywell (PW6K/7K Mercury)", "Access control", "— Honeywell (access control) —"),
        (
            "BACnet dev 1234567 · Automated Logic Corp",
            "Power / fire / intrusion",
            "— BACnet dev 1234567 (power/fire) —",
        ),
    ],
)
def test_long_name_is_cut_in_the_heading_and_shown_in_full_below(name, kind, heading):
    assert texts(device_head(name, kind)) == [SEP, heading, name]


def test_short_name_is_shown_once():
    assert texts(device_head("axis-accc8e010203", "Cameras")) == [SEP, "— axis-accc8e010203 (camera) —"]
