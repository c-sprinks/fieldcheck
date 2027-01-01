"""The screens of Read a card, and the way out of every other screen."""

import shutil
import textwrap

from fieldcheck.cards.chips import card_lines
from fieldcheck.cards.commands import can_copy
from fieldcheck.cards.sound import VOLUMES, volume
from fieldcheck.logs import log_name
from fieldcheck.screen import ACC, BAD, BAR, DIM, FG, OK, WARN, W, draw_row, fit, load_font
from fieldcheck.ui import UI, UP_DOWN

BIG_SIZES = (26, 20, 16)
ROW_H = 14
WRAP_OVER, WRAP_AT = 44, 42  # characters


class Leave(Exception):
    """Esc held, from any screen, or the launcher asked the app to close."""


class CardUI(UI):
    title = "Cards"

    def __init__(self, scr):
        super().__init__(scr)
        scr.big = {size: load_font(size, bold=True) for size in BIG_SIZES}

    def ready(self, sc, tick):
        """Waiting for a card, or for the Proxmark."""
        if sc.state == "error":
            img, d = self.frame("Cards", "error", BAD)
            self.center(d, 48, "Reading went wrong", self.s.fb[15], FG)
            self.center(d, 78, "It keeps trying. The details are in", self.s.f[11], DIM)
            self.center(d, 96, "fieldcheck-logs/errors.txt", self.s.f[11], DIM)
        elif sc.state == "no reader":
            img, d = self.frame("Cards", "no reader", BAD)
            text = "Plug in the Proxmark" if shutil.which("proxmark3") else "No proxmark3 program"
            self.center(d, 48, text, self.s.fb[15], FG)
            self.center(d, 78, "big USB port, next to the network jack", self.s.f[11], DIM)
            self.center(d, 96, "USB switch to the RIGHT (Host)", self.s.f[11], DIM)
        else:
            state = {"start": "starting", "reading": "reading"}.get(sc.state, "ready")
            img, d = self.frame("Cards", state, OK if state == "ready" else WARN)
            self.draw_waiting(d, sc, tick)
        self.footer(d, {"Esc": "Back", "V": f"Beep {VOLUMES[volume()][0]}", "L": "Logs"})
        self.s.show(img)

    def draw_waiting(self, d, sc, tick):
        text = "Reading, hold still" if sc.state == "reading" else "Hold a card on it, up to 10 sec"
        self.center(d, 38, text, self.s.fb[15], FG)
        # the end being checked right now lights up
        self.center(d, 66, "HID Prox, 125 kHz:  big copper coil", self.s.f[11], ACC if sc.side == "coil" else DIM)
        self.center(d, 84, "iCLASS, MIFARE:  the other end", self.s.f[11], ACC if sc.side == "other" else DIM)
        if sc.misses >= 2:
            self.center(d, 101, "try the other end, or Enter for every type", self.s.f[11], WARN)
        x = (tick * 11) % (W - 80)
        d.rounded_rectangle([20, 118, W - 20, 124], radius=3, fill=BAR)
        d.rounded_rectangle([20 + x, 118, 60 + x, 124], radius=3, fill=ACC)

    def card(self, sc, top):
        """The card that was read. Returns the scroll position it really used."""
        chips = sc.card
        first = chips[0]
        name = log_name(sc.path) if sc.path else ""
        states = {
            "reading": "reading",
            "no reader": "no reader",
            "error": "error",
            "on it": f"scan {sc.count}  {sc.when}",
        }
        colours = {"reading": WARN, "no reader": BAD, "error": BAD}
        img, d = self.frame(
            name or "Cards", states.get(sc.state, f"ready, {sc.count} so far"), colours.get(sc.state, OK)
        )
        d.text((8, 25), fit(d, first.kind, self.s.fb[13], W - 16), font=self.s.fb[13], fill=ACC)
        self.draw_big(d, first.big, FG if first.good else WARN)
        y = 76 if first.big else 44
        top, more = self.rows(d, y, card_lines(chips), top, (152 - y) // ROW_H)
        copy = {"C": "Copy"} if any(can_copy(chip) for chip in chips) else {}
        self.footer(d, {"Esc": "Clear", "S": "Note", "N": "Name", **copy, **more, "Enter": "Scan"})
        self.s.show(img)
        return top

    def draw_big(self, d, parts, col):
        """Facility and card number, as large as they fit."""
        size = next((size for size in BIG_SIZES if self.width(d, parts, size) <= W - 16), BIG_SIZES[-1])
        x = 8
        for label, value in parts:
            if label:
                d.text((x, 42 + size - 12), label, font=self.s.f[11], fill=DIM)
                x += d.textlength(label, font=self.s.f[11]) + 6
            d.text((x, 42), value, font=self.s.big[size], fill=col)
            x += d.textlength(value, font=self.s.big[size]) + 16

    def width(self, d, parts, size):
        total = 16 * (len(parts) - 1)
        for label, value in parts:
            if label:
                total += d.textlength(label, font=self.s.f[11]) + 6
            total += d.textlength(value, font=self.s.big[size])
        return total

    def rows(self, d, y, lines, top, count):
        """Draw count of these lines, from the one at top on.

        Returns the scroll position it really used, and the button for the footer when there are more.
        """
        lines = self.wrapped(lines)
        top = max(0, min(top, len(lines) - count))
        for status, text in lines[top : top + count]:
            draw_row(d, y, status, text, self.s.f[11])
            y += ROW_H
        return top, {UP_DOWN: "More"} if len(lines) > count else {}

    def wrapped(self, lines):
        """Long lines broken up, so nothing is cut off at the edge."""
        out = []
        for status, text in lines:
            parts = textwrap.wrap(text, WRAP_AT) if len(text) > WRAP_OVER else [text]
            out += [(None, "  " + part) if i else (status, part) for i, part in enumerate(parts)]
        return out
