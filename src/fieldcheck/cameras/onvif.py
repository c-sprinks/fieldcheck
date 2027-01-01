"""The parts of ONVIF that Cameras needs: requests, the camera's clock and its video profiles."""

import base64
import hashlib
import os
import re
import urllib.parse
from datetime import UTC, datetime
from xml.sax.saxutils import escape

from fieldcheck.cameras.client import fetch

DEV = "http://www.onvif.org/ver10/device/wsdl"
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
WS_SECURITY = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"

# More than this and the phone and the Wi-Fi can't keep up.
MAX_WIDTH, MAX_HEIGHT = 1280, 960


def security_header(user, password, when):
    """The WS-Security login: a digest of the password with a nonce and the time, never the password itself."""
    nonce = os.urandom(16)
    created = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (
        f'<s:Header><Security s:mustUnderstand="1" xmlns="{WS_SECURITY}wssecurity-secext-1.0.xsd"><UsernameToken>'
        f"<Username>{escape(user)}</Username>"
        f'<Password Type="{WS_SECURITY}username-token-profile-1.0#PasswordDigest">{digest}</Password>'
        f'<Nonce EncodingType="{WS_SECURITY}soap-message-security-1.0#Base64Binary">'
        f"{base64.b64encode(nonce).decode()}</Nonce>"
        f'<Created xmlns="{WS_SECURITY}wssecurity-utility-1.0.xsd">{created}</Created>'
        "</UsernameToken></Security></s:Header>"
    )


def soap(url, body, user=None, password=None, when=None):
    """One request -> (status, answer, headers). when = the time to stamp the login with, the camera's own clock:
    a camera refuses a right password with a wrong time."""
    header = security_header(user, password, when or datetime.now(UTC)) if user else ""
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        f"{header}<s:Body>{body}</s:Body></s:Envelope>"
    )
    return fetch(url, envelope.encode(), content_type="application/soap+xml; charset=utf-8")


def tag(xml, name):
    """The text of the first element with that name, whatever its namespace prefix, or ""."""
    match = re.search(rf"<(?:\w+:)?{name}(?:\s[^>]*)?>([^<]*)<", xml)
    return match.group(1).strip() if match else ""


def ask_clock(url):
    """The camera's answer about its date and time. Every ONVIF camera gives it without a login."""
    status, answer, _ = soap(url, f'<GetSystemDateAndTime xmlns="{DEV}"/>')
    return status, answer


def read_time(answer, name):
    """UTCDateTime or LocalDateTime out of a clock answer, or None."""
    match = re.search(rf"<(?:\w+:)?{name}\b.*?</(?:\w+:)?{name}>", answer, re.S)
    if not match:
        return None
    try:
        parts = [int(tag(match.group(0), part)) for part in ("Year", "Month", "Day", "Hour", "Minute", "Second")]
        return datetime(*parts, tzinfo=UTC)
    except ValueError:
        return None


def onvif_clock(url):
    """-> (the camera's UTC time or None, why there is none)"""
    status, answer = ask_clock(url)
    utc = read_time(answer, "UTCDateTime")
    if utc:
        return utc, ""
    return None, f"HTTP {status}" if status else "no answer"


def onvif_times(base):
    """-> [UTC, what the camera shows on its own wall clock], either can be None"""
    _, answer = ask_clock(base)
    return [read_time(answer, "UTCDateTime"), read_time(answer, "LocalDateTime")]


def grab_profiles(xml):
    """GetProfiles answer -> [(token, encoding, width, height)]"""
    profiles = []
    for token, body in re.findall(
        r'<(?:\w+:)?Profiles\b[^>]*?\btoken="([^"]+)"[^>]*>(.*?)</(?:\w+:)?Profiles>', xml, re.S
    ):
        encoder = re.search(
            r"<(?:\w+:)?VideoEncoderConfiguration\b.*?</(?:\w+:)?VideoEncoderConfiguration>", body, re.S
        )
        if encoder:
            video = encoder.group(0)
            encoding = tag(video, "Encoding").upper()
            profiles.append((token, encoding, int(tag(video, "Width") or 0), int(tag(video, "Height") or 0)))
    return profiles


def best_profile(profiles):
    """The biggest H.264 picture the phone can keep up with, else the smallest H.264, else None."""
    h264 = sorted((p for p in profiles if p[1] == "H264"), key=lambda p: p[2] * p[3])
    fitting = [p for p in h264 if p[2] <= MAX_WIDTH and p[3] <= MAX_HEIGHT]
    if fitting:
        return fitting[-1]
    return h264[0] if h264 else None


def at(url, ip):
    """The same address on the IP we reach the camera by: cameras often name another one of theirs."""
    parts = urllib.parse.urlsplit(url)
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        port = ""
    return urllib.parse.urlunsplit((parts.scheme, ip + port, parts.path, parts.query, ""))
