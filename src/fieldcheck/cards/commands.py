"""Proxmark commands for one 125 kHz card: read it again, copy it, or act like it."""

import re

# Asking for one card type takes 0.3 s, `lf search` takes 4 s. The output has the same card lines but not the
# "Valid ... found!" line. `lf indala reader` never returns on the Zero, so Indala is left to the search.
# key prefix -> (command, pattern that proves an answer, name for the "Valid ..." line)
QUICK = {
    "hid": ("lf hid reader", "[Rr]aw: ?[0-9A-Fa-f]{8}", "HID Prox"),
    "em": ("lf em 410x reader", "EM 410x ID", "EM410x"),
    "AWID": ("lf awid reader", "AWID - [Ll]en", "AWID"),
    "io": ("lf io reader", r"XSF\(", "IO Prox"),
    "Pyramid": ("lf pyramid reader", "Pyramid - [Ll]en", "Pyramid"),
}


def quick_for(keys):
    """The one-type read for a card already known, or None."""
    for key in keys:
        for prefix, quick in QUICK.items():
            if re.match(prefix + "[0-9A-Fa-f]", key):
                return quick
    return None


def copy_command(card):
    """The command that writes this 125 kHz card onto a T5577, or None."""
    key = card.key
    big = dict(card.big)
    if re.fullmatch("hid[0-9a-f]{8,}", key):
        return f"lf hid clone -r {key[3:]}"
    if re.fullmatch("em[0-9A-F]{10}", key):
        return f"lf em 410x clone --id {key[2:]}"
    if re.fullmatch("indala[0-9a-f]+", key):
        return f"lf indala clone -r {key[6:]}"
    if re.fullmatch("Pyramid[0-9a-f]{32}", key):
        return f"lf pyramid clone --raw {key[7:]}"
    if key.startswith("AWID") and card.bits in (26, 34, 37, 50):
        return f"lf awid clone --fmt {card.bits} --fc {big['Facility']} --cn {big['Card']}"
    if key.startswith("io") and card.version is not None:
        return f"lf io clone --vn {card.version} --fc {big['Facility']} --cn {big['Card']}"
    return None


def can_copy(card):
    """Is there a way to copy this kind of card? A MIFARE or iCLASS card still has to give up its keys."""
    return bool(copy_command(card) or "MIFARE Classic" in card.kind or (card.key.startswith("ic") and card.good))


def sim_command(card):
    """The command that acts like this 125 kHz card, or None if there isn't one here."""
    key = card.key
    big = dict(card.big)
    if key.startswith("hid") and card.good:
        return f"lf hid sim -r {key[3:]}"
    if key.startswith("em"):
        return f"lf em 410x sim --id {big['ID']}"
    if key.startswith("AWID") and card.bits:
        return f"lf awid sim --fmt {card.bits} --fc {big['Facility']} --cn {big['Card']}"
    if key.startswith("indala"):
        return f"lf indala sim --raw {key[6:]}"
    if re.fullmatch("Pyramid[0-9a-f]{32}", key):
        return f"lf pyramid sim --raw {key[7:]}"
    return None
