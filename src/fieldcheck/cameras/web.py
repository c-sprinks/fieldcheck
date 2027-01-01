"""The page the phone opens: signing in with a PIN or a QR code, and everything the page asks for afterwards."""

import hmac
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fieldcheck.cameras.log import log
from fieldcheck.cameras.pages import HOME, MANIFEST, sign_in_page
from fieldcheck.cameras.video import GO_PORT
from fieldcheck.errors import save_error
from fieldcheck.paths import ASSETS

PORT = 80
AT = "" if PORT == 80 else f":{PORT}"
NAME = socket.gethostname().lower()
COOKIE = "cc"
TRIES, PAUSE_S, MAX_PAUSE_S = 5, 30, 600
SEEN_S = 8  # a phone that asked for status this recently counts as connected
IDLE_S = 3600  # a phone that stayed away this long has to sign in again
MAX_BODY = 4000
SEEN_FIELDS = ("player", "size", "first", "seconds", "frames", "longest_gap", "restarts")
CAN_FIELDS = ("h265_webrtc", "h265_mse", "h264_webrtc", "h264_mse")


class Door:
    """The PIN, the QR code and the phones that are signed in. Closing the app signs every phone out."""

    def __init__(self):
        self.lock = threading.Lock()
        self.phones = {}  # cookie -> last time seen
        self.wrong = 0
        self.pause = PAUSE_S
        self.until = 0.0  # no PIN is taken before this time
        self.new_pin()
        self.new_ticket()

    def new_ticket(self):
        self.ticket = os.urandom(8).hex()

    def scan(self, ticket):
        """The QR code's way in -> cookie or "". The code is too long to guess, and used up by the first phone."""
        with self.lock:
            if not hmac.compare_digest(ticket.encode(), self.ticket.encode()):
                return ""
            self.new_ticket()
            return self.sign_in()

    def sign_in(self):
        cookie = os.urandom(16).hex()
        self.phones[cookie] = time.monotonic()
        return cookie

    def new_pin(self):
        self.pin = f"{int.from_bytes(os.urandom(4), 'big') % 10000:04d}"

    def wait_s(self):
        """Whole seconds until a PIN is taken again."""
        return max(0, int(self.until - time.monotonic() + 0.99))

    def too_many(self):
        return f"Too many wrong PINs. Wait {self.wait_s()} seconds, then use the new PIN on the Zero."

    def knock(self, typed):
        """Try a PIN -> (cookie, "") or ("", what to tell the phone)"""
        with self.lock:
            if self.wait_s():
                return "", self.too_many()
            if hmac.compare_digest(typed.strip().encode(), self.pin.encode()):
                self.wrong, self.pause = 0, PAUSE_S
                return self.sign_in(), ""
            self.wrong += 1
            if self.wrong >= TRIES:
                self.new_pin()
                self.wrong = 0
                self.until = time.monotonic() + self.pause
                self.pause = min(self.pause * 2, MAX_PAUSE_S)
                return "", self.too_many()
            left = TRIES - self.wrong
            return "", f"Wrong PIN. {left} {'try' if left == 1 else 'tries'} left."

    def knows(self, cookie):
        with self.lock:
            now = time.monotonic()
            self.phones = {phone: seen for phone, seen in self.phones.items() if now - seen < IDLE_S}
            if cookie not in self.phones:
                return False
            self.phones[cookie] = now
            return True

    def connected(self):
        """How many phones have the page open."""
        with self.lock:
            return sum(time.monotonic() - seen < SEEN_S for seen in self.phones.values())


class Listener(ThreadingHTTPServer):
    """The page on one network device. net = the app's Net: its door, its cameras and its status."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, dev, addr, net):
        self.dev, self.net = dev, net
        super().__init__((addr, PORT), Page)

    def server_bind(self):
        # Tied to the device, not just to its address: Linux would otherwise also answer a packet for the Wi-Fi address
        # that came in on the camera cable.
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.dev.encode())
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Not HTTPServer's own server_bind: it asks DNS for our name, which hangs without internet.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]

    def handle_error(self, request, client_address):
        error = sys.exception()
        if not isinstance(error, (ConnectionError, TimeoutError)):  # a phone that walked off mid-answer is not news
            save_error("phone page", error)

    def leave(self):
        self.shutdown()
        self.server_close()


class Page(BaseHTTPRequestHandler):
    """One request from a phone."""

    timeout = 15
    server_version = "FieldCheck"
    sys_version = ""

    def log_message(self, *a):
        pass

    def out(self, code, body=b"", kind="text/html; charset=utf-8", **more):
        """Send an answer. more = extra headers, with _ for -."""
        body = body.encode() if isinstance(body, str) else body
        headers = {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            **more,
        }
        self.send_response(code)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def let_in(self, cookie):
        """To the front page, signed in."""
        self.out(303, Location="/", Set_Cookie=f"{COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Lax")

    def ours(self):
        """Was one of our own names asked for? A web page elsewhere can point its name at the Zero to read this one."""
        host = self.headers.get("Host", "").lower().rsplit(":", 1)[0].rstrip(".")
        if host in (NAME, NAME + ".local", self.server.server_address[0]):
            return True
        return host.startswith(NAME + ".") and host.endswith(".ts.net")

    def from_our_page(self, origin):
        return urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")

    def known(self):
        """Is this phone signed in?"""
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return False
        return bool(cookie) and self.server.net.door.knows(cookie.value)

    def do_GET(self):
        if not self.ours():
            return self.out(421, "Wrong address.")
        path = self.path.split("?")[0]
        if path == "/manifest.json":
            return self.out(200, MANIFEST, "application/manifest+json")
        if icon := re.fullmatch(r"/icon-(192|512)\.png", path):
            return self.icon(icon.group(1))
        if path == "/":
            return self.out(200, HOME if self.known() else sign_in_page())
        if path.startswith("/q/"):
            return self.scanned(path.removeprefix("/q/"))
        if not self.known():
            return self.out(401)
        if path == "/pic":
            return self.picture()
        if path == "/ws":
            return self.video()
        if path == "/status":
            return self.out(200, json.dumps(self.server.net.status()), "application/json")
        self.out(404)

    def do_HEAD(self):
        """A phone peeking at a link, which must not use up the QR code."""
        self.out(200 if self.ours() else 421)

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        if not self.ours() or (origin and not self.from_our_page(origin)):
            return self.out(421, "Wrong address.")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self.out(413)
        body = self.rfile.read(length).decode("utf-8", "replace")
        if self.path == "/pin":
            return self.pin(body)
        self.out(self.order(body) if self.known() else 401)

    def icon(self, size):
        try:
            with open(f"{ASSETS}/icon-{size}.png", "rb") as f:
                self.out(200, f.read(), "image/png")
        except OSError:
            self.out(404)

    def scanned(self, ticket):
        """The address in the QR code was opened."""
        if self.known():
            return self.out(303, Location="/")
        cookie = self.server.net.door.scan(ticket)
        log("phone", self.client_address[0], "on", self.server.dev, "QR code", "ok" if cookie else "refused")
        if cookie:
            return self.let_in(cookie)
        self.out(403, sign_in_page("That code was already used. Scan the one on the Zero now, or type the PIN."))

    def pin(self, body):
        typed = urllib.parse.parse_qs(body).get("pin", [""])[0]
        cookie, problem = self.server.net.door.knock(typed)
        log("phone", self.client_address[0], "on", self.server.dev, "PIN ok" if cookie else "PIN refused")
        if cookie:
            return self.let_in(cookie)
        self.out(403, sign_in_page(problem))

    def picture(self):
        """One still for the grid."""
        number = urllib.parse.parse_qs(self.path.partition("?")[2]).get("id", [""])[0]
        jpeg = self.server.net.worker.still_picture(int(number)) if number.isdecimal() else None
        if jpeg:
            self.out(200, jpeg, "image/jpeg")
        else:
            self.out(404 if self.known() else 401)

    def order(self, body):
        """Do what a signed-in phone asks -> HTTP status. Never log the body: it can hold the camera's login."""
        worker = self.server.net.worker
        without_details = {
            "/forget": worker.forget_login,
            "/back": worker.show_grid,
            "/again": worker.look_for_more,
        }
        try:
            order = json.loads(body or "{}")
            if self.path == "/login":
                user, password = text_field(order, "user", 100), text_field(order, "password", 200)
                on_every_camera, clear_text = order.get("all") is True, order.get("clear") is True
                worker.jobs.ask(worker.log_in, int(order["id"]), user, password, on_every_camera, clear_text)
            elif self.path == "/pick":
                worker.jobs.ask(worker.open, int(order["id"]))
            elif self.path in without_details:
                worker.jobs.ask(without_details[self.path])
            elif self.path == "/seen":  # how the video really played on the phone
                log("video:", " ".join(f"{name}={str(order[name])[:12]}" for name in SEEN_FIELDS if name in order))
            elif self.path == "/can":  # which players the browser has, to know who could watch H.265
                players = [f"{name}={order[name] is True}" for name in CAN_FIELDS if name in order]
                log("browser can play:", " ".join(players))
            else:
                return 404
        except (ValueError, KeyError, TypeError):
            return 400
        return 204

    def video(self):
        """Join the phone's web socket to go2rtc's. Browsers let any web page open one, so the origin is checked."""
        if not self.known() or not self.from_our_page(self.headers.get("Origin", "")):
            return self.out(401)
        self.close_connection = True
        try:
            player = socket.create_connection(("127.0.0.1", GO_PORT), 5)
        except OSError:
            return self.out(503)
        phone = self.connection
        phone.settimeout(None)
        player.settimeout(None)
        # A phone that walked away is noticed in about 40 seconds.
        phone.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        phone.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 20)
        phone.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
        phone.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
        handshake = [
            "GET /api/ws?src=cam HTTP/1.1",
            f"Host: 127.0.0.1:{GO_PORT}",
            "Connection: Upgrade",
            "Upgrade: websocket",
            *(f"{name}: {value}" for name, value in self.headers.items() if name.lower().startswith("sec-websocket-")),
        ]
        player.sendall(("\r\n".join(handshake) + "\r\n\r\n").encode())
        back = threading.Thread(target=pump, args=(phone, player), daemon=True)
        back.start()
        pump(player, phone)
        back.join(3)
        player.close()


def text_field(order, name, longest):
    """A text the phone sent, or ValueError."""
    text = order[name]
    if not isinstance(text, str) or len(text) > longest:
        raise ValueError(name)
    return text


def pump(source, target):
    """Pass everything along until one side stops, then hang up on both."""
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    for sock in (source, target):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
