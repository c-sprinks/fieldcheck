"""What the page answers, and to whom. A real listener on this computer with a stand-in for the camera thread."""

import http.client
import json
import threading
import time
from types import SimpleNamespace

import pytest

from fieldcheck.cameras import web

JSON_LOGIN = json.dumps({"id": 3, "user": "root", "password": "hunter2", "all": True})


class StandInWorker:
    """Takes orders and does nothing. asked = the name of each order and its arguments."""

    def __init__(self):
        self.asked = []
        self.jobs = self

    def ask(self, work, *arguments):
        self.asked.append((work.__name__, *arguments))

    def still_picture(self, camera_id):
        return b"\xff\xd8jpeg" if camera_id == 3 else None

    def open(self): ...

    def log_in(self): ...

    def forget_login(self): ...

    def show_grid(self): ...

    def look_for_more(self): ...


class Phone:
    """Sends requests the way a browser on the page would, unless told otherwise."""

    def __init__(self, address):
        self.address = f"{address[0]}:{address[1]}"
        self.cookie = ""

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection(self.address, timeout=5)
        connection.request(method, path, body, {"Cookie": self.cookie, **headers})
        answer = connection.getresponse()
        answer.body = answer.read()
        connection.close()
        return answer

    def get(self, path, **headers):
        return self.request("GET", path, **headers)

    def post(self, path, body="{}", **headers):
        return self.request("POST", path, body, **headers)


@pytest.fixture
def log(monkeypatch):
    lines = []
    monkeypatch.setattr(web, "log", lambda *words: lines.append(" ".join(map(str, words))))
    return lines


@pytest.fixture
def app():
    return SimpleNamespace(door=web.Door(), worker=StandInWorker(), status=lambda: {"wifi": "Home"})


@pytest.fixture
def phone(app, log, monkeypatch):
    monkeypatch.setattr(web, "PORT", 0)
    monkeypatch.setattr(web, "NAME", "cardzero")
    listener = web.Listener("lo", "127.0.0.1", app)
    threading.Thread(target=listener.serve_forever, args=(0.01,), daemon=True).start()
    yield Phone(listener.server_address)
    listener.leave()


@pytest.fixture
def signed_in(phone, app):
    phone.cookie = "cc=" + app.door.scan(app.door.ticket)
    return phone


def test_pin_form_until_signed_in(phone):
    assert b'name="pin"' in phone.get("/").body


def test_camera_page_once_signed_in(signed_in):
    assert b'id="grid"' in signed_in.get("/").body


def test_pages_are_whole(signed_in):
    """Every placeholder is filled in, and style and script come along instead of with a request of their own."""
    home = signed_in.get("/").body
    sign_in = signed_in.post("/pin", "pin=wrong").body
    for page in (home, sign_in):
        assert b"{{" not in page
        assert b"<style>" in page
        assert b"src=" not in page
        assert b'rel="stylesheet"' not in page
    assert b"keepRefreshing();" in home


def test_right_pin_gives_a_cookie_that_opens_the_page(phone, app):
    answer = phone.post("/pin", f"pin={app.door.pin}")
    assert (answer.status, answer.headers["Location"]) == (303, "/")
    cookie, *flags = answer.headers["Set-Cookie"].split("; ")
    assert flags == ["Path=/", "HttpOnly", "SameSite=Lax"]
    phone.cookie = cookie
    assert phone.get("/status").status == 200


def test_wrong_pin_gives_no_cookie(phone, app):
    answer = phone.post("/pin", "pin=wrong")
    assert answer.status == 403
    assert answer.headers["Set-Cookie"] is None
    assert b"Wrong PIN. 4 tries left." in answer.body


def test_qr_code_signs_in_one_phone(phone, app):
    path = f"/q/{app.door.ticket}"
    first, second = phone.get(path), phone.get(path)
    assert first.status == 303
    assert first.headers["Set-Cookie"].startswith("cc=")
    assert second.status == 403
    assert b"That code was already used" in second.body


def test_link_preview_does_not_use_up_the_qr_code(phone, app):
    ticket = app.door.ticket
    assert phone.request("HEAD", f"/q/{ticket}").status == 200
    assert app.door.ticket == ticket


def test_signed_in_phone_does_not_use_up_the_next_qr_code(signed_in, app):
    ticket = app.door.ticket
    assert signed_in.get(f"/q/{ticket}").status == 303
    assert app.door.ticket == ticket


@pytest.mark.parametrize("path", ["/status", "/pic?id=3", "/ws", "/nothing"])
def test_nothing_is_shown_before_signing_in(phone, path):
    assert phone.get(path).status == 401


@pytest.mark.parametrize("path", ["/login", "/pick", "/forget", "/back", "/again"])
def test_nothing_is_done_before_signing_in(phone, app, path):
    assert phone.post(path, JSON_LOGIN).status == 401
    assert app.worker.asked == []


@pytest.mark.parametrize("host", ["cardzero", "CardZero.local", "cardzero.example.ts.net", "cardzero.local.:80"])
def test_page_answers_to_its_own_names(phone, host):
    assert phone.get("/", Host=host).status == 200


@pytest.mark.parametrize("host", ["evil.example", "cardzero.evil.example", "evil.ts.net", "10.0.0.1", ""])
@pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
def test_page_does_not_answer_to_other_names(signed_in, method, host):
    assert signed_in.request(method, "/", Host=host).status == 421


def test_order_from_another_web_page_is_refused(signed_in, app):
    assert signed_in.post("/login", JSON_LOGIN, Origin="http://evil.example").status == 421
    assert app.worker.asked == []


def test_video_for_another_web_page_is_refused(signed_in):
    assert signed_in.get("/ws", Origin="http://evil.example").status == 401


def test_cookie_that_cannot_be_read_is_not_signed_in(phone):
    phone.cookie = "a,b=1"
    assert phone.get("/status").status == 401


def fail_with(error):
    def fail(*_):
        raise error

    return fail


def saved_error(path):
    """What is in errors.txt. The listener writes it after it hung up on the phone, so wait a moment."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and (text := path.read_text()):
            return text
        time.sleep(0.01)
    return ""


def test_fault_while_answering_is_saved_without_its_message(signed_in, app, errors_file):
    app.status = fail_with(ValueError("hunter2"))
    with pytest.raises(http.client.RemoteDisconnected):
        signed_in.get("/status")
    saved = saved_error(errors_file)
    assert "phone page" in saved
    assert "ValueError" in saved
    assert "hunter2" not in saved


@pytest.mark.parametrize("error", [BrokenPipeError(), ConnectionResetError(), TimeoutError()])
def test_phone_that_walked_off_is_no_fault(monkeypatch, errors_file, error):
    monkeypatch.setattr(web.sys, "exception", lambda: error)
    web.Listener.handle_error(None, None, None)
    assert not errors_file.exists()


def test_login_goes_to_the_camera(signed_in, app):
    assert signed_in.post("/login", JSON_LOGIN, Origin=f"http://{signed_in.address}").status == 204
    assert app.worker.asked == [("log_in", 3, "root", "hunter2", True, False)]


def test_tap_in_the_grid_opens_that_camera(signed_in, app):
    assert signed_in.post("/pick", '{"id": 3}').status == 204
    assert app.worker.asked == [("open", 3)]


def test_ticked_box_allows_an_unencrypted_password(signed_in, app):
    order = {**json.loads(JSON_LOGIN), "clear": True}
    signed_in.post("/login", json.dumps(order), Origin=f"http://{signed_in.address}")
    assert app.worker.asked == [("log_in", 3, "root", "hunter2", True, True)]


def test_login_is_never_logged(signed_in, log):
    signed_in.post("/login", JSON_LOGIN)
    signed_in.post("/login", JSON_LOGIN[:-1])
    assert "hunter2" not in "\n".join(log)


@pytest.mark.parametrize(
    "path, order", [("/forget", "forget_login"), ("/back", "show_grid"), ("/again", "look_for_more")]
)
def test_button_goes_to_the_camera(signed_in, app, path, order):
    assert signed_in.post(path).status == 204
    assert app.worker.asked == [(order,)]


@pytest.mark.parametrize(
    "body",
    [
        "[]",
        "{",
        '{"id": 1, "user": 1, "password": "x"}',
        json.dumps({"id": 1, "user": "u" * 101, "password": "x"}),
        json.dumps({"id": 1, "user": "u", "password": "p" * 201}),
        '{"id": 1}',
    ],
)
def test_junk_login_is_refused(signed_in, app, body):
    assert signed_in.post("/login", body).status == 400
    assert app.worker.asked == []


def test_unknown_order_is_not_found(signed_in):
    assert signed_in.post("/bench").status == 404


def test_oversized_order_is_refused(signed_in):
    assert signed_in.post("/login", "x" * 4001).status == 413


def test_playback_report_is_logged_without_unknown_fields(signed_in, log):
    assert signed_in.post("/seen", '{"player": "webrtc", "frames": 12, "other": "x"}').status == 204
    assert log == ["video: player=webrtc frames=12"]


def test_browser_report_is_logged(signed_in, log):
    assert signed_in.post("/can", '{"h264_mse": true, "h265_mse": "yes"}').status == 204
    assert log == ["browser can play: h265_mse=False h264_mse=True"]


def test_picture_is_passed_along(signed_in):
    answer = signed_in.get("/pic?id=3")
    assert (answer.status, answer.headers["Content-Type"], answer.body) == (200, "image/jpeg", b"\xff\xd8jpeg")


@pytest.mark.parametrize("number", ["", "-1", "999", "x", "%c2%b2"])
def test_odd_picture_number_is_not_found(signed_in, number):
    assert signed_in.get(f"/pic?id={number}").status == 404


def test_pages_may_not_be_framed_or_kept(phone):
    headers = phone.get("/").headers
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("size", [192, 512])
def test_app_icon_needs_no_sign_in(phone, size):
    answer = phone.get(f"/icon-{size}.png")
    assert (answer.status, answer.headers["Content-Type"]) == (200, "image/png")


def test_manifest_needs_no_sign_in(phone):
    assert json.loads(phone.get("/manifest.json").body)["name"] == "Field Check"
