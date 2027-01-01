"""The tools at the reader: its signal, acting like a badge, watching a scan, and the best spot for a card."""

import re
import time

from fieldcheck.cards.chips import who
from fieldcheck.cards.commands import quick_for, sim_command
from fieldcheck.cards.decode import WEAK, parse_lf, parse_number
from fieldcheck.cards.scanner import Field
from fieldcheck.cards.screens import Leave
from fieldcheck.cards.sound import beep
from fieldcheck.cards.watched import scan_story
from fieldcheck.keys import BACK_KEYS, GO_KEYS
from fieldcheck.screen import ACC_LINE, BAD, BAR, DIM, FG, OK, WARN, W, fit

METER_FULL_V = 25
SIM_START_S = 6  # a simulation that hasn't started by now won't

# What happened when a badge number was sent: (answer, status, headline, what to do)
SIM_ENDS = [
    (
        "Panel shows it",
        OK,
        "Reader and wiring are good",
        "look at the badge, or its access in the system",
    ),
    (
        "Panel shows a different number",
        WARN,
        "Number changes on the way",
        "reader or panel card format, or noisy wiring",
    ),
    (
        "Reader beeped, panel shows nothing",
        BAD,
        "Stops after the reader",
        "wiring to the panel, reader port, or the panel",
    ),
    (
        "Reader did nothing",
        WARN,
        "Reader ignored it",
        "it may not read 125 kHz, or it's off. Run Reader signal",
    ),
]

# one look of the position finder
SPOT_NOTHING, SPOT_WEAK, SPOT_CLEAN = range(3)
SPOT_COL = {SPOT_CLEAN: OK, SPOT_WEAK: WARN, SPOT_NOTHING: (90, 50, 55)}
SPOT_SAYS = [("No card seen", DIM), ("Weak read", WARN), ("Reading, hold it there", FG)]
SPOT_LOOKS = 12  # looks kept and shown


class FieldTools:
    def reader_signal(self):
        if not self.pm3.start("hw detectreader"):
            return self.no_reader()
        field = Field()
        started = time.time()
        done = ended = False
        try:
            while not done:
                new = self.pm3.feed(0.05)
                if new is None:
                    return self.no_reader()
                appeared = [field.line(line) for line in new]
                if any(appeared):
                    beep("good")
                if any("Done!" in line for line in new):  # stopped by the Proxmark's own button
                    ended = done = True
                self.draw_signal(field, time.time() - started)
                for k in self.keys(0.15):
                    if k in GO_KEYS:
                        done = True
                    elif k in BACK_KEYS:
                        return
        finally:
            if self.pm3.p and not ended:
                self.pm3.finish(("Signal Strength", "Done!"))
        st, big, _ = field.verdict()
        self.result("Reader signal", "Reader signal", st, big, field.lines()[1:])

    def draw_signal(self, field, seconds):
        st, big, why = field.verdict()
        found = st == OK
        if not found:
            big = "Hold it flat on the reader"
            why = "try BOTH ends of the Proxmark" if seconds < 12 else "still nothing: other end? reader power?"
        img, d = self.ui.frame("Reader signal", "signal" if found else "listening", OK if found else WARN)
        self.ui.center(d, 28, big, self.scr.fb[15], FG)
        self.draw_meter(d, 56, "125 kHz", field.now.get("LF", 0), field.seen("LF"))
        self.draw_meter(d, 90, "13.56 MHz", field.now.get("HF", 0), field.seen("HF"))
        self.ui.center(d, 126, fit(d, why, self.scr.f[10], W - 12), self.scr.f[10], DIM if found else WARN)
        self.ui.footer(d, {"Esc": "Don't save", "Enter": "Done, save it"})
        self.scr.show(img)

    def draw_meter(self, d, y, name, volts, seen):
        font = self.scr.fb[13]
        text = f"{volts:.1f} V"
        d.text((10, y), name, font=font, fill=FG if seen else DIM)
        d.text((W - 10 - d.textlength(text, font=font), y), text, font=font, fill=OK if seen else DIM)
        d.rounded_rectangle([10, y + 18, W - 10, y + 26], radius=4, fill=BAR)
        if volts >= 0.3:
            x = 18 + int((W - 28) * min(1, volts / METER_FULL_V))
            d.rounded_rectangle([10, y + 18, x, y + 26], radius=4, fill=OK if seen else WARN)

    def act_like(self):
        chosen = self.badge_to_send()
        if chosen and self.send_badge(*chosen):
            self.badge_outcome(*chosen[1:])

    def badge_to_send(self):
        """(command, number, kind of card), or None for back."""
        last = next((card for card in self.recent() if sim_command(card)), None)
        options = [("Scan the badge", "125 kHz, on the big copper coil")]
        if last:
            options.append(("Last card: " + " ".join(value for _, value in last.big)[:20], last.kind))
        options.append(("Type a number", "HID Prox 26-bit: facility and card number"))
        i = self.ui.choose(self.kb, "Act like a badge", options)
        if i is None:
            return None
        if i < len(options) - 1:
            card = last if i else self.scan_badge()
            return card and (sim_command(card), who(card), card.name)
        number = self.ask_number()
        if number is None:
            return None
        facility, card = number
        return f"lf hid sim -w H10301 --fc {facility} --cn {card}", f"{facility}-{card}", "HID Prox 26-bit"

    def scan_badge(self):
        """Read the badge to act like and have it taken off the coil. The card, or None for back."""
        if not self.wait_enter(
            "Act like a badge",
            "Badge to act like",
            [
                (None, "Lay it flat on the BIG COPPER COIL."),
                (None, ""),
                (None, "125 kHz only: HID Prox, EM4100, Indala,"),
                (None, "AWID, Pyramid. Not iCLASS or MIFARE."),
            ],
            yes="read it",
        ):
            return None
        while True:
            self.busy("Reading the badge")
            card = self.on_coil(tries=2)
            if card and sim_command(card):
                break
            if not self.again("Can't act like that type" if card else self.no_badge(), "badge", band="lf"):
                return None
        beep("good")
        ready = self.wait_enter(
            "Act like a badge",
            who(card),
            [
                (ACC_LINE, card.kind),
                (None, "Take the badge OFF the coil."),
                (None, "Then hold the BIG COPPER COIL on the reader."),
                (None, ""),
                (WARN, "If it has access, the door WILL open."),
            ],
            yes="start sending",
        )
        return card if ready else None

    def no_badge(self):
        """Why there is nothing to send: a badge of the other kind, or none."""
        if self.sc.look(frozenset(["14a", "ic"])):
            return "That's 13.56 MHz, can't send it"
        return "No 125 kHz badge read"

    def ask_number(self):
        """Type facility and card number until they fit a 26-bit card. (facility, card), or None for back."""
        text = ""
        while True:
            text = self.ui.ask_text(self.kb, "Facility, space, card number", text, "123 4567")
            if text is None:
                return None
            try:
                return parse_number(text)
            except ValueError as problem:
                self.ui.notice(self.kb, str(problem))

    def send_badge(self, command, number, kind):
        """Act like the badge until a key is pressed. True = ask what happened, False = never mind."""
        if not self.pm3.start(command):
            self.no_reader()
            return False
        started = time.time()
        sending = ended = False
        error = ""
        try:
            while True:
                new = self.pm3.feed(0.05)
                if new is None:
                    self.no_reader()
                    return False
                sending = sending or any("abort simulation" in line for line in new)
                if sending and any("Done!" in line for line in new):
                    ended = True
                    beep("bad")
                    if not self.wait_enter(
                        "Act like a badge",
                        "It stopped sending",
                        [
                            (WARN, "The Proxmark's button was pressed."),
                            (None, ""),
                            (None, f"It is NOT sending {number} now."),
                        ],
                        yes="send it again",
                        no="say what happened",
                        bigcol=WARN,
                    ):
                        return True
                    if not self.pm3.start(command):
                        self.no_reader()
                        return False
                    started = time.time()
                    sending = ended = False
                    error = ""
                    continue
                error = error or next((line for line in new if re.match(r"\[(!|-)", line)), "")
                if (error or time.time() - started > SIM_START_S) and not sending:
                    self.ui.notice(self.kb, "The Proxmark could not send that one")
                    return False
                self.show_sending(sending, number, kind)
                go = False
                for k in self.keys(0.3):
                    if k in BACK_KEYS:
                        return False
                    if k in GO_KEYS:
                        go = True
                if go:
                    return True
        finally:
            if self.pm3.p and not ended:
                self.pm3.finish()

    def show_sending(self, sending, number, kind):
        self.show(
            "Act like a badge",
            "sending" if sending else "starting",
            OK if sending else WARN,
            number,
            [
                (ACC_LINE, kind),
                (None, "Hold the BIG COPPER COIL flat on the reader."),
                (None, "Take it away and bring it back to send again."),
                (WARN, "If this number has access, the door WILL open"),
                (None, ""),
                (None, f"Then look for {number} at the panel."),
            ],
            {"Esc": "Stop", "Enter": "Say what happened"},
        )

    def badge_outcome(self, number, kind):
        """Ask what the reader and the panel did, and save what that means."""
        i = self.pick("What happened?", [end[0] for end in SIM_ENDS])
        if i is None:
            return
        answer, st, headline, advice = SIM_ENDS[i]
        self.result(
            "Act like a badge",
            f"{number} sent to reader",
            st,
            headline,
            [
                (None, "look at: " + advice if i else advice),
                (None, f"sent {kind} {number}"),
                (None, "answer: " + answer.lower()),
            ],
        )

    def watch(self):
        i = self.pick(
            "Watch what?",
            [
                "Badge + reader: MIFARE, Seos, CAC",
                "Badge + reader: iCLASS",
                "Reader + panel: Wiegand wires",
                "Reader + panel: OSDP wires",
            ],
        )
        if i is None:
            return
        if i == 2:
            return self.wiegand()
        if i == 3:
            return self.osdp()
        iclass = i == 1
        if not self.sniff(iclass):
            return
        text = self.pm3.run("hf iclass list" if iclass else "hf 14a list", 25)
        if text is None:
            return self.no_reader()
        st, big, lines = scan_story(text)
        self.result("Watch a scan", "Watched a scan " + ("iclass" if iclass else "13.56"), st, big, lines)

    def sniff(self, iclass):
        """Record badge and reader talking. True = something was recorded, False = back.

        An iCLASS sniff stops only on the Proxmark's own button. Leaving before that would leave the board stuck until
        it is unplugged, so the first Esc hold only asks for the button. A second hold leaves anyway.
        """
        if not self.pm3.start("hf iclass sniff" if iclass else "hf 14a sniff -i"):
            self.no_reader()
            return False
        self.pm3.sniffing = iclass
        started = time.time()
        done = ended = False
        leaving = let_go = False  # Esc was held once, and let go after that
        try:
            while not done:
                new = self.pm3.feed(0.05)
                if new is None:
                    ended = True
                    self.no_reader()
                    return False
                if any("Hint: Try" in line for line in new):  # it stopped by itself: button, or memory full
                    ended = done = True
                self.show_sniffing(iclass, leaving, int(time.time() - started))
                try:
                    pressed = self.keys(0.3)
                    let_go = True
                except Leave:
                    if not iclass or self.closing or (leaving and let_go):
                        raise
                    leaving, let_go, pressed = True, False, []
                    time.sleep(0.2)
                if iclass:
                    continue
                for k in pressed:
                    if k in GO_KEYS:
                        done = True
                    elif k in BACK_KEYS:
                        return False
        finally:
            if ended:
                self.pm3.sniffing = False
            if self.pm3.p and not ended and not iclass:
                self.pm3.finish()
        if leaving:
            raise Leave
        return True

    def show_sniffing(self, iclass, leaving, seconds):
        self.show(
            "Watch a scan",
            f"listening {seconds} s",
            OK,
            "Press the Proxmark's button first" if leaving else "Scan the badge now",
            [
                (None, "1  Proxmark flat on the reader, iCLASS/MIFARE end"),
                (None, "2  badge on top of it, 1 or 2 scans"),
                (None, "3  press the BUTTON on the Proxmark" if iclass else "3  press Enter here"),
                (None, ""),
                (None, "Did the reader beep? One miss doesn't count,"),
                (None, "the Proxmark in between weakens the signal."),
            ],
            {} if iclass else {"Esc": "Cancel", "Enter": "Done"},
            note="stop with the Proxmark's button" if iclass else "",
        )

    def spot(self, band, how):
        """One quick look for the position finder.

        Returns (SPOT_CLEAN / SPOT_WEAK / SPOT_NOTHING, how to ask next time), with None first when the Proxmark is
        gone. how = what answered last time, None = any kind of card.
        """
        return self.spot_hf(how) if band == "hf" else self.spot_lf(how)

    def spot_hf(self, how):
        if how != "ic":
            text = self.pm3.run("hf 14a info")
            if text is None:
                return None, how
            if "UID:" in text:
                return SPOT_WEAK if WEAK.search(text) else SPOT_CLEAN, "14a"
            if how == "14a":
                return SPOT_NOTHING, how
        text = self.pm3.run("hf iclass info")
        if text is None:
            return None, how
        return (SPOT_CLEAN, "ic") if "CSN:" in text else (SPOT_NOTHING, how)

    def spot_lf(self, how):
        """how = (command, pattern of a good answer)."""
        if how:
            command, sign = how
            text = self.pm3.run(command, 6)
            if text is None:
                return None, how
            return SPOT_CLEAN if re.search(sign, text) else SPOT_NOTHING, how
        text = self.pm3.run("lf search", 12)
        if text is None:
            return None, how
        card = parse_lf(text)
        if card:
            quick = quick_for([card.key])
            return SPOT_CLEAN, quick and quick[:2]
        if "Chipset... T55" in text:
            return SPOT_WEAK, ("lf t55xx detect", r"Chip type\W+T55x7")
        return SPOT_NOTHING, None

    def find_spot(self, band=None):
        """Beeps when the card reads 4 times in a row. Only reads. True = use this spot, False = back.

        The place matters: the same blank can read 3 times in 15 as it lies, and every time after a small move.
        """
        if band is None:
            i = self.pick("Find the best spot", ["13.56 MHz: MIFARE, iCLASS", "125 kHz: prox, on the coil"])
            if i is None:
                return False
            band = ("hf", "lf")[i]
        looks, how, found = [], None, False
        while True:
            self.draw_spot(band, looks, found)
            for k in self.keys(0.05):
                if k in BACK_KEYS:
                    return False
                if k in GO_KEYS:
                    return True
            look, how = self.spot(band, how)
            if look is None:
                self.no_reader()
                return False
            looks = [*looks, look][-SPOT_LOOKS:]
            if not found and looks[-4:] == [SPOT_CLEAN] * 4:
                found = True
                beep("good")
            elif found and sum(look != SPOT_CLEAN for look in looks[-4:]) >= 2:
                found = False  # it moved: beep again at the next good spot
            if looks[-6:] == [SPOT_NOTHING] * 6:
                how = None  # maybe another kind of card now

    def draw_spot(self, band, looks, found):
        img, d = self.ui.frame("Find the spot", "good spot" if found else "looking", OK if found else WARN)
        big, col = SPOT_SAYS[looks[-1] if looks else SPOT_NOTHING]
        if found:
            big, col = "Good spot, leave it there", OK
        where = "on the end away from the copper coil" if band == "hf" else "on the big copper coil"
        self.ui.center(d, 36, big, self.scr.big[20], col)
        self.ui.center(d, 68, where, self.scr.f[11], DIM)
        for i in range(SPOT_LOOKS):
            box = SPOT_COL[looks[i]] if i < len(looks) else BAR
            d.rounded_rectangle([20 + i * 24, 92, 38 + i * 24, 112], radius=3, fill=box)
        self.ui.center(d, 122, "green = clean   yellow = weak   dark = nothing", self.scr.f[10], DIM)
        self.ui.footer(d, {"Esc": "Back", "Enter": "Use this spot"})
        self.scr.show(img)
