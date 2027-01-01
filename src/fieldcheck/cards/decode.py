"""Turns the Proxmark's text output into chips."""

import re
import time

from fieldcheck.cards.chips import Chip
from fieldcheck.screen import ACC_LINE, BAD, OK, WARN

WEAK = re.compile(r"Collision|BCC\d incorrect|Aborting|[Ee]rror")  # a 13.56 MHz read that came back garbled


def csn_in(text):
    """The serial in the text of `hf iclass info` as 16 hex digits, or ""."""
    m = re.search(r"CSN:\s*((?:[0-9A-F]{2} ?){8})", text)
    return m[1].replace(" ", "") if m else ""


def parse_number(text):
    """'123 4567' or '123-4567' -> (123, 4567). ValueError says why it doesn't fit a 26-bit HID card."""
    m = re.fullmatch(r"\s*(\d+)[\s\-/,.:]+(\d+)\s*", text or "")
    if not m:
        raise ValueError("Type facility, space, card number")
    facility, card = int(m[1]), int(m[2])
    if facility > 255 or card > 65535:
        raise ValueError("26-bit goes up to 255 and 65535")
    return facility, card


def parse_wiegand(text):
    """[(format, facility or None, card, parity)] best first: parity-checked formats before unchecked ones."""
    rows = []
    for m in re.finditer(r"^\[\+\] \[\S+\s*\] (.+?)\s{2,}(?:FC: (\d+)\s+)?CN: (\d+)([^\n]*)$", text, re.M):
        if "fail" not in m[4]:
            rows.append((m[1], m[2], m[3], "ok" in m[4]))
    return sorted(rows, key=lambda row: not row[3])


def wiegand_lines(rows):
    """Rows of parse_wiegand() -> (lines, big, number as one word)."""

    def possible(some):
        return [
            (None, f"{name[:22]} " + (f"{facility}-" if facility else "") + card) for name, facility, card, _ in some
        ]

    name, facility, card, parity = rows[0]
    if not parity and len(rows) > 1:  # nothing in the bits says which format is right: don't pick one
        lines = [(WARN, "The card doesn't say which one:"), *possible(rows)]
        return lines, [("", f"{len(rows)} possible numbers")], f"{len(rows)} possible"
    lines = [(OK if parity else WARN, name + ("" if parity else "  (no parity check)"))]
    if len(rows) > 1:
        lines += [(ACC_LINE, "— Could also be"), *possible(rows[1:])]
    big = [("Facility", facility)] if facility else []
    return lines, [*big, ("Card", card)], "-".join(part for part in (facility, card) if part)


def parse_lf(text):
    """One 125 kHz card out of `lf search`, or None."""
    found = re.search(r"Valid (.+?) (?:ID )?found!", text)
    if not found or "No known" in text:
        return None
    kind = found[1].strip()
    raw = (re.search(r"[Rr]aw:? ?([0-9A-Fa-f]{8,})", text) or [None, ""])[1].lower()
    if kind.startswith("HID Prox"):
        return hid_prox(text, raw)
    if kind.startswith("Indala"):
        return awid_or_pyramid(text, raw) or indala(text, raw)
    for parse in (awid_or_pyramid, io_prox, em4100, keri):
        card = parse(text, raw)
        if card:
            return card
    return other_lf(kind, text)


def hid_prox(text, raw):
    rows = parse_wiegand(text)
    if not rows:
        lines = [(WARN, "Format not known"), (None, "raw " + raw)]
        return Chip("HID Prox", [], lines, "hid" + raw, "hid prox unknown", False)
    lines, big, number = wiegand_lines(rows)
    return Chip("HID Prox  (125 kHz)", big, lines, "hid" + raw, f"{number} hid prox", proven=rows[0][3])


def awid_or_pyramid(text, raw):
    m = re.search(r"(AWID|Pyramid|G-Prox-II) - [Ll]en: ?(\d+),? FC: (\d+) Card: (\d+)", text)
    if not m:
        return None
    maker, bits, facility, card = m.groups()
    return Chip(
        f"{maker}  (125 kHz)",
        [("Facility", facility), ("Card", card)],
        [(OK, f"{bits}-bit")],
        maker + raw,
        f"{facility}-{card} {maker}",
        bits=int(bits),
    )


def indala(text, raw):
    size = re.search(r"Indala \(len (\d+)\)", text)
    if "Odd size" in text or not size or size[1] not in ("64", "224"):
        return None  # `lf search` makes up Indala cards out of noise
    m = re.search(r"Fmt 26 FC: (\d+) Card: (\d+)", text)
    big, slug = [], ""
    lines = [(WARN, "long format, no number")]
    if m and size[1] == "64":
        big = [("Facility", m[1]), ("Card", m[2])]
        slug = f"{m[1]}-{m[2]} "
        lines = indala_26_bit(text, int(m[1]), int(m[2]))
    return Chip(
        "Indala  (125 kHz)", big, [*lines, (None, "raw " + raw[:28])], "indala" + raw, slug + "indala", bool(big)
    )


def indala_26_bit(text, facility, card):
    """The Proxmark prints a 26-bit number for every 64-bit Indala; only the parity says if it can be one."""

    def odd(number):
        return number.bit_count() % 2

    parity = re.search(r"Fmt 26 FC: \d+ Card: \d+ Parity: (\d\d)", text)
    if not parity:
        lines = [(WARN, "26-bit, if it's the standard format")]
    elif parity[1] == f"{odd(facility << 4 | card >> 12)}{1 - odd(card & 0xFFF)}":
        lines = [(OK, "26-bit, and its parity fits")]
    else:
        lines = [(WARN, "26-bit parity does NOT fit: maybe not this number")]
    other = re.search(r"Heden-2L\.* *(\d+)", text)
    if other:
        lines += [(ACC_LINE, "— Could also be"), (None, f"Heden-2L  {other[1]}")]
    return lines


def io_prox(text, raw):
    m = re.search(r"XSF\((\d+)\)([0-9a-fA-F]{2}):(\d+)", text)
    if not m:
        return None
    facility, card = int(m[2], 16), int(m[3])
    return Chip(
        "Kantech ioProx  (125 kHz)",
        [("Facility", str(facility)), ("Card", str(card))],
        [(OK, f"printed XSF({m[1]}){m[2]}:{m[3]}")],
        "io" + raw,
        f"{facility}-{card} ioprox",
        version=int(m[1]),
    )


def em4100(text, raw):
    m = re.search(r"EM 410x ID ([0-9A-F]{10})", text)
    if not m:
        return None
    lines = [(OK, "ID only, no facility code")]
    printed = re.search(r"DEZ 10\s*: (\d+)", text)
    if printed:
        lines.append((None, f"printed as {printed[1]}"))
    printed = re.search(r"DEZ 5\.5\s*: ([\d.]+)", text)
    if printed:
        lines.append((None, f"        or {printed[1]}"))
    return Chip("EM4100  (125 kHz)", [("ID", m[1])], lines, "em" + m[1], f"{m[1]} em4100", proven=True)


def keri(text, raw):
    m = re.search(r"Descrambled MS - FC: (\d+) Card: (\d+)", text)
    if not m:
        return None
    return Chip(
        "Keri  (125 kHz)",
        [("Facility", m[1]), ("Card", m[2])],
        [(OK, "MS format"), *((None, line) for line in re.findall(r"Internal ID: \d+", text))],
        "keri" + raw,
        f"{m[1]}-{m[2]} keri",
    )


def other_lf(kind, text):
    """Anything else the Proxmark can name: its own lines, with the numbers picked out if they are labelled."""
    chatter = (
        r"Valid |[Cc]hipset|loaded|execute|Session|UART|Communicating|OFFLINE|False Pos|Checking|Searching|history"
    )
    own = [
        line[4:].strip()
        for line in text.splitlines()
        if re.match(r"\[[+=]\] ", line) and not re.search(chatter, line) and line[4:].strip()
    ]
    body = " ".join(own)
    site = re.search(r"(?:Facility|FC|Site code): (0x)?([0-9A-Fa-f]+)", body)
    card = re.search(r"(?:Card No\.|Card|User code)(?::|(?= )) ?([0-9A-Fa-f]+)\b", body) or re.search(
        r"\bID: ([0-9A-Fa-f]+)\b", body
    )
    if not card:
        lines = [(OK, kind), *((None, re.sub(r"\.{3,}", " ", line)) for line in own[:12])]
        return Chip(f"{kind}  (125 kHz)", [], lines, kind + "|".join(own), kind.lower(), bool(own))
    facility = None
    if site:
        facility = str(int(site[2], 16)) if site[1] else site[2]
    return Chip(
        f"{kind}  (125 kHz)",
        [*([("Facility", facility)] if facility else []), ("Card", card[1])],
        [(OK, kind), *((None, line) for line in own[:12])],
        kind + body,
        "-".join(part for part in (facility, card[1]) if part) + " " + kind.lower(),
    )


# HID's own names, read off real cards and matched to their data. Key = blocks 7 + 8. For MIFARE CSN #2 the printed
# label says 26 bit and the Proxmark's table says 16; the label is right.
HID_LABELS = {
    "AC00A780A89FA901 AD0DAE010000FFFF": ("Keypad Output #1", "Buffer one key, 8 bit (Dorado)", "2000-00-01-000009"),
    "AC00A780A89FA901 AD15AE0BAFFFB301": ("Keypad Output #2", "Buffer 1 to 5 keys, std 26 bit", "2000-00-01-000014"),
    "AC00A780A89FA901 AD6DAE00B303FFFF": ("Keypad Output #3", "Local PIN verify", "2000-00-01-000022"),
    "AC00A88FA780A901 FFFFFFFFFFFFFFFF": ("Audio/Visual #1", "LED off, flash green on read", "2000-00-00-020000"),
    "AC00A81FA780A901 FFFFFFFFFFFFFFFF": ("Audio/Visual #2", "LED red, PANEL must flash green", "2000-00-00-040000"),
    "AC00A80FA903A780 FFFFFFFFFFFFFFFF": ("Audio/Visual #3", "LED off, PANEL must flash LED", "2000-00-00-060000"),
    "AC01A780A89FA901 FFFFFFFFFFFFFFFF": ("MIFARE CSN #1", "32 bit reverse output", "2000-00-00-000100"),
    "AC02A780A89FA901 FFFFFFFFFFFFFFFF": ("MIFARE CSN #2", "26 bit output", "2000-00-00-000200"),
    "AC03A780A89FA901 FFFFFFFFFFFFFFFF": ("MIFARE CSN #3", "34 bit output", "2000-00-00-000300"),
}
LED = ("off", "red", "green", "amber")


def config_settings(b7, b8):
    """What the reader settings in blocks 7 and 8 do. They are pairs of bytes: a setting's code and its value."""
    pairs = dict(re.findall(r"(..)(..)", b7 + b8))
    says = []
    if "A7" in pairs:
        beeps = {"80": "on", "01": "off"}.get(pairs["A7"], "?" + pairs["A7"])
        says.append("beep on read: " + beeps)
    if "A8" in pairs:
        light = int(pairs["A8"], 16) >> 4
        says.append(f"light: {LED[light & 3]} idle, {LED[light >> 2]} on read")
    if pairs.get("AC", "00") != "00":
        says.append("MIFARE serial: " + {"01": "32 bit reverse", "02": "26 bit", "03": "34 bit"}.get(pairs["AC"], "?"))
    if "AE" in pairs:
        keypad = {
            "01": "one key, 8 bit",
            "0B": "1-5 keys, 26 bit",
            "00": "local PIN" if pairs.get("AD") == "6D" else "?",
        }
        says.append("keypad: " + keypad.get(pairs["AE"], "?" + pairs["AE"]))
    return says


def config_card(b6, b7, b8, csn):
    """An iCLASS card that programs a READER. b6..b8 = 16 hex digits each."""

    def card(name, lines, slug):
        warning = [(WARN, "Changes the reader it touches"), (None, "serial " + csn)]
        return Chip("HID config card", [("", name)], lines + warning, "ic" + csn, "config " + slug)

    if b6 == "000000000000001C":
        lines = [(WARN, "Reader back to factory default"), (None, "part 2000-01-00-000000")]
        return card("Reset Card", lines, "Reset Card")
    if b6.endswith("1C"):
        what = "Changes the reader's master key" if b6.startswith("28CB919D") else "Reset type, not known"
        return card("Key / reset", [(WARN, what)], "key or reset")
    if b6.startswith("0C000001"):
        return card("Elite key", [(WARN, "Changes which card keys work")], "elite key")
    name = "Reader settings"
    lines = [(WARN, "Not one of the HID cards on file")]
    known = HID_LABELS.get(f"{b7} {b8}")
    if known:
        name, what, part = known
        lines = [(OK, what), (None, "part " + part)]
    lines.append((ACC_LINE, "— The card sets"))
    lines += [(None, setting) for setting in config_settings(b7, b8)]
    return card(name, lines, name.replace("/", " ").replace("#", ""))


def iclass_chip(info, blocks, decode):
    """An iCLASS card, or None.

    info = the text of `hf iclass info`, blocks(n) -> 16 hex digits or None, decode(block 7, encryption) -> the text
    of `wiegand decode`.
    """
    csn = csn_in(info)
    if not csn:
        return None
    kind = (re.search(r"Credential\.+ *(.+)", info) or [None, "iCLASS"])[1].strip()
    serial = (None, "serial " + csn)

    def unreadable(big, why, detail, slug, locked=False):
        lines = [(WARN, why), (None, detail), serial]
        return Chip(kind, [("", big)], lines, "ic" + csn, slug, False, locked=locked)

    b6, b7, b8 = blocks(6), blocks(7), blocks(8)
    if not (b6 and b7 and b8):
        return unreadable(
            "Number locked", "Newer or custom-key card:", "only the serial can be read", "iclass locked", locked=True
        )
    if b6[-2:] in ("18", "1C"):
        return config_card(b6, b7, b8, csn)
    if b7 in ("F" * 16, "0" * 16):
        return unreadable("No badge number", "Nothing where the number goes:", "not programmed?", "iclass no number")
    rows = parse_wiegand(decode(b7, int(b6[-1], 16) & 3))
    if not rows:
        return unreadable(
            "Number not decoded", "Has data in a format I don't know", "block 7 " + b7, "iclass not decoded"
        )
    lines, big, number = wiegand_lines(rows)
    return Chip(kind, big, [lines[0], serial, *lines[1:]], "ic" + csn, f"{number} iclass", format=rows[0][0])


def possible_types(text):
    """The list under "Possible types:" in `hf 14a info`."""
    types = []
    for line in text.partition("Possible types:")[2].splitlines()[1:]:
        name = line[3:].strip() if line.startswith("[+]") else ""
        if not name:
            break
        types.append(name)
    return types


def parse_14a(text):
    m = re.search(r"UID: ((?:[0-9A-F]{2} ?){4,10})", text)
    if not m:
        return None
    uid = m[1].replace(" ", "")
    types = possible_types(text)
    kind = types[0] if types else "13.56 MHz card"
    others = [(None, "or " + name[:36]) for name in types[1:4]]
    words = re.sub(r"[^a-z0-9]+", " ", kind.lower()).strip()
    if len(uid) == 8 and uid.startswith("08"):  # by the standard, a made-up serial that changes every time
        lines = [
            (WARN, "this badge changes its serial every time"),
            (None, "so the reader must use a number inside it"),
        ]
        return Chip(
            kind[:34], [("", "no fixed serial")], lines + others, "14a08" + kind, "changing serial " + words[:20]
        )
    lines = [(OK, "serial number only"), (None, "the badge number may differ"), *others]
    sak = re.search(r"SAK: ([0-9A-Fa-f]{2})", text)
    if sak:
        lines.append((None, "SAK " + sak[1]))
    return Chip(kind[:34], [("Serial", uid)], lines, "14a" + uid, f"{uid} {words[:24]}")


def fascn(raw):
    """25-byte FASC-N in hex -> dict of its fields, or None if any digit's check bit is wrong."""
    bits = bin(int(raw, 16))[2:].zfill(200)
    text = ""
    for i in range(0, 195, 5):  # each digit is 4 bits, lowest first, and a parity bit
        five = bits[i : i + 5]
        if five.count("1") % 2 == 0:
            return None
        digit = int(five[3::-1], 2)
        text += str(digit) if digit < 10 else {11: "S", 13: "F", 15: "E"}.get(digit, "?")
    m = re.fullmatch(r"S(\d{4})F(\d{4})F(\d{6})F(\d)F(\d)F(\d{10})(\d)(\d{4})(\d)E", text)
    names = ("agency", "system", "cred", "series", "issue", "person", "oc", "org", "poa")
    return m and dict(zip(names, m.groups(), strict=True))


def piv_expiry(text):
    """The expiry date as a list of one line, or an empty list."""
    m = re.search(r"'Expiry Date':\s*'?\D*(\d{4})\D?(\d{2})\D?(\d{2})", text)
    if not m:
        return []
    year, month, day = m.groups()
    if year + month + day < time.strftime("%Y%m%d"):
        return [(BAD, f"EXPIRED {month}-{day}-{year}")]
    return [(None, f"good until {month}-{day}-{year}")]


def piv_guid(text):
    m = re.search(
        r"'GUID':\s*\{?([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4})-([0-9A-Fa-f]{4})-?([0-9A-Fa-f]{12})", text
    )
    return "-".join(m.groups()).lower() if m else ""


def parse_piv(text):
    """The free-to-read ID record of a CAC / PIV badge, out of `piv getdata -st 5fc102`. No PIN, no certificates."""
    m = re.search(r"'FASC-N':\s*'([0-9A-Fa-f]{50})'", text)
    if not m:
        return None
    raw = m[1].upper()
    fields = fascn(raw)
    expiry = piv_expiry(text)
    if not fields:
        lines = [(WARN, "its badge number has bad check bits"), (None, raw[:32]), (None, raw[32:]), *expiry]
        return Chip("CAC / PIV badge", [("", "number not readable")], lines, "14apiv" + raw, "cac piv", False)
    number = f"{fields['agency']}-{fields['system']}-{fields['cred']}"
    lines = [
        (OK, "agency - system - credential"),
        (None, f"person ID {fields['person']}"),
        (None, f"series {fields['series']}, issue {fields['issue']}"),
    ]
    if fields["agency"] == "9999":
        guid = piv_guid(text)
        lines = [
            (WARN, "9999 = not federal, the panel uses the GUID"),
            (None, "GUID " + guid if guid.strip("0-") else "but it has no GUID on it"),
            *expiry,
            *lines,
        ]
        raw += guid  # these badges can all carry the same number, the GUID is what tells them apart
    else:
        lines += expiry
    return Chip("CAC / PIV badge", [("", number)], lines, "14apiv" + raw, f"{number} cac piv")


def parse_15(text):
    m = re.search(r"UID[ .:]*((?:[0-9A-F]{2} ?){8})", text)
    if not m:
        return None
    uid = m[1].replace(" ", "")
    return Chip("ISO 15693 card", [("Serial", uid)], [(OK, "serial number only")], "15" + uid, uid + " iso15693")
