"""OSDP: what is heard between a panel and its readers, and the verdict about it."""

import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from fieldcheck.cards.wires import Osdp, crc16, frames
from fieldcheck.keys import Z_LEFT

from .fakes import RecordingApp

POLL, TAMPER_STATUS, START_ENCRYPTION = 0x60, 0x64, 0x76
ACK, NAK, CRYPTOGRAM = 0x40, 0x41, 0x76
NOT_SUPPORTED, NO_ENCRYPTION, NEEDS_ENCRYPTION = 3, 5, 6
USES_CRC, HAS_SECURITY_BLOCK = 4, 8


def with_checksum(message):
    return message + crc16(message).to_bytes(2, "little")


def message(code, data=b"", reply=False, security=b""):
    """One OSDP message to or from reader 0."""
    length = 5 + len(security) + 1 + len(data) + 2
    control = USES_CRC | (HAS_SECURITY_BLOCK if security else 0)
    head = bytes([0x53, 0x80 if reply else 0]) + length.to_bytes(2, "little") + bytes([control])
    return with_checksum(head + security + bytes([code]) + data)


def refusal(reason):
    return message(NAK, bytes([reason]), reply=True)


ACKNOWLEDGED = message(ACK, reply=True)


class Bus:
    """An OSDP bus with its own clock, polled five times a second."""

    def __init__(self):
        self.osdp, self.now = Osdp(), 1000.0

    def hear(self, *messages):
        self.osdp.feed(bytearray(b"".join(messages)), self.now)

    def talk(self, seconds, answer=ACKNOWLEDGED):
        """answer = b"" for a reader that says nothing."""
        for _ in range(seconds * 5):
            self.hear(message(POLL), answer)
            self.now += 0.2

    def verdict(self):
        state, headline, _ = self.osdp.verdict(self.now)
        return state, headline

    def details(self):
        return " ".join(text for _, text in self.osdp.verdict(self.now)[2])


@pytest.fixture
def bus():
    return Bus()


def test_reader_that_dies_after_a_long_good_time_is_not_answering(bus):
    bus.talk(600)
    bus.talk(12, answer=b"")
    assert bus.verdict() == ("bad", "Reader 0 not answering")


def test_bad_start_is_forgotten_once_the_reader_answers(bus):
    bus.talk(60, answer=b"")
    bus.talk(15)
    assert bus.verdict()[0] == "ok"


def test_one_question_is_not_enough_for_a_verdict(bus):
    bus.hear(message(POLL))
    assert bus.verdict() == ("warn", "Panel is asking, no answer yet")


def test_bus_that_goes_silent_is_reported(bus):
    bus.talk(60)
    bus.now += 8
    assert bus.verdict() == ("bad", "The wires went quiet")


def test_reader_that_refuses_nearly_everything_refuses_the_panel(bus):
    bus.talk(15, answer=refusal(NEEDS_ENCRYPTION))
    assert bus.verdict() == ("bad", "Reader 0 refuses the panel")


def test_one_unsupported_command_is_fine(bus):
    bus.talk(5)
    bus.hear(message(TAMPER_STATUS), refusal(NOT_SUPPORTED))
    bus.talk(5)
    assert bus.verdict()[0] == "ok"


# 0x11 and 0x12 set an encrypted session up, 0x15 and 0x16 are messages inside one.
ASKS_FOR_FACTORY_KEY = message(START_ENCRYPTION, bytes(8), security=b"\x03\x11\x00")


def test_panel_only_asking_for_encryption_is_not_called_encrypted(bus):
    bus.talk(3)
    bus.hear(ASKS_FOR_FACTORY_KEY, refusal(NO_ENCRYPTION))
    assert "encrypted" not in bus.details()
    assert "factory" not in bus.details()


def test_running_session_with_the_factory_key_is_reported(bus):
    bus.hear(
        ASKS_FOR_FACTORY_KEY,
        message(CRYPTOGRAM, bytes(32), reply=True, security=b"\x03\x12\x00"),
        message(POLL, security=b"\x02\x15"),
        message(ACK, reply=True, security=b"\x02\x16"),
    )
    assert "encrypted" in bus.details()
    assert "factory" in bus.details()


def test_message_without_a_command_is_skipped():
    empty = with_checksum(bytes([0x53, 0, 7, 0, USES_CRC]))
    messages, junk = frames(bytearray(empty + message(POLL)))
    assert [code for _, _, code, *_ in messages] == [POLL]
    assert junk == 1


class DeadPort:
    baudrate = 9600

    def read(self, size):
        return b""

    def reset_input_buffer(self):
        pass

    def close(self):
        pass


@pytest.fixture
def listen(monkeypatch, replace):
    """listen(pins_work): a serial port on which nothing is heard, for long enough to try every speed.
    Returns the app and the order of what was done to the pins and the port."""

    def listen(pins_work=True):
        app, done, clock = RecordingApp(), [], [time.time()]

        def run(command, **_):
            done.append(command[0])
            return subprocess.CompletedProcess(command, 0 if pins_work else 1)

        def open_serial(*_):
            done.append("open port")
            return DeadPort()

        def keys(*_):
            clock[0] += 9
            return [Z_LEFT] if len(app.shown) > 4 else []

        app.keys = keys
        replace("open_serial", open_serial)
        replace("grove_5v", lambda on: True)
        monkeypatch.setattr(subprocess, "run", run)
        monkeypatch.setattr(time, "time", lambda: clock[0])
        app.osdp()
        return app, done

    return listen


@pytest.fixture
def pyserial(monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(SerialException=OSError))


def test_pins_are_switched_before_the_port_is_opened(listen, pyserial):
    _, done = listen()
    assert done == ["pinctrl", "open port"]


def test_silent_bus_says_nothing_on_the_wires(listen, pyserial):
    app, _ = listen()
    assert app.shown[-1].headline == "Nothing on the wires"


def test_refused_pins_are_not_blamed_on_the_panel(listen, pyserial):
    app, _ = listen(pins_work=False)
    assert app.shown[-1].headline == "Can't tell"
    assert "The Zero could not switch its own pins." in app.shown[-1].lines


def test_missing_pyserial_is_a_message(listen, monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", None)
    app, done = listen()
    assert app.notices == ["python3-serial is not installed on the Zero"]
    assert done == []
