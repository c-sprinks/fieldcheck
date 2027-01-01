"""The wires between reader and panel: Wiegand and OSDP. Listens only, never puts anything on them.

Wiegand: a passive resistor tap on the Zero's Grove port, yellow G14 = D0, white G15 = D1, black = ground. The usual
tap is for 5 V only; a 12 V line needs the one with 30k/10k resistors.

OSDP: an M5Stack isolated RS-485 unit (U094) on the same port, seen as /dev/ttyS0. Its 120 ohm resistor stays off,
because the bus already has one at each end. Messages that set an encryption key are never shown or saved. On an
encrypted bus this shows who talks, not the card numbers, and it doesn't try to decrypt.
"""

import re
import subprocess
import time
from collections import Counter

from fieldcheck.cards.pm3 import without_colours

D0, D1 = 14, 15
CHIP = "/dev/gpiochip0"
GROVE_5V = "/sys/class/leds/grove_5v_out/brightness"
SERIAL = "/dev/ttyS0"
BAUDS = (9600, 38400, 115200, 19200, 57600, 230400)


def grove_5v(on):
    """Switch the Grove port's 5 V. False = refused."""
    try:
        with open(GROVE_5V, "w") as f:
            f.write("1" if on else "0")
        return True
    except OSError:
        return False


def serial_pins():
    """Give the two Grove pins (back) to the serial port. False = refused: OSDP would hear nothing on a good bus."""
    try:
        return subprocess.run(["pinctrl", "set", f"{D0},{D1}", "a5", "pn"], capture_output=True).returncode == 0
    except OSError:
        return False


class Wiegand:
    """Turns falling edges into reads. edge(line, ns) for each, done(ns) returns the bits once the line goes quiet."""

    GAP = 25_000_000  # quiet this long = the read is over (the standard allows up to 20 ms between bits)
    NOISE = 100_000  # two edges closer than 0.1 ms = noise: real bits are 0.2 ms or more apart

    def __init__(self):
        self.bits = ""
        self.last = 0
        self.noise = 0
        self.over = []  # finished reads that done() has not handed out yet

    def edge(self, line, ns):
        if self.bits and ns - self.last < self.NOISE:
            self.noise += 1
            return
        if self.bits and ns - self.last >= self.GAP:  # edges that waited while the app was busy: a new read
            self.over.append((self.bits, self.noise))
            self.bits, self.noise = "", 0
        self.bits += "0" if line == D0 else "1"
        self.last = ns

    def done(self, ns):
        """The next finished read as (bits, noise count), or None. Call until None: several can be waiting."""
        if self.over:
            return self.over.pop(0)
        if not self.bits or ns - self.last < self.GAP:
            return None
        got = self.bits, self.noise
        self.bits, self.noise = "", 0
        return got


def key_press(bits):
    """Keypad burst -> '5', or None.

    4 bits; 8 bits where the first half is the second half flipped (Dorado); or 6 bits, 4 with a parity bit at each
    end (Rosslare). Makers disagree on 0, * and # in the 6-bit kind, so those come back as '?'.
    """
    if len(bits) == 6:
        if bits[:3].count("1") % 2 or not bits[3:].count("1") % 2:
            return None
        n = int(bits[1:5], 2)
        return str(n) if 1 <= n <= 9 else "?"
    if len(bits) == 8:
        if any(a == b for a, b in zip(bits[:4], bits[4:], strict=True)):
            return None
        bits = bits[4:]
    if len(bits) != 4:
        return None
    n = int(bits, 2)
    return str(n) if n < 10 else {10: "*", 11: "#"}.get(n)


def decode_bits(bits):
    """The Proxmark client's own card-format table, used without a Proxmark plugged in."""
    if not 24 <= len(bits) <= 56 or not re.fullmatch("[01]+", bits):
        return ""
    try:
        text = subprocess.run(
            ["proxmark3", "-c", f"wiegand decode --bin {bits}"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=8,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return without_colours(text)


NAKS = {
    1: "bad checksum",
    2: "wrong length",
    3: "command not supported",
    4: "out of sequence",
    5: "encryption not supported",
    6: "needs encryption first",
    7: "bio not supported",
    8: "bio format",
    9: "can't do that",
}

START_OF_MESSAGE = 0x53
QUIET_MARK = 0xFF  # sent in front of a message
MIN_MESSAGE, MAX_MESSAGE = 7, 1440
# bits of the control byte
USES_CRC = 4  # else a one-byte checksum
HAS_SECURITY_BLOCK = 8
# answers of a reader
NAK, ID_REPORT, LOCAL_STATUS, CARD_READ, KEYPAD = 0x41, 0x45, 0x48, 0x50, 0x53
KEYPAD_KEYS = {0x7F: "*", 0x0D: "#"}
EVERY_READER = 0x7F  # the address that all of them listen to
# types of security block
READER_CHOSE_KEY = 0x12
SESSION_TYPES = range(0x15, 0x19)  # an encrypted session that is really running
DATA_ENCRYPTED = (0x17, 0x18)


def crc16(data):
    crc = 0x1D0F
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def checksum_good(message):
    if message[4] & USES_CRC:
        return crc16(message[:-2]) == message[-2] | message[-1] << 8
    return (-sum(message[:-1]) & 0xFF) == message[-1]


def frames(buf):
    """Pull whole, checksum-good OSDP messages out of a bytearray; an unfinished one stays in it.

    Returns ([(reply?, address, code, data, encrypted, security block or None)], how many pieces were junk).
    """
    out, junk = [], 0
    while buf:
        if buf[0] != START_OF_MESSAGE:
            junk += buf[0] != QUIET_MARK
            del buf[0]
            continue
        if len(buf) < 5:
            break
        size = buf[2] | buf[3] << 8
        if not MIN_MESSAGE <= size <= MAX_MESSAGE:
            junk += 1
            del buf[0]
            continue
        if len(buf) < size:
            break
        message = bytes(buf[:size])
        if not checksum_good(message):
            junk += 1
            del buf[0]
            continue
        del buf[:size]
        control = message[4]
        body = message[5 : -2 if control & USES_CRC else -1]
        security = None
        if control & HAS_SECURITY_BLOCK and len(body) > 1:
            if not 2 <= body[0] < len(body):
                junk += 1
                continue
            security, body = body[: body[0]], body[body[0] :]
        if not body:  # passes its checksum but has no command in it
            junk += 1
            continue
        encrypted = bool(security) and security[1] in DATA_ENCRYPTED
        out.append((bool(message[1] & 0x80), message[1] & 0x7F, body[0], body[1:], encrypted, security))
    return out, junk


def card_bits(data):
    """The bits of a card read, or "" when fewer arrived than it says."""
    count = data[2] | data[3] << 8
    bits = "".join(f"{byte:08b}" for byte in data[4:])[:count]
    return bits if len(bits) == count else ""


def keypad_text(data):
    typed = data[2 : 2 + data[1]]
    return "".join(KEYPAD_KEYS.get(byte, chr(byte) if 48 <= byte <= 57 else "?") for byte in typed)


class Osdp:
    """Everything heard on the bus, per reader address.

    The verdict is about now (the last WINDOW seconds); the totals are only for the detail lines.
    """

    WINDOW = 10  # seconds
    QUIET = 5  # seconds without any message
    FEW = 5  # fewer messages than this are too few to judge

    def __init__(self):
        self.recent = []  # [(when, 'ask' / 'ans' / 'nak', address)]
        self.missed = {}  # address -> asks in a row without an answer
        self.heard_at = None
        self.asked, self.answered = {}, {}
        self.info, self.naks, self.tamper = {}, {}, {}
        self.enc, self.factory_key = set(), set()
        self.good = self.junk = 0

    def quiet(self, now=None):
        """Seconds since the last good message, 0 before the first one."""
        if self.heard_at is None:
            return 0
        return (time.monotonic() if now is None else now) - self.heard_at

    def feed(self, buf, now=None):
        """Take the messages out of buf. Returns the new reads: [(address, 'card' / 'key', bits or keys)]."""
        now = time.monotonic() if now is None else now
        new, junk = frames(buf)
        self.junk += junk
        got = []
        for reply, address, code, data, encrypted, security in new:
            self.count(now, reply, address, code == NAK and not encrypted)
            if security:
                self.note_security(reply, address, security)
            if reply and not encrypted:
                read = self.note_answer(address, code, data)
                if read:
                    got.append(read)
        self.recent = [heard for heard in self.recent if now - heard[0] <= self.WINDOW]
        return got

    def count(self, now, reply, address, refused):
        self.good += 1
        self.heard_at = now
        side = self.answered if reply else self.asked
        side[address] = side.get(address, 0) + 1
        self.missed[address] = 0 if reply else self.missed.get(address, 0) + 1
        if not reply:
            what = "ask"
        elif refused:
            what = "nak"
        else:
            what = "ans"
        self.recent.append((now, what, address))

    def note_security(self, reply, address, security):
        kind = security[1]
        if kind in SESSION_TYPES:
            self.enc.add(address)
        if reply and kind == READER_CHOSE_KEY and len(security) > 2 and security[2] == 0:
            self.factory_key.add(address)

    def note_answer(self, address, code, data):
        """Keep what a reader said about itself. A card or keypad read is returned, anything else gives None."""
        if code == NAK and data:
            self.naks[address] = NAKS.get(data[0], f"code {data[0]}")
        elif code == ID_REPORT and len(data) >= 12:
            maker = data[:3].hex().upper()
            serial = int.from_bytes(data[5:9], "little")
            self.info[address] = f"maker {maker}  serial {serial}  fw {data[9]}.{data[10]}.{data[11]}"
        elif code == LOCAL_STATUS and len(data) >= 2:
            self.tamper[address] = data[0] != 0
        elif code == CARD_READ and len(data) >= 4:
            bits = card_bits(data)
            if bits:
                return address, "card", bits
        elif code == KEYPAD and len(data) >= 2:
            return address, "key", keypad_text(data)
        return None

    def details(self):
        """The lines about each reader and the encryption."""
        lines = []
        for address in sorted(set(self.asked) | set(self.answered)):
            asked, answered = self.asked.get(address, 0), self.answered.get(address, 0)
            if asked and not answered:
                state = "bad"
            elif answered >= asked * 0.9:
                state = "ok"
            else:
                state = "warn"
            lines.append((state, f"reader {address}: asked {asked}, answered {answered}"))
            if address in self.info:
                lines.append((None, self.info[address]))
            if address in self.naks:
                lines.append(("warn", f"reader {address} refused: {self.naks[address]}"))
            if self.tamper.get(address):
                lines.append(("warn", f"reader {address} says TAMPER"))
        if self.enc:
            lines.append((None, "encrypted: card numbers are hidden, that's normal"))
        if self.factory_key:
            lines.append(("warn", "using the factory encryption key: should be changed"))
        return lines

    def verdict(self, now=None):
        """(state, headline, lines): state 'ok' / 'warn' / 'bad'."""
        now = time.monotonic() if now is None else now
        if not self.good:
            if self.junk > 20:
                return "warn", "Noise, no messages", [(None, "swap A and B, or it isn't OSDP")]
            return "warn", "Nothing on the wires", [(None, "panel off, wrong pair, or not OSDP")]
        lines = self.details()
        quiet = self.quiet(now)
        if quiet > self.QUIET:
            why = f"no messages for {int(quiet)} s: panel off, or a wire came off"
            return "bad", "The wires went quiet", [*lines, (None, why)]
        if not self.asked:
            return "warn", "Only heard the reader", lines
        state, headline, why = self.judge_readers(now)
        return state, headline, [*lines, (None, why)] if why else lines

    def judge_readers(self, now):
        """(state, headline, reason or "") for a bus that is alive."""
        asked = [address for address in self.asked if address != EVERY_READER]
        silent = [address for address in sorted(asked) if self.missed.get(address, 0) >= self.FEW]
        if silent:
            return "bad", f"Reader {silent[0]} not answering", "check its power, address, speed, A and B"
        if asked and not any(self.answered.get(address) for address in asked):
            return "warn", "Panel is asking, no answer yet", ""
        counts = Counter((what, address) for when, what, address in self.recent if now - when <= self.WINDOW)
        for address in asked:
            refused, answered = counts["nak", address], counts["ans", address]
            # one or two refused commands are normal, refusing nearly all is not
            if refused + answered >= self.FEW and refused > answered:
                return "bad", f"Reader {address} refuses the panel", "reader and panel are not set up the same way"
        for address in asked:
            questions = counts["ask", address]
            answers = counts["ans", address] + counts["nak", address]
            # the -1: the newest question may still be waiting for its answer
            if questions >= self.FEW and answers < questions * 0.9 - 1:
                return "warn", f"Reader {address} misses some", "long run, bad splice, or end resistor"
        return "ok", "Panel and reader talking", ""


def open_serial(baud, port=None):
    import serial  # only on the Zero

    return serial.Serial(port or SERIAL, baud, timeout=0, exclusive=True)
