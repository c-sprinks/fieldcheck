"""Requests to a camera, against small HTTP and RTSP servers on this computer."""

import hashlib
import itertools
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fieldcheck.cameras import client

LOG_IN_FIRST = b"<html>401 Unauthorized</html>"  # real cameras send a page along with the refusal


class CameraPages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def challenge(self, *offers):
        self.send_response(401)
        for offer in offers:
            self.send_header("WWW-Authenticate", offer)
        self.send_header("Content-Length", str(len(LOG_IN_FIRST)))
        self.end_headers()
        self.wfile.write(LOG_IN_FIRST)

    def redirect(self, target):
        self.send_response(302)
        self.send_header("Location", target)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def body(self, data):
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def endless(self):
        self.send_response(200)
        self.end_headers()
        try:
            while True:
                self.wfile.write(b"x" * 65536)
        except OSError:
            pass

    def cut_short(self):
        self.send_response(200)
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.write(b"abc")

    def do_GET(self):
        login = self.headers.get("Authorization", "")
        self.server.seen.append((self.path, login))
        if self.path == "/digest" and not login:
            self.challenge('Digest realm="r", nonce="n", qop="auth"')
        elif self.path == "/digest":
            self.body(b"in")
        elif self.path == "/refused":
            self.challenge('Digest realm="r", nonce="n"')
        elif self.path == "/elsewhere":
            self.redirect(f"http://localhost:{self.server.server_port}/secret")
        elif self.path == "/moved":
            self.redirect("/plain")
        elif self.path == "/endless":
            self.endless()
        elif self.path == "/short":
            self.cut_short()
        elif self.path == "/garbage":
            self.wfile.write(b"garbage\r\n\r\n")
        else:
            self.body(b"plain")


@pytest.fixture
def web():
    server = ThreadingHTTPServer(("127.0.0.1", 0), CameraPages)
    server.seen = []
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


def test_page_that_comes_with_a_refusal_is_read(web):
    status, body, headers = client.request(web.url + "/refused")
    assert (status, body) == (401, LOG_IN_FIRST.decode())
    assert headers["WWW-Authenticate"].startswith("Digest")


def md5(*parts):
    return hashlib.md5(":".join(parts).encode()).hexdigest()


@pytest.fixture
def rtsp_server():
    """Start a camera that offers the given logins and accepts u / p over MD5 digest."""
    listeners = []

    def start(*offers):
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)
        logins = []

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                request = conn.recv(4096).decode()
                login = [line for line in request.split("\r\n") if line.startswith("Authorization")]
                logins.extend(login)
                uri = request.split(" ")[1]
                expected = md5(md5("u", "R", "p"), "md5nonce", md5("DESCRIBE", uri))
                if login and expected in login[0]:
                    sdp = "a=rtpmap:96 H264/90000\r\n"
                    answer = f"RTSP/1.0 200 OK\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}"
                else:
                    challenges = "".join(f"WWW-Authenticate: {offer}\r\n" for offer in offers)
                    answer = f"RTSP/1.0 401 Unauthorized\r\n{challenges}\r\n"
                conn.sendall(answer.encode())
                conn.close()

        threading.Thread(target=serve, daemon=True).start()
        return f"rtsp://127.0.0.1:{listener.getsockname()[1]}/x", logins

    yield start
    for listener in listeners:
        listener.close()


@pytest.fixture
def one_connection_camera():
    """A camera like Hanwha's: each connection gets its own nonce, and only that connection may answer it."""
    listener = socket.create_server(("127.0.0.1", 0))
    logins = []

    def talk(conn, nonce):
        with conn:
            while request := conn.recv(4096).decode():
                login = [line for line in request.split("\r\n") if line.startswith("Authorization")]
                logins.extend(login)
                uri = request.split(" ")[1]
                expected = md5(md5("u", "R", "p"), nonce, md5("DESCRIBE", uri))
                if login and expected in login[0]:
                    conn.sendall(b"RTSP/1.0 200 OK\r\n\r\n")
                else:
                    offer = f'WWW-Authenticate: Digest realm="R", nonce="{nonce}"'
                    conn.sendall(f"RTSP/1.0 401 Unauthorized\r\n{offer}\r\n\r\n".encode())

    def serve():
        for count in itertools.count():
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=talk, args=(conn, f"nonce{count}"), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    yield f"rtsp://127.0.0.1:{listener.getsockname()[1]}/x", logins
    listener.close()


BASIC_OFFER = 'Basic realm="R"'
MD5_OFFER = 'Digest realm="R", nonce="md5nonce", algorithm=MD5'
SHA_OFFER = 'Digest realm="R", nonce="shanonce", algorithm=SHA-256'


def test_digest_login(web):
    status, body, _ = client.fetch(web.url + "/digest", login=("u", "p"))
    assert (status, body) == (200, "in")


def test_refused_login_is_sent_once(web):
    status, _, _ = client.fetch(web.url + "/refused", login=("u", "p"))
    assert status == 401
    assert len([login for _, login in web.seen if login]) == 1


def test_redirect_to_another_host_is_not_followed(web):
    status, _, _ = client.fetch(web.url + "/elsewhere", login=("u", "p"))
    assert status == 302
    assert "/secret" not in [path for path, _ in web.seen]


def test_redirect_on_the_camera_is_followed(web):
    assert client.fetch(web.url + "/moved")[:2] == (200, "plain")


@pytest.mark.parametrize("raw", [True, False])
def test_endless_answer_is_cut_off(web, raw):
    started = time.monotonic()
    assert client.fetch(web.url + "/endless", raw=raw)[0] == 0
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("path", ["/short", "/garbage"])
def test_broken_answer_counts_as_no_answer(web, path):
    assert client.fetch(web.url + path)[0] == 0


def test_user_name_outside_latin_1(web):
    assert client.fetch(web.url + "/digest", login=("юзер", "p"))[0] == 200


@pytest.mark.parametrize("offers", [(MD5_OFFER,), (SHA_OFFER, MD5_OFFER), (BASIC_OFFER, MD5_OFFER)])
def test_video_login_picks_an_offer_it_can_answer(rtsp_server, offers):
    uri, logins = rtsp_server(*offers)
    assert client.rtsp_login(uri, "u", "p") == client.VideoAnswer("RTSP/1.0 200 OK", "H264/90000")
    assert len(logins) == 1
    assert "Digest" in logins[0]


def test_readable_password_is_not_sent_unless_allowed(rtsp_server):
    uri, logins = rtsp_server(BASIC_OFFER)
    assert client.rtsp_login(uri, "u", "p").clear_text_only
    assert logins == []


def test_readable_password_is_sent_when_allowed(rtsp_server):
    uri, logins = rtsp_server(BASIC_OFFER)
    client.rtsp_login(uri, "u", "p", clear_text=True)
    assert logins == ["Authorization: Basic dTpw"]


def test_video_login_stays_on_the_connection_that_asked(one_connection_camera):
    uri, logins = one_connection_camera
    assert client.rtsp_login(uri, "u", "p").status == "200"
    assert len(logins) == 1


def test_refused_video_login_is_sent_once(one_connection_camera):
    uri, logins = one_connection_camera
    assert client.rtsp_login(uri, "u", "wrong").status == "401"
    assert len(logins) == 1
