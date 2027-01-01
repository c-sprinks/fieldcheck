"""Copy onto, wipe and restore a T5577, the rewritable 125 kHz card."""

import os
import re
import time
from collections.abc import Callable
from typing import NamedTuple

from fieldcheck.cards.chips import TYPED, same_card, who
from fieldcheck.cards.copying import HOW_TO_UNDO
from fieldcheck.cards.records import BLANKS, remove_dump
from fieldcheck.cards.sound import beep
from fieldcheck.screen import ACC_LINE, BAD, OK, WARN

T5577_BYTES = 48
T5577_PAGE0 = 32  # page 0 is the settings and the badge data, page 1 the chip maker's
MAKER_DATA = slice(36, 44)  # blocks 1 and 2 of page 1: the chip maker's, a wipe or copy never touches them
EMPTY = "empty (blank T5577)"  # what the undo record calls a wiped card
NO_NUMBER = "no number"  # what it calls a card that didn't read


def read_blocks(path, blocks):
    with open(path, "rb") as f:
        return f.read()[blocks]


# An undo record without these two fields is still good: then its words say the same.
def was_wiped(record):
    return record.get("wiped", record["new"] == EMPTY)


def had_number(record):
    return record.get("had_number", record["old"] != NO_NUMBER)


class LfWrite(NamedTuple):
    """One write to a T5577, for lf_write()."""

    record: dict  # the undo record
    saved: bool  # whether there is a backup to undo it with
    doing: str  # what the screen says meanwhile
    cut_off: str  # headline when the Proxmark went away
    failed: str  # title of the question whether to try again
    write: Callable  # write(password) sends it; None = the Proxmark is gone
    read_back: Callable  # read_back() -> (did it take, the card on the coil or None)
    show: Callable  # show(did it take, the card on the coil or None)


class CopyLf:
    has_pwd = False  # whether the card that detect() found has a password

    def detect(self, pwd=""):
        """Is a rewritable card on the coil? None = no Proxmark.

        "yes", or "locked", which can also be a card that isn't rewritable: they look the same.
        """
        for _ in range(2):
            text = self.pm3.run("lf t55xx detect" + (f" -p {pwd}" if pwd else ""), 15)
            if text is None:
                return None
            if re.search(r"Chip type\W+T55x7", text):
                self.has_pwd = not re.search(r"Password set\W+No", text)  # -p works on a card without one too
                return "yes"
        return "locked"

    def open_t5577(self, text):
        """Wait for a rewritable card. Its password ("" = none), or None after saying why not.

        text = what the screen says meanwhile.
        """
        pwd = ""
        while True:
            self.busy(text)
            state = self.detect(pwd)
            if state is None:
                self.no_reader()
                return None
            if state == "yes":
                return pwd if self.has_pwd else ""
            pwd = self.unlock()
            if pwd is None:
                return None

    def unlock(self):
        """The card didn't answer as rewritable: ask for its password or try the common ones. Password, or None."""
        i = self.pick(
            self.wrong_card("lf") or "Can't rewrite this card yet",
            ["Move it and try again", "Type its password", "Try common copier passwords"],
        )
        if i is None:
            return None
        if i == 0:
            return ""
        # a password sent to a card that has none is taken as a write, and can ruin it
        self.busy("Checking the card once more")
        if self.detect() == "yes":
            return ""
        if not self.wait_enter(
            "Use a password",
            "This can ruin a blank",
            [
                (WARN, "Only for a card you KNOW has a password."),
                (None, "A card without one that just lies badly"),
                (None, "can be scrambled or locked for good."),
                (None, ""),
                (None, "Not sure? Go back and move the card."),
            ],
            yes="go on",
            no="back",
            bigcol=WARN,
        ):
            return None
        return self.ask_password() if i == 1 else self.try_common_passwords()

    def ask_password(self):
        text = self.ui.ask_text(self.kb, "Password, 8 characters 0-9 a-f", "", "51243648")
        if text and re.fullmatch("[0-9a-fA-F]{8}", text.strip()):
            return text.strip()
        if text is not None:
            self.ui.notice(self.kb, "Needs 8 characters, 0-9 and a-f")
        return None

    def try_common_passwords(self):
        # Any input stops this command, so it can't have a marker behind it.
        found = self.live("lf t55xx chk", r"time in check pwd|no keys found", "Trying common passwords", 150, still=15)
        if found is None:
            self.no_reader()
            return None
        m = re.search(r"found valid password\W+([0-9A-Fa-f]{8})", found)
        if m:
            return m[1]
        self.ui.notice(self.kb, "No common password worked")
        return None

    def lf_again(self, title, pwd, names):
        """After a write that didn't take: let the card be moved, and check that it is still the same one.

        names = the numbers it may show. Returns the password it needs now ("" = none), or None to stop. The old
        password is never tried by itself: the write before this one cleared it, and a password sent to a card without
        one can scramble it. unlock() asks and warns first.
        """
        while self.again(title, band="lf"):
            need = ""
            while True:
                self.busy("Checking the card")
                state = self.detect(need)
                if state is None:
                    self.no_reader()
                    return None
                if state == "yes":
                    need = need if self.has_pwd else ""
                    break
                if not pwd:
                    break
                need = self.unlock()
                if need is None:
                    return None
            if state != "yes":
                title = "The card isn't answering"
                continue
            card = self.on_coil(tries=1)
            if card and who(card) not in names:
                title = "Not the same card. Nothing changed"
                continue
            return need
        return None

    def dump_t5577(self, path, pwd=""):
        """The card's 12 blocks as 48 bytes, saved as path.bin, or b"" if it didn't read."""
        remove_dump(path)
        self.pm3.run(f"lf t55xx dump -f {path}" + (f" -p {pwd} --override" if pwd else ""), 20)
        try:
            data = read_blocks(path + ".bin", slice(None))
        except OSError:
            return b""
        return data if len(data) == T5577_BYTES else b""

    def backup_t5577(self, path, pwd=""):
        """Save the card for undo. The chip has no checksum, so two reads must agree on page 0."""
        check = BLANKS + "/check"
        first = self.dump_t5577(path, pwd)
        second = self.dump_t5577(check, pwd) if first else b""
        remove_dump(check)
        return bool(first) and first[:T5577_PAGE0] == second[:T5577_PAGE0]

    def new_backup(self, pwd):
        """Back up the card, with the time as its name. (path without its ending, whether it worked)."""
        os.makedirs(BLANKS, exist_ok=True)
        base = f"{BLANKS}/{time.strftime('%Y%m%d-%H%M%S')}"
        return base, self.backup_t5577(base, pwd)

    def blocks_now(self, blocks):
        """Some of what is on the card now, or b"" if it didn't read."""
        check = BLANKS + "/check"
        remove_dump(check)
        self.pm3.run(f"lf t55xx dump -f {check}", 20)
        data = read_blocks(check + ".bin", blocks) if os.path.exists(check + ".bin") else b""
        remove_dump(check)
        return data

    def lf_copy(self, src, cmd):
        """Copy a 125 kHz card. cmd = the Proxmark command that writes it."""
        want = who(src)
        if not self.wait_enter(
            "Copy a card",
            want,
            [
                (ACC_LINE, src.kind),
                (None, "Take the original OFF."),
                (None, "Put the REWRITABLE card (ID-5577 or T5577)"),
                (None, "flat on the middle of the BIG COPPER COIL."),
                (None, "Real HID cards can't be the blank."),
            ],
            yes="check the blank",
        ):
            return
        pwd = self.open_t5577("Checking the blank")
        if pwd is None:
            return
        old = self.on_coil(src, 1) or self.on_coil(tries=1)
        had = who(old) if old else NO_NUMBER
        if same_card(old, src):
            self.ui.notice(self.kb, "It already has that number. Is it the original?")
            return
        self.busy("Backing up the blank")
        base, saved = self.new_backup(pwd)
        if not self.wait_enter(
            "Copy a card",
            "Erase this card?",
            [
                (None, f"on it now:   {had}"),
                (OK, f"will be:       {want}"),
                (None, ""),
                (OK, "backed up, so you can undo it") if saved else (WARN, "NOT backed up, there is no undo"),
                (None, "Don't move it until it beeps."),
            ],
            yes="write it",
            bigcol=WARN,
        ):
            return
        record = {
            "bin": base + ".bin",
            "old": had,
            "new": want,
            "old_key": old.key if old else "",
            "new_key": src.key,
            "had_number": bool(old),
            "wiped": False,
        }

        def write(pwd):
            if pwd:  # the copy commands can't use a password, so clear it first
                self.pm3.run(f"lf t55xx wipe -p {pwd}", 20)
            return self.pm3.run(cmd, 25)

        def read_back():
            now = self.on_coil(src)
            return same_card(now, src), now

        def show(good, now):
            self.show_copied(src, now, had, good, saved)

        failed = "Copy did NOT take"
        self.lf_write(LfWrite(record, saved, f"Writing {want}", failed, failed, write, read_back, show), pwd)

    def lf_write(self, job, pwd):
        """Write, read back and show it. If it didn't take, let the card be moved and write again.

        pwd = the password the card has now, "" = none.
        """
        record = job.record
        while True:
            self.busy(job.doing)
            if job.saved:
                self.remember(**record)
            else:
                self.forget_undo()
            if job.write(pwd) is None:
                self.dropped_out(job.cut_off, job.saved)
                return
            good, now = job.read_back()
            beep("good" if good else "bad")
            if good:
                self.finished()
            elif job.saved and now:
                self.remember(**record, half=who(now))
            job.show(good, now)
            if good:
                return
            seen = who(now) if now else record["old"]
            pwd = self.lf_again(job.failed, pwd, (record["old"], record["new"], seen))
            if pwd is None:
                return

    def show_copied(self, src, now, had, good, saved):
        want = who(src)
        if good:
            line = (OK, f"read back {want}, matches")
        else:
            line = (BAD, f"read back {who(now)}" if now else "nothing read back")
        lines = [line, (None, src.kind), (None, f"it had {had} before")]
        if saved:
            lines.append(HOW_TO_UNDO)
        self.result(
            "Copy a card",
            f"{want} copied to card" if good else f"{want} copy failed",
            OK if good else BAD,
            "Copy is good" if good else "Copy did NOT take",
            lines,
        )

    def undo(self, record):
        """Put back what was on a 125 kHz card before a copy or wipe."""
        if not self.wait_enter(
            "Undo a copy",
            f"Put {record['old']} back",
            [
                (None, f"Lay the ID / 125 kHz card with {record['new']}"),
                (None, "flat on the BIG COPPER COIL."),
                (None, "Don't move it until it beeps."),
            ],
            yes="put it back",
        ):
            return
        while True:
            self.busy("Checking the card")
            state = self.detect()
            if state is None:
                return self.no_reader()
            now = self.on_coil(tries=2)
            answers = state == "yes"
            ours = answers and self.is_undo_card(record, now)
            # A write that was cut off can leave any number, or settings that keep the card from answering.
            unfinished = record.get("unfinished") or record.get("half")
            if not ours and (unfinished or (answers and not now)):
                i = self.ask_right_card(record, now, answers)
                if i == 0:
                    continue
                if i != 1:
                    return
                ours = True
            if not ours and not answers:
                if not self.again_missing("lf", "The card isn't answering"):
                    return
                continue
            if not ours:
                why = "Not the same card. Nothing changed"
            else:
                good = self.put_back(record)
                if good is None:
                    return self.dropped_out("It did NOT go back")
                if good:
                    return
                why = "It did NOT go back"
            if not self.again(why, band="lf"):
                return

    @staticmethod
    def is_it(card, key, text):
        """Is this the card an undo record talks about? By its data when that was saved, else by the text it showed."""
        if not card:
            return False
        return card.key == key if key and key != TYPED else who(card) == text

    def is_undo_card(self, record, now):
        """Does the card show what the record says: the new number, the old one, or what a half-taken write left?"""
        if self.is_it(now, record.get("new_key"), record["new"]) or self.is_it(
            now, record.get("old_key"), record["old"]
        ):
            return True
        half = record.get("half")
        return bool(now and half and who(now) == half)

    def ask_right_card(self, record, now, answers=True):
        """The card can't prove it is the right one. 0 = change or move it, 1 = it is the right one, else cancel."""
        wiped = answers and not now and was_wiped(record)
        if not answers:
            title = "The card isn't answering"
        elif wiped and self.other_maker_data(record):
            title = "Looks like ANOTHER card"
        elif wiped:
            title = "Is this the card you wiped?"
        elif now:
            title = f"This card shows {who(now)}"
        else:
            title = "This card shows no number"
        self.drop_keys()
        return self.pick(
            title,
            [
                "Change the card, then try again" if wiped else "Move the card, then try again",
                "It's the right one: undo it",
                "Cancel",
            ],
        )

    def other_maker_data(self, record):
        """True = the maker's data differs from the backup: another card.

        False = the same or not readable, which proves nothing: some copy chips all carry the same data.
        """
        want = read_blocks(record["bin"], MAKER_DATA)
        got = self.blocks_now(MAKER_DATA)
        return len(want) == len(got) == 8 and got != want

    def put_back(self, record):
        """Write the backup to the card and say how it went. True / False, None = no Proxmark."""
        self.busy("Putting it back")
        self.remember(**record)
        if self.pm3.run(f"lf t55xx restore -f {record['bin']}", 40) is None:
            return None
        good, now = self.lf_restored(record)
        if good:
            self.forget_undo()
        beep("good" if good else "bad")
        if now:
            line = f"reads {who(now)}"
        else:
            line = "read back, matches the backup" if good else "could not confirm it"
        self.result(
            "Undo a copy",
            f"{record['old']} put back" if good else "Undo failed",
            OK if good else BAD,
            "Back to how it was" if good else "It did NOT go back",
            [(OK if good else BAD, line), (None, f"it had {record['new']}")],
        )
        return good

    def lf_restored(self, record):
        """Did the undo take? (True or False, the card read back or None).

        A number has to read back. A card that had none is read out and compared with its backup, because "nothing
        read" also happens when the card slid off or the Proxmark is gone.
        """
        card = self.on_coil(tries=2)
        if had_number(record):
            return self.is_it(card, record.get("old_key"), record["old"]), card
        page0 = slice(T5577_PAGE0)
        want = read_blocks(record["bin"], page0)
        for _ in range(3):
            got = self.blocks_now(page0) if self.detect() == "yes" else b""
            if got == want:
                return True, card
        return False, card

    def wipe_lf(self):
        if not self.wait_enter(
            "Wipe a blank",
            "ID-5577 or T5577 blank",
            [
                (None, "Put the REWRITABLE card flat on the middle"),
                (None, "of the BIG COPPER COIL."),
                (None, "Real HID / EM cards can't be wiped."),
            ],
            yes="check the card",
        ):
            return
        pwd = self.open_t5577("Checking the card")
        if pwd is None:
            return
        old = self.on_coil(tries=1)
        had = who(old) if old else NO_NUMBER
        self.busy("Backing up the card")
        base, saved = self.new_backup(pwd)
        if not self.wait_enter(
            "Wipe a blank",
            "Wipe this card?",
            [
                (None, f"on it now:   {had}"),
                (OK, f"will be:       {EMPTY}"),
                (None, ""),
                (OK, "backed up, so you can undo it") if saved else (WARN, "NOT backed up, no undo"),
                (None, "Don't move it until it beeps."),
            ],
            yes="wipe it",
            bigcol=WARN,
        ):
            return
        record = {
            "bin": base + ".bin",
            "old": had,
            "new": EMPTY,
            "old_key": old.key if old else "",
            "new_key": "",
            "had_number": bool(old),
            "wiped": True,
        }

        def write(pwd):
            return self.pm3.run("lf t55xx wipe" + (f" -p {pwd}" if pwd else ""), 25)

        def read_back():
            now = self.on_coil(tries=2)
            return now is None and self.detect() == "yes", now  # it has to answer: not just out of place

        def show(good, now):
            self.show_wiped(now, good, saved)

        job = LfWrite(record, saved, "Wiping the card", "Wipe did NOT take", "Wipe failed", write, read_back, show)
        self.lf_write(job, pwd)

    def show_wiped(self, now, good, saved):
        if good:
            big, line = "Blank now", (OK, "wiped, reads as blank now")
        elif now:
            big, line = "Still has data", (BAD, f"still reads {who(now)}")
        else:
            big, line = "Can't tell", (BAD, "the card isn't answering")
        lines = [line, HOW_TO_UNDO] if saved else [line]
        self.result("Wipe a blank", "Card wiped" if good else "Wipe failed", OK if good else BAD, big, lines)
