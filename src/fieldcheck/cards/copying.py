"""Copy a card: which card to copy, the undo record, comparing two cards, and commands that need watching."""

import json
import os
import re
import time
from typing import NamedTuple

from fieldcheck.cards.chips import TYPED, Chip, same_card, who
from fieldcheck.cards.commands import can_copy, copy_command, quick_for
from fieldcheck.cards.records import BLANKS, key_file, swap_in, to_storage
from fieldcheck.cards.sound import beep
from fieldcheck.keys import BACK_KEYS, read_keys
from fieldcheck.screen import ACC_LINE, BAD, OK, SEP, WARN

SETTLE_S = 0.7  # quiet this long after its last line, a command is finished
HOW_TO_UNDO = (None, "undo: Copy a card, then Undo")


class Source(NamedTuple):
    """What goes onto the blank."""

    way: str  # "lf", "mf" or "iclass" = a copy of that kind of card, "undo" = what was on the blank before
    original: object  # Chip, MifareOriginal, IclassOriginal or the undo record
    command: str = ""  # the one that writes a 125 kHz card


AGAIN = Source("again", None)  # the original didn't read, and the user wants another try


class ResultTexts(NamedTuple):
    """What the screen and the saved file say after a write."""

    title: str
    number: str  # what was written
    name: str  # of the saved file
    good: str  # headline when it reads back right
    bad: str  # headline when it doesn't
    more: list  # lines at the end


def undo_path():
    return f"{BLANKS}/last.json"


def key_files(record):
    """The key files of an undo record that are there: for what was written, then for what was on the card before."""
    return [path for path in (record.get("keys"), key_file(record["bin"])) if path and os.path.exists(path)]


def fixed_serials(chips):
    """Without the ones that make up a new serial every time."""
    return [chip for chip in chips if not chip.key.startswith("14a08")]


def same_iclass_number(a, b):
    """An iCLASS copy keeps its own serial, so only the number can match."""
    return (
        a.key.startswith("ic")
        and b.key.startswith("ic")
        and a.good
        and b.good
        and a.big == b.big
        and a.format == b.format
        and bool(a.big)
        and a.big[-1][0] == "Card"
    )


def compared_card(label, chips, same):
    """One of the two cards in the result of Compare."""
    lines = [
        (None, SEP),
        (ACC_LINE, f"— {label}"),
        (None, " / ".join(who(chip) for chip in chips)[:34]),
        (None, " + ".join(chip.name for chip in chips)[:34]),
    ]
    if same and any(chip.rewrites for chip in chips):
        lines.append((WARN, "rewritable, so it could be a copy"))
    elif same and any(chip.weak for chip in chips):
        lines.append((WARN, "weak read, can't tell if it's rewritable"))
    return lines


# what Scanner.look() calls a kind of card -> its name on the screen. The cards sold with a Proxmark3 only have IC-...
# (13.56 MHz) or ID-... (125 kHz) printed on them.
CARD_KINDS = {"14a": "IC / MIFARE", "ic": "iCLASS", "lf": "ID / 125 kHz"}


class Copying:
    def copy(self):
        if not self.past_unfinished():
            return
        self.write_copy(self.source())

    def copy_scanned(self, chips):
        """Copy the card that Read a card shows."""
        if not self.past_unfinished():
            return
        able = [chip for chip in chips if can_copy(chip)]
        i = 0
        if len(able) > 1:
            i = self.pick("Two chips. Copy which one?", [chip.name for chip in able])
            if i is None:
                return
        command = copy_command(able[i])
        if command:
            self.write_copy(Source("lf", able[i], command))
        else:  # Read a card only asks a MIFARE or iCLASS card who it is, not for what is stored on it
            self.write_copy(self.read_original("Reading the rest of the card"))

    def write_copy(self, source):
        """source = the answer of source()."""
        if not source:
            return
        if source.way == "undo":
            self.undo_record(source.original)
        elif source.way == "iclass":
            self.iclass_copy(source.original)
        elif source.way == "mf":
            self.mf_copy(source.original)
        else:
            self.lf_copy(source.original, source.command)

    def undo_record(self, record):
        if record.get("iclass"):
            self.iclass_undo(record)
        elif record.get("mf"):
            self.mf_undo(record)
        else:
            self.undo(record)

    def source(self):
        """Ask what to copy: a Source, or None for back."""
        last = next((card for card in self.recent() if copy_command(card)), None)
        undo = self.last_copy()
        choices = []
        if last:
            choices.append((f"Last card: {who(last)[:22]}", lambda: Source("lf", last, copy_command(last))))
        choices.append(("Read the card to copy", self.read_source))
        choices.append(("Type a number (HID 26-bit)", self.typed_source))
        if undo:
            choices.append((f"Undo: put {undo['old'][:18]} back", lambda: Source("undo", undo)))
        i = self.pick("Copy a card: from where?", [name for name, _ in choices])
        if i is None:
            return None
        _, chosen = choices[i]
        return chosen()

    def typed_source(self):
        """A badge number that is typed in: a Source, or None for back."""
        number = self.ask_number()
        if number is None:
            return None
        facility, card = number
        typed = Chip(
            "HID Prox  (125 kHz)",
            [("Facility", str(facility)), ("Card", str(card))],
            [(OK, "HID H10301 26-bit")],
            TYPED,
            "",
        )
        return Source("lf", typed, f"lf hid clone -w H10301 --fc {facility} --cn {card}")

    def read_source(self):
        """Have the original laid down and read it: a Source, or None for back."""
        if not self.wait_enter(
            "Copy a card",
            "Card to copy",
            [
                (None, "Prox cards (HID Prox, EM4100, Indala, AWID,"),
                (None, "ioProx, Pyramid): on the BIG COPPER COIL."),
                (None, "MIFARE Classic, iCLASS: on the OTHER END."),
                (None, "Printed ID-... = coil, IC-... = other end."),
            ],
        ):
            return None
        return self.read_original()

    def read_original(self, text="Reading the card to copy"):
        """Read the original that is lying there until it works: a Source, or None for back."""
        while True:
            self.busy(text)
            source = self.source_once()
            if source is not AGAIN:
                return source

    def source_once(self):
        """One try at reading the original: a Source, AGAIN, or None."""
        info = self.pm3.run("hf 14a info") or ""
        if "UID:" in info:
            if "Classic" in info:
                return self.mf_source(info)
            # Ultralight and NTAG can't be copied: the Proxmark's restore never writes the serial, nor the last pages
            # of a plain Ultralight.
            self.ui.notice(self.kb, "Can't copy that type yet")
            return None
        info = self.pm3.run("hf iclass info") or ""
        if "CSN" in info:
            return self.iclass_source(info)
        card = self.on_coil(tries=2)
        if not card:
            return AGAIN if self.again(self.nothing_read(), band=None) else None
        command = copy_command(card)
        if not command:
            self.ui.notice(self.kb, "Can't copy that type yet")
            return None
        return Source("lf", card, command)

    def nothing_read(self):
        """Why no number came back: no card at all, or a card without one."""
        if self.sc.look(frozenset(["lf"]), nameless=True):
            return "That card has no number on it"
        return "No card read. Try either end"

    def wrong_card(self, needs):
        """Title for when the kind of card a step needs didn't answer but another kind does, or "".

        needs = a key of CARD_KINDS. The two antennas hear different cards, so a step that only asks its own
        can't tell a wrong card from no card.
        """
        for kind in CARD_KINDS:
            chips = self.sc.look(frozenset([kind]), nameless=True) if kind != needs else None
            if chips:
                return f"Needs {CARD_KINDS[needs]}, found {chips[0].name.split(' Classic')[0]}"
        return ""

    def again_missing(self, needs, title, what="card"):
        """again() for a card that didn't answer. title = what to say when no other card is there either."""
        wrong = self.wrong_card(needs)
        band = "lf" if needs == "lf" else "hf"
        return self.again(wrong or title, what, band, "Wrong card: change it, try again" if wrong else "")

    def on_coil(self, like=None, tries=3):
        """The 125 kHz card on the coil now, or None. like = a card of the type to ask for first."""
        quick = like and quick_for([like.key])
        for _ in range(tries):
            chips = self.sc.look(frozenset(["lf"]), quick)
            if chips:
                return chips[0]
        return None

    def remember(self, **record):
        """Save the undo record before a write to the card, so a dropout halfway still has its undo.

        It counts as unfinished until finished() says that the write was read back.
        """
        for backup in (record["bin"], *key_files(record)):
            to_storage(backup)  # the Proxmark client doesn't wait for that
        swap_in(undo_path(), json.dumps(record | {"unfinished": True}))

    def finished(self):
        """The write was read back and is good."""
        record = self.last_copy()
        if record and record.pop("unfinished", False):
            swap_in(undo_path(), json.dumps(record))

    def past_unfinished(self):
        """Offer the undo of a write that didn't finish, because the next write replaces it. True = go on."""
        record = self.last_copy()
        if not record or not record.get("unfinished"):
            return True
        i = self.pick(
            "The last write didn't finish",
            [f"Undo: put {record['old'][:18]} back", "Go on (replaces that undo)", "Cancel"],
        )
        if i == 0:
            self.undo_record(record)
        return i == 1

    def dropped_out(self, fail, undo=True):
        """The Proxmark went away during a write. fail = what didn't happen, undo = whether there is one."""
        beep("bad")
        self.result(
            "Write cut off",
            "Card write cut off",
            BAD,
            fail,
            [
                (BAD, "the Proxmark stopped answering"),
                (WARN, "the card may be half written"),
                (None, "Unplug the Proxmark and plug it in again."),
                HOW_TO_UNDO if undo else (WARN, "NOT backed up, there is no undo"),
            ],
        )

    @staticmethod
    def forget_undo():
        """After an undo, and before a write without a backup: no other card must get this undo.

        The backup file stays.
        """
        if os.path.exists(undo_path()):
            os.remove(undo_path())

    def last_copy(self):
        """The undo record, or None."""
        try:
            with open(undo_path()) as f:
                record = json.load(f)
            return record if os.path.exists(record["bin"]) else None
        except (OSError, ValueError, KeyError):
            return None

    def live(self, cmd, end, text, limit=60, stop=False, still=8):
        """Run a command that must not be cut off. Returns everything it printed, or None if the Proxmark is gone.

        Anything sent while `hf mf chk` or `hf mf dump` runs ends it and hangs the board until it is unplugged. So no
        marker is sent behind the command as PM3.run() does: it is over when a line matches end, or when nothing at
        all was printed for `still` seconds.

        limit = after this many seconds the screen says that it takes long; it never cuts the command off.
        stop = left may stop it.
        """
        if not self.pm3.start(cmd):
            return None
        out, dots = [], ""
        started = heard = time.monotonic()
        while True:
            seconds = int(time.monotonic() - started)
            if stop:
                hint = f"{seconds} s"
            elif seconds >= limit:
                hint = f"{seconds} s, still working. Don't move the card"
            else:
                hint = "don't move the card"
            self.busy(text + "." * (seconds % 4), hint, {"Esc": "Stop"} if stop else None)
            new = self.pm3.feed(0.3)
            if new is None:
                return None
            if new or self.pm3.rest != dots:
                out += new
                heard = time.monotonic()
                dots = self.pm3.rest
            quiet = time.monotonic() - heard
            if quiet > still or (quiet > SETTLE_S and any(re.search(end, line) for line in out)):
                break
            if stop and any(k in BACK_KEYS for k in read_keys(self.kb, 0)):
                self.pm3.type("\n")
                stop, limit = False, 0  # it was asked to stop; wait until it has
        self.pm3.run("rem", 8)
        return "\n".join(out)

    def read_both_ends(self, which):
        """Wait for Enter, then one full pass over both antennas. The chips found, or None."""
        if not self.wait_enter(
            "Compare two cards",
            which,
            [
                (None, "Lay the card on the BIG COPPER COIL, 125 kHz"),
                (None, "or the OTHER END (13.56 MHz), then Enter."),
            ],
        ):
            return None
        while True:
            for last_try in (False, False, True):
                self.busy(f"Reading the {which.lower()}")
                self.sc.fresh = True
                try:
                    chips = self.sc.look()
                finally:
                    self.sc.fresh = False
                if chips is None:
                    self.no_reader()
                    return None
                # a weak read hides the sign of a rewritable card
                if chips and (last_try or not any(chip.weak for chip in chips)):
                    beep("good")
                    return chips
            if not self.again(self.nothing_read(), band=None):
                return None

    def compare(self):
        first = self.read_both_ends("First card")
        if not first:
            return
        second = self.read_both_ends("Second card")
        if not second:
            return
        first_fixed, second_fixed = fixed_serials(first), fixed_serials(second)
        same = any(same_card(a, b) for a in first_fixed for b in second_fixed)
        twin = not same and any(same_iclass_number(a, b) for a in first for b in second)
        both_change = len(first_fixed) < len(first) and len(second_fixed) < len(second)
        blind = not same and not twin and both_change and not (first_fixed and second_fixed)
        if same or twin:
            beep("good")
        elif blind:
            beep("again")
        else:
            beep("bad")
        lines = []
        if blind:
            big, name = "Can't tell", "Can't tell cards apart"
            lines = [(WARN, "these change their serial every time")]
        elif not same and not twin:
            big, name = "Different", "Different cards"
        elif twin or any(chip.rewrites or chip.weak for chip in first + second):
            big = name = "Same number"  # which doesn't prove that it is the same card
        else:
            big = name = "Same card"
        if twin:
            lines = [(WARN, "different serials, so one could be a copy")]
        lines += compared_card("First card", first, same) + compared_card("Second card", second, same)
        self.result("Compare two cards", name, OK if big == "Same card" else WARN, big, lines)

    def wipe(self):
        if not self.past_unfinished():
            return
        i = self.pick("Wipe a card blank", ["ID-5577 / T5577 (125 kHz)", "IC-UID or IC-CUID (MIFARE)"])
        if i == 0:
            self.wipe_lf()
        elif i == 1:
            self.wipe_mf()
