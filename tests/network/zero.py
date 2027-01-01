"""A pretend CardputerZero: the wired port, the network behind it, the clock, the keypad and somebody using them."""

import contextlib
import copy
import os
import re
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

from fieldcheck import keys, shell
from fieldcheck.network import app, arp, dhcp, discovery, handoff, link, loan, mdns, probe, records, run, sweep

ZERO_MAC = "aa:aa:aa:aa:aa:aa"
SELF_ASSIGNED = "inet 169.254.9.9/16 brd 169.254.255.255 scope link noprefixroute eth0"
MAKERS = {
    "BC3400": "IEEE REGISTRATION AUTHORITY",
    "BC34000": "Q-PRODUCTS a. s.",
    "BC34003": "Altronix , Corp",
    "004084": "Honeywell",
    "00095B": "Netgear",
    "FCECDA": "Ubiquiti Inc",
    "ACCC8E": "Axis Communications AB",
    "001122": "Honeywell",
    "18B169": "SonicWall",
}


def wait_until(condition, timeout=5):
    """Give the app's own threads real time to get there."""
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.005)


class Clock:
    """Stands in for the time module. Sleeping moves it on at once."""

    GIVE_UP = 3600  # far longer than any check

    def __init__(self):
        self.now = self.started = 1000.0
        self.epoch = 1.8e9
        self.on_sleep = []
        self._lock = threading.Lock()

    def monotonic(self):
        return self.now

    def time(self):
        return self.epoch + self.now

    def advance(self, secs):
        with self._lock:
            self.now += secs

    def sleep(self, secs):
        assert self.now - self.started < self.GIVE_UP, "the check never ends"
        self.advance(secs)
        time.sleep(0.0005)  # let the other threads run
        for call in list(self.on_sleep):
            call()


class Server:
    """The dnsmasq process the app starts to hand out addresses."""

    pid = 1

    def __init__(self, clock, command, starts=True):
        self.clock, self.command = clock, command
        self.started_at, self.stopped_at = clock.now, None if starts else clock.now

    def poll(self):
        return None if self.stopped_at is None else 0

    def terminate(self):
        self.stopped_at = self.clock.now

    kill = terminate

    def wait(self, timeout=None):
        return 0


class Zero:
    """The wired port and what is on the wire. A test describes its network by setting the attributes."""

    def __init__(self, monkeypatch, folder):
        self.monkeypatch = monkeypatch
        self.originals = {}
        self.clock = Clock()
        self.commands = []
        self.replies = {}  # part of a command -> what it prints, or a function that gets the command

        self.addresses = [SELF_ASSIGNED]
        self.plugged_in = True
        self.link_changes = 1
        self.traffic = ""  # what tcpdump prints
        self.devices = {}  # address -> (MAC, maker), as arp-scan finds them
        self.dhcp_servers = []
        self.dhcp_check_works = True
        self.owners = {}  # address -> MACs that say it is theirs
        self.owner_questions = []
        self.is_free = lambda ip: True
        self.leases = ""  # what our own DHCP server has given out
        self.servers = []
        self.server_starts = True

        self.heard = {}  # what listening for devices brings, see heard()
        self.while_listening = lambda: None
        self.named = []  # mDNS: (name, MAC, addresses)
        self.onvif = {}  # address -> (name, hardware)
        self.hid = []
        self.hikvision = []
        self.bacnet = []
        self.computers = {}  # address -> the name Windows gives
        self.asked_for_name = []

        self._replace_machine(folder)
        self._replace_finders()

    def _replace_machine(self, folder):
        path_exists = os.path.exists
        self.monkeypatch.setattr(
            os.path, "exists", lambda path: str(path).startswith("/sys/class/net/") or path_exists(path)
        )
        self.monkeypatch.setattr(subprocess, "Popen", self._popen)
        self.replace(link, "time", self.clock)
        self.replace(shell, "sh", self._sh)
        self.replace(shell, "read", self._read)
        self.replace(run, "LOCK", str(folder / "fieldcheck.lock"))
        self.replace(handoff, "HANDOFF", str(folder / "cameras.json"))
        self.monkeypatch.setattr(records.LOGS, "folder", str(folder / "logs"))

    def _replace_finders(self):
        self.replace(sweep, "listen_for_devices", self._listen)
        self.replace(mdns, "mdns_devices", lambda *args: self.named)
        self.replace(discovery, "onvif_probe", lambda *args: self.onvif)
        self.replace(discovery, "hid_probe", lambda *args: self.hid)
        self.replace(discovery, "sadp_probe", lambda *args: self.hikvision)
        self.replace(discovery, "bacnet_whois", lambda *args: self.bacnet)
        self.replace(discovery, "netbios_names", self._netbios_names)
        self.replace(probe, "rtsp_hello", lambda ip: (False, ""))
        self.replace(arp, "oui_table", lambda: MAKERS)
        self.replace(arp, "arp_owners", self._arp_owners)
        self.replace(loan, "nobody_has", lambda ip: self.is_free(ip))

    def replace(self, home, name, fake):
        """Replace a name in every module that took it from home: each one keeps its own reference."""
        current = getattr(home, name)
        self.originals.setdefault((home.__name__, name), current)
        for module_name, module in list(sys.modules.items()):
            if module_name.startswith("fieldcheck.") and vars(module).get(name) is current:
                self.monkeypatch.setattr(module, name, fake)

    def use_real(self, home, name):
        self.replace(home, name, self.originals[home.__name__, name])

    def on_command(self, part, do):
        """Call do each time a command with part in it runs. The command prints nothing."""

        def reply(command):
            do()
            return ""

        self.replies[part] = reply

    # What the network does

    def lease(self, address, flags="dynamic "):
        """The network gives the Zero an address."""
        self.addresses.append(f"inet {address} brd 1.1.1.1 scope global {flags}noprefixroute eth0")

    def unplug(self):
        self.plugged_in = False
        self.link_changes += 1

    def plug_in(self):
        self.plugged_in = True
        self.link_changes += 1

    def move_cable(self):
        """Out of one port and into another between two looks at the link."""
        self.link_changes += 2
        self.addresses = [line for line in self.addresses if "scope global" not in line]

    def already_checked(self):
        """This link has been looked at: nobody hands out addresses here."""
        link.link_state()
        link.NET.update(settled=True, hands_off=False)

    def while_serving(self, after, do):
        """Call do once, that many seconds after the app first starts handing out addresses."""

        def check():
            if self.servers and self.clock.now - self.servers[0].started_at >= after:
                self.clock.on_sleep.remove(check)
                do()

        self.clock.on_sleep.append(check)

    # What the app did

    @property
    def serving(self):
        return any(server.poll() is None for server in self.servers)

    @property
    def range_searches(self):
        """The arp-scan commands that asked a whole range."""
        return [c for c in self.commands if "arp-scan -I" in c and "/24" in c]

    @property
    def searched(self):
        """The ranges asked, in order: ["192.168.0", ...]."""
        return [re.search(r"(\d+\.\d+\.\d+)\.0/24", c)[1] for c in self.range_searches]

    @property
    def searched_gently(self):
        """There was a search, and every one stayed at 10 requests a second."""
        scans = [c for c in self.commands if "arp-scan" in c and "pkill" not in c]
        return bool(self.range_searches) and all("--interval=100 " in c for c in scans)

    @property
    def borrowed(self):
        """Every address the app took for itself, in order: ["192.168.0.247/24", ...]."""
        return [re.search(r"add (\S+)", c)[1] for c in self.commands if "addr add" in c and "eth0:dc" in c]

    @property
    def still_borrowing(self):
        return any(line.endswith("eth0:dc") for line in self.addresses)

    @property
    def tested_a_device(self):
        return any("nmap -Pn" in c for c in self.commands)

    # The replacements

    def _listen(self, secs=None):
        self.while_listening()
        return copy.deepcopy(self.heard)

    def _arp_owners(self, ips, now=False):
        self.owner_questions.extend(ips)
        return {ip: set(self.owners.get(ip, ())) for ip in ips}

    def _netbios_names(self, ips, timeout=2):
        self.asked_for_name.extend(ips)
        return {ip: name for ip, name in self.computers.items() if ip in ips}

    def _popen(self, command, **kwargs):
        assert "/usr/sbin/dnsmasq" in command, f"a real command would have run: {command}"
        self.servers.append(Server(self.clock, command, self.server_starts))
        return self.servers[-1]

    def _read(self, path, default=""):
        if path == dhcp.LEASES:
            return self.leases
        if path.startswith("/sys/class/net/"):
            wanted = path.rsplit("/", 1)[1]
            port = {
                "carrier": str(int(self.plugged_in)),
                "carrier_changes": str(self.link_changes),
                "address": ZERO_MAC,
            }
            return port.get(wanted, "1000")
        return self.originals["fieldcheck.shell", "read"](path, default)

    def _sh(self, command, timeout=30):
        self.commands.append(command)
        for part, reply in self.replies.items():
            if part in command:
                return reply(command) if callable(reply) else reply
        simulated = {
            "ip -4 addr": self._show_addresses,
            "ip addr add": self._add_address,
            "ip addr del": self._remove_address,
            "broadcast-dhcp-discover": self._ask_for_dhcp,
            "tcpdump": self._capture,
            "arp-scan -I": self._arp_scan,
        }
        for part, simulate in simulated.items():
            if part in command and "pkill" not in command:
                return simulate(command)
        if "ping" in command:
            return "rtt min/avg/max/mdev = 0.1/1.0/2.0/0.1 ms"
        return "200" if "http_code" in command else ""

    def _show_addresses(self, command):
        return "2: eth0: <UP>\n" + "\n".join(f"    {line}\n       valid_lft forever" for line in self.addresses)

    def _add_address(self, command):
        address = re.search(r"add (\S+)", command)[1]
        network = address.rsplit(".", 1)[0]
        if "scope link" in command and any(line.startswith(f"inet {network}.") for line in self.addresses):
            return "Error: Invalid argument.\nrc=2"  # Linux: no link-scope address beside one in the same network
        if any(line.startswith(f"inet {address} ") for line in self.addresses):
            return "Error: ipv4: Address already assigned.\nrc=2"
        label = re.search(r"label (\S+)", command)
        scope = "link" if "scope link" in command else "global"
        proto = re.search(r"proto (\d+)", command)
        mark = f"proto {int(proto[1]):#x} " if proto else ""
        self.addresses.append(f"inet {address} scope {scope} {mark}{label[1] if label else 'eth0'}")
        return "rc=0"

    def _remove_address(self, command):
        address = re.search(r"del (\S+)", command)[1]
        self.addresses = [line for line in self.addresses if f"inet {address} " not in line]
        return ""

    def _ask_for_dhcp(self, command):
        self.clock.advance(5)
        if not self.dhcp_check_works:
            return ""
        return "".join(f"Server Identifier: {ip}\n" for ip in self.dhcp_servers) + "Nmap done: 0 IP addresses"

    def _capture(self, command):
        self.clock.advance(int(re.search(r"timeout (\d+)", command)[1]))
        return self.traffic

    def _arp_scan(self, command):
        self.clock.advance(2)
        found = [(ip, *device) for ip, device in self.devices.items() if ip.rsplit(".", 1)[0] + ".0/24" in command]
        return "\n".join("\t".join(row) for row in found)


class Wire:
    """The raw ARP socket: keeps what was sent and when, and delivers frames at their time."""

    def __init__(self, clock):
        self.clock = clock
        self.sent = []  # (time, frame)
        self._arriving = []

    def deliver(self, frame, after=0.0):
        self._arriving.append((self.clock.now + after, frame))

    def send(self, frame):
        self.sent.append((self.clock.now, frame))

    def recv(self, size):
        return self._arriving.pop(0)[1]

    def close(self):
        pass

    def select(self, readable, writable, broken, timeout):
        time.sleep(0.0005)
        arrival = self._arriving[0][0] if self._arriving else float("inf")
        self.clock.advance(max(0.0, min(timeout, arrival - self.clock.now)))
        return (readable if self.clock.now >= arrival else []), [], []


class Keypad:
    """Keys pressed and let go at set times, read through the app's own read_keys."""

    def __init__(self, clock):
        self.clock = clock
        self.fd, self._writer = os.pipe()
        self._events = []  # (time, code, pressed)
        self._free_at = clock.now + 0.1

    def hold(self, code, secs):
        """Press a key once the earlier ones are let go, and keep it down."""
        self._events += [(self._free_at, code, 1), (self._free_at + secs, code, 0)]
        self._free_at += secs + 0.1

    def tap(self, *codes):
        for code in codes:
            self.hold(code, 0.05)

    @property
    def busy(self):
        return bool(self._events)

    def select(self, readable, writable, broken, timeout):
        if not self._events:
            assert self.clock.now < self._free_at + 60, "the screen still waits for a key"
            self.clock.advance(timeout)
            return [], [], []
        at, code, pressed = self._events[0]
        if at > self.clock.now + timeout:
            self.clock.advance(timeout)
            return [], [], []
        self.clock.advance(max(0.0, at - self.clock.now))
        self._events.pop(0)
        os.write(self._writer, struct.pack(keys.EV_FORMAT, 0, 0, keys.EV_KEY, code, pressed))
        return [self.fd], [], []

    def close(self):
        for fd in (self.fd, self._writer):
            with contextlib.suppress(OSError):
                os.close(fd)


class Technician:
    """Somebody at the screen: answers questions, picks from lists, and leaves once a result is shown."""

    def __init__(self, zero):
        self.zero = zero
        self.answers = []  # to yes/no questions; No when it runs out
        self.search = "Full"  # the kind of search picked in Find devices
        self.keys_at_result = []  # pressed before leaving
        self.key_while_working = lambda hint: []

        self.questions = []  # (title, lines, no, yes)
        self.lists = []
        self.hints = [""]
        self.enter_words = set()  # what the Enter button said while working
        self.results_shown = []  # (title, lines, saved, buttons)
        self.notices = []
        self.s = SimpleNamespace(close=lambda: self.notices.append("screen closed"))
        self._at_result = False

        zero.replace(keys, "read_keys", self._read_keys)
        zero.replace(app, "wait_for_cable", lambda *args, **kwargs: True)

    def run(self, check):
        """Open a check from the menu -> the lines of its result."""
        self._at_result = False
        next(tile for tile in app.MENU if tile.name == check).open(self, [])
        lines = self.results_shown[-1][1]
        assert "Error: " not in lines[0][1], lines  # the app catches every error, also those of a failed test
        return lines

    def find_maker(self, brand):
        """Maker defaults, this maker, find it on this wire, and back out -> the lines of its result."""
        self.zero.monkeypatch.setattr(app.BrandList, "run", lambda makers: makers.open(brand))
        self.zero.replace(app, "brand_screen", lambda *args: True)
        return self.run("Maker defaults")

    def _read_keys(self, fds, timeout=0.2):
        time.sleep(0.001)
        if not self._at_result:
            return self.key_while_working(self.hints[-1])
        return [self.keys_at_result.pop(0) if self.keys_at_result else keys.K_ESC]

    # The part of fieldcheck.ui.UI that a check uses

    def confirm(self, fds, *question):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else False

    def choose(self, fds, title, options, *args):
        self.lists.append(title)
        return [name for name, _ in options].index(self.search)

    def working(self, name, tick, hint, buttons=None):
        self.hints.append(hint)
        self.enter_words.add((buttons or {}).get("Enter"))

    def results(self, title, lines, top, saved="", buttons=None):
        self.results_shown.append((title, lines, saved, buttons or {}))
        self._at_result = True

    def notice(self, fds, text):
        self.notices.append(text)
