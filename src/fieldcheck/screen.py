"""The 320x170 screen: the framebuffer, fonts, colours and the drawing every part shares."""

import mmap
import os
from functools import lru_cache

import numpy as np
from PIL import Image, ImageFont

from fieldcheck.paths import ASSETS

FB_DEV = "/dev/fb0"
W, H = 320, 170
FONT = "/usr/share/fonts/truetype/firacode/FiraCode-Medium.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/firacode/FiraCode-Bold.ttf"

BG = (14, 17, 22)
BAR = (28, 34, 44)
FG = (225, 228, 232)
DIM = (168, 176, 188)
ACC = (64, 156, 255)
WHITE = (255, 255, 255)
NO_COL = (98, 108, 132)
YES_COL = (24, 140, 112)

# A result list is made of (status, text) lines. The status is one of these, or None for a plain line.
OK = (70, 200, 110)
BAD = (235, 80, 80)
WARN = (240, 180, 60)
ACC_LINE = "H"  # a heading, drawn in ACC without a dot
SEP = "=" * 43  # the text of a line between two devices

REMEMBERED = 256  # pieces of drawn text kept for each font

_ICONS = {}


class Screen:
    def __init__(self):
        self.fd = os.open(FB_DEV, os.O_RDWR)
        self.mm = mmap.mmap(self.fd, W * H * 2, mmap.MAP_SHARED, mmap.PROT_WRITE | mmap.PROT_READ)
        load_fonts(self)

    def show(self, img):
        self.mm.seek(0)
        rgb = np.asarray(img.convert("RGB"), dtype=np.uint16)
        rgb565 = ((rgb[..., 0] & 0xF8) << 8) | ((rgb[..., 1] & 0xFC) << 3) | (rgb[..., 2] >> 3)
        self.mm.write(rgb565.astype("<u2").tobytes())

    def close(self):
        self.mm.close()
        os.close(self.fd)


class PlainFont(ImageFont.FreeTypeFont):
    """Shows every character as it is. Fira Code would join some, like -> and ==, into one sign."""

    PLAIN = ("-calt", "-liga")

    def __init__(self, *args):
        super().__init__(*args)
        # A piece of text takes the Zero 4 ms, and most of a screen stays the same from one key to the next.
        self.getlength = lru_cache(REMEMBERED)(self.getlength)
        self.getmask2 = lru_cache(REMEMBERED)(self.getmask2)

    def getlength(self, text, mode="", direction=None, features=None, language=None):
        return super().getlength(text, mode, direction, features or self.PLAIN, language)

    def getmask2(self, text, mode="", direction=None, features=None, *args, **kwargs):
        return super().getmask2(text, mode, direction, features or self.PLAIN, *args, **kwargs)


def load_font(size, bold=False):
    return PlainFont(FONT_BOLD if bold else FONT, size)


def load_fonts(scr):
    """Give a screen the sizes every part uses: f for text, fb for bold."""
    scr.f = {size: load_font(size) for size in (10, 11, 13)}
    scr.fb = {size: load_font(size, bold=True) for size in (10, 13, 15)}


def fit(d, text, font, width):
    """Shorten text to a pixel width, ending in … when cut."""
    if d.textlength(text, font=font) <= width:
        return text
    while text and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def draw_row(d, y, status, text, font):
    """One line of a result list. A heading loses its dashes, which are there for the saved file."""
    if status in (OK, BAD, WARN):
        d.ellipse([7, y + 3, 13, y + 9], fill=status)
    text = " ".join(text.splitlines())
    if status == ACC_LINE and text.startswith("— "):
        text = text.strip("— ")
    colour = status if status in (BAD, WARN) else ACC if status == ACC_LINE else FG
    d.text((18, y), text, font=font, fill=colour)


def answer_boxes(d, s, y, no, yes):
    """NO on the left and YES on the right, like their arrow keys.

    no and yes are (word, explanation lines); without explanations the boxes are one line high.
    """
    _answer_box(d, s, 4, y, NO_COL, no, "\u25c0", on_left=True)
    _answer_box(d, s, 163, y, YES_COL, yes, "\u25b6", on_left=False)


def _answer_box(d, s, x, y, colour, answer, arrow, on_left):
    word, explanation = answer
    if explanation:
        height, radius, font, text_y, arrow_y = 85, 8, s.fb[15], y + 4, y + 7
    else:
        height, radius, font, text_y, arrow_y = 19, 6, s.fb[10], y + 3, y + 3
    d.rounded_rectangle([x, y, x + 153, y + height], radius=radius, fill=colour)
    arrow_w = d.textlength(arrow, font=s.f[11])
    d.text((x + 8 if on_left else x + 145 - arrow_w, arrow_y), arrow, font=s.f[11], fill=WHITE)
    word = fit(d, word, font, 128)
    word_x = x + 24 if on_left else x + 139 - arrow_w - d.textlength(word, font=font)
    d.text((word_x, text_y), word, font=font, fill=WHITE)
    for i, line in enumerate(explanation):
        d.text((x + 9, y + 28 + 17 * i), line, font=s.f[11], fill=WHITE)


def tile_pic(name):
    """The picture for a menu tile, or None when there is no such file."""
    if name not in _ICONS:
        try:
            _ICONS[name] = Image.open(f"{ASSETS}/{name}.png").convert("RGBA")
        except OSError:
            _ICONS[name] = None
    return _ICONS[name]
