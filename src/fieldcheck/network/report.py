"""Result lines for devices, written the same way by every check.

A result is a list of (status, text) lines. A device is a block that starts with device_head().
"""

from itertools import pairwise

from fieldcheck.network.arp import maker_of_mac, next_to
from fieldcheck.network.discovery import HID_FIXED
from fieldcheck.network.link import real_first
from fieldcheck.network.makers import NET_GEAR, WIRELESS_LINKS
from fieldcheck.screen import ACC_LINE, BAD, OK, SEP, WARN

LINE_CHARS = 45  # characters that fit on one screen line
HEAD_CHARS = 43  # the same for a heading, without its dashes

PLUG_IN = [(None, "Plug the device in, then press R")]
LINK_LOST = [
    (BAD, "LINK WENT DOWN during test"),
    (None, "  port security / BPDU guard /"),
    (None, "  ARP limit? Don't re-plug:"),
    (None, "  call IT to re-enable it."),
]

# kind -> (tag after the device's name, one of them, several)
KIND_WORD = {
    "Cameras": ("camera", "camera", "cameras"),
    "Access control": ("access control",) * 3,
    "Intercom / paging": ("intercom", "intercom / paging", "intercom / paging"),
    "Power / fire / intrusion": ("power/fire", "power / fire / intrusion", "power / fire / intrusion"),
    "Network gear": ("network gear",) * 3,
    "Wireless links": ("wireless link", "wireless link", "wireless links"),
    "Servers / PCs": ("server/PC", "server / PC", "servers / PCs"),
    "Other": ("", "other", "other"),
}
HEARD_ONLY = (WARN, "Heard only: it did not answer")
NOT_ASKED = (None, "Heard only: outside the range we may ask")
COULD_NOT_ASK = (None, "Heard only: it could not be asked")
NOT_CHECKED = (WARN, "Couldn't check the addresses: run it again")
NO_REPLIES = [
    (WARN, "This port gets no replies. Try another port"),
    (None, "  on the switch, or have this one checked"),
]

MAC_MARK = "MAC (hardware ID): "
NO_ADDR = "no address"  # the tag of a device that totals() leaves out


def is_net_gear(mac):
    """A switch, router, access point or wireless link, going by who made it."""
    maker = maker_of_mac(mac).lower()
    return any(word in maker for word in NET_GEAR + WIRELESS_LINKS)


def shared_warning(ip, count, their_ips):
    """count devices answer on one address; their_ips = every address those devices have."""
    if ip == HID_FIXED:
        advice = "  normal for HID: use the other one"
    elif any(other.startswith("169.254.") and other != ip for other in their_ips):
        advice = "  use their 169.254 addresses"
    else:
        advice = "  plug in one at a time"
    return [(WARN, f"{count} devices share {ip}"), (WARN, advice)]


def test_lines(ips, web, what):
    """Ping, web page, login, video and clock for one device. web = {ip: answers_at()} for the tested addresses.

    One pair of ping and web lines when every address answered alike, else a pair for each.
    """
    tested = [(ip, web[ip]) for ip in ips if ip in web]
    alike = len(tested) == len(ips) and len({(bool(got.ping_ms), _web_page(got)) for _, got in tested}) == 1
    rows = []
    if alike:
        who = {1: what, 2: "both addresses"}.get(len(tested), "all addresses")
        got = tested[0][1]
        ping = f"Ping: {who} answered in {got.ping_ms} ms" if got.ping_ms else "Ping: no answer"
        rows += [_ok(got.ping_ms, ping), _ok(got.http or got.https, f"Web page: {_web_page(got)}")]
    else:
        for ip, got in tested:
            ping = f"Ping {ip}: answered in {got.ping_ms} ms" if got.ping_ms else f"Ping {ip}: no answer"
            rows += [_ok(got.ping_ms, ping), _ok(got.http or got.https, f"Web {ip}: {_web_page(got)}")]

    # It is one device, so for these any address will do.
    login = next((got.login for _, got in tested if got.login), "")
    clock = next((got.clock for _, got in tested if got.clock), "")
    if login:
        rows.append((OK, f"Login: {login}"))
    if any(got.video for _, got in tested):
        rows.append((OK, "Video (RTSP): works"))
    elif any(got.video is not None for _, got in tested):
        rows.append((WARN, "Video (RTSP): no answer"))
    if clock:
        rows.append((WARN, f"Camera clock is wrong: {clock}"))
    return rows


def _ok(good, text):
    return OK if good else WARN, text


def _web_page(got):
    return f"http {'works' if got.http else 'none'}, https {'works' if got.https else 'none'}"


def address_lines(ips, brand, shared=(), what="device"):
    """One line per address, saying what it is: main, second, only or shared, and whether it is the maker's default."""
    ips = sorted(ips, key=real_first)
    out = []
    for position, ip in enumerate(ips):
        if not ip[:1].isdigit():  # "Answers on IPv6"
            out.append((None, f"{ip}, IPv4 address not found"))
            continue
        if ip in shared:
            role = "shared address"
        elif len(ips) == 1:
            role = "only address found"
        else:
            role = "main address" if position == 0 else "second address"
        line = f"{ip} = {role}"
        self_assigned = ip.startswith("169.254.")
        tag = "default" if ip == brand.get("try") else "backup" if self_assigned and len(ips) > 1 else ""
        if tag:
            with_maker = f"{line}/{brand['name'].split()[0]} {tag}" if brand["name"] else f"{line}/{tag}"
            line = with_maker if len(with_maker) <= LINE_CHARS else f"{line}/{tag}"
        out.append((WARN if ip in shared else OK, line))
        if self_assigned and not tag:
            out.append((None, f"  the {what} gave itself this one"))
    return out


def device_head(name, kind="Other", tag=""):
    """The two lines every device starts with: ======= and its name as a heading. A long name follows in full."""
    tag = tag or KIND_WORD[kind][0]
    tag = f" ({tag})" if tag else ""
    short = name
    if len(name) + len(tag) > HEAD_CHARS:
        short = name.split(" (")[0].split(" · ")[0][: HEAD_CHARS - len(tag)].strip()
    head = [(None, SEP), (ACC_LINE, f"— {short}{tag} —")]
    return head if short == name else head + [(None, name[:LINE_CHARS])]


def head_kind(head):
    """The kind a device's heading gives it."""
    return next((kind for kind, (tag, *_) in KIND_WORD.items() if tag and head.endswith(f" ({tag}) —")), "Other")


def totals(lines):
    """How many devices, then how many of each kind. Counted from the finished lines, so it always matches them."""
    heads = [
        text
        for before, (status, text) in pairwise(lines)
        if status == ACC_LINE and before[1] == SEP and not text.endswith(f" ({NO_ADDR}) —")
    ]
    kinds = [head_kind(head) for head in heads]
    out = []
    if heads:
        out.append((OK, f"{len(heads)} device{'' if len(heads) == 1 else 's'} found"))
    for kind, (_, one, several) in KIND_WORD.items():
        count = kinds.count(kind)
        if count:
            out.append((None, f"{count} {one if count == 1 else several}"))
    return out


def device_lines(name, ips, mac, brand, shared, web, more=(), kind="Other"):
    """One tested device: name, addresses, tests, anything extra, MAC."""
    what = "camera" if brand["group"] == "Camera" else "device"
    return (
        device_head(name, kind)
        + address_lines(ips, brand, shared, what)
        + test_lines(sorted(ips, key=real_first), web, what)
        + list(more)
        + mac_line(mac)
    )


def device_short(name, ips, mac, brand, shared, maker="", more=(), kind="Other"):
    """One device that was not tested: name, addresses, anything extra, maker, MAC."""
    addresses = [line for line in address_lines(ips, brand, shared) if not line[1].startswith("  ")]
    return device_head(name, kind) + addresses + list(more) + maker_line(maker, name) + mac_line(mac)


def mac_line(mac):
    return [(None, MAC_MARK + mac)] if mac else []


def maker_line(maker, name):
    """The maker, unless the name already says it."""
    return [(None, f"Maker: {maker[:38]}")] if maker and maker.split()[0].lower() not in name.lower() else []


def quiet_lines(quiet, seen, names):
    """The devices we heard talking that never showed an address.

    quiet = their MACs, seen = what listen_for_devices() heard, names = {mac: name} of the devices found.
    """
    out = []
    for mac in quiet[:3]:
        out += device_head(seen[mac]["host"] or maker_of_mac(mac) or "Unknown device", tag=NO_ADDR)
        out.append((WARN, "Heard it, but it showed no address"))
        out += mac_line(mac)
        same_box = next((name for other, name in names.items() if next_to(mac, other)), "")
        if same_box:
            out.append((None, f"Same box as {same_box[:22]}? MACs match up"))
    if len(quiet) > 3:
        out += [(None, SEP), (WARN, f"{len(quiet) - 3} more like that")]
    return out


def asked_blocks(devices):
    """A block for each device from asked_devices()."""
    out = []
    for device in devices:
        out += device_head(device.name, device.kind)
        out += address_lines({device.ip or "Answers on IPv6"}, {"name": "", "group": "", "try": ""})
        out += device.lines
        out += mac_line(device.mac)
    return out
