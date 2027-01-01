"""The Zero's way to the cameras: a borrowed address when the network gives none, and a route per camera."""

import ipaddress
import re
import subprocess
import threading

from fieldcheck.network.link import IFACE, routable_ip4
from fieldcheck.network.loan import ADDRESS_SERVER_AT, LOAN
from fieldcheck.shell import read, sh

MARK = "proto 177"  # our routes carry this, so what a killed run left can be found and removed


def used_elsewhere(ip):
    """Is this the Zero's own gateway or name server? A route for it on the cable would send that traffic there."""
    gateways = re.findall(r"default via (\S+) dev (\S+)", sh("ip -4 route show default"))
    servers = re.findall(r"(?m)^nameserver\s+(\S+)", read("/etc/resolv.conf"))
    return ip in [gateway for gateway, port in gateways if port != IFACE] + servers


def has_own_route(ip):
    """Did somebody else set a route for this one address? Ours would replace it, and close() would then remove it.

    A route with a metric is safe: ours goes beside it.
    """
    routes = sh(f"ip -4 route show {ip}/32").splitlines()
    return any(route.strip() and MARK not in route and " metric " not in route for route in routes)


class Way:
    """One host route per camera, never a whole range: the phone's Wi-Fi may use the same range as the cameras.
    Everything set here is taken back by close()."""

    def __init__(self):
        self.lock = threading.Lock()
        self.undo_commands = []  # the commands that take our routes away again
        self.routed = set()  # the addresses that have a route
        self.is_closed = False

    def ready(self, ip):
        """Can open() do without borrowing an address, which takes a while?"""
        if routable_ip4() or ip.startswith("169.254.") or ip in self.routed:
            return True
        return ip.rsplit(".", 1)[0] in LOAN.have

    def open(self, ip, taken=()):
        """Set the route to a camera -> "" or why not. taken = every camera's address, never to be borrowed."""
        lease = routable_ip4()
        if ip.startswith("169.254.") or ip in self.routed:
            return ""  # the port always has a 169.254 address itself
        if used_elsewhere(ip):
            return f"Found, no video: {ip} is also an address the Zero needs on Wi-Fi. Use another Wi-Fi network."
        if has_own_route(ip):
            return f"Found, no video: the Zero already has another route to {ip}."
        if lease:
            if ipaddress.ip_address(ip) not in ipaddress.ip_interface(lease).network:
                return f"Found, no video: this camera's address isn't in the range this network uses ({lease})."
            source = lease.split("/")[0]
        else:
            source, problem = LOAN.take(ip, 32, taken)
            if problem.startswith(ADDRESS_SERVER_AT):
                return (
                    "This network has an address server, but it gave the Zero no address. Ask whoever runs it for one."
                )
            if problem:
                return f"Found, no video: {problem}."
        with self.lock:
            if self.is_closed:
                return "closing"
            self.undo_commands.append(f"ip route del {ip}/32 dev {IFACE} {MARK}")
            if sh(f"ip route replace {ip}/32 dev {IFACE} src {source} scope link {MARK} 2>&1").strip():
                return "The Zero couldn't set its way to the camera."
            self.routed.add(ip)
        return ""

    def close(self, for_good=False):
        """for_good = the app is closing: set nothing more."""
        with self.lock:
            self.is_closed = self.is_closed or for_good
            while self.undo_commands:
                subprocess.run(self.undo_commands.pop().split(), capture_output=True, timeout=5)
            self.routed.clear()
        LOAN.give_back(for_good=for_good)
