"""mDNS: reading replies, and looking up who sent them."""

import socket
import struct

from fieldcheck.network import arp, mdns

from .samples import CAMERA

ADDRESS_RECORD = b"\x03cam\x05local\0" + struct.pack("!HHIH", 1, 1, 120, 4) + socket.inet_aton("10.0.0.9")
PARSED = (("cam", "local"), 1, "10.0.0.9")


def reply(*records):
    return struct.pack("!6H", 0, 0x8400, 0, len(records), 0, 0) + b"".join(records)


def test_reads_every_record():
    assert mdns._dns_records(reply(ADDRESS_RECORD, ADDRESS_RECORD)) == [PARSED, PARSED]


def test_reply_that_is_cut_off_keeps_what_was_read():
    assert mdns._dns_records(reply(ADDRESS_RECORD, ADDRESS_RECORD[:-2])) == [PARSED]


def test_every_name_is_listed_when_mac_lookups_are_slow(zero):
    found = [(f"cam{n}", "_http", [f"10.0.0.{n}"]) for n in range(10, 40)]

    def slow_lookup(ip):
        zero.clock.advance(1)
        return CAMERA

    zero.use_real(mdns, "mdns_devices")
    zero.replace(mdns, "dnssd", lambda secs: found)
    zero.replace(arp, "mac_of", slow_lookup)
    start = zero.clock.now
    assert len(mdns.mdns_devices()) == len(found)
    assert zero.clock.now - start <= mdns.MAC_LOOKUP_S
