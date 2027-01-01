"""The screens for the wires between reader and panel: Wiegand and OSDP."""

import time

from fieldcheck.cards.chips import Chip, who
from fieldcheck.cards.decode import parse_wiegand, wiegand_lines
from fieldcheck.cards.records import clock_time, log_scan, note_scan
from fieldcheck.cards.sound import beep
from fieldcheck.cards.wires import (
    BAUDS,
    CHIP,
    D0,
    D1,
    Osdp,
    Wiegand,
    decode_bits,
    grove_5v,
    key_press,
    open_serial,
    serial_pins,
)
from fieldcheck.keys import BACK_KEYS, DOWN_KEYS, GO_KEYS, UP_KEYS
from fieldcheck.screen import ACC_LINE, BAD, FG, OK, SEP, WARN

NOISE_BITS = 20  # no card format is this short: electrical noise
CARD_BITS = 24  # the shortest card format
KEYPAD_SHOWN = 12  # the last keys pressed on a keypad
SPEED_TRY_S = 2.5  # listen this long at one OSDP speed before trying the next
SPEEDS_S = 16  # by then every speed had its turn
VERDICT_COL = {"ok": OK, "warn": WARN, "bad": BAD}


SAME_TWICE = (OK, "same bits twice: the wires are clean")


def numbered_chip(bits, rows, wire, before):
    """A read with a number in it. rows = the answer of parse_wiegand(), before = the bits of the last read."""
    lines, big, number = wiegand_lines(rows)
    count, parity = len(bits), rows[0][3]
    sure = parity or not wire or bits == before
    note = None
    if not sure and before and len(before) != count:
        note = (WARN, f"last scan was {len(before)} bits: other badge, or noise?")
    elif not sure:
        note = (WARN, "can't check itself: scan it again")
    elif not parity and wire:
        note = SAME_TWICE
    kind, slug = f"On the wires, {count}-bit", f"{number} on wires"
    return Chip(kind, big, lines, "wire" + bits, slug, bits=count, sure=sure, note=note)


def unnumbered_chip(bits, failed, wire, before):
    """A read without a number. failed = it has a known length, but its parity is wrong."""
    count, twice = len(bits), bits == before
    broken = wire and not twice and (failed or count < CARD_BITS)
    note = None
    if broken:
        lines = [
            (WARN, f"{count} bits, fails its own check" if failed else f"{count} bits, too short for a card"),
            (None, "bits lost or added: noise or a bad wire"),
            (None, "scan it again to be sure"),
        ]
    else:
        lines = [(WARN, "format not known, so no number"), (None, "the bits:")]
        lines += [(None, bits[i : i + 40]) for i in range(0, count, 40)]
        if wire:
            note = SAME_TWICE if twice else (WARN, "scan it again: same bits twice = clean wires")
    return Chip(
        f"On the wires, {count}-bit",
        [("", f"{count} bits")],
        lines,
        "wire" + bits,
        f"{count} bits on wires",
        good=False,
        bits=count,
        sure=not wire or twice,
        broken=broken,
        note=note,
    )


class WireScreens:
    last_bits = ""  # the last read off the wires, to see if the same bits come twice

    def bits_chip(self, bits, wire=True):
        """A read off the wires as a chip, with what is known about this one scan.

        wire = Wiegand, where nothing but the card's own parity says that every bit arrived. An OSDP message has a
        checksum, so its bits are right.
        """
        before, self.last_bits = self.last_bits, bits
        text = decode_bits(bits)
        rows = parse_wiegand(text)
        if rows:
            return numbered_chip(bits, rows, wire, before)
        return unnumbered_chip(bits, "( fail )" in text, wire, before)

    def against_card(self, card):
        """Does what the reader sent match the last card the Proxmark read? A (status, line), or None."""
        last = next(
            (other for other in self.recent() if other.good and other.big and other.big[-1][0] == "Card"),
            None,
        )
        if not last or not card.good:
            return None
        number = who(last)
        return (OK, f"same as the card: {number}") if number == who(card) else (BAD, f"the card itself says {number}")

    def heard(self, card, noise=0):
        """Log a read like a card scan, and beep. Returns the lines for the screen."""
        same = self.against_card(card)
        if card.broken:  # all in one record, not one file each
            details = [(WARN, "bits lost or added on the way")]
            path, count = log_scan([Chip("Broken reads on the wires", [], details, "", "broken reads", False)])
            notes = [f"{card.bits} bits"]
        else:
            path, count = log_scan([card])
            notes = []
        about = [line for line in (same, card.note) if line]
        notes += [text for _, text in reversed(about)]
        saved = bool(path)
        for note in notes:
            saved = note_scan(path, note) and saved
        if card.broken or (same and same[0] == BAD):
            beep("bad")
        elif card.good and card.sure:
            beep("good")
        else:
            beep("again")
        lines = [(ACC_LINE, f"scan {count}   {clock_time()}"), *about]
        if not saved:
            lines.append((WARN, "NOT SAVED"))
        if noise:
            lines.append((WARN, f"{noise} noise spikes: check the shield"))
        return lines + card.lines

    def wiegand(self):
        if not self.wait_enter(
            "Wiegand wires",
            "Meter it first",
            [
                (WARN, "D0 to ground must be about 5 V."),
                (BAD, "12 V burns out the Zero: use the 12 V tap."),
                (None, ""),
                (None, "D0 (green) = yellow    D1 (white) = white"),
                (None, "ground = black         red = not used"),
                (None, "Clip on at the reader or at the panel."),
            ],
            yes="listen",
        ):
            return
        pins = self.request_wires()
        if not pins:
            return
        self.last_bits = ""
        blips = []  # when there was noise
        try:
            self.listen_wiegand(pins, blips)
        finally:
            pins.release()
            if blips:
                self.save_noise(blips)
            serial_pins()

    def request_wires(self):
        """The two data pins as inputs that report falling edges, or None."""
        try:
            import gpiod
            from gpiod.line import Bias, Direction, Edge
        except ImportError:
            self.ui.notice(self.kb, "python3-libgpiod is not installed")
            return None
        # pull-down: an unplugged tap reads low, a real 5 V line through the tap still reads high
        settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_DOWN, edge_detection=Edge.FALLING)
        try:
            grove_5v(False)
            return gpiod.request_lines(CHIP, consumer="fieldcheck", event_buffer_size=1024, config={(D0, D1): settings})
        except OSError:
            self.ui.notice(self.kb, "Grove port is busy")
            return None

    def listen_wiegand(self, pins, blips):
        """Show every read until left is pressed. The times of noise are added to blips."""
        wires = Wiegand()
        card, lines, top, pressed = None, [], 0, ""
        while True:
            self.take_edges(pins, wires)
            while True:  # several reads can be waiting: a badge, then its PIN keys
                read = wires.done(time.clock_gettime_ns(time.CLOCK_MONOTONIC))
                if not read:
                    break
                bits, noise = read
                key = key_press(bits)
                if key:
                    pressed = (pressed + key)[-KEYPAD_SHOWN:]
                    beep("again")
                elif len(bits) < NOISE_BITS:  # counted, but no beep
                    blips.append(time.time())
                else:
                    card = self.bits_chip(bits)
                    lines = self.heard(card, noise)
                    top = 0
            if not wires.bits:
                high = [bool(level.value) for level in pins.get_values((D0, D1))]
                top = self.show_wiegand(high, card, self.keypad_and_noise(pressed, blips), lines, top)
            for k in self.keys(0, True):
                if k in BACK_KEYS:
                    return
                top += (k in DOWN_KEYS) - (k in UP_KEYS)

    @staticmethod
    def take_edges(pins, wires):
        """All edges that are waiting. gpiod hands over 64 at a time, and a badge with its PIN can be more."""
        for n in range(32):
            if not pins.wait_edge_events(0 if n else 0.02):
                break
            for event in pins.read_edge_events():
                wires.edge(event.line_offset, event.timestamp_ns)

    @staticmethod
    def keypad_and_noise(pressed, blips):
        lines = []
        if pressed:
            lines.append((ACC_LINE, "keypad: " + pressed + ("   (? = 0, * or #)" if "?" in pressed else "")))
        if blips:
            lines.append((WARN, f"noise: {len(blips)} blips, last {clock_time(blips[-1])}"))
        return lines

    def show_wiegand(self, high, card, extra, lines, top):
        """high = whether D0 and D1 sit high, as they do between reads. Returns the scroll position."""
        up = all(high)
        if up:
            state = "ready"
        elif not any(high):
            state = "not connected"
        else:
            state = f"{'D1' if high[0] else 'D0'} is low"
        col = OK if up else WARN
        back = {"Esc": "Back"}
        if card:
            colour = FG if card.good else WARN
            again = "scan again any time"
            return self.show("Wiegand wires", state, col, who(card), extra + lines, back, top, colour, note=again)
        if up:
            help_lines = [(None, "Both data wires sit high, that's right.")]
        else:
            help_lines = [
                (None, "D0 and D1 should both sit near 5 V."),
                (None, "One low = open wire, short, or reader off."),
                (None, "Both low = tap not clipped on, or panel off."),
            ]
        big = "Scan a badge" if up else "No signal wires"
        self.show("Wiegand wires", state, col, big, extra + help_lines, back)
        return top

    def save_noise(self, blips):
        by_minute = {}
        for when in blips:
            minute = time.strftime("%I:%M %p", time.localtime(when)).lstrip("0")
            by_minute[minute] = by_minute.get(minute, 0) + 1
        self.save(
            "Noise on reader wires",
            [
                (WARN, f"{len(blips)} blips with no badge"),
                (None, "wiring, shield or something big switching on"),
                (ACC_LINE, "— by the minute"),
                *((None, f"{minute}   {count}") for minute, count in by_minute.items()),
            ],
        )

    def osdp(self, port=None):
        if not self.wait_enter(
            "OSDP wires",
            "RS-485 box on Grove",
            [
                (None, "A, B on the reader's A and B, in parallel."),
                (None, "Ground to ground. Don't cut the run."),
                (BAD, "Leave V empty and the 120 ohm resistor off."),
                (None, ""),
                (None, "Listens only. Finds the speed by itself."),
            ],
            yes="listen",
        ):
            return
        try:
            import serial
        except ImportError:
            self.ui.notice(self.kb, "python3-serial is not installed on the Zero")
            return
        problem = ""  # without these, silence says nothing about the panel or the wires
        pins = serial_pins()  # the Wiegand screen uses the same two pins
        powered = grove_5v(True)
        if not pins:
            problem = "switch its own pins"
        elif not powered:
            problem = "power the Grove port"
        line = None
        try:
            line = open_serial(BAUDS[0], port)
            self.listen_osdp(line, problem)
        except (OSError, serial.SerialException):
            self.ui.notice(self.kb, "Serial port is busy")
        finally:
            if line:
                line.close()
            grove_5v(False)

    def listen_osdp(self, line, problem):
        """Show the bus until left or Enter. problem = what the Zero could not switch on, or ""."""
        bus, buf = Osdp(), bytearray()
        speed = 0
        card, keypad, lines, top = None, [], [], 0
        started = since = time.time()
        while True:
            buf += line.read(4096)
            for address, what, value in bus.feed(buf):
                if what == "card":
                    card = self.bits_chip(value, wire=False)
                    keypad, lines = [], [*self.heard(card), (None, f"from reader {address}")]
                    top = 0
                else:
                    keypad = [(None, f"keypad on reader {address}: {value}")]
                    beep("again")
            talking = bus.good and bus.quiet() <= bus.QUIET
            if not talking and time.time() - since > SPEED_TRY_S:  # nothing makes sense at this speed: try the next
                speed = (speed + 1) % len(BAUDS)
                line.baudrate = BAUDS[speed]
                since = time.time()
                buf.clear()
                line.reset_input_buffer()
            col, big, details = self.osdp_verdict(bus, problem, time.time() - started)
            top = self.show_osdp(BAUDS[speed], talking, col, big, details, card, keypad + lines, top)
            for k in self.keys(0.1, True):
                if k in GO_KEYS:
                    if talking:
                        details = [*details, (None, f"{BAUDS[speed]} baud")]
                    return self.result("OSDP wires", "OSDP wires", col, big, details)
                if k in BACK_KEYS:
                    return
                top += (k in DOWN_KEYS) - (k in UP_KEYS)

    @staticmethod
    def osdp_verdict(bus, problem, seconds):
        """(status, headline, lines) for the bus as it is now."""
        state, big, details = bus.verdict()
        if problem and not bus.good:
            state, big = "warn", "Can't tell"
            details = [
                ("warn", f"The Zero could not {problem}."),
                (None, "Restart the Zero, then listen again."),
            ]
        details = [(VERDICT_COL.get(status), text) for status, text in details]
        if not bus.good and seconds < SPEEDS_S:
            big, details = "Listening", [(None, "trying each speed, about 15 seconds")]
        return VERDICT_COL[state], big, details

    def show_osdp(self, baud, talking, col, big, details, card, lines, top):
        """The last badge on top, or the bus if that went bad. Returns the scroll position."""
        headline = big
        if card and col == BAD:  # a badge read earlier must not cover up a bus that died
            rows = [*details, (None, SEP), (ACC_LINE, f"— Last badge: {who(card)}"), *lines]
        else:
            rows = list(lines)
            if lines:
                rows += [(None, SEP), (ACC_LINE, "— The bus")]
            if card:
                headline = who(card)
                rows.append((col, big))
            rows += details
        return self.show(
            "OSDP wires",
            f"{baud} baud" if talking else f"trying {baud}",
            OK if talking else WARN,
            headline,
            rows,
            {"Esc": "Back", "Enter": "Save it"},
            top,
            FG if col == OK or (card and col != BAD) else col,
        )
