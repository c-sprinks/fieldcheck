"""Errors nobody expected: they are kept, without anything private in them."""

import errno
import ssl
import threading

import pytest

from fieldcheck.errors import kind_of, save_error
from fieldcheck.lookup import Lookup


def broken_login(password):
    raise ValueError(f"bad login {password}")


def test_error_file_says_where_and_what_without_the_message(errors_file):
    typed = "-".join(["one", "two"])
    try:
        broken_login(typed)
    except ValueError as error:
        save_error("camera login", error)
    saved = errors_file.read_text()
    assert "camera login" in saved
    assert "in broken_login" in saved
    assert "ValueError" in saved
    assert typed not in saved


def save_broken_login(where):
    try:
        broken_login("x")
    except ValueError as error:
        save_error(where, error)


def test_same_error_is_saved_once_for_each_place_it_came_up(errors_file):
    for where in ["watching the cable", "watching the cable", "camera login"]:
        save_broken_login(where)
    saved = errors_file.read_text()
    assert saved.count("watching the cable") == 1
    assert saved.count("camera login") == 1


def test_error_that_could_not_be_saved_is_tried_again(errors_file, monkeypatch):
    with monkeypatch.context() as full_card:
        full_card.setattr("fieldcheck.errors.ERRORS", "/dev/null/errors.txt")
        save_broken_login("camera login")
    save_broken_login("camera login")
    assert "camera login" in errors_file.read_text()


@pytest.mark.parametrize(
    "error, kind",
    [
        (OSError(errno.ENETUNREACH, "Network is unreachable"), "OSError ENETUNREACH"),
        (OSError("timed out"), "OSError"),
        (ssl.SSLError(1, "wrong version number"), "SSLError"),
        (ValueError("typed"), "ValueError"),
    ],
)
def test_kind_names_the_system_error_and_never_the_message(error, kind):
    assert kind_of(error) == kind


def test_folder_that_cannot_be_written_does_not_raise(monkeypatch):
    monkeypatch.setattr("fieldcheck.errors.ERRORS", "/dev/null/errors.txt")
    save_error("anything", ValueError())


def test_lookup_returns_what_it_found():
    lookup = Lookup("names", lambda first, second: [first, second], "a", "b")
    assert lookup.result([]) == ["a", "b"]
    assert not lookup.failed


def test_lookup_that_breaks_is_told_apart_from_one_that_found_nothing(errors_file):
    lookup = Lookup("names", broken_login, "typed")
    assert lookup.result([]) == []
    assert lookup.failed
    saved = errors_file.read_text()
    assert "lookup: names" in saved
    assert "bad login typed" not in saved


@pytest.mark.parametrize("timeout", [0, 0.05])
def test_slow_lookup_is_not_waited_for(timeout):
    go_on = threading.Event()
    lookup = Lookup("names", go_on.wait)
    assert lookup.result("nothing yet", timeout) == "nothing yet"
    assert not lookup.failed
    go_on.set()
