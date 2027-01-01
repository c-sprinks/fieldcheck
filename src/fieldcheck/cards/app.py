"""The Cards part, for a Proxmark3 Easy on the USB port: is it the card, the reader or the panel?

Runs as the ordinary user, because root has no sound session. Only Copy a card ever writes to a card, and only after
Enter on its "Erase" or "Wipe" question. Every card read is saved on the Zero and nowhere else.
"""

import os
import shutil
import signal

from fieldcheck.cards.commands import can_copy
from fieldcheck.cards.copy_iclass import CopyIclass
from fieldcheck.cards.copy_lf import CopyLf
from fieldcheck.cards.copy_mifare import CopyMifare
from fieldcheck.cards.copying import Copying
from fieldcheck.cards.field import FieldTools
from fieldcheck.cards.pm3 import PORT
from fieldcheck.cards.records import LOGS, keep_private, note_scan
from fieldcheck.cards.scanner import Scanner
from fieldcheck.cards.screens import CardUI, Leave
from fieldcheck.cards.sound import beep, next_volume
from fieldcheck.cards.wire_screens import WireScreens
from fieldcheck.keys import (
    BACK_KEYS,
    DOWN_KEYS,
    EXIT_HOLD_S,
    GO_KEYS,
    HOLD_SHOWS_S,
    K_ENTER,
    K_N,
    K_NUM,
    K_S,
    K_V,
    UP_KEYS,
    Z_LEFT,
    Z_RIGHT,
    Tap,
    esc_held,
    open_keys,
    read_keys,
    scroll_keys,
    step,
)
from fieldcheck.launch import go_front
from fieldcheck.logs import name_run, set_log_name
from fieldcheck.screen import ACC, BAD, DIM, FG, OK, WARN, WHITE, Screen, W, answer_boxes, tile_pic
from fieldcheck.ui import UP_DOWN

K_L = 38
K_C = 46  # on the keypad this is the right arrow too
ROWS, ROWS_OVER_ANSWERS = 7, 6  # small lines that fit on a screen

MENU = [
    ("Read a card", "type, facility, number"),
    ("Reader signal", "is it on, which cards"),
    ("Act like a badge", "send a known card number"),
    ("Watch a scan", "on the card or the wires"),
    ("Copy a card", "copy, compare or wipe"),
    ("Logs", "open, search or name"),
]
TILE_COL = [(36, 112, 214), (24, 140, 112), (138, 82, 200), (204, 112, 34), (190, 58, 96), (74, 84, 106)]


class App(FieldTools, WireScreens, Copying, CopyLf, CopyMifare, CopyIclass):
    """The menu, the screens every tool uses, and Read a card. The other tools are in the mixins."""

    closing = False  # set by SIGTERM: leave at the next key check, never in the middle of a command

    def __init__(self, scr=None, keys=None, pm3=None):
        self.scr = scr or Screen()
        self.ui = CardUI(self.scr)
        self.kb = open_keys() if keys is None else keys
        self.sc = Scanner(pm3)
        self.sc.pause = True
        self.sc.start()
        self.pm3 = self.sc.pm3

    def recent(self):
        """The last card read, also after it was cleared from the screen."""
        return self.sc.card or self.sc.last_card or []

    def drop_keys(self):
        """Forget keys pressed while the app was busy: a spare Enter must not answer the next question."""
        for _ in range(50):
            if not read_keys(self.kb, 0):
                break

    def keys(self, wait=0.25, hold=False):
        """Keys pressed. Holding Esc counts down and leaves the app from anywhere.

        hold = something is on the screen to scroll, so a held arrow repeats.
        """
        while True:
            pressed = (scroll_keys if hold else read_keys)(self.kb, wait)
            held = esc_held()
            if held >= EXIT_HOLD_S or self.closing:
                raise Leave
            if held < HOLD_SHOWS_S:
                return pressed
            wait = min(wait, 0.1)
            self.ui.leaving(held)

    def show(self, title, right, col, big, lines, buttons, top=0, bigcol=FG, answers=None, note=""):
        """Title, one big line, then small lines. Returns the scroll position it really used.

        answers = (no, yes) draws those two instead of the buttons. note = a few words beside the buttons.
        """
        img, d = self.ui.frame(title, right, col)
        size = next((size for size in (20, 16) if d.textlength(big, font=self.scr.big[size]) <= W - 16), 16)
        d.text((8, 27), big, font=self.scr.big[size], fill=bigcol)
        top, more = self.ui.rows(d, 55, lines, top, ROWS_OVER_ANSWERS if answers else ROWS)
        if answers:
            no, yes = answers
            answer_boxes(d, self.scr, 147, (no, ()), (yes, ()))
        else:
            self.ui.footer(d, buttons | more, note)
        self.scr.show(img)
        return top

    def busy(self, text, hint="don't move the card", buttons=None):
        img, d = self.ui.frame("Copy a card", "working", WARN)
        self.ui.center(d, 60, text, self.scr.fb[15], FG)
        self.ui.center(d, 90, hint, self.scr.f[11], DIM)
        self.ui.footer(d, buttons or {})
        self.scr.show(img)

    def no_reader(self):
        installed = shutil.which("proxmark3")
        self.ui.notice(
            self.kb,
            "Proxmark not answering. Unplug it, plug it in" if installed else "The proxmark3 program isn't installed",
        )

    def pick(self, title, names):
        """Up to 5 one-line choices. Index, or None for back."""
        sel = 0
        while True:
            img, d = self.ui.frame(title)
            for i, name in enumerate(names):
                y = 28 + i * 25
                if i == sel:
                    d.rounded_rectangle([4, y, W - 4, y + 22], radius=5, fill=ACC)
                d.text((12, y + 3), f"{i + 1}  {name}", font=self.scr.fb[13], fill=WHITE if i == sel else FG)
            self.ui.footer(d, {"Esc": "Back", "Enter": "Choose"})
            self.scr.show(img)
            for k in self.keys(1.0, True):
                if k in K_NUM and K_NUM[k] <= len(names):
                    return K_NUM[k] - 1
                if k in GO_KEYS:
                    return sel
                if k in BACK_KEYS:
                    return None
                sel = step(sel, (k in DOWN_KEYS) - (k in UP_KEYS), len(names))

    def wait_enter(self, title, big, lines, yes="go on", no="cancel", bigcol=FG):
        """Stop until Enter or right (True) or left (False).

        yes and no = what the two buttons say. Under a question they start with YES and NO.
        """
        if big.endswith("?"):
            yes, no = "YES, " + yes, "NO, " + no
        if len(lines) > ROWS_OVER_ANSWERS:
            lines = [line for line in lines if line[1]]  # the buttons need the room of one empty line
        self.drop_keys()
        top = 0
        while True:
            top = max(0, min(top, len(lines) - ROWS_OVER_ANSWERS))
            more = f"{UP_DOWN} for more" if len(lines) > ROWS_OVER_ANSWERS else ""
            top = self.show(title, more, DIM, big, lines, {}, top, bigcol, (no, yes))
            for k in self.keys(1.0, True):
                if k in GO_KEYS:
                    return True
                if k in BACK_KEYS:
                    return False
                top += (k in DOWN_KEYS) - (k in UP_KEYS)

    def again(self, title, what="card", band="hf", first=""):
        """Something didn't work: offer to move the card and go on from here. True = try again.

        band = which end the position finder watches; None = ask, "" = position isn't the problem, don't offer it.
        first = another text for the first choice.
        """
        beep("bad")
        names = [first or f"Move the {what}, then try again"]
        if band != "":
            names.append("Find the spot (it beeps)")
        names.append("Cancel")
        while True:
            self.drop_keys()
            i = self.pick(title, names)
            if i is None or names[i] == "Cancel":
                return False
            if i == 0 or self.find_spot(band):
                self.busy("Trying again")
                return True

    def save(self, name, lines, label=""):
        """Returns the path, or "" if it could not be saved."""
        try:
            path = LOGS.save(name, lines)
        except OSError:
            return ""
        if label:
            set_log_name(path, label)
        return path

    def result(self, title, name, st, big, lines):
        """Save it, then show it until left/Enter. N names it."""
        path = self.save(name, [(st, big), *lines])
        top = 0
        label = ""
        self.drop_keys()
        while True:
            top = self.show(
                label or title,
                "saved" if path else "NOT SAVED",
                DIM if path else BAD,
                big,
                lines,
                {"Esc": "Back", "N": "Name the door"} if path else {"Esc": "Back"},
                top,
                st if st != OK else FG,
            )
            for k in self.keys(1.0, True):
                if k == K_N and path:
                    label = name_run(self.ui, self.kb, path)
                elif k in UP_KEYS:
                    top -= 1
                elif k in DOWN_KEYS:
                    top += 1
                elif k in BACK_KEYS or k in GO_KEYS:
                    return path

    def past_checks(self):
        LOGS.browse(self.ui, self.kb)

    def read_card(self):
        sc = self.sc
        sc.pause = False
        tick = top = 0
        shown = sc.version
        try:
            while True:
                if sc.version != shown:
                    shown, top = sc.version, 0
                    if not sc.saved:
                        self.ui.notice(self.kb, "Could not save this scan")
                if sc.card:
                    top = self.ui.card(sc, top)
                else:
                    self.ui.ready(sc, tick)
                tick += 1
                for k in self.keys(hold=bool(sc.card)):
                    if k == K_L:
                        sc.pause = True
                        self.past_checks()
                        sc.pause = False
                    elif k == K_V:
                        next_volume()
                    elif sc.card:
                        top += (k in DOWN_KEYS) - (k in UP_KEYS)
                        self.card_key(k)
                    elif k in BACK_KEYS:
                        return
                    elif k in GO_KEYS:
                        sc.rescan = True
        finally:
            sc.pause = True

    def card_key(self, k):
        """A key pressed while a card is on the screen."""
        sc = self.sc
        if k == K_N and sc.path:
            name_run(self.ui, self.kb, sc.path)
        elif k == K_S and sc.path:
            path, scan = sc.path, sc.count  # this card, even if another one is laid down during the typing
            note = self.ui.ask_text(self.kb, f"Note for scan {scan}", "", "after panel reset   new reader")
            if note and not note_scan(path, note, scan):
                self.ui.notice(self.kb, "Could not save the note")
        elif k == K_C:
            chips = sc.card  # the reader loop can put another card here at any time
            if any(can_copy(chip) for chip in chips):
                self.free()
                self.copy_scanned(chips)
                sc.pause = False
        elif k == K_ENTER:
            sc.rescan = True
        elif k in BACK_KEYS:
            sc.last_card = sc.card or sc.last_card
            sc.card = None

    def copy_menu(self):
        i = self.pick(
            "Copy a card",
            ["Copy a card onto a blank", "Compare two cards", "Wipe a card blank", "Find the best spot (it beeps)"],
        )
        if i is not None:
            (self.copy, self.compare, self.wipe, self.find_spot)[i]()

    def menu(self, sel):
        here = os.path.exists(PORT)
        if not here and not self.sc.busy:
            self.pm3.close()  # a client whose Proxmark was pulled never finds it again: start a new one next time
        img, d = self.ui.frame("Cards", "Proxmark on" if here else "plug in Proxmark", OK if here else WARN)
        for i, (name, _) in enumerate(MENU):
            x, x2 = 4 + i % 3 * 105, 106 + i % 3 * 105
            y = 26 + (i // 3) * 64
            mid = (x + x2) // 2
            d.rounded_rectangle(
                [x, y, x2, y + 60], radius=8, fill=TILE_COL[i], outline=WHITE if i == sel else None, width=3
            )
            pic = tile_pic(f"card-{i}")
            img.paste(pic, (mid - 18, y + 4), pic)
            font = self.scr.fb[10]
            d.text((mid - d.textlength(name, font=font) / 2, y + 42), name, font=font, fill=WHITE)
            d.text((x + 6, y + 4), str(i + 1), font=self.scr.f[10], fill=(225, 232, 245))
        self.ui.footer(d, {"Esc": "Back", "Enter": "Open"}, MENU[sel][1])
        self.scr.show(img)

    def free(self):
        """Wait for the card reader loop to let go of the Proxmark."""
        self.sc.pause = True
        tick = 0
        while self.sc.busy:
            self.ui.working("One moment", tick, "finishing the last read")
            tick += 1
            self.keys(0.2)

    def main(self):
        """The menu, until the app is left. Tapping Esc goes back to the front page."""
        front = False
        try:
            self.run_menu()
            front = True
        except Leave:
            pass
        finally:
            self.close()
            if front:
                go_front(3)
        return 0

    def run_menu(self):
        """Open tools until Esc is tapped."""
        tools = (self.read_card, self.reader_signal, self.act_like, self.watch, self.copy_menu, self.past_checks)
        sel = 0
        tap = Tap()
        while True:
            self.menu(sel)
            go = False
            pressed = self.keys(1.0)
            if tap(pressed):
                return
            for k in pressed:
                if k in K_NUM and K_NUM[k] <= len(MENU):
                    sel, go = K_NUM[k] - 1, True
                elif k == K_ENTER:
                    go = True
                else:
                    sel = menu_move(sel, k)
            if go:
                self.free()
                try:
                    tools[sel]()
                except OSError as e:
                    self.ui.notice(self.kb, f"Stopped: {e.strerror or e}")

    def close(self):
        self.sc.stop = True
        self.sc.join(3)
        if not self.pm3.sniffing:  # else the client lives on by itself until the Proxmark's button is pressed
            self.pm3.close()
        for fd in self.kb:
            os.close(fd)
        self.scr.close()


def menu_move(sel, k):
    """Arrows over 2 rows of 3 tiles."""
    if k == Z_RIGHT:
        return (sel + 1) % len(MENU)
    if k == Z_LEFT:
        return (sel - 1) % len(MENU)
    if (k in DOWN_KEYS and sel < 3) or (k in UP_KEYS and sel >= 3):
        return (sel + 3) % 6
    return sel


def main():
    keep_private()
    app = App()

    def close_soon(*_):
        app.closing = True

    # The Zero's launcher sends SIGTERM during an Esc hold and kills the app 3 s after that. Closing at the next key
    # check lets a card command finish first.
    signal.signal(signal.SIGTERM, close_soon)
    return app.main()
