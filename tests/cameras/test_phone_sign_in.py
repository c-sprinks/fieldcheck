"""The PIN and the QR code: the two ways a phone signs in."""

from types import SimpleNamespace

import pytest

from fieldcheck.cameras import web


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(web, "time", SimpleNamespace(monotonic=clock.monotonic))
    return clock


@pytest.fixture
def door(clock):
    return web.Door()


def wrong_pin(door):
    return "0000" if door.pin != "0000" else "1111"


def lock_out(door):
    """Wrong PINs until the door shuts -> the seconds it stays shut."""
    for _ in range(web.TRIES):
        door.knock(wrong_pin(door))
    return door.wait_s()


def test_right_pin_signs_in(door):
    cookie, message = door.knock(f" {door.pin} ")
    assert door.knows(cookie)
    assert message == ""


def test_wrong_pin_says_how_many_tries_are_left(door):
    messages = [door.knock(wrong_pin(door)) for _ in range(web.TRIES - 1)]
    assert messages[0] == ("", "Wrong PIN. 4 tries left.")
    assert messages[-1] == ("", "Wrong PIN. 1 try left.")


def test_fifth_wrong_pin_shuts_the_door_for_30_seconds(door):
    assert lock_out(door) == 30


def test_lock_out_changes_the_pin(door, monkeypatch):
    door.pin = "1234"
    monkeypatch.setattr(web.os, "urandom", lambda size: (5678).to_bytes(size, "big"))
    lock_out(door)
    assert door.pin == "5678"


def test_right_pin_is_refused_during_the_pause(door):
    lock_out(door)
    assert door.knock(door.pin) == (
        "",
        "Too many wrong PINs. Wait 30 seconds, then use the new PIN on the Zero.",
    )


def test_right_pin_works_after_the_pause(door, clock):
    clock.now += lock_out(door)
    assert door.knows(door.knock(door.pin)[0])


def test_pause_doubles_up_to_ten_minutes(door, clock):
    pauses = []
    for _ in range(7):
        pauses.append(lock_out(door))
        clock.now += pauses[-1]
    assert pauses == [30, 60, 120, 240, 480, 600, 600]


def test_right_pin_resets_the_pause(door, clock):
    clock.now += lock_out(door)
    door.knock(door.pin)
    assert lock_out(door) == 30


def test_qr_code_works_once(door):
    code = door.ticket
    assert door.knows(door.scan(code))
    assert door.scan(code) == ""


def test_wrong_qr_code_does_not_use_up_the_real_one(door):
    assert door.scan("0" * 16) == ""
    assert door.scan(door.ticket)


def test_made_up_cookie_is_not_known(door):
    assert not door.knows("made up")


def test_phone_counts_as_connected_only_while_it_keeps_asking(door, clock):
    cookie = door.scan(door.ticket)
    assert door.connected() == 1
    clock.now += web.SEEN_S
    assert door.connected() == 0
    door.knows(cookie)
    assert door.connected() == 1


def test_phone_that_keeps_asking_stays_signed_in(door, clock):
    cookie = door.scan(door.ticket)
    for _ in range(3):
        clock.now += web.IDLE_S - 1
        assert door.knows(cookie)


def test_phone_that_stayed_away_has_to_sign_in_again(door, clock):
    cookie = door.scan(door.ticket)
    clock.now += web.IDLE_S
    assert not door.knows(cookie)
    assert not door.knows(cookie)
    assert door.phones == {}
