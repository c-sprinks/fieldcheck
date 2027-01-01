"""Reading cards in the background, and following a reader's signal."""

import re
import threading
import time

from fieldcheck.cards.chips import NAMELESS, Chip
from fieldcheck.cards.commands import quick_for
from fieldcheck.cards.decode import WEAK, csn_in, iclass_chip, parse_14a, parse_15, parse_lf, parse_piv
from fieldcheck.cards.pm3 import PM3
from fieldcheck.cards.records import clock_time, log_scan, rewrite_card
from fieldcheck.cards.sound import beep
from fieldcheck.errors import save_error
from fieldcheck.screen import OK, WARN

SMART_CARD = 0x20  # bit of the SAK: the chip can hold applications, such as PIV


class Field:
    """Follows `hw detectreader`: how strong each frequency is now and at its best, in volts."""

    SEEN = 1.5  # an empty bench reads under 0.1 V; the Proxmark reports changes of 1 V and up

    def __init__(self):
        self.now, self.top = {}, {}

    def line(self, text):
        """Take one line of output. True = a frequency is seen for the first time."""
        m = re.search(r"\b(LF|HF) [\d./]+ ?[kM]Hz (Baseline|Field Change): *(\d+)mV", text)
        if not m:
            return False
        band, volts = m[1], int(m[3]) / 1000
        before = self.seen(band)
        self.now[band] = volts
        self.top[band] = max(volts, self.top.get(band, 0))
        return self.seen(band) and not before

    def seen(self, band):
        return self.top.get(band, 0) >= self.SEEN

    def verdict(self):
        """(status, headline, why)."""
        lf, hf = self.seen("LF"), self.seen("HF")
        if lf and hf:
            return OK, "Reader is ON, both kinds", "should read HID Prox type AND iCLASS / MIFARE type cards"
        if lf:
            return OK, "Reader is ON, 125 kHz only", "HID Prox type cards. It can't see iCLASS, MIFARE or Seos"
        if hf:
            return OK, "Reader is ON, 13.56 MHz only", "iCLASS / MIFARE / Seos type. It can't see HID Prox cards"
        return WARN, "No signal seen", "check reader power, or try the other end of the Proxmark"

    def lines(self):
        """The verdict and both frequencies as (status, line)."""
        st, big, why = self.verdict()
        lines = [(st, big), *((None, part) for part in why.split(". "))]
        for band, name in (("LF", "125 kHz"), ("HF", "13.56 MHz")):
            if self.seen(band):
                lines.append((OK, f"{name}: seen, best {self.top[band]:.1f} V"))
            else:
                lines.append((None, f"{name}: nothing"))
        return lines


class Scanner(threading.Thread):
    """Looks for cards all the time, unless paused. The screens read its attributes."""

    ALL = frozenset(("14a", "ic", "15", "lf"))  # the kinds of card one look can ask for
    # The Proxmark needs 1.5 s to change card type and 0.3 s to ask for the same type again. So the type of the last
    # card is asked first, and every type only this often.
    FULL_S = 10
    GONE_S = 1.2  # empty this long = card taken away (shorter can be a hand wobble)
    # Together these take about 8 s, so they are only asked when the user wants another look. Not yet tried with real
    # cards: the patterns come from the Proxmark's own wording.
    RARE = (
        ("hf 14b info", "ISO 14443-B card"),
        ("hf legic info", "LEGIC card"),
        ("hf topaz info", "Topaz / NFC tag"),
        ("hf felica info", "FeliCa card"),
    )

    def __init__(self, pm3=None):
        super().__init__(daemon=True)
        self.pm3 = pm3 or PM3()
        # what the screens show
        self.card = None  # the card on the screen: a list of chips
        self.last_card = None  # the one before the screen was cleared, still used by Copy, Act like a badge, the wires
        self.path = ""  # its record
        self.saved = True  # whether the last scan is in there
        self.count, self.when = 0, ""  # scans of it so far, and the time of the last one
        self.version = 0  # goes up with every new scan
        self.state = "start"  # start / no reader / ready / reading / on it / error
        self.side = ""  # which end is being checked right now: "coil" / "other"
        self.misses = 0  # looks in a row that found nothing
        # set from outside
        self.pause = self.rescan = self.stop = False
        self.busy = False  # still using the Proxmark
        self.fresh = False  # read everything again, don't trust an earlier answer
        # what is known
        self.here = set()  # keys of the chips lying there now
        self.seen = {}  # keys of a card -> (its record, its chips), since the app opened
        self.last = ""  # key of the last chip read
        self.full = False  # nothing more to expect from the card that is here: only ask for its own type
        self.full_at = self.on_at = 0.0  # when every type was asked last, and when a card last answered
        self.no_piv = set()  # smart cards that turned out not to be a CAC / PIV
        self.piv_uid = {}  # serial -> CAC / PIV chip already read
        self.piv_tries = {}  # key -> how often a card said it is no CAC / PIV

    def look(self, only=ALL, quick=None, nameless=False):
        """One pass over both antennas, or just the kinds in only. None = no Proxmark, else the chips found.

        A chip that was read still counts when the Proxmark stops answering after it.

        nameless = also report a 125 kHz card that has no readable number. The copy steps leave it off, because
        "nothing read" is how they know that a card is empty.
        """
        found = []
        self.side = "other" if only != {"lf"} else "coil"
        if "14a" in only:
            text = self.pm3.run("hf 14a info")
            if text is None:
                return None
            badge = self.badge(text)
            if badge:
                badge.rewrites = bool(re.search(r"capabilities\W+Gen", text))
                badge.weak = bool(WEAK.search(text))
                found.append(badge)
        if "ic" in only:
            text = self.pm3.run("hf iclass info")
            if text is None:
                return found or None
            iclass = self.look_iclass(text) if "CSN:" in text else None
            if iclass:
                found.append(iclass)
        if "15" in only and not found:
            card = parse_15(self.pm3.run("hf 15 reader") or "")
            if card:
                found.append(card)
        if "lf" in only:
            self.side = "coil"
            text = self.lf(quick)
            if text is None:
                return found or None
            card = self.look_lf(text, quick, nameless and not found)
            if card:
                found.append(card)
        return found

    def look_iclass(self, info):
        self.state = "reading"
        key = "ic" + csn_in(info)
        old = self.known(key)
        # The serial stays when a card is rewritten, and a card set down crooked reads as "locked". So an old answer
        # only counts if it was a good one, or while that card is still lying there.
        if old and not self.fresh and (old.good or key in self.here):
            return old
        return self.iclass(info)

    def look_lf(self, text, quick, nameless):
        card = parse_lf(text)
        if card and not self.known(card.key) and not card.proven:
            # noise can look like a card, but not twice the same
            self.state = "reading"
            twice = parse_lf(self.lf(quick) or "")
            card = card if twice and twice.key == card.key else None
        if card:
            card.rewrites = bool(re.search(r"Chipset\.+ *(T55|EM4x05|EM4x50|Hitag)", text))
        elif nameless and not quick:
            return self.no_number(text)
        return card

    def lf(self, quick):
        """The text of `lf search`, or of the one-type read quick, with the line parse_lf() goes by added to it."""
        if not quick:
            return self.pm3.run("lf search")
        command, sign, name = quick
        text = self.pm3.run(command, 6)
        if text and re.search(sign, text):
            text += f"\n[+] Valid {name} ID found!\n"
        return text

    def iclass(self, info):
        for _ in range(2):  # a card still being set down reads halfway: try once more before saying "locked"
            card = iclass_chip(info, self.iclass_block, self.iclass_number)
            if card is None or not card.locked:
                break
        return card

    def iclass_block(self, n):
        """Block n as 16 hex digits, or None."""
        text = self.pm3.run(f"hf iclass rdbl --blk {n} --ki 0") or ""
        m = re.search(rf"block\s+{n}/0x\w+ : ((?:[0-9A-F]{{2}} ){{7}}[0-9A-F]{{2}})", text)
        return m and m[1].replace(" ", "")

    def iclass_number(self, block7, encryption):
        """The text of `wiegand decode` for the number in block 7. encryption: 0 = none, 3 = 3DES."""
        if encryption == 3:
            text = self.pm3.run(f"hf iclass decrypt -d {block7}") or ""
            m = re.search(r"plain\.+ *([0-9A-F]{16})", text)
            if not m:
                return ""
            block7 = m[1]
        elif encryption:
            return ""
        bits = bin(int(block7, 16))[3:]  # without the marker bit in front of the number
        return (self.pm3.run(f"wiegand decode --bin {bits}") or "") if 24 <= len(bits) <= 56 else ""

    def badge(self, text):
        """A 13.56 MHz chip; if it's a smart card, ask for its CAC / PIV badge number too."""
        card = parse_14a(text)
        sak = re.search(r"SAK: ([0-9A-Fa-f]{2})", text)
        if not card or not sak or not int(sak[1], 16) & SMART_CARD:
            return card
        if card.key in self.no_piv or (card.key in self.here and not self.fresh):
            return card
        uid = re.search(r"UID: ([0-9A-F ]+)", text)[1].replace(" ", "")
        old = self.piv_uid.get(uid)
        if old:
            return old
        self.state = "reading"
        for _ in range(2):
            answer = self.pm3.run("piv getdata -st 5fc102", 15) or ""
            piv = parse_piv(answer)
            if piv:
                if not uid.startswith("08"):  # those serials are made up again every time
                    self.piv_uid[uid] = piv
                return piv
        if "No ISO14443-A Card in field" in answer:  # a badge being lifted must not count as another card
            return card if "UID:" in (self.pm3.run("hf 14a info") or "") else None
        if re.search(r"6A ?82|not found|[Aa]pplet", answer) and "14a08" not in card.key:
            # The Proxmark says the same thing for "isn't one" and for a bad moment, so believe it the second time the
            # card is laid down.
            self.piv_tries[card.key] = self.piv_tries.get(card.key, 0) + 1
            if self.piv_tries[card.key] >= 2:
                self.no_piv.add(card.key)
        return card

    def no_number(self, text):
        """A 125 kHz card that answers but gives no number, or None. A factory-blank T5577 is one.

        `lf search` names the chip; it has to answer a second time before it counts.
        """
        m = re.search(r"Chipset\.+ *([^\n]+)", text)
        if not m:
            return None
        name = m[1].strip()
        if name.startswith("T55"):
            for _ in range(2):
                answer = self.pm3.run("lf t55xx detect") or ""
                if re.search(r"Chip type\W+T55x7", answer):
                    return self.t5577_no_number(answer)
        if name not in (self.pm3.run("lf search") or ""):
            return None
        return Chip(
            f"{name[:20]} chip  (125 kHz)",
            [("", "No number found")],
            [
                (WARN, "there is a card, but no number I can read"),
                (None, "blank, password-locked, or lying off center"),
            ],
            NAMELESS + name,
            "no number " + re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()[:16],
            False,
        )

    @staticmethod
    def t5577_no_number(answer):
        kind = "T5577 rewritable card  (125 kHz)"
        works = (OK, "the chip answers, the card works")
        if re.search(r"Block0\W+000880E[08]\b", answer):  # how they ship, and what `lf t55xx wipe` leaves
            lines = [works, (None, "can be used as the blank for a copy")]
            return Chip(kind, [("", "Blank, no number")], lines, NAMELESS + "T5577 blank", "blank t5577", False)
        lines = [works, (WARN, "set up as a type I can't read, or half written")]
        return Chip(kind, [("", "No number found")], lines, NAMELESS + "T5577", "t5577 no number", False)

    def rare(self):
        """Ask for the types in RARE. A list of one chip, or an empty list."""
        self.state, self.side = "reading", "other"
        for command, name in self.RARE:
            text = self.pm3.run(command, 10) or ""
            m = re.search(r"\b(?:UID|IDm)\W+((?:[0-9A-F]{2} ?){4,10})", text) or re.search(
                r"MCD\W+([0-9A-F]{2}\W+MSN\W+(?:[0-9A-F]{2} ?){3})", text
            )
            uid = re.sub(r"MSN|[^0-9A-F]", "", m[1]) if m else ""
            if uid.strip("0"):
                lines = [(OK, "serial number only"), (None, "the badge number may differ")]
                return [Chip(name, [("Serial", uid)], lines, "rare" + uid, f"{uid} {name.split()[0].lower()}")]
        return []

    def known(self, key):
        """A chip already read since the app opened."""
        return next((chip for _, chips in self.seen.values() for chip in chips if chip.key == key), None)

    def forget(self, key):
        """This card was just written: nothing read from it before counts any more."""
        for keys in [keys for keys in self.seen if key in keys]:
            del self.seen[keys]
        self.here.discard(key)
        if any(chip.key == key for chip in self.last_card or []):
            self.last_card = None

    @staticmethod
    def kinds(keys):
        """Which of ALL these chip keys belong to."""
        return frozenset(next((kind for kind in ("14a", "ic", "15") if key.startswith(kind)), "lf") for key in keys)

    def step(self):
        """One look, and what changes because of it."""
        chips = self.next_look()
        if chips is None:
            self.state, self.here = "no reader", set()
            return
        if not chips:
            self.misses += 1
            if self.misses >= 2 and time.time() - self.on_at >= self.GONE_S:
                self.here = set()
            self.state = "ready"
            return
        self.misses, self.state, self.on_at = 0, "on it", time.time()
        if not {chip.key for chip in chips} <= self.here:
            self.new_chips(chips)

    def next_look(self):
        """Look for the type of the last card or for every type, whichever makes sense now. Returns what look() does."""
        force, self.rescan = self.rescan, False
        self.fresh = force
        if force:
            self.here = set()
            self.no_piv.clear()
            self.piv_tries.clear()
        # a numbered 125 kHz card that slips a little must not turn into "no number"
        nameless = not any(self.kinds([key]) == {"lf"} and not key.startswith((NAMELESS, "rare")) for key in self.here)
        if self.here:
            same_type = self.full
        else:
            same_type = force or time.time() - self.full_at < self.FULL_S
        if self.last and same_type:
            chips = self.look(self.kinds([self.last]), quick_for([self.last]), nameless)
            if force and chips == []:
                chips = self.look(nameless=nameless)
                self.full_at = time.time()
        else:
            chips = self.look(nameless=nameless)
            self.full = bool(self.here)
            self.full_at = time.time()
        if force and chips == []:
            chips = self.rare()
        return chips

    def new_chips(self, chips):
        """Show, save and beep for a card that wasn't there before, or for the second chip of one that was."""
        keys = {chip.key for chip in chips}
        joined = bool(keys & self.here)
        old = next((seen for seen in self.seen if seen & keys), None)
        if joined:
            self.card = [chip for chip in self.card or [] if chip.key not in keys] + chips
            self.here |= keys
        else:
            self.card = self.updated(self.seen[old][1], chips) if old and keys <= old else chips
            self.here = {chip.key for chip in self.card}
            self.full = bool(old)
        self.last, self.full_at = chips[0].key, time.time()
        if joined and old:  # one card, one scan: rewrite its record with both chips
            self.path = self.seen.pop(old)[0]
            self.saved = rewrite_card(self.path, self.card)
            again = True
        else:
            self.path, self.count = log_scan(self.card)
            self.saved = bool(self.path)
            again = self.count > 1
            self.when = clock_time()
        self.seen[frozenset(self.here)] = (self.path, self.card)
        self.version += 1
        if again:
            beep("again")
        elif any(chip.good for chip in self.card):
            beep("good")
        else:
            beep("bad")

    @staticmethod
    def updated(before, chips):
        """The card as it was read before, with what an iCLASS chip says now: that can be more, or something else."""
        now = {chip.key: chip for chip in chips if chip.key.startswith("ic")}
        card = []
        for old in before:
            new = now.get(old.key, old)
            card.append(new if new.good or not old.good else old)
        return card

    def run(self):
        while not self.stop:
            if self.pause:
                self.busy = False
                time.sleep(0.1)
                continue
            self.busy = True
            try:
                self.step()
            except Exception as error:  # without this thread the screen would say "ready" forever
                self.state = "error"
                save_error("card reader", error)
                time.sleep(1)
            if self.state == "no reader":
                time.sleep(1)
        self.pm3.close()
