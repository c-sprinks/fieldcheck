"""Borrowing a free address on a network that hands out none, by RFC 5227 (IPv4 Address Conflict Detection)."""

import ipaddress
import random
import re
import select
import threading
import time

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import arp_frame, arp_socket, wants
from fieldcheck.network.dhcp import other_dhcp_server
from fieldcheck.network.link import ADDR_WAIT_S, IFACE, LINK_UP, NET, link_state, may_borrow, routable_ip4
from fieldcheck.network.progress import collect
from fieldcheck.network.wire import wire_facts
from fieldcheck.screen import WARN
from fieldcheck.shell import read, sh

LAST_WAIT_S = 2.0  # RFC 5227 ANNOUNCE_WAIT: how long after the last question somebody may still object
ANNOUNCEMENTS = 2
ANNOUNCE_EVERY_S = 2
ADDRESS_SERVER_AT = "address server at"  # start of the reason not to borrow where one answered


def settle_net():
    """No address from the network: does anybody hand them out, and is there a live switch? Once per link-up."""
    if link_state()[0] and not routable_ip4() and not NET["settled"]:
        find_out_net()


def find_out_net():
    """Listen to the wire and ask for an address server at the same time, then fill in NET."""
    link = LINK_UP["changes"]
    just_up = time.monotonic() - LINK_UP["at"] < ADDR_WAIT_S
    listener = Lookup("Listening", _hear_network)
    server = other_dhcp_server()
    facts = collect(listener, wire_facts(""), "a switch may be missed", 15)
    if not link_state()[0] or LINK_UP["changes"] != link:
        return  # moved while we looked: that answer was for the old one
    if server is None:  # not the same as nobody answering
        why = "couldn't check for an address server"
    else:
        why = f"{ADDRESS_SERVER_AT} {server}" if server else ""
    switch = bool(facts["stp"] or facts["bridge"] or facts["vlans"] or len(facts["macs"]) > 2)
    NET.update(settled=True, hands_off=bool(why), why=why, switch=switch, early=just_up and switch and not server)


def _hear_network():
    me = read(f"/sys/class/net/{IFACE}/address").lower()
    return wire_facts(sh(f"timeout 6 tcpdump -l -n -e -v -i {IFACE} not ether src {me} 2>/dev/null", 12))


def nobody_has(ip):
    """RFC 5227 2.1.1: three questions 1 to 2 s apart, then 2 s more. False = somebody has it, or we couldn't ask.

    They don't wait for a running search, which asks 10 a second. The two together stay at 11 a second, and a switch
    that limits ARP shuts the port above 15.
    """
    try:
        sock = arp_socket()
    except OSError:
        return False
    try:
        for wait in (random.uniform(0, 1), random.uniform(1, 2), random.uniform(1, 2)):
            if _claimed_within(sock, ip, wait):
                return False
            sock.send(arp_frame(ip))
        return not _claimed_within(sock, ip, LAST_WAIT_S)
    except OSError:
        return False
    finally:
        sock.close()


def _claimed_within(sock, ip, secs):
    end = time.monotonic() + secs
    while (left := end - time.monotonic()) > 0:
        if select.select([sock], [], [], left)[0] and wants(sock.recv(100), (ip,)):
            return True
    return False


class Loan:
    """The addresses borrowed right now, one per /24.

    While one is out, a thread listens for anybody else using it and gives it back at once if so. A device that was
    switched off while we asked is only noticed when it comes on.
    """

    LAST = (247, 243, 238, 234, 229, 226)  # not round numbers: .250, .200 and .100 are what people give their recorders

    def __init__(self):
        self.taking = threading.Lock()  # held by take(), so two checks can't look for an address at the same time
        self.lock = threading.Lock()  # guards have and shut
        self.have = {}  # {"192.168.0": (address, mask)}
        self.lost = ""  # the address somebody else started using
        self.gone = threading.Event()  # set when nothing is borrowed any more; ends the listening thread
        self.shut = False  # the app is closing: lend nothing more
        self.on_lost = lambda: None  # called at once, from the listening thread

    def take(self, ip, mask=24, taken=()):
        """An address beside ip. -> (address, "") or ("", why not)"""
        net = ip.rsplit(".", 1)[0]
        with self.taking:
            if net in self.have:
                return self.have[net][0], ""
            link = LINK_UP["changes"]
            if NET["early"] and link_state()[0] and not routable_ip4():  # a device answered, so the port is open now
                find_out_net()
                NET["early"] = False
            if not may_borrow() or LINK_UP["changes"] != link:
                return "", NET["why"] if NET["hands_off"] else "the network changed"
            usual = [f"{net}.{last}" for last in self.LAST]
            candidates = [address for address in usual if address != ip and address not in taken]
            for address in candidates[:3]:
                if not nobody_has(address):
                    continue
                if not may_borrow() or LINK_UP["changes"] != link:
                    return "", "the network changed"
                why_not = self._put_on_port(net, address, mask)
                return ("", why_not) if why_not else (address, "")
        return "", "no free address found to use there"

    def _put_on_port(self, net, address, mask):
        """-> "" or why it could not be added"""
        with self.lock:
            if self.shut:
                return "closing"
            # Link scope does NOT stop avahi announcing the address; deny-interfaces=eth0 in avahi-daemon.conf does.
            added = sh(f"ip addr add {address}/{mask} dev {IFACE} label {IFACE}:dc scope link 2>&1; echo rc=$?")
            if "rc=0" not in added:
                return "the Zero couldn't get on its network"
            self.have[net] = (address, mask)
            self.lost = ""
            if len(self.have) == 1:
                self.gone = threading.Event()
                threading.Thread(target=self.watch, args=(self.gone,), daemon=True).start()
        return ""

    def watch(self, gone):
        """RFC 5227 2.3 and 2.4: say twice that we use it, then listen for as long as we do."""
        try:
            sock = arp_socket()
        except OSError:
            return
        said = {}  # {address: (times announced, when last)}
        try:
            while not gone.wait(0.05):
                self._announce(sock, said)
                if select.select([sock], [], [], 0.3)[0]:
                    claimed = wants(sock.recv(100), self._addresses())
                    if claimed:
                        self.lost = claimed  # first: whoever sees it gone must also see why
                        self.give_back(claimed)
                        self.on_lost()
        except OSError:
            pass
        finally:
            sock.close()

    def _addresses(self):
        return tuple(address for address, _ in list(self.have.values()))

    def _announce(self, sock, said):
        now = time.monotonic()
        for address in self._addresses():
            times, last = said.get(address, (0, 0.0))
            if times < ANNOUNCEMENTS and now - last >= ANNOUNCE_EVERY_S:
                said[address] = times + 1, now
                sock.send(arp_frame(address, address))

    def give_back(self, only="", for_good=False):
        """-> the ones that would not come off (none, normally). for_good = the app is closing: lend nothing more."""
        with self.lock:
            self.shut = self.shut or for_good
            left = []
            for net, (address, mask) in list(self.have.items()):
                if not only or address == only:
                    sh(f"ip addr del {address}/{mask} dev {IFACE} 2>&1")
                    del self.have[net]
                    if f"inet {address}/" in sh(f"ip -4 addr show {IFACE}"):
                        left.append(address)
            if not self.have:
                self.gone.set()
        return left


LOAN = Loan()


def borrow(ip, mask, work):
    """Run work() with the Zero on ip's network -> (what it returned or None, warnings only if something went wrong).

    On that network already: just run it. Else a free address is borrowed and kept until this check ends.
    """
    port_addresses = re.findall(r"inet (\d\S+/\d+)", sh(f"ip -4 addr show {IFACE}"))
    # Linux refuses a link-scope address beside ours on one subnet (handing out addresses, we are 192.168.250.1).
    if any(ipaddress.ip_address(ip) in ipaddress.ip_interface(port_address).network for port_address in port_addresses):
        lost_before = LOAN.lost
        got = work()
        return (None, address_lost()) if LOAN.lost and LOAN.lost != lost_before else (got, [])
    if routable_ip4():
        return None, [(WARN, "Not tested: on another network")]
    if ip.startswith("169.254."):
        return None, [(WARN, "Not tested: the Zero has no 169.254 address")]
    address, why_not = LOAN.take(ip, mask)
    if not address:
        return None, [(WARN, f"Not tested: {why_not}")]
    got = work()
    return (None, address_lost()) if LOAN.lost else (got, [])


def address_lost():
    return [
        (WARN, f"Not tested: another device started using {LOAN.lost}"),
        (None, "  the Zero let go of it. Run it again"),
    ]
