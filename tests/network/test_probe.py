"""What one device's web page, certificate, clock and video service say."""

import os
import shlex
import socket
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from fieldcheck.network import probe, web_page


@pytest.fixture
def answers(monkeypatch):
    """What each command prints: the first entry whose key is in the command."""
    answers = {}
    monkeypatch.setattr(probe, "routable_ip4", lambda: "")
    answers_to = {"openssl": "", "nmap": ""}  # looked for first: the certificate's command has an https:// address too

    def sh(command, *_):
        return next((text for key, text in (answers_to | answers).items() if key in command), "")

    monkeypatch.setattr(probe, "sh", sh)
    monkeypatch.setattr(web_page, "sh", sh)
    return answers


def page(title):
    return f"HTTP/1.1 200 OK\n\n<title>{title}"


def lines(answers):
    answers["nmap"] = "80/tcp open http\n443/tcp open https\n"
    return [text for _, text in probe.port_lines("192.168.1.9")]


def test_title_and_certificate_are_shown(answers):
    answers |= {"https://": page("Door panel"), "openssl": "subject=C=US, O=Acme, CN=panel"}
    assert lines(answers)[1:] == ["Web title: Door panel", "Certificate: Acme"]


def test_empty_https_title_falls_back_to_http(answers):
    answers |= {"https://": page(" "), "http://": page("Door panel")}
    assert lines(answers)[1:] == ["Web title: Door panel"]


def test_blank_organization_falls_back_to_the_common_name(answers):
    answers["openssl"] = "subject=O= , CN=panel"
    assert lines(answers)[1:] == ["Certificate: panel"]


def test_nothing_is_printed_for_blank_answers(answers):
    answers |= {"https://": page(""), "openssl": "subject=O= , CN="}
    assert len(lines(answers)) == 1


def test_everything_is_asked_over_the_cable(monkeypatch):
    """The phone's Wi-Fi may use the same range, and then another device has this address there."""
    commands = []

    def sh(command, *_):
        commands.append(command)
        return "443/tcp open https" if "nmap" in command else ""

    monkeypatch.setattr(probe, "sh", sh)
    monkeypatch.setattr(web_page, "sh", sh)
    probe.port_lines("192.168.1.9")
    asking = [command for command in commands if "192.168.1.9" in command]
    assert len(asking) == 4
    assert all(f"-e {probe.IFACE} " in command or f"--interface {probe.IFACE} " in command for command in asking)


@pytest.mark.parametrize("page", ["/view;reboot", "/$(reboot)", "/`reboot`", "/a|reboot", "/a&reboot", "/[1-9999]"])
def test_a_cameras_page_address_is_never_run_as_a_command(monkeypatch, page):
    commands = []

    def sh(command, *_):
        commands.append(command)
        return "401" if "http_code" in command else f'<meta http-equiv="refresh" content="0; url={page}">'

    monkeypatch.setattr(probe, "sh", sh)
    assert probe.axis_login("http://192.168.0.90") == "password already set"
    assert shlex.split(commands[-1])[-1] == f"http://192.168.0.90{page}"
    assert "--globoff" in commands[-1]


NOON = datetime(2026, 12, 30, 12, tzinfo=UTC)


@pytest.fixture
def clock_says(zero, monkeypatch):
    """What is said about a device's clock when the Zero's own says it is noon."""
    monkeypatch.setattr(os.path, "getmtime", lambda path: (NOON - timedelta(days=30)).timestamp())
    zero.clock.epoch = NOON.timestamp() - zero.clock.now

    def clock_says(date, zero_is_set=True):
        zero.replies["timedatectl"] = f"NTPSynchronized={'yes' if zero_is_set else 'no'}"
        return probe.clock_wrong(date if isinstance(date, str) else format_datetime(date))

    return clock_says


@pytest.mark.parametrize("date", ["", "yesterday", NOON, NOON + timedelta(minutes=5), NOON - timedelta(minutes=5)])
def test_clock_that_is_about_right_or_unreadable_is_not_mentioned(clock_says, date):
    assert clock_says(date) == ""


@pytest.mark.parametrize(
    "date, wrong",
    [
        (NOON - timedelta(hours=2, minutes=15), "off by 2 h 15 min"),
        (NOON + timedelta(minutes=6), "off by 0 h 6 min"),
        (datetime(2000, 1, 1, 12, tzinfo=UTC), "says Jan 1, 2000"),
    ],
)
def test_wrong_clock_is_described(clock_says, date, wrong):
    assert clock_says(date) == wrong


def test_without_the_right_time_itself_the_zero_only_doubts_dates_before_the_program(clock_says):
    assert clock_says(NOON - timedelta(days=2), zero_is_set=False) == ""
    assert clock_says(datetime(2000, 1, 1, 12, tzinfo=UTC), zero_is_set=False) == "says Jan 1, 2000"


@pytest.fixture
def camera(zero, monkeypatch):
    """A camera that gives this reply to anything sent to its video port, or refuses when the reply is None."""

    class Camera:
        reply = b""
        asked = b""

        def __init__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        settimeout = setsockopt

        def connect(self, address):
            if Camera.reply is None:
                raise ConnectionRefusedError

        def sendall(self, message):
            Camera.asked += message

        def recv(self, size):
            return Camera.reply[:size]

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", Camera)
    zero.use_real(probe, "rtsp_hello")
    return Camera


@pytest.mark.parametrize(
    "reply, works, date",
    [
        (
            b"RTSP/1.0 200 OK\r\nCSeq: 1\r\ndate: Wed, 30 Dec 2026 12:00:00 GMT\r\n\r\n",
            True,
            "Wed, 30 Dec 2026 12:00:00 GMT",
        ),
        (b"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n\r\n", True, ""),
        (b"HTTP/1.0 400 Bad Request\r\n\r\n", False, ""),
        (b"", False, ""),
        (None, False, ""),
    ],
)
def test_video_service_is_known_by_its_answer(camera, reply, works, date):
    camera.reply = reply
    assert probe.rtsp_hello("192.168.0.90") == (works, date)


def test_video_service_is_only_asked_what_it_supports(camera):
    probe.rtsp_hello("192.168.0.90")
    assert camera.asked == b"OPTIONS rtsp://192.168.0.90/ RTSP/1.0\r\nCSeq: 1\r\n\r\n"
