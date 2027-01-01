"""Screens every part uses: the frame, lists, questions, typing, messages and results."""

from PIL import Image, ImageDraw

from fieldcheck.keys import (
    CLOSE_KEYS,
    DOWN_KEYS,
    EXIT_HOLD_S,
    GO_KEYS,
    K_BKSP,
    K_ENTER,
    K_ESC,
    TYPE_KEYS,
    UP_KEYS,
    read_keys,
    scroll_keys,
    step,
)
from fieldcheck.screen import ACC, BAD, BAR, BG, DIM, FG, WARN, WHITE, H, W, answer_boxes, draw_row, fit

ROWS = 9  # lines of a result list that fit on the screen
CHOICES = 3  # options of choose() that fit
TYPE_MAX = 40
SELECTED_DIM = (225, 235, 255)  # small text on a selected row
BUTTON_H = 16
BUTTON = (46, 56, 74)
BUTTON_EDGE = (98, 112, 138)
ROOMY, TIGHT = (5, 3), (3, 2)  # pixels inside a button's ends, and between two buttons
ROW_STEP = 4  # pixels: how finely the rows of buttons are evened out
UP_DOWN = "\u25b2\u25bc"


def scrolled(top, key, count):
    """The first line to show after this key, in a list of count lines."""
    if key in DOWN_KEYS and top + ROWS < count:
        return top + 1
    if key in UP_KEYS and top > 0:
        return top - 1
    return top


def first_row(sel, rows, count):
    """The first line to show so that the selected one, and the one after it, are on the screen."""
    return min(max(0, sel - rows + 2), max(0, count - rows))


def split(items, widths, limit):
    """Put items on rows, in order, starting a new row when one would get wider than limit."""
    rows, used = [[]], 0
    for item, width in zip(items, widths, strict=True):
        if rows[-1] and used + width > limit:
            rows.append([])
            used = 0
        rows[-1].append(item)
        used += width
    return rows


class UI:
    title = "Field Check"  # on the screens that don't name a check

    def __init__(self, scr):
        self.s = scr

    def frame(self, title, right=None, right_col=DIM):
        """An empty screen with its title bar; right = a short status with a coloured dot. Returns (image, draw)."""
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 22], fill=BAR)
        right_w = d.textlength(right, font=self.s.f[11]) if right else 0
        title_w = W - 16 - (right_w + 22 if right else 0)
        d.text((8, 4), fit(d, title, self.s.fb[13], title_w), font=self.s.fb[13], fill=FG)
        if right:
            d.ellipse([W - right_w - 22, 7, W - right_w - 14, 15], fill=right_col)
            d.text((W - right_w - 8, 5), right, font=self.s.f[11], fill=right_col)
        return img, d

    def center(self, d, y, text, font, col=FG):
        d.text(((W - d.textlength(text, font=font)) // 2, y), text, font=font, fill=col)

    def leaving(self, held):
        """Esc has been down for held seconds: how much longer until the app closes."""
        img, d = self.frame(self.title)
        self.center(d, 60, "Keep holding Esc", self.s.fb[15], WARN)
        self.center(d, 90, f"exit in {max(0.0, EXIT_HOLD_S - held):.0f} s", self.s.f[11])
        self.s.show(img)

    def button_width(self, key, words, inside=ROOMY[0]):
        return self.s.fb[10].getlength(key + ".") + self.s.f[10].getlength(words) + 2 * inside

    def button(self, d, x, y, width, key, words, chosen=False):
        """A key and what it does, as "S.Find", in the middle of a box."""
        fill, edge = (ACC, WHITE) if chosen else (BUTTON, BUTTON_EDGE)
        d.rounded_rectangle([x, y, x + width, y + BUTTON_H - 2], radius=4, fill=fill, outline=edge)
        x += (width - self.button_width(key, words, 0)) / 2
        d.text((x, y + 1), key + ".", font=self.s.fb[10], fill=WHITE if chosen else ACC)
        d.text((x + self.s.fb[10].getlength(key + "."), y + 1), words, font=self.s.f[10], fill=WHITE)

    def button_row(self, d, y, buttons, chosen=None, x=4):
        """Buttons for these (key, words) from x to the right edge, sharing the space that is left."""
        room = W - 4 - x
        for inside, gap in (ROOMY, TIGHT):
            widths = [self.button_width(key, words, inside) for key, words in buttons]
            spare = room - sum(widths) - gap * (len(buttons) - 1)
            if spare >= 0:
                break
        for (key, words), width in zip(buttons, widths, strict=True):
            width += spare / len(buttons)
            self.button(d, x, y, width, key, words, chosen=key == chosen)
            x += width + gap

    def button_rows(self, buttons):
        """Split (key, words) pairs over as few rows as they need, each about as full as the others."""
        inside, gap = ROOMY
        widths = [self.button_width(key, words, inside) + gap for key, words in buttons]
        fewest = split(buttons, widths, W - 8 + gap)
        for limit in range(ROW_STEP, W, ROW_STEP):
            rows = split(buttons, widths, limit)
            if len(rows) == len(fewest) and limit >= max(widths):
                return rows
        return fewest

    def footer(self, d, buttons, note="", x=4):
        """The keys that work here, as {key: what it does}. note = a few words between the first and the last one.

        Esc is given first and Enter last, so they sit where NO and YES do, and like the arrow keys that do the same.
        """
        y, buttons = H - BUTTON_H, list(buttons.items())
        if len(buttons) > 1 and not note:
            self.button_row(d, y, buttons, x=x)
            return
        end = W - 4
        for key, words in buttons:
            width = self.button_width(key, words)
            if key == "Enter":
                end -= width
                self.button(d, end, y, width, key, words)
            else:
                self.button(d, x, y, width, key, words)
                x += width + ROOMY[1]
        if note:
            note = fit(d, note, self.s.f[10], end - x - 6)
            d.text(((x + end - self.s.f[10].getlength(note)) / 2, y + 1), note, font=self.s.f[10], fill=DIM)

    def choose(self, keys, title, opts, go="Choose"):
        """Pick one of a few (name, explanation) options. Returns its index, or None for back."""
        sel = 0
        while True:
            img, d = self.frame(title)
            y = 30
            top = max(0, sel - CHOICES + 1)
            for i, (name, sub) in list(enumerate(opts))[top : top + CHOICES]:
                if i == sel:
                    d.rounded_rectangle([4, y - 1, W - 4, y + 33], radius=5, fill=ACC)
                d.text((14, y + 1), name, font=self.s.fb[15], fill=WHITE if i == sel else FG)
                d.text((14, y + 19), sub, font=self.s.f[10], fill=SELECTED_DIM if i == sel else DIM)
                y += 40
            self.footer(d, {"Esc": "Back", "Enter": go})
            self.s.show(img)
            for k in scroll_keys(keys, 1.0):
                if k in CLOSE_KEYS:
                    return None
                if k in UP_KEYS:
                    sel = step(sel, -1, len(opts))
                elif k in DOWN_KEYS:
                    sel = step(sel, 1, len(opts))
                elif k in GO_KEYS:
                    return sel

    def confirm(self, keys, title, lines, no, yes):
        """A yes/no question; right or Enter = yes. no and yes = up to 3 lines on what each one means."""
        img, d = self.frame(title)
        for i, line in enumerate(lines):
            d.text((10, 28 + 16 * i), line, font=self.s.f[11], fill=FG)
        answer_boxes(d, self.s, 66, ("NO", no), ("YES", yes))
        self.footer(d, {"Esc": "No", "Enter": "Yes"})
        self.s.show(img)
        while True:
            for k in read_keys(keys, 1.0):
                if k in GO_KEYS:
                    return True
                if k in CLOSE_KEYS:
                    return False

    def ask_text(self, keys, title, text="", example=""):
        """Type one line. Returns the text on Enter, None on Esc."""
        while True:
            img, d = self.frame(title)
            d.rounded_rectangle([10, 56, W - 10, 82], radius=5, fill=BAR)
            shown = text + "_"
            while d.textlength(shown, font=self.s.fb[15]) > W - 40:
                shown = shown[1:]
            d.text((18, 60), shown, font=self.s.fb[15], fill=ACC)
            if example:
                d.text((18, 92), "like:  " + example, font=self.s.f[11], fill=DIM)
            self.footer(d, {"Esc": "Cancel", "Enter": "Save"})
            self.s.show(img)
            for k in read_keys(keys, 1.0):
                if k == K_ENTER:
                    return " ".join(text.split())
                if k == K_ESC:
                    return None
                if k == K_BKSP:
                    text = text[:-1]
                elif k in TYPE_KEYS and len(text) < TYPE_MAX:
                    text += TYPE_KEYS[k]

    def notice(self, keys, text):
        """A message that stays until a key is pressed."""
        img, d = self.frame(self.title, "problem", BAD)
        rows = [""]
        for word in text.split():
            longer = f"{rows[-1]} {word}".strip()
            if d.textlength(longer, font=self.s.fb[13]) <= W - 28 or not rows[-1]:
                rows[-1] = longer
            else:
                rows.append(word)
        for i, row in enumerate(rows):
            d.text((14, 60 + 18 * i), row, font=self.s.fb[13], fill=FG)
        self.footer(d, {"Enter": "OK"})
        self.s.show(img)
        while not read_keys(keys, 1.0):
            pass

    def working(self, name, tick, hint, head="Working...", buttons=None):
        """One picture of a running check; the bar moves with tick."""
        img, d = self.frame(name)
        d.text(((W - d.textlength(head, font=self.s.fb[15])) // 2, 60), head, font=self.s.fb[15], fill=FG)
        d.text((W // 2 - d.textlength(hint, font=self.s.f[11]) // 2, 90), hint, font=self.s.f[11], fill=DIM)
        bar = (tick * 9) % (W - 40)
        d.rounded_rectangle([20, 120, W - 20, 126], radius=3, fill=BAR)
        d.rounded_rectangle([20 + bar, 120, min(W - 20, 60 + bar), 126], radius=3, fill=ACC)
        self.footer(d, buttons or {})
        self.s.show(img)

    def results(self, name, lines, top, saved="", buttons=None):
        """A result list from line top on; saved = the note in the title bar, buttons = other keys than back."""
        img, d = self.frame(name, saved or None, DIM)
        y = 26
        for status, text in lines[top : top + ROWS]:
            draw_row(d, y, status, text, self.s.f[11])
            y += 14
        more = {UP_DOWN: "More"} if len(lines) > ROWS else {}
        self.footer(d, {"Esc": "Back", **(buttons or {}), **more})
        self.s.show(img)
