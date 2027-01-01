"""Copy MIFARE Classic 1K and 4K onto a blank whose serial can be changed, and wipe or restore those blanks.

The two kinds of blank are IC-UID (Gen 1a, "1a" here), which has a back door that ignores keys and access rights,
and IC-CUID (Gen 2, "cuid"), which is written like an ordinary card. A key file is all A keys followed by all
B keys, 6 bytes each.
"""

import glob
import os
import re
import time
from dataclasses import dataclass
from typing import NamedTuple

from fieldcheck.cards.copying import AGAIN, HOW_TO_UNDO, ResultTexts, Source, key_files
from fieldcheck.cards.decode import WEAK
from fieldcheck.cards.records import BLANKS, key_file, remove_dump
from fieldcheck.cards.sound import beep
from fieldcheck.screen import BAD, OK, WARN

SECTORS = {"1k": 16, "4k": 40}
BYTES = {"1k": 1024, "4k": 4096}
BLOCK = 16  # bytes
KEY = 6  # bytes
CLIENT_ERROR = r"^\[!!\]"  # how the client marks a command that failed
LOST_CARD = "Lost the card. Lay it flat and try again"

# What `hf mf cwipe` leaves: this serial block, and all the others empty with factory keys
WIPED_BLOCK0 = bytes.fromhex("005678BB9508040002B21E2423271E1D")
WIPED_1A = "005678BB"  # the serial in it, which every wiped IC-UID has
EMPTY_TRAILER = bytes.fromhex("FFFFFFFFFFFFFF078069FFFFFFFFFFFF")
EMPTY_1K = b"".join(EMPTY_TRAILER if block % 4 == 3 else bytes(BLOCK) for block in range(1, 64))


class Keys(NamedTuple):
    """What a search for the keys of a card found."""

    path: str  # the key file
    missing: int  # how many keys are not in it


class Blank(NamedTuple):
    kind: str  # "1a" or "cuid"
    uid: str  # the serial
    size: str  # "1k" or "4k"


class MifareOriginal(NamedTuple):
    """A card that was read whole, to be copied."""

    uid: str
    size: str
    img: bytes  # everything on it
    keys: str  # its key file
    unread: int = 0  # blocks that nobody can read, which are zeros in img
    is_blank: bool = False  # it is a rewritable blank itself


@dataclass
class MifareWrite:
    """One write to a blank, and what it has to look like afterwards."""

    kind: str
    size: str
    img: bytes
    keys: str | None  # the key file that opens the card now. An IC-UID needs none
    keys_after: str | None  # the one that opens it once the write is done
    uids: tuple  # the serials it may show, before and after
    texts: ResultTexts


def serial_in(text):
    """The serial in the text of `hf 14a info` as hex digits, or ""."""
    m = re.search(r"UID:\s*((?:[0-9A-F]{2} ?)+)", text)
    return re.sub(r"\s", "", m[1]) if m else ""


def has_serial(img, uid):
    return img[: len(uid) // 2].hex().upper() == uid


def check_byte_good(block0):
    """The fifth byte of a card with a 4-byte serial is those four XORed. A wrong one can ruin an IC-CUID."""
    return block0[0] ^ block0[1] ^ block0[2] ^ block0[3] == block0[4]


def sector_0_keys(keyfile, size):
    """The two keys that may write the serial block, as [(option of `hf mf wrbl`, key)]: B, then A."""
    with open(keyfile, "rb") as f:
        keys = f.read()
    b = SECTORS[size] * KEY
    return [("-b", keys[b : b + KEY]), ("-a", keys[:KEY])]


class CopyMifare:
    unread = ()  # (sector, block) that no key could read in the last mf_read()

    def mf_keys(self, name, size="1k"):
        """Try the factory and common keys, and save them as {name}-key.bin. Returns Keys, or None = lost the card."""
        nsec = SECTORS[size]
        own = self.own_keys()  # a blank that carries a copy has that badge's keys
        if own:
            path = BLANKS + "/own.dic"  # from a file: the client cuts a command off at 255 characters
            with open(path, "w") as f:
                f.write("\n".join(own) + "\n")
            keys = self.check_keys(path, name, size, nsec)
            if keys and not keys.missing:
                return keys
        return self.check_keys("mfc_default_keys", name, size, nsec)

    def check_keys(self, dictionary, name, size, nsec):
        text = self.live(
            f"hf mf chk --{size} --dump -f {dictionary}",
            rf"keys have been dumped|Failed to save|{CLIENT_ERROR}",
            "Trying the usual keys",
        )
        return self.keys_from(text, name, nsec)

    def own_keys(self):
        """The unusual keys the last copy or undo put on a card (hex)."""
        record = self.last_copy() or {}
        if not record.get("mf"):
            return []
        out = []
        for path in key_files(record):
            with open(path, "rb") as f:
                data = f.read()
            out += [data[i : i + KEY].hex().upper() for i in range(0, len(data) - KEY + 1, KEY)]
        return [key for key in dict.fromkeys(out) if key not in ("F" * 12, "0" * 12)]

    @staticmethod
    def keys_from(text, name, nsec=16):
        """Keep the key file that a command saved, as {name}-key.bin. text = what the command printed.

        Returns Keys, or None when it didn't get through all sectors.
        """
        rows = re.findall(r"^\[\+\]\s+\d{3} \| \d{3} \| (\S+)\s*\| (\w) \| (\S+)\s*\| (\w)", text or "", re.M)
        dumped = re.search(r"[Kk]eys have been dumped to `([^`]+)`", text or "")
        if len(rows) != nsec or not dumped or not os.path.exists(dumped[1]):
            return None
        path = key_file(f"{BLANKS}/{name}")
        os.replace(dumped[1], path)
        return Keys(path, sum((a_found == "0") + (b_found == "0") for _, a_found, _, b_found in rows))

    def find_keys(self, uid, size):
        """Work out the keys that aren't the usual ones, which can take minutes. Returns Keys or None."""
        # The command also saves the card in the home folder.
        pattern = os.path.expanduser(f"~/hf-mf-{uid}-*")
        before = set(glob.glob(pattern))
        text = self.live(
            f"hf mf autopwn --{size}",
            rf"execution time|{CLIENT_ERROR}|aborted",
            "Finding the keys",
            900,
            stop=True,
            still=60,
        )
        text = re.sub(r"[Ff]ound keys have been dumped", "keys have been dumped", text or "")
        found = self.keys_from(text, "source", SECTORS[size])
        for path in set(glob.glob(pattern)) - before:
            os.remove(path)
        return found

    def mf_read(self, gen1a, keyfile, name, tries=3, size="1k"):
        """All bytes of the card, or None. They are also in {name}.bin."""
        base = f"{BLANKS}/{name}"
        for _ in range(tries):
            remove_dump(base)
            text = self.live(
                f"hf mf csave --{size} -f {base}" if gen1a else f"hf mf dump --{size} -f {base} -k {keyfile}",
                rf"json file|Can't get magic|{CLIENT_ERROR}",
                "Reading the whole card",
                60,
            )
            if text is None:
                return None
            if not os.path.exists(base + ".bin"):
                continue
            if re.search(r"\( *fail|Can't get magic|Timeout reading sector", text):
                continue
            with open(base + ".bin", "rb") as f:
                img = f.read()
            if len(img) == BYTES[size] and (gen1a or self.keys_fit(img, keyfile, SECTORS[size])):
                # blocks the card lets nobody read come back as zeros
                skipped = re.findall(r"reading sector\W+(\d+)\W+block\W+(\d+)\W+skip", text)
                self.unread = [(int(sector), int(block)) for sector, block in skipped]
                return img
        return None

    @staticmethod
    def trailers(img, nsec):
        """The last block of each sector: keys and access rights. From sector 32 on, a sector has 16 blocks."""
        ends = [s * 4 + 3 if s < 32 else 128 + (s - 32) * 16 + 15 for s in range(nsec)]
        return [img[block * BLOCK : (block + 1) * BLOCK] for block in ends]

    @classmethod
    def keys_fit(cls, img, keyfile, nsec):
        """Are the keys in the image the ones that opened the card?

        After weak tries the Proxmark blanks a key in what it saves and still says it read everything. A copy of that
        would carry a wrong key and match its own read-back.
        """
        with open(keyfile, "rb") as f:
            keys = f.read()
        a_keys, b_keys = keys[: nsec * KEY], keys[nsec * KEY :]
        return all(
            trailer[:KEY] == a_keys[s * KEY : (s + 1) * KEY] and trailer[10:] == b_keys[s * KEY : (s + 1) * KEY]
            for s, trailer in enumerate(cls.trailers(img, nsec))
        )

    @classmethod
    def locks(cls, img, nsec):
        """How many sectors of this image can't be changed again once they are on a card that obeys access rights."""
        # The access bits (C1, C2, C3) that still let a key change the trailer, and those that block a data block
        trailer_open = ((0, 0, 1), (0, 1, 1), (1, 0, 1))
        data_shut = ((0, 1, 0), (1, 0, 1), (0, 0, 1), (1, 1, 1))
        count = 0
        for trailer in cls.trailers(img, nsec):
            c1, c2, c3 = trailer[7] >> 4, trailer[8] & 15, trailer[8] >> 4
            *data, own = [(c1 >> i & 1, c2 >> i & 1, c3 >> i & 1) for i in range(4)]
            count += own not in trailer_open or any(bits in data_shut for bits in data)
        return count

    def mf_source(self, info):
        """Read the original: a Source, AGAIN, or None. info = the text of `hf 14a info`."""
        uid = serial_in(info)
        if "Classic 4K" in info:
            size = "4k"
        elif "Classic 1K" in info:
            size = "1k"
        else:
            size = None
        if not size or len(uid) not in (8, 14):
            self.ui.notice(self.kb, "Only MIFARE Classic 1K / 4K (4- or 7-byte serial) for now")
            return None
        os.makedirs(BLANKS, exist_ok=True)
        keys = self.mf_keys("source", size)
        if not keys:
            return AGAIN if self.again("Weak read of the card") else None
        if keys.missing:
            title = f"{keys.missing} of {SECTORS[size] * 2} keys are not the usual ones"
            if self.pick(title, ["Find them (can take minutes)", "Cancel"]) != 0:
                return None
            keys = self.find_keys(uid, size)
            if not keys or keys.missing:
                return AGAIN if self.again("Could not find every key", band="") else None
        img = self.mf_read(False, keys.path, "source", size=size)
        if not img or not has_serial(img, uid):
            return AGAIN if self.again("Could not read all of it") else None
        beep("good")
        if self.unread and not self.accept_unread():
            return None
        is_blank = bool(re.search(r"capabilities\W+Gen [12]", info))
        return Source("mf", MifareOriginal(uid, size, img, keys.path, len(self.unread), is_blank))

    def accept_unread(self):
        """Ask whether to copy a card that has blocks nobody can read."""
        blocks = ", ".join(f"sector {sector} block {block}" for sector, block in self.unread[:2])
        return self.wait_enter(
            "Copy a card",
            "Part of it can't be read",
            [
                (WARN, f"{len(self.unread)} blocks are closed to every key:"),
                (None, blocks + (" ..." if len(self.unread) > 2 else "")),
                (None, "The copy will have zeros there, so a system"),
                (None, "that uses them can still refuse it."),
            ],
            yes="copy it anyway",
            bigcol=WARN,
        )

    def mf_blank(self):
        """The Blank lying there, or None after saying why not.

        A weak read hides the sign that marks a blank, so only a clean read without it means an ordinary card.
        """
        while True:
            for _ in range(6):
                text = self.pm3.run("hf 14a info")
                if text is None:
                    self.no_reader()
                    return None
                kind = None
                if re.search(r"capabilities\W+Gen 1a", text):
                    kind = "1a"
                elif re.search(r"capabilities\W+Gen 2", text):
                    kind = "cuid"
                weak = bool(WEAK.search(text))
                if "UID:" in text and (kind or not weak):
                    break
            uid = serial_in(text)
            size = "4k" if "Classic 4K" in text else "1k"
            if uid and kind and "Classic" in text:
                return Blank(kind, uid, size)
            if uid and not weak and "Classic" in text and self.our_cuid(uid, size):
                return Blank("cuid", uid, size)
            if uid and not weak:
                self.ui.notice(self.kb, "Ordinary card, not a blank: its serial can't be changed")
                return None
            if uid:
                go_on = self.again("Weak read, can't check the card")
            else:
                go_on = self.again_missing("14a", "No card found")
            if not go_on:
                return None

    def our_cuid(self, uid, size):
        """Is this the IC-CUID of the undo record?

        A CUID stops looking like one once a badge with its own keys is on it, because the Proxmark tests with the
        factory key. If the record has this serial, write the serial block back exactly as it is: a CUID takes that,
        an ordinary card always refuses it (the original has the same serial!), and nothing on it changes.
        """
        record = self.last_copy() or {}
        if record.get("mf") != "cuid" or uid not in (record.get("old"), record.get("new")):
            return False
        for path in key_files(record):
            keys = sector_0_keys(path, size)
            block0 = self.read_block0(keys[1][1])
            if len(block0) != BLOCK or not has_serial(block0, uid) or (len(uid) == 8 and not check_byte_good(block0)):
                continue
            for option, key in keys:
                answer = self.write_block0(option, key, block0, "Checking the blank")
                if re.search(r"Write \( *ok", answer, re.I):
                    return True
        return False

    def read_block0(self, key):
        """The serial block, read with this A key, or b""."""
        text = self.live(
            f"hf mf rdbl --blk 0 -k {key.hex()}", rf"\|\s*0 \||\( *fail|{CLIENT_ERROR}", "Checking the blank", 15
        )
        m = re.search(r"\b((?:[0-9A-F]{2} ){15}[0-9A-F]{2})\b", text or "")
        return bytes.fromhex(m[1]) if m else b""

    def write_block0(self, option, key, block0, text):
        """Write the serial block. Returns what the command printed. text = what the screen says meanwhile."""
        answer = self.live(
            f"hf mf wrbl --blk 0 {option} -k {key.hex()} -d {block0.hex()} --force",
            rf"\( *(ok|fail)|{CLIENT_ERROR}",
            text,
            20,
        )
        return answer or ""

    def mf_write(self, job):
        """Put the whole image on the card."""
        path = BLANKS + "/write.bin"
        with open(path, "wb") as f:
            f.write(job.img)
        if job.kind == "1a":
            end = rf"Done!|^\[!\] Can't|{CLIENT_ERROR}"
            for _ in range(6):  # a cheap blank misses a write now and then; the command gives up at the first miss
                if "Done!" in (self.live(f"hf mf cload --{job.size} -f {path}", end, "Writing the card", 40) or ""):
                    break
        else:
            # the serial first, while the old keys still work
            for option, key in sector_0_keys(job.keys, job.size):
                if re.search(r"\bok\b", self.write_block0(option, key, job.img[:BLOCK], "Writing the serial"), re.I):
                    break
            self.live(
                f"hf mf restore --{job.size} -f {path} -k {job.keys} --ka --force",
                rf"Done!|{CLIENT_ERROR}",
                "Writing the card",
                90,
            )
        os.remove(path)

    def mf_put(self, job, write):
        """Write and read back; if it didn't take, let the card be moved and write again. True = it took.

        write(job) = what sends it: mf_write, or one of the wipes.
        """
        while True:
            write(job)
            if self.pm3.run("rem") is None:
                self.dropped_out(job.texts.bad)
                return False
            if self.mf_done(job):
                return True
            if not self.ready_again(job):
                return False

    def ready_again(self, job):
        """After a write that didn't take: wait for the same card, and find the keys it has now. False = stop."""
        while True:
            if not self.again(job.texts.bad):
                return False
            self.busy("Checking the card")
            blank = self.mf_blank()
            if not blank:
                return False
            if blank.kind != job.kind or blank.uid not in job.uids:
                self.ui.notice(self.kb, "Not the same card. Nothing was changed")
                continue
            if job.kind == "1a":
                return True
            keys = self.mf_keys("again", job.size)  # part of it may have the new keys already
            if not keys:
                continue
            if keys.missing:
                self.ui.notice(self.kb, "Part of it has new keys I can't open. Can't try again")
                return False
            job.keys = keys.path
            return True

    def mf_done(self, job):
        """Read the card back and show whether it matches the image."""
        img, texts = job.img, job.texts
        back = self.mf_read(job.kind == "1a", job.keys_after, "check", size=job.size)
        good = back == img
        if good:
            self.finished()
        remove_dump(BLANKS + "/check")
        remove_dump(BLANKS + "/source")
        beep("good" if good else "bad")
        if good:
            line = (OK, f"read back, all {len(img)} bytes match")
        elif back:
            wrong = sum(a != b for a, b in zip(back, img, strict=False))
            line = (BAD, f"{wrong} of {len(img)} bytes differ, serial {back[:4].hex().upper()}")
        else:
            line = (BAD, "could not read it back. Lay it flat, read it again")
        self.result(
            texts.title,
            texts.name if good else texts.name + " failed",
            OK if good else BAD,
            texts.good if good else texts.bad,
            [line, (None, f"MIFARE Classic {job.size.upper()}  {texts.number}"), *texts.more],
        )
        return good

    def mf_copy(self, src):
        uid, size, img = src.uid, src.size, src.img
        if len(uid) == 8 and not check_byte_good(img):
            self.ui.notice(self.kb, "Serial check byte is wrong. Read it again")
            return
        if not self.wait_enter(
            "Copy a card",
            uid,
            [
                (OK, f"MIFARE Classic {size.upper()}, all of it read"),
                *([(WARN, "This one is a rewritable blank itself")] if src.is_blank else []),
                (None, "Take the original OFF."),
                (None, "Put the BLANK (IC-UID, IC-CUID) flat on the"),
                (None, "same end. What's on it gets replaced, so no"),
                (None, "need to wipe it. Ordinary MIFARE won't work."),
            ],
            yes="check the blank",
        ):
            return
        found = self.mf_copy_blank(uid, size)
        if not found:
            return
        blank, keys, base = found
        stuck = self.locks(img, SECTORS[size]) if blank.kind == "cuid" else 0
        if not self.confirm_mf_copy(blank.uid, uid, stuck):
            return
        now_keys = key_file(f"{BLANKS}/{base}-now")
        with open(src.keys, "rb") as f, open(now_keys, "wb") as g:
            g.write(f.read())
        self.remember(mf=blank.kind, size=size, bin=f"{BLANKS}/{base}.bin", keys=now_keys, old=blank.uid, new=uid)
        more = []
        if src.unread:
            more.append((WARN, f"{src.unread} blocks could not be read, zeros there"))
        more.append((None, f"it had {blank.uid} before"))
        if not stuck:
            more.append(HOW_TO_UNDO)
        name = f"{uid} copied to card"
        texts = ResultTexts("Copy a card", uid, name, "Copy is good", "Copy did NOT take", more)
        self.mf_put(MifareWrite(blank.kind, size, img, keys, now_keys, (blank.uid, uid), texts), self.mf_write)

    def mf_copy_blank(self, uid, size):
        """Find a blank that fits and back it up: (Blank, its key file or None, name of the backup), or None.

        A blank lying a little off gives garbled reads: let it be moved, don't start over.
        """
        while True:
            self.busy("Checking the blank")
            blank = self.mf_blank()
            if not blank:
                return None
            if blank.uid == uid:
                if not self.again("Same number: is it the original?", band=""):
                    return None
                continue
            if blank.size != size:
                self.ui.notice(
                    self.kb, f"Blank is {blank.size.upper()}, the card is {size.upper()}. Use a {size.upper()} blank"
                )
                return None
            # A longer serial would land on the check byte, and the blank would never answer again.
            if len(blank.uid) != len(uid):
                self.ui.notice(
                    self.kb,
                    f"Card has a {len(uid) // 2}-byte serial, this blank has {len(blank.uid) // 2}. Wrong blank",
                )
                return None
            base = time.strftime("%Y%m%d-%H%M%S")
            key_path = None
            if blank.kind == "cuid":
                keys = self.mf_keys(base, size)
                if not keys or keys.missing:
                    self.ui.notice(self.kb, "The blank has keys I don't know" if keys else LOST_CARD)
                    return None
                key_path = keys.path
            old = self.mf_read(blank.kind == "1a", key_path, base, size=size)
            if old and has_serial(old, blank.uid):  # the backup is of this card
                return blank, key_path, base
            if not self.again("Weak read. Nothing changed", "blank"):
                return None

    def confirm_mf_copy(self, had, want, stuck):
        """The last question before a write. stuck = sectors that would be locked for good."""
        return self.wait_enter(
            "Copy a card",
            "Erase this card?",
            [
                (None, f"on it now:   {had}"),
                (OK, f"will be:       {want}"),
                (None, ""),
                *(
                    [
                        (BAD, f"LOCKS {stuck} sectors for good: undo won't work"),
                        (WARN, "use an IC-UID blank to avoid that"),
                    ]
                    if stuck
                    else [(OK, "backed up, so you can undo it")]
                ),
                (None, "Don't move it until it beeps."),
            ],
            yes="write it",
            bigcol=WARN,
        )

    def mf_undo(self, record):
        """Put back what was on a blank before a copy or wipe."""
        if not self.wait_enter(
            "Undo a copy",
            f"Put {record['old']} back",
            [
                (None, f"Lay the IC / MIFARE card with {record['new']}"),
                (None, "flat on the OTHER END, not the copper coil."),
                (None, "Don't move it until it beeps."),
            ],
            yes="put it back",
        ):
            return
        if not self.find_undo_blank(record):
            return
        kind, size = record["mf"], record.get("size", "1k")
        with open(record["bin"], "rb") as f:
            img = f.read()
        keys = record["keys"]
        if kind == "cuid" and record.get("unfinished"):  # some sectors have the new keys, some still the old ones
            self.busy("Checking the card")
            found = self.mf_keys("again", size)
            if found and not found.missing:
                keys = found.path
        self.remember(**record)
        old, new = record["old"], record["new"]
        more = [(None, f"it had {new}")]
        texts = ResultTexts("Undo a copy", old, f"{old} put back", "Back to how it was", "It did NOT go back", more)
        job = MifareWrite(kind, size, img, keys, key_file(record["bin"]), (new, old), texts)
        if self.mf_put(job, self.mf_write):
            self.forget_undo()

    def find_undo_blank(self, record):
        """Wait for the card of the undo record. True = it is there."""
        while True:
            self.busy("Checking the card")
            blank = self.mf_blank()
            if not blank:
                return False
            uid, same_kind = blank.uid, blank.kind == record["mf"]
            ours = same_kind and uid in (record["new"], record["old"])
            # A write that was cut off can leave another serial. One of another length is another card.
            half = same_kind and record.get("unfinished") and len(uid) == len(record["old"])
            if not ours and not half:
                if not self.again("Not the same card. Nothing changed", band=""):
                    return False
                continue
            # Every wiped IC-UID has the same serial, so it can't say which one this is.
            if ours and (uid != WIPED_1A or record["new"] != WIPED_1A):
                return True
            self.drop_keys()
            i = self.pick(
                "Is this the card you wiped?" if ours else f"This card shows {uid}",
                ["Change the card, then try again", "It's the right one: undo it", "Cancel"],
            )
            if i == 1:
                return True
            if i != 0:
                return False

    def wipe_mf(self):
        if not self.wait_enter(
            "Wipe a blank",
            "IC-UID or IC-CUID blank",
            [
                (None, "Put the rewritable MIFARE blank flat on the"),
                (None, "OTHER END, not the copper coil."),
                (None, "Ordinary MIFARE cards can't be wiped."),
            ],
            yes="check the card",
        ):
            return
        self.busy("Checking the card")
        while True:
            blank = self.mf_blank()
            if not blank:
                return
            if blank.size != "1k":
                self.ui.notice(self.kb, "Only 1K blanks can be wiped for now")
                return
            base = time.strftime("%Y%m%d-%H%M%S")
            old = keys = None
            if blank.kind == "1a":
                old = self.mf_read(True, None, base)
            else:
                keys = self.mf_keys(base)
                if keys and keys.missing:
                    self.ui.notice(self.kb, "The blank has keys I don't know")
                    return
                if keys:
                    old = self.mf_read(False, keys.path, base)
            if old and has_serial(old, blank.uid):
                break
            if not self.again("Weak read. Nothing changed"):
                return
            self.busy("Checking the card")
        if blank.kind == "cuid":
            self.wipe_cuid(blank.uid, keys.path, base, old)
        else:
            self.wipe_1a(blank.uid, base)

    def wipe_1a(self, uid, base):
        """Back to a factory blank, with the serial block that `hf mf cwipe` writes. base = name of the backup."""
        if not self.wait_enter(
            "Wipe a blank",
            "Wipe this card?",
            [
                (None, f"serial {uid}"),
                (OK, "will be: factory blank, default keys"),
                (None, ""),
                (OK, "backed up, so you can undo it"),
                (None, "Don't move it until it beeps."),
            ],
            yes="wipe it",
            bigcol=WARN,
        ):
            return
        img = WIPED_BLOCK0 + EMPTY_1K
        new = img[: len(uid) // 2].hex().upper()
        self.remember(mf="1a", size="1k", bin=f"{BLANKS}/{base}.bin", keys="", old=uid, new=new)

        def write(job):
            self.live("hf mf cwipe", rf"Card wiped|Can't wipe|{CLIENT_ERROR}", "Wiping the card", 90, still=20)

        texts = ResultTexts("Wipe a blank", "blank", "Card wiped", "Blank now", "Wipe did NOT take", [HOW_TO_UNDO])
        self.mf_put(MifareWrite("1a", "1k", img, None, None, (uid, new), texts), write)

    def wipe_cuid(self, uid, keys, base, old):
        """Everything to zero and factory keys, but the serial block left alone.

        `hf mf wipe` skips block 0 unless told otherwise, and a bad write there is what ruins this kind of card.
        """
        if not self.wait_enter(
            "Wipe a blank",
            "Wipe this card?",
            [
                (None, f"serial {uid}  (stays the same)"),
                (OK, "will be: empty, default keys"),
                (None, ""),
                (OK, "backed up, so you can undo it"),
                (None, "Don't move it until it beeps."),
            ],
            yes="wipe it",
            bigcol=WARN,
        ):
            return
        img = old[:BLOCK] + EMPTY_1K
        now_keys = key_file(f"{BLANKS}/{base}-now")
        with open(now_keys, "wb") as f:
            f.write(b"\xff" * KEY * 2 * SECTORS["1k"])
        self.remember(mf="cuid", size="1k", bin=f"{BLANKS}/{base}.bin", keys=now_keys, old=uid, new=uid)

        def write(job):
            self.live(f"hf mf wipe -f {job.keys}", rf"Done!|failed to load|{CLIENT_ERROR}", "Wiping the card", 90)

        texts = ResultTexts("Wipe a blank", uid, f"{uid} wiped", "Blank now", "Wipe did NOT take", [HOW_TO_UNDO])
        self.mf_put(MifareWrite("cuid", "1k", img, keys, now_keys, (uid,), texts), write)
