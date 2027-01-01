"""The makers' own search messages, and which address they leave from."""

import socket
import struct

import pytest

from fieldcheck.network import discovery
from fieldcheck.network.report import asked_blocks

from .samples import shown

HID_ANSWER = f"{discovery.HID_FIXED}\t00:06:8E:00:00:01\tHID Corporation"


def i_am(instance, routed=False):
    """A BACnet/IP I-Am from vendor 7. routed = it names the network behind a router it came from."""
    network = b"\x01\x08\x00\x05\x01\x0a" if routed else b"\x01\x00"
    device = b"\x10\x00\xc4" + ((8 << 22) | instance).to_bytes(4, "big")
    body = network + device + b"\x22\x05\xc4\x91\x03\x21\x07"
    return b"\x81\x0b" + (len(body) + 4).to_bytes(2, "big") + body


def node_status(*names):
    """A NetBIOS node status answer. names = (name, its last byte, belongs to a group)."""
    rows = [name.ljust(15).encode() + bytes([suffix, 0x84 if group else 0x04, 0]) for name, suffix, group in names]
    head = b"\x00\x01\x84\x00" + bytes(4) + b"\x00\x01" + bytes(2)
    record = b"\x20CK" + b"A" * 30 + b"\x00" + b"\x00\x21\x00\x01" + bytes(4) + b"\x00\xff"
    return head + bytes(12 - len(head)) + record + bytes([len(rows)]) + b"".join(rows) + bytes(46)


@pytest.fixture
def udp(zero, monkeypatch):
    """The answers waiting for the next search: (message, sender's address)."""
    answers = []

    class Socket:
        def __init__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        bind = settimeout = sendto = setsockopt

        def recvfrom(self, size):
            if answers:
                message, sender = answers.pop(0)
                return message, (sender, 47808)
            zero.clock.advance(0.5)
            raise TimeoutError

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", Socket)
    return answers


def onvif_answer(scopes):
    return f"<d:ProbeMatch><d:Scopes>{scopes}</d:Scopes><d:XAddrs>http://x/</d:XAddrs></d:ProbeMatch>".encode()


@pytest.mark.parametrize(
    "scopes, name_and_hardware",
    [
        (
            "onvif://www.onvif.org/type/video_encoder onvif://www.onvif.org/name/AXIS%20P3343"
            " onvif://www.onvif.org/hardware/P3343",
            ("AXIS P3343", "P3343"),
        ),
        ("onvif://www.onvif.org/hardware/DS-2CD2143", ("", "DS-2CD2143")),
        ("", ("", "")),
    ],
)
def test_onvif_answer_gives_name_and_hardware(zero, udp, scopes, name_and_hardware):
    udp.append((onvif_answer(scopes), "192.168.0.90"))
    zero.use_real(discovery, "onvif_probe")
    assert discovery.onvif_probe() == {"192.168.0.90": name_and_hardware}


def test_hid_controller_is_read_from_its_answer(zero, udp):
    udp += [
        (b"discovered;098;00-06-8E-00-00-01;North door;10.1.2.50;1;EdgePlus E400;2.3.1.603;2014-07-01;", "10.1.2.9"),
        (b"discover;013;", "10.1.2.7"),
        (b"discovered;020;00-06-8E-00-00-02;cut off", "10.1.2.8"),
    ]
    zero.use_real(discovery, "hid_probe")
    assert discovery.hid_probe() == [
        {
            "mac": "00:06:8e:00:00:01",
            "name": "North door",
            "ip": "10.1.2.50",
            "model": "EdgePlus E400",
            "fw": "2.3.1.603",
        }
    ]


def test_hid_answer_with_a_bad_mac_and_address_goes_by_its_sender(zero, udp):
    udp.append((b"discovered;098;$(id);door;300.1.1.1;1;V1000;2.2.7;2010-01-01;", "10.1.2.9"))
    zero.use_real(discovery, "hid_probe")
    (controller,) = discovery.hid_probe()
    assert (controller["mac"], controller["ip"]) == ("", "10.1.2.9")


SADP_ANSWER = (
    "<ProbeMatch><DeviceDescription>DS-2CD2143G2-I</DeviceDescription><MAC>44-19-b6-00-00-01</MAC>"
    "<IPv4Address>192.168.1.64</IPv4Address><SoftwareVersion>V5.7.1build 210621</SoftwareVersion>"
    "<Activated>false</Activated></ProbeMatch>"
)


def test_hikvision_camera_is_read_from_its_answer(zero, udp):
    our_own_question = discovery.SADP_PROBE.format(message_id="X")
    udp += [(our_own_question.encode(), "169.254.9.9"), (SADP_ANSWER.encode(), "10.0.0.7")]
    zero.use_real(discovery, "sadp_probe")
    (camera,) = discovery.sadp_probe()
    assert camera == {
        "ip": "192.168.1.64",
        "mac": "44:19:b6:00:00:01",
        "model": "DS-2CD2143G2-I",
        "fw": "V5.7.1build 210621",
        "activated": "false",
    }
    assert discovery.activation_lines(camera) == [discovery.NOT_ACTIVATED]


def test_hikvision_answer_without_the_details_goes_by_its_sender(zero, udp):
    udp.append((b"<ProbeMatch><DeviceType>12345</DeviceType></ProbeMatch>", "10.0.0.7"))
    zero.use_real(discovery, "sadp_probe")
    (recorder,) = discovery.sadp_probe()
    assert recorder == {"ip": "10.0.0.7", "mac": "", "model": "12345", "fw": "", "activated": ""}
    assert discovery.activation_lines(recorder) == []


def test_every_bacnet_panel_behind_one_address_is_kept(zero, udp):
    udp += [(i_am(1), "192.168.0.50"), (i_am(2, routed=True), "192.168.0.50"), (i_am(3, routed=True), "192.168.0.50")]
    zero.use_real(discovery, "bacnet_whois")
    assert discovery.bacnet_whois() == [
        {"ip": "192.168.0.50", "instance": 1, "vendor": 7, "routed": False},
        {"ip": "192.168.0.50", "instance": 2, "vendor": 7, "routed": True},
        {"ip": "192.168.0.50", "instance": 3, "vendor": 7, "routed": True},
    ]


def test_bacnet_panel_past_a_router_is_shown_as_such(zero):
    zero.bacnet = [{"ip": "192.168.0.50", "instance": 2, "vendor": 7, "routed": True}]
    result = shown(asked_blocks(discovery.asked_devices()))
    assert "BACnet dev 2 · Siemens" in result
    assert "Past router: this is the router's address" in result


def test_hid_fixed_address_is_asked_without_an_address_from_the_network(zero):
    zero.replies[discovery.HID_FIXED] = HID_ANSWER
    assert discovery.hid_fixed_macs() == ["00:06:8e:00:00:01"]


def test_hid_fixed_address_is_not_asked_on_a_network_that_gave_us_one(zero):
    """ARP inspection logs a question that comes from any other address."""
    zero.lease("10.0.0.5/24")
    assert discovery.hid_fixed_macs() == []
    assert not any("arp-scan" in command for command in zero.commands)


@pytest.mark.parametrize(
    "self_assigned, lease, sources",
    [
        (True, "10.0.0.5/24", ["10.0.0.5", "169.254.9.9"]),
        (True, "", ["169.254.9.9"]),
        (False, "", []),
    ],
)
def test_searches_leave_from_every_address_of_the_port(zero, self_assigned, lease, sources):
    if not self_assigned:
        zero.addresses.clear()
    if lease:
        zero.lease(lease)
    asked = []

    def ask(source):
        asked.append(source)
        return {}

    discovery.ask_from_each_address("", "", ask)
    assert discovery.probe_sources() == sources
    assert sorted(asked) == sorted(sources)


def test_answers_to_every_address_are_put_together(zero):
    zero.lease("10.0.0.5/24")
    answers = discovery.ask_from_each_address("", "", lambda source: {source: "camera"})
    assert answers == {"10.0.0.5": "camera", "169.254.9.9": "camera"}


def test_windows_pc_gives_its_own_name_and_not_its_domain(zero, udp):
    zero.lease("10.0.0.5/24")
    udp += [
        (node_status(("SHOP", 0x00, True), ("FRONT-DESK", 0x20, False), ("FRONT-DESK", 0x00, False)), "10.0.0.7"),
        (node_status(("STRANGER", 0x00, False)), "10.0.0.8"),
    ]
    zero.use_real(discovery, "netbios_names")
    assert discovery.netbios_names(["10.0.0.7", "10.0.0.9"]) == {"10.0.0.7": "FRONT-DESK"}


@pytest.mark.parametrize("size", [0, 12, 56, 57, 60, 74])
def test_name_answer_that_is_cut_off_has_no_name(size):
    assert discovery.parse_netbios(node_status(("FRONT-DESK", 0x00, False))[:size]) == ""


def test_name_question_is_the_one_windows_expects():
    """RFC 1002: a node status request for the name "*", each half of a byte sent as a letter from A on."""
    ask = discovery.NETBIOS_ASK
    _, flags, questions, answers, authorities, additionals = struct.unpack("!6H", ask[:12])
    name = b"*" + bytes(15)
    letters = "".join(chr(ord("A") + half) for byte in name for half in (byte >> 4, byte & 15))
    node_status_question, internet = 0x21, 1
    assert (flags, questions, answers, authorities, additionals) == (0, 1, 0, 0, 0)
    assert ask[12:] == b"\x20" + letters.encode() + b"\0" + struct.pack("!2H", node_status_question, internet)
