"""Every choice of the front page and Network is drawn once. A fixture checks that the text stays on the screen."""

from types import SimpleNamespace

import pytest

from fieldcheck import front, screen
from fieldcheck.cards import app as cards
from fieldcheck.cards.screens import CardUI
from fieldcheck.network import app as network
from fieldcheck.network.makers import BRANDS


@pytest.fixture
def paper():
    pictures = []
    scr = SimpleNamespace(pictures=pictures, show=pictures.append)
    screen.load_fonts(scr)
    return scr


def test_front_page(paper):
    for tile in range(len(front.TILES)):
        front.Page(paper).home(tile)
    assert len(paper.pictures) == len(front.TILES)


def test_network(paper):
    for tile in range(len(network.MENU)):
        network.NetUI(paper).menu(tile)
    assert len(paper.pictures) == len(network.MENU)


def test_maker_defaults(paper):
    makers = network.BrandList(network.NetUI(paper), [])
    for makers.sel in range(len(BRANDS)):
        makers.draw()
    assert len(paper.pictures) == len(BRANDS)


@pytest.mark.parametrize(
    "page, buttons, menu",
    [
        (front.Page, {"Hold Esc": "Exit", "Enter": "Open"}, front.TILES),
        (network.NetUI, {"Esc": "Back", "Enter": "Open"}, network.MENU),
        (CardUI, {"Esc": "Back", "Enter": "Open"}, cards.MENU),
    ],
)
def test_words_about_a_tile_are_shown_whole(paper, monkeypatch, page, buttons, menu):
    drawn = []
    monkeypatch.setattr("fieldcheck.ui.fit", lambda *args: drawn.append(screen.fit(*args)) or drawn[-1])
    ui = page(paper)
    for _, about, *_ in menu:
        _, d = ui.frame("")
        drawn.clear()
        ui.footer(d, buttons, about)
        assert drawn == [about]


@pytest.mark.parametrize("count", range(1, 10))
def test_rows_of_buttons_reach_the_right_edge_and_are_even(paper, monkeypatch, count):
    ui, boxes = network.NetUI(paper), []
    monkeypatch.setattr(ui, "button", lambda d, x, y, width, *args, **kwargs: boxes.append((y, x + width)))
    buttons = [(str(number), "Wireless-12") for number in range(count)]
    rows = ui.button_rows(buttons)
    for y, row in enumerate(rows):
        ui.button_row(None, y, row)
    assert [button for row in rows for button in row] == buttons
    assert [round(max(right for at, right in boxes if at == y)) for y in range(len(rows))] == [screen.W - 4] * len(rows)
    assert max(map(len, rows)) - min(map(len, rows)) <= len(rows)
