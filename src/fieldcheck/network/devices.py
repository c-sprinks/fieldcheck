"""The devices in a result: taken back out of its finished lines, so a saved run works the same as a new one."""

import re
from dataclasses import dataclass
from functools import cached_property

from fieldcheck.network.makers import kind_of
from fieldcheck.network.report import MAC_MARK, head_kind
from fieldcheck.screen import ACC_LINE, SEP, WARN

ADDRESS = re.compile(r"(\d+\.\d+\.\d+\.\d+) = ")
MAC_DIGITS = 6  # fewer than this in a search could be part of an address or a model


@dataclass
class Device:
    name: str
    kind: str
    ips: list
    mac: str
    lines: list

    @cached_property
    def warned(self):
        return any(status == WARN for status, _ in self.lines)

    @cached_property
    def text(self):
        """Everything it says about itself except its addresses and MAC, which are matched on their own."""
        texts = [text for _, text in self.lines]
        return "\n".join(text for text in texts if not ADDRESS.match(text) and not text.startswith(MAC_MARK)).lower()


def split_result(lines):
    """A result -> (its devices by address, the lines that are not about one device)."""
    blocks, others = [], []
    current = others
    for i, line in enumerate(lines):
        if line[1] == SEP:
            starts_device = i + 1 < len(lines) and lines[i + 1][0] == ACC_LINE
            current = [] if starts_device else others
            if starts_device:
                blocks.append(current)
            continue
        current.append(line)
    return sorted(map(as_device, blocks), key=by_address), others


def as_device(block):
    head = block[0][1]
    texts = [text for _, text in block]
    macs = [text.removeprefix(MAC_MARK) for text in texts if text.startswith(MAC_MARK)]
    makers = [text for text in texts if text.startswith("Maker: ")]
    return Device(
        name=re.sub(r" \([^()]*\)$", "", head.strip("— ")),
        kind=filed_as(head, " ".join([head, *makers])),
        ips=[found[1] for found in map(ADDRESS.match, texts) if found],
        mac=macs[0] if macs else "",
        lines=block,
    )


def filed_as(head, text):
    """The kind in the heading. An older run may have filed a maker under Other that has a kind by now."""
    kind = head_kind(head)
    newer = kind_of(text) if kind == "Other" else kind
    # A Honeywell device stays in Other when the check could not tell a camera from a Pro-Watch board.
    return kind if newer == "Access control" else newer


def by_address(device):
    """Sort key: by the numbers in the address, so .20 comes before .100. Self-assigned ones go last, then those
    without an address.
    """
    if not device.ips:
        return 2, [], device.name.lower()
    address = device.ips[0]
    return int(address.startswith("169.254.")), [int(part) for part in address.split(".")], device.name.lower()


def matches(device, query):
    """Is every word in the device's name, maker, address or MAC?

    A space does for the dot in an address, because the dot needs a second key on the keypad: "9 241" is 9.241.
    """
    query = query.lower().strip()
    if re.fullmatch(r"[\d. ]+", query):
        query = re.sub(r"[. ]+", ".", query)
    return all(word_matches(device, word) for word in query.split())


def word_matches(device, word):
    if word in device.text or word in device.mac:
        return True
    if re.fullmatch(r"[\d.]+", word):
        # From the start of one of the numbers; the last one may be half typed.
        address = re.compile(r"(?<!\d)" + re.escape(word))
        if any(address.search(ip) for ip in device.ips):
            return True
    digits = re.sub(r"[^0-9a-f]", "", word)
    is_mac = len(digits) >= MAC_DIGITS and not re.search(r"[^0-9a-f:.-]", word)
    return is_mac and digits in device.mac.replace(":", "")
