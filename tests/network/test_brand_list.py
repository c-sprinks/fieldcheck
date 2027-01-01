"""Maker defaults: the buttons and the search."""

import pytest

from fieldcheck import keys
from fieldcheck.network import app
from fieldcheck.network.makers import BRANDS


@pytest.fixture
def opened(keypad, paper, monkeypatch):
    """Press these keys in the list and leave -> the makers that were opened."""

    def opened(*codes):
        names = []
        monkeypatch.setattr(app, "brand_screen", lambda ui, fds, brand: names.append(brand["name"]))
        keypad.tap(*codes)
        keypad.tap(*[keys.K_ESC] * 3)
        app.BrandList(app.NetUI(paper), [keypad.fd]).run()
        return names

    return opened


def test_every_maker_has_a_button():
    assert {brand["group"] for brand in BRANDS} == set(app.BrandList.kind_words)


def test_number_shows_one_kind_of_maker(opened):
    first = next(brand["name"] for brand in BRANDS if brand["group"] == "Access")
    assert opened(3, keys.K_ENTER) == [first]


def test_search_finds_a_maker_by_its_name(opened):
    hanwha = [35, 30, 49]
    assert opened(keys.K_S, *hanwha, keys.K_ENTER, keys.K_ENTER) == ["Hanwha"]
