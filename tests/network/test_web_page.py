"""A device's web page is asked over the cable, and only that device is asked."""

import pytest

from fieldcheck.network import web_page
from fieldcheck.network.link import IFACE

DOOR = "https://192.168.1.9/"
TITLE = "HTTP/1.1 200 OK\nContent-Type: text/html\n\n<html><title>Door panel</title>"


def redirect(location):
    return f"HTTP/1.1 302 Found\nLocation: {location}\n\n<title>Moved</title>"


@pytest.fixture
def pages(monkeypatch):
    """{address: what it answers}. The commands that were run are in pages.commands."""

    class Pages(dict):
        commands = []

    pages = Pages()

    def sh(command, *_):
        pages.commands.append(command)
        return next((answer for url, answer in pages.items() if f" {url} " in command), "")

    monkeypatch.setattr(web_page, "sh", sh)
    monkeypatch.setattr(pages, "commands", [])
    return pages


def test_status_and_title(pages):
    pages[DOOR] = TITLE
    assert web_page.page_at(DOOR) == ("200", "Door panel")
    assert f"--interface {IFACE} " in pages.commands[0]


def test_no_answer(pages):
    assert web_page.page_at(DOOR) == ("", "")


def test_title_over_several_lines(pages):
    pages[DOOR] = "HTTP/1.1 401 Unauthorized\n\n<TITLE lang=en>\n  Door\n  panel </TITLE>"
    assert web_page.page_at(DOOR) == ("401", "Door panel")


@pytest.mark.parametrize("location", ["/login", "login", "https://192.168.1.9/login", "//192.168.1.9/login"])
def test_redirect_to_its_own_page_is_followed(pages, location):
    pages[DOOR] = redirect(location)
    pages[DOOR + "login"] = TITLE
    assert web_page.page_at(DOOR) == ("200", "Door panel")


@pytest.mark.parametrize(
    "location",
    [
        "http://127.0.0.1/",
        "http://192.168.1.1/",
        "https://example.com/",
        "//example.com/",
        "http://192.168.1.9@example.com/",
        "http://192.168.1.9.example.com/",
        "file:///etc/passwd",
        "http://[broken/",
    ],
)
def test_redirect_to_anywhere_else_is_not_followed(pages, location):
    pages[DOOR] = redirect(location)
    assert web_page.page_at(DOOR) == ("302", "Moved")
    assert len(pages.commands) == 1


def test_redirects_in_a_circle_end(pages):
    pages[DOOR] = redirect("/")
    web_page.page_at(DOOR)
    assert len(pages.commands) == 1 + web_page.MAX_REDIRECTS


def test_address_from_the_device_is_never_run_as_a_command(pages):
    pages[DOOR] = redirect("/;reboot")
    web_page.page_at(DOOR)
    assert "'https://192.168.1.9/;reboot'" in pages.commands[1]
