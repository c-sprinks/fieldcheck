"""Copy the badge number of a legacy iCLASS card onto a writable legacy iCLASS blank. Not yet tried on real cards.

Reads and writes with the standard key (--ki 0). The number is in blocks 6 to 9 of 8 bytes each. The serial (CSN)
stays the blank's own, which is fine because readers go by the number. SE, Seos and Elite cards can't be copied:
reading them fails.
"""

import os
import re
import time
from typing import NamedTuple

from fieldcheck.cards.copying import AGAIN, HOW_TO_UNDO, ResultTexts, Source
from fieldcheck.cards.decode import csn_in
from fieldcheck.cards.records import BLANKS, remove_dump
from fieldcheck.cards.sound import beep
from fieldcheck.screen import BAD, OK, WARN

NUMBER = slice(6 * 8, 10 * 8)  # blocks 6 to 9 in a dump


def number_blocks(img):
    """Blocks 6 to 9, or None when the dump is too short to have them."""
    return img[NUMBER] if img and len(img) >= NUMBER.stop else None


class IclassOriginal(NamedTuple):
    csn: str  # the serial
    img: bytes  # the whole card


class CopyIclass:
    def iclass_csn(self):
        """Serial of the iCLASS card lying there now, or ""."""
        return csn_in(self.pm3.run("hf iclass info") or "")

    def iclass_dump(self, name):
        """The whole card, also saved as {name}.bin, or None."""
        base = f"{BLANKS}/{name}"
        # The client puts -dump behind the name it is given, or not.
        remove_dump(base)
        remove_dump(base + "-dump")
        text = self.live(
            f"hf iclass dump --ki 0 -f {base}", r"saved to|Saved|Done|^\[!!\]", "Reading with the standard key", 40
        )
        if text is None or re.search(r"[Ff]ailed|time out|aborted", text):  # part of it is not a backup
            return None
        path = base + ".bin"
        if not os.path.exists(path):
            if not os.path.exists(base + "-dump.bin"):
                return None
            os.replace(base + "-dump.bin", path)
        with open(path, "rb") as f:
            return f.read()

    def iclass_source(self, info):
        """Read the original: a Source, AGAIN, or None. info = the text of `hf iclass info`."""
        os.makedirs(BLANKS, exist_ok=True)
        csn = csn_in(info)
        img = self.iclass_dump("source")
        if not csn or not number_blocks(img):  # without the serial the blank can't be told from the original
            return AGAIN if self.again("Can't read it (SE / Seos never copy)") else None
        beep("good")
        return Source("iclass", IclassOriginal(csn, img))

    def iclass_write(self, img, csn):
        path = BLANKS + "/write.bin"
        with open(path, "wb") as f:
            f.write(img)
        self.live(
            f"hf iclass restore -f {path} --ki 0 --first 6 --last 9",
            r"Done|saved|written|restore.*complete|^\[!!\]",
            "Writing the credential",
            40,
        )
        os.remove(path)
        self.sc.forget("ic" + csn)  # the serial stays, so an earlier read would still show the old number

    def iclass_put(self, img, record, texts):
        """Write and read back, only ever on the card with the serial in the undo record. True = it took.

        The record is saved right before the write: until then the undo of an earlier card still counts.
        """
        csn = record["csn"]
        written = False
        while True:
            now = self.iclass_csn()
            if now == csn:
                self.remember(**record)
                self.iclass_write(img, csn)
                written = True
                if self.iclass_csn() == csn and self.iclass_done(img, texts):
                    return True
                why = texts.bad
            else:
                why = "Not the same card. Nothing changed" if now else "No iCLASS card seen"
            if self.pm3.run("rem") is None:
                if written:
                    self.dropped_out(texts.bad)
                else:
                    self.no_reader()
                return False
            if not self.again(why):
                return False

    def iclass_done(self, img, texts):
        """Read the card back and show whether the number matches img."""
        back = self.iclass_dump("check")
        remove_dump(BLANKS + "/check")
        remove_dump(BLANKS + "/source")
        good = number_blocks(back) is not None and number_blocks(back) == number_blocks(img)
        if good:
            self.finished()
        beep("good" if good else "bad")
        if good:
            line = (OK, "read back, the number matches (blocks 6-9)")
        elif back is not None:
            line = (WARN, "wrote, but blocks 6-9 read back different")
        else:
            line = (BAD, "could not read it back. Lay it flat, try again")
        self.result(
            texts.title,
            texts.name if good else texts.name + " check",
            OK if good else WARN,
            texts.good if good else texts.bad,
            [line, (None, texts.number), *texts.more],
        )
        return good

    def iclass_copy(self, src):
        want = src.csn
        if not self.wait_enter(
            "Copy a card",
            want,
            [
                (OK, "iCLASS legacy, read with the standard key"),
                (None, "Take the original OFF."),
                (None, "Put a WRITABLE legacy iCLASS blank on the"),
                (None, "13.56 end. SE, Seos, Elite can't be a blank,"),
                (None, "and the serial (CSN) can't be changed."),
            ],
            yes="check the blank",
        ):
            return
        blank = self.iclass_blank(src.csn)
        if not blank:
            return
        csn, base = blank
        if not self.wait_enter(
            "Copy a card",
            "Write the credential?",
            [
                (None, f"onto serial {csn}"),
                (OK, f"from serial {want}"),
                (None, "copies blocks 6-9 (the number)"),
                (None, "the serial (CSN) stays the blank's own"),
                (OK, "backed up, so you can undo it"),
                (None, "Don't move it until it beeps."),
            ],
            yes="write it",
            bigcol=WARN,
        ):
            return
        record = {"iclass": True, "bin": f"{BLANKS}/{base}.bin", "old": "the blank", "new": want, "csn": csn}
        more = [(None, "the reader keys on the number, not the serial"), HOW_TO_UNDO]
        name = f"{want} written"
        texts = ResultTexts("Copy a card", want, name, "Credential copied", "Copy did NOT take", more)
        self.iclass_put(src.img, record, texts)

    def iclass_blank(self, original):
        """Find a blank and back it up: (its serial, name of the backup), or None. original = serial of the original."""
        while True:
            self.busy("Checking the blank")
            csn = self.iclass_csn()
            if csn and csn == original:
                if not self.again("Same serial: is it the original?", band=""):
                    return None
                continue
            base = time.strftime("%Y%m%d-%H%M%S")
            if csn and number_blocks(self.iclass_dump(base)) and self.iclass_csn() == csn:
                return csn, base
            if csn:
                go_on = self.again("Can't read the blank", "blank")
            else:
                go_on = self.again_missing("ic", "No iCLASS card seen", "blank")
            if not go_on:
                return None

    def iclass_undo(self, record):
        """Put back the number a blank had before a copy."""
        if not self.wait_enter(
            "Undo a copy",
            f"Put {record['old']} back",
            [
                (None, f"Lay the iCLASS card that now has {record['new']}"),
                (None, "flat on the 13.56 end."),
                (None, "Don't move it until it beeps."),
            ],
            yes="put it back",
        ):
            return
        if not self.find_iclass_undo_card(record):
            return
        with open(record["bin"], "rb") as f:
            img = f.read()
        old, more = record["old"], [(None, f"it had {record['new']}")]
        name = f"{old} put back"
        texts = ResultTexts("Undo a copy", old, name, "Back to how it was", "It did NOT go back", more)
        if self.iclass_put(img, record, texts):
            self.forget_undo()

    def find_iclass_undo_card(self, record):
        """Wait for the card of the undo record. True = it is there."""
        while True:
            self.busy("Checking the card")
            csn = self.iclass_csn()
            if csn and csn == record["csn"]:
                return True
            if csn:
                go_on = self.again("Not the same card. Nothing changed")
            else:
                go_on = self.again_missing("ic", "No iCLASS card seen")
            if not go_on:
                return False
