"""Listening for devices: reading tcpdump's output as it comes in."""

import os
import subprocess
import threading
from types import SimpleNamespace

import pytest

from fieldcheck.network import sweep
from fieldcheck.network.progress import DIRECT_GO

from .samples import CAMERA, ROUTER
from .zero import ZERO_MAC

RECORDER = "00:09:5b:00:00:09"
ONE_PACKET = f"""\
12:00:00.4 {CAMERA} > 01:00:5e:00:00:fb, ethertype IPv4 (0x0800), length 100: (tos 0x0)
    192.168.7.7.5353 > 224.0.0.251.5353: 0 PTR
"""


class Capture:
    """A tcpdump whose output the test writes."""

    def __init__(self):
        reader, self._writer = os.pipe()
        self.process = SimpleNamespace(
            stdout=os.fdopen(reader, "rb"), terminate=lambda: None, kill=lambda: None, wait=lambda timeout: 0
        )

    def write(self, text):
        os.write(self._writer, text.encode())

    def end(self):
        os.close(self._writer)


@pytest.fixture
def capture(zero, monkeypatch):
    tcpdump = Capture()
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: tcpdump.process)
    zero.use_real(sweep, "listen_for_devices")
    return tcpdump


def after(secs, call):
    threading.Timer(secs, call).start()


def test_router_is_known_by_its_own_address_only(capture):
    """Answers to the Zero's own internet traffic come through the router and carry other people's addresses."""
    capture.write(f"""\
12:00:00.1 {ROUTER} > {ZERO_MAC}, ethertype IPv4 (0x0800), length 66: (tos 0x0, ttl 64, length 52)
    203.0.113.10.443 > 10.0.0.5.5555: Flags [.], length 0
12:00:00.2 {ROUTER} > ff:ff:ff:ff:ff:ff, ethertype ARP (0x0806), length 60: Request who-has 10.0.0.5 tell 10.0.0.1
12:00:00.3 {ROUTER} > {ZERO_MAC}, ethertype IPv4 (0x0800), length 342: (tos 0x0)
    10.0.0.1.67 > 10.0.0.5.68: BOOTP/DHCP, Reply, length 300
\t    DHCP-Message (53), length 1: ACK
""")
    capture.end()
    router = sweep.listen_for_devices(5)[ROUTER]
    assert router["ips"] == {"10.0.0.1"}
    assert not router["dhcp"]


def test_device_asking_for_dhcp_is_noticed(capture):
    capture.write(f"""\
12:00:00.5 {RECORDER} > ff:ff:ff:ff:ff:ff, ethertype IPv4 (0x0800), length 342: (tos 0x0)
    0.0.0.0.68 > 255.255.255.255.67: BOOTP/DHCP, Request from {RECORDER}, length 300
""")
    capture.end()
    recorder = sweep.listen_for_devices(5)[RECORDER]
    assert recorder["dhcp"]
    assert recorder["ips"] == set()


def test_device_that_speaks_once_is_heard(capture):
    capture.write(ONE_PACKET)
    after(0.3, DIRECT_GO.set)
    assert sweep.listen_for_devices(5)[CAMERA]["ips"] == {"192.168.7.7"}
    capture.end()


def test_line_that_arrives_in_two_pieces_is_read_whole(capture):
    middle_of_the_address = ONE_PACKET.index("192.168.7.7") + 9
    capture.write(ONE_PACKET[:middle_of_the_address])
    after(0.1, lambda: capture.write(ONE_PACKET[middle_of_the_address:]))
    after(0.4, DIRECT_GO.set)
    assert sweep.listen_for_devices(5)[CAMERA]["ips"] == {"192.168.7.7"}
    capture.end()
