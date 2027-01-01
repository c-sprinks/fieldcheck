"""Set up the wired port for testing, without a permanent change.

NetworkManager's own settings give up on a port that hands out no address, and send all of the Zero's traffic
through the wire when it does. Field Check needs an address of its own on a silent port, and the customer's
network should not carry the Zero's internet traffic while it is on Wi-Fi.
"""

from fieldcheck.network.link import IFACE, link_state
from fieldcheck.shell import run

NAME = "Field Check"
LINK_LOCAL_ON = ("3", "4")  # nmcli prints numbers here: enabled, fallback
WIFI_METRIC = 600  # NetworkManager's default; a higher number is used less
SETTINGS = {
    "connection.autoconnect-priority": "50",
    "ipv4.method": "auto",
    "ipv4.link-local": "fallback",
    "ipv4.dhcp-timeout": "infinity",
    "ipv4.route-metric": "700",
    "ipv4.dns-priority": "200",
    "ipv6.route-metric": "1100",
    "ipv6.dns-priority": "200",
}


def nmcli(*words):
    """-> (did it work, what it printed)"""
    done = run("nmcli", *words)
    return done.returncode == 0, done.stdout


def already_suitable():
    """Has the owner set up the port this way already? Then their profile stays in charge."""
    _, listing = nmcli("-t", "-f", "UUID,TYPE", "connection", "show")
    for line in listing.splitlines():
        uuid, _, kind = line.partition(":")
        if kind != "802-3-ethernet":
            continue
        fields = "connection.interface-name,ipv4.link-local,ipv4.route-metric"
        _, values = nmcli("-g", fields, "connection", "show", uuid)
        name, link_local, metric = (values.split("\n") + ["", "", ""])[:3]
        if name in ("", IFACE) and link_local in LINK_LOCAL_ON and metric.isdigit() and int(metric) > WIFI_METRIC:
            return True
    return False


def prepare_port():
    """Add the profile until the next restart. -> "" or why it could not be done"""
    if already_suitable():
        return ""
    words = [word for setting in SETTINGS.items() for word in setting]
    added, _ = nmcli("connection", "add", "save", "no", "type", "ethernet", "con-name", NAME, "ifname", IFACE, *words)
    if not added:
        return "Could not set up the wired port. Without an address from the network, some searches find nothing."
    if link_state()[0]:
        nmcli("--wait", "0", "connection", "up", NAME, "ifname", IFACE)
    return ""


def prepare_on_screen(ui, keys):
    """prepare_port() with a picture meanwhile, because nmcli can take seconds, and a notice if it fails."""
    ui.working(ui.title, 0, "Setting up the wired port")
    problem = prepare_port()
    if problem:
        ui.notice(keys, problem)
