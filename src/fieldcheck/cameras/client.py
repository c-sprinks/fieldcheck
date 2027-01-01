"""Requests to a camera over HTTP and RTSP, with a login that is sent once.

urllib's own digest login isn't used because it sends a refused password six times, enough to lock some cameras.
"""

import base64
import contextlib
import hashlib
import http.client
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NamedTuple

TEXT_LIMIT = 2 * 1024 * 1024
PICTURE_LIMIT = 8 * 1024 * 1024
RTSP_LIMIT = 256 * 1024
TOTAL_S = 20  # for a whole answer; the socket timeout only covers one read
HASHES = {"MD5": hashlib.md5, "SHA-256": hashlib.sha256}


class SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect on the camera itself, never to another host: the login would go along."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_limited(response, limit):
    """The body, or OSError when it is too long or takes too long."""
    deadline = time.monotonic() + TOTAL_S
    body = bytearray()
    while chunk := response.read1(65536):
        body += chunk
        if len(body) > limit:
            raise OSError("answer too long")
        if time.monotonic() > deadline:
            raise OSError("answer took too long")
    if response.length:
        raise OSError("answer cut off")
    return bytes(body)


def request(url, data=None, headers=None, raw=False):
    """(status, body, headers). Status 0 means no usable answer, with the reason as the body."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), SameHostRedirects)
    try:
        try:
            response = opener.open(urllib.request.Request(url, data=data, headers=headers or {}), timeout=10)
        except urllib.error.HTTPError as error:
            response, raw = error, False  # not error.fp: that is closed as soon as the error is dropped
        with contextlib.closing(response):
            body = read_limited(response, PICTURE_LIMIT if raw else TEXT_LIMIT)
            return response.status, body if raw else body.decode("utf-8", "replace"), response.headers
    except (OSError, http.client.HTTPException, ValueError) as error:
        return 0, str(error), http.client.HTTPMessage()


def parse_digest(challenge):
    """The fields of one WWW-Authenticate line, or None when it isn't a digest offer we can answer."""
    scheme, _, rest = challenge.strip().partition(" ")
    if scheme.lower() != "digest":
        return None
    fields = {k.lower(): quoted or plain for k, quoted, plain in re.findall(r'([\w-]+)=(?:"([^"]*)"|([^\s,]+))', rest)}
    fields["algorithm"] = fields.get("algorithm", "MD5").upper()
    return fields if "nonce" in fields and fields["algorithm"] in HASHES else None


def digest_header(challenges, method, uri, user, password):
    """The Authorization value for a camera's digest offers, or "" when there is none to answer.
    Cameras may list several. MD5 is preferred because every one of them supports it."""
    offers = sorted(filter(None, map(parse_digest, challenges)), key=lambda f: f["algorithm"] != "MD5")
    if not offers:
        return ""
    offer = offers[0]

    def digest(*parts):
        return HASHES[offer["algorithm"]](":".join(parts).encode()).hexdigest()

    realm, nonce = offer.get("realm", ""), offer["nonce"]
    secret, target = digest(user, realm, password), digest(method, uri)
    fields = [f'username="{user}"', f'realm="{realm}"', f'nonce="{nonce}"', f'uri="{uri}"']
    if "algorithm=" in " ".join(challenges).lower():
        fields.append(f"algorithm={offer['algorithm']}")
    if "auth" in [q.strip() for q in offer.get("qop", "").split(",")]:
        client_nonce = os.urandom(8).hex()
        answer = digest(secret, nonce, "00000001", client_nonce, "auth", target)
        fields += ["qop=auth", "nc=00000001", f'cnonce="{client_nonce}"']
    else:
        answer = digest(secret, nonce, target)
    fields.append(f'response="{answer}"')
    if "opaque" in offer:
        fields.append(f'opaque="{offer["opaque"]}"')
    return "Digest " + ", ".join(fields)


def fetch(url, data=None, login=None, content_type=None, raw=False):
    """request(), answering the camera's digest challenge once with login = (user, password)."""
    headers = {"Content-Type": content_type} if content_type else {}
    status, body, answer = request(url, data, headers, raw)
    if not login or status != 401:
        return status, body, answer
    path = "/" + url.split("/", 3)[3]
    header = digest_header(answer.get_all("WWW-Authenticate") or [], "GET" if data is None else "POST", path, *login)
    if not header:
        return status, body, answer
    headers["Authorization"] = header.encode().decode("latin-1")  # http.client sends latin-1; the camera wants UTF-8
    return request(url, data, headers, raw)


class RtspConnection:
    """One connection to a camera's video port."""

    def __init__(self, uri):
        host, port = re.match(r"rtsp://([^/:]+)(?::(\d+))?", uri).groups()
        self.uri = uri
        self.requests = 0
        self.sock = socket.create_connection((host, int(port or 554)), 8)
        self.sock.settimeout(8)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.sock.close()

    def describe(self, authorization=""):
        """The camera's whole answer to DESCRIBE, as text."""
        self.requests += 1
        lines = [f"DESCRIBE {self.uri} RTSP/1.0", f"CSeq: {self.requests}", "Accept: application/sdp"]
        if authorization:
            lines.append(f"Authorization: {authorization}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        deadline = time.monotonic() + TOTAL_S
        answer = b""
        while len(answer) < RTSP_LIMIT and time.monotonic() < deadline:
            part = self.sock.recv(4096)
            answer += part
            head, end, body = answer.partition(b"\r\n\r\n")
            length = re.search(rb"(?i)content-length:\s*(\d+)", head)
            if not part or (end and len(body) >= int(length.group(1) if length else 0)):
                return answer.decode("utf-8", "replace")
        raise OSError("answer too long")


def describe_with_login(connection, authorization):
    """Answer the login on the connection that asked for it: Hanwha cameras refuse it on any other.
    A camera that hung up after asking gets a new connection."""
    try:
        answer = connection.describe(authorization)
    except ConnectionError:
        answer = ""
    if answer:
        return answer
    with RtspConnection(connection.uri) as fresh:
        return fresh.describe(authorization)


class VideoAnswer(NamedTuple):
    """What a video address said. clear_text_only = it only takes the password readable, so the login wasn't sent."""

    line: str  # its status line, or why there is none
    formats: str = ""
    clear_text_only: bool = False

    @property
    def status(self):
        """The number in the status line, as text, or ""."""
        if not self.line.startswith("RTSP/") or " " not in self.line:
            return ""
        return self.line.split(" ")[1]


def rtsp_login(uri, user, password, clear_text=False):
    """Ask a video address what it plays, logging in when it wants that -> VideoAnswer. Plays nothing.
    clear_text allows Basic, which sends the password readable, for cameras that offer nothing else."""
    if not re.match(r"rtsp://[^/:]+", uri):
        return VideoAnswer("not a video address")
    try:
        with RtspConnection(uri) as connection:
            answer = connection.describe()
            if answer.split(" ")[1:2] == ["401"]:
                challenges = re.findall(r"(?im)^WWW-Authenticate:\s*(.*?)\s*$", answer)
                header = digest_header(challenges, "DESCRIBE", uri, user, password)
                if not header and any(challenge.lower().startswith("basic") for challenge in challenges):
                    if not clear_text:
                        return VideoAnswer("only takes a readable password", clear_text_only=True)
                    header = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
                if header:
                    answer = describe_with_login(connection, header)
    except OSError as error:
        return VideoAnswer(f"no answer: {error}")
    formats = re.findall(r"a=rtpmap:\d+ (\S+)", answer)
    return VideoAnswer(answer.split("\r\n")[0], ", ".join(formats))
