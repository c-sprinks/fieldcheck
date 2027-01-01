"""Testing one device without a login: does it answer, which services are open, is it still factory-new.

There is one careful way for every network, because a technician can't know whose network it is or what guards it:
  - at most 10 ARP requests a second (Cisco Dynamic ARP Inspection allows 15 on an access port, then shuts it);
  - with an address from the network, only that address and only its own subnet are used;
  - with none, ask from 0.0.0.0 as a device does before it takes an address, and borrow a free one to talk (loan.py);
  - where an address server is there but gave us nothing, borrow nothing: that network decides who gets on.
"""

import os
import re
import shlex
import socket
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

from fieldcheck.network.link import IFACE, routable_ip4
from fieldcheck.network.loan import borrow
from fieldcheck.network.web_page import page_at
from fieldcheck.screen import OK, WARN
from fieldcheck.shell import sh

GENTLE_PORTS = "21,22,23,80,443,554,4050,4070,8000,8080,8443,37777"  # what field devices use
RTSP_PORT = 554
MAX_TESTED = 3  # of the devices a check finds; the rest are listed without tests
CLOCK_SLACK_S = 300
DAY_S = 86400
# What axis_login() says of a camera
NEEDS_SETUP = "new, needs setup"
PASSWORD_SET = "password already set"


@dataclass
class Answers:
    """What one address says without a login."""

    ping_ms: int = 0  # 0 = no answer
    http: bool = False
    https: bool = False
    login: str = ""  # whether a password was ever set, when it says so
    video: bool | None = None  # None = not a camera, so not asked
    clock: str = ""  # what is wrong with its clock


def answers_at(ip, brand):
    ping = re.search(r"= [\d.]+/([\d.]+)/", sh(f"ping -c 2 -i 0.3 -W 2 -I {IFACE} {ip}", 10))
    answers = Answers(ping_ms=max(1, round(float(ping.group(1)))) if ping else 0)
    answers.http = _has_web_page(f"http://{ip}/")
    answers.https = _has_web_page(f"https://{ip}/")
    if brand["group"] == "Camera":
        answers.video, date = rtsp_hello(ip)
        answers.clock = clock_wrong(date)
    if brand["name"] == "Axis" and (answers.http or answers.https):
        answers.login = axis_login(f"{'http' if answers.http else 'https'}://{ip}")
    return answers


def _has_web_page(url):
    code = sh(f"curl -q -sk -m 4 --interface {IFACE} -o /dev/null -w '%{{http_code}}' {url}", 8)
    return code not in ("", "000")


def rtsp_hello(ip):
    """(does the video service answer, the date it gives). Asks what it supports, never opens a stream (RFC 2326)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, IFACE.encode())
        sock.settimeout(2)
        sock.connect((ip, RTSP_PORT))
        sock.sendall(f"OPTIONS rtsp://{ip}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        reply = sock.recv(2000).decode(errors="replace")
    except OSError:
        return False, ""
    finally:
        sock.close()
    date = re.search(r"(?im)^Date:\s*(.+?)\s*$", reply)
    return reply.startswith("RTSP/"), date.group(1) if date else ""


def clock_wrong(date):
    """What is wrong with the device's clock, "" if it is right, unknown, or the Zero can't judge."""
    try:
        there = parsedate_to_datetime(date).timestamp()
    except (TypeError, ValueError):
        return ""
    off = abs(there - time.time())
    if off <= CLOCK_SLACK_S:
        return ""
    # The Zero's own clock may be wrong with no internet: then only a date older than this program counts.
    if there > os.path.getmtime(__file__) and "yes" not in sh("timedatectl show -p NTPSynchronized"):
        return ""
    if off >= DAY_S:
        return "says " + datetime.fromtimestamp(there).strftime("%b %d, %Y").replace(" 0", " ")
    return f"off by {int(off // 3600)} h {int(off % 3600 // 60)} min"


def axis_login(url):
    """Has someone set a password?

    AXIS OS 9.50 and newer: systemready.cgi says so without a login (documented by Axis). Older: a start page that asks
    for a login means set. A start page that points at pwdroot is read as not set yet; Axis doesn't document that one
    and it was never seen on a real camera.
    """
    get = f"curl -q -sk -m 5 --interface {IFACE} "
    ready = sh(
        get
        + '-H \'Content-Type: application/json\' -d \'{"apiVersion":"1.0","method":"systemready"}\' '
        + f"{url}/axis-cgi/systemready.cgi",
        8,
    )
    needs_setup = re.search(r'"needsetup"\s*:\s*"(yes|no)"', ready)
    if needs_setup:
        return NEEDS_SETUP if needs_setup.group(1) == "yes" else PASSWORD_SET
    start = re.search(r'(?i)http-equiv="?refresh"?[^>]*url=([^"\'>\s]+)', sh(get + url + "/", 8))
    if not start:
        return ""
    page = start.group(1)
    if "pwdroot" in page.lower():
        return NEEDS_SETUP
    if not page.startswith("/"):
        return ""
    address = shlex.quote(f"{url}/{page.lstrip('/')}")  # the camera wrote this, and it goes into a shell command
    code = sh(get + f"--globoff -o /dev/null -w '%{{http_code}}' {address}", 8)
    return PASSWORD_SET if code.strip() == "401" else ""


def poke(brand):
    """Test the maker's factory address -> (answers_at() or None, warnings)."""
    return borrow(brand["try"], brand["mask"], lambda: answers_at(brand["try"], brand))


def port_lines(ip):
    """Result lines: open TCP ports, web title, certificate owner. 20 packets/s at most.

    On a network that gave us an address, only the ports a field device uses: a top-100 SYN sweep is the textbook IDS
    alert.
    """
    gentle = bool(routable_ip4())
    scan = f"nmap -Pn -n -T3 --max-rate 20 -e {IFACE} {'-p ' + GENTLE_PORTS if gentle else '--top-ports 100'} {ip}"
    ports = re.findall(r"^(\d+)/tcp\s+open\s+\S+", sh(scan + " 2>/dev/null", 60), re.M)
    none_open = "none of the usual ones" if gentle else "none of the usual 100"
    text = "Open ports: " + (" ".join(ports) or none_open)
    if len(text) > 45:
        text = text[:42].rsplit(" ", 1)[0] + " ..."
    out = [(OK if ports else WARN, text)]
    title = _web_title(ip)
    if title:
        out.append((None, f"Web title: {title[:34]}"))
    owner = _certificate_owner(ip) if "443" in ports else ""
    if owner:
        out.append((None, f"Certificate: {owner[:32]}"))
    return out


def _web_title(ip):
    """The page's title, or ""."""
    return page_at(f"https://{ip}/")[1] or page_at(f"http://{ip}/")[1]


def _certificate_owner(ip):
    """The organization, else the common name, or ""."""
    subject = sh(
        f"curl -q -sk -m 6 --interface {IFACE} -o /dev/null -w '%{{certs}}' https://{ip}/"
        " | openssl x509 -noout -subject 2>/dev/null",
        10,
    )
    for field in ("O", "CN"):
        owner = re.search(rf"\b{field} ?= ?([^,/]*)", subject)
        if owner and owner[1].strip():
            return owner[1].strip()
    return ""


def look_at(ip, ips, brand):
    """Test one device: -> ({ip: answers_at()}, port + warning lines)."""
    got, notes = borrow(ip, 24, lambda: (answers_at(ip, brand), port_lines(ip)))
    web, ports = ({ip: got[0]}, got[1]) if got else ({}, [])
    if routable_ip4():
        return web, ports + notes
    if "inet 169.254." in sh(f"ip -4 addr show {IFACE}"):
        for other in ips:
            if other.startswith("169.254.") and other not in web:
                web[other] = answers_at(other, brand)
    return web, ports + notes
