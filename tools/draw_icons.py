#!/usr/bin/env python3
"""Draw every picture the app ships: the launcher icon, the part icons Cameras uses, and the tiles.

    python3 tools/draw_icons.py FOLDER

The pictures are drawn on a 100 x 100 grid, eight times oversized, then scaled down.
network.png and cards.png are drawn by hand and read from src/fieldcheck/assets.
"""

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parents[1] / "src/fieldcheck/assets"
SCALE = 8
SIZE = 100 * SCALE

WHITE = ((255, 255, 255), (214, 224, 238))
GREY = ((214, 224, 238), (166, 182, 206))
NAVY = ((44, 58, 84), (22, 32, 50))
GOLD = ((255, 200, 84), (236, 160, 30))
BLUE = ((130, 210, 255), (30, 90, 190))
GREEN = ((80, 220, 130), (28, 160, 84))
PLAIN_WHITE = ((255, 255, 255), (255, 255, 255))


def scaled(*values):
    return [int(value * SCALE) for value in values]


def gradient(top, bottom):
    column = Image.new("RGBA", (1, SIZE))
    for y in range(SIZE):
        column.putpixel((0, y), tuple(int(a + (b - a) * y / SIZE) for a, b in zip(top, bottom, strict=True)) + (255,))
    return column.resize((SIZE, SIZE))


class Picture:
    def __init__(self, tilt=0, pivot=(50, 50)):
        self.image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        self.tilt, self.pivot = tilt, pivot

    def mask(self, paint):
        mask = Image.new("L", (SIZE, SIZE), 0)
        paint(ImageDraw.Draw(mask))
        if self.tilt:
            mask = mask.rotate(self.tilt, Image.BICUBIC, center=scaled(*self.pivot))
        return mask

    def shadow(self, mask, drop=3, blur=3, strength=120):
        shade = Image.new("L", (SIZE, SIZE), 0)
        shade.paste(mask, (0, int(drop * SCALE)))
        shade = shade.filter(ImageFilter.GaussianBlur(blur * SCALE)).point(lambda v: v * strength // 255)
        black = Image.new("L", (SIZE, SIZE), 0)
        self.image.alpha_composite(Image.merge("RGBA", [black, black, black, shade]))

    def fill(self, mask, colour, lift=False):
        if lift:
            self.shadow(mask)
        self.image.paste(gradient(*colour), (0, 0), mask)

    def box(self, corners, radius, colour, lift=False):
        shape = self.mask(lambda d: d.rounded_rectangle(scaled(*corners), scaled(radius)[0], fill=255))
        self.fill(shape, colour, lift)

    def oval(self, corners, colour, lift=False):
        self.fill(self.mask(lambda d: d.ellipse(scaled(*corners), fill=255)), colour, lift)

    def dot(self, x, y, radius, colour, lift=False):
        self.oval((x - radius, y - radius, x + radius, y + radius), colour, lift)

    def ring(self, x, y, radius, width, colour, lift=False):
        corners = scaled(x - radius, y - radius, x + radius, y + radius)
        self.fill(self.mask(lambda d: d.ellipse(corners, outline=255, width=scaled(width)[0])), colour, lift)

    def polygon(self, points, colour, lift=False):
        self.fill(self.mask(lambda d: d.polygon(scaled(*points), fill=255)), colour, lift)

    def line(self, points, width, colour, lift=False):
        def paint(draw):
            draw.line(scaled(*points), fill=255, width=scaled(width)[0], joint="curve")
            for x, y in (points[:2], points[-2:]):
                draw.ellipse(scaled(x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=255)

        self.fill(self.mask(paint), colour, lift)

    def waves(self, x, y, radii, width, colour):
        def paint(draw):
            for r in radii:
                draw.arc(scaled(x - r, y - r, x + r, y + r), -45, 45, fill=255, width=scaled(width)[0])

        self.fill(self.mask(paint), colour, lift=True)

    def tick(self, x, y, radius):
        """A green check mark in a white ring."""
        self.dot(x, y, radius, PLAIN_WHITE, lift=True)
        self.dot(x, y, radius - 2.6, GREEN)
        r = radius
        points = (x - 0.42 * r, y + 0.04 * r, x - 0.1 * r, y + 0.36 * r, x + 0.46 * r, y - 0.32 * r)
        self.line(points, 0.24 * r, PLAIN_WHITE)

    def id_card(self, x, y, scale=1.0):
        def at(*values):
            return [value * scale + (y if i % 2 else x) for i, value in enumerate(values)]

        self.box(at(0, 0, 50, 78), 8 * scale, WHITE, lift=True)
        self.box(at(16, 6, 34, 12), 3 * scale, NAVY)
        self.dot(*at(25, 30), 9.5 * scale, NAVY)
        self.fill(self.mask(lambda d: d.pieslice(scaled(*at(8, 42, 42, 80)), 180, 360, fill=255)), NAVY)
        self.box(at(9, 66, 41, 72), 3 * scale, GOLD)

    def tile(self, top, bottom, edge):
        """The rounded background of an icon, lighter towards the top."""
        corner = 20 if edge else 0
        self.box((edge, edge, 100 - edge, 100 - edge), corner, (top, bottom))
        shape = self.image.getchannel("A")
        light = self.mask(lambda d: d.ellipse(scaled(-30, -62, 130, 44), fill=34))
        white = Image.new("L", (SIZE, SIZE), 255)
        self.image.alpha_composite(Image.merge("RGBA", [white, white, white, ImageChops.multiply(light, shape)]))

    def resized(self, pixels):
        return self.image.resize((pixels, pixels), Image.LANCZOS)


def camera():
    """A wall camera looking slightly down, with a check mark."""
    picture = Picture()
    picture.line((20, 68, 37, 68, 37, 48), 7.5, GREY, lift=True)
    picture.box((13, 52, 23, 84), 4, WHITE, lift=True)

    head = Picture(tilt=-9, pivot=(44, 36))
    head.box((15, 25, 68, 50), 7, WHITE, lift=True)
    head.oval((54, 23, 82, 53), WHITE, lift=True)
    head.oval((57.5, 26.8, 78.5, 49.2), NAVY)
    head.oval((62, 31.6, 74, 44.4), BLUE)
    head.oval((64, 33.4, 68.2, 37.8), PLAIN_WHITE)
    head.box((11, 18.5, 80, 27.5), 4.5, WHITE, lift=True)

    picture.image.alpha_composite(head.image)
    picture.tick(74, 72, 18)
    return picture


def cameras_icon(pixels, edge):
    icon = Picture()
    icon.tile((58, 150, 255), (20, 78, 190), edge)
    front = camera().image
    if not edge:  # a phone cuts the corners off, so everything stays in the middle
        small = int(SIZE * 0.78)
        front = front.resize((small, small), Image.LANCZOS)
    offset = (SIZE - front.width) // 2
    icon.image.alpha_composite(front, (offset, offset))
    return icon.resized(pixels)


def app_icon(pixels, parts):
    """The three parts' icons on one dark tile."""
    icon = Picture()
    icon.tile((58, 70, 92), (20, 26, 38), 4)
    for part, corner in zip(parts, ((9, 10), (51, 10), (9, 52)), strict=True):
        icon.image.alpha_composite(part.convert("RGBA").resize(scaled(40, 40), Image.LANCZOS), tuple(scaled(*corner)))
    icon.tick(71, 72, 18)
    return icon.resized(pixels)


def check_mark(p):
    p.tick(50, 50, 43)


def switch(p):
    p.box((2, 24, 98, 78), 10, WHITE, lift=True)
    for x in (9, 31, 53, 75):
        p.box((x, 40, x + 17, 66), 3, NAVY)
        p.box((x + 3, 57, x + 14, 66), 0, GOLD)
        p.dot(x + 8.5, 33, 3.6, GREEN)


def magnifier(p):
    p.line((66, 66, 87, 87), 17, GREY, lift=True)
    p.ring(42, 42, 38, 12, WHITE, lift=True)
    p.dot(42, 42, 27, BLUE)
    p.oval((25, 23, 41, 37), WHITE)


def cable(p):
    p.line((4, 50, 34, 50), 17, NAVY, lift=True)
    p.box((24, 24, 76, 76), 9, WHITE, lift=True)
    p.box((74, 30, 97, 70), 3, GREY, lift=True)
    for y in (34, 42.5, 51, 59.5):
        p.box((78, y, 97, y + 5), 0, GOLD)
    p.box((36, 40, 60, 60), 5, GREY)


def one_to_three(p):
    for x in (15, 50, 85):
        p.line((50, 26, 50, 50, x, 50, x, 74), 7, GREY, lift=True)
    p.dot(50, 22, 20, WHITE, lift=True)
    p.dot(50, 22, 11, BLUE)
    for x in (16, 50, 84):
        p.box((x - 15, 65, x + 15, 95), 6, WHITE, lift=True)
        p.box((x - 8, 72, x + 8, 82), 2, NAVY)


def factory(p):
    p.box((70, 6, 88, 60), 3, GREY, lift=True)
    p.polygon((5, 92, 5, 34, 33, 52, 33, 34, 62, 52, 95, 52, 95, 92), WHITE, lift=True)
    for x in (15, 41, 67):
        p.box((x, 64, x + 17, 78), 2, NAVY)
    p.box((5, 86, 95, 92), 0, GOLD)


def clipboard(p):
    p.box((14, 11, 86, 97), 9, WHITE, lift=True)
    p.box((32, 3, 68, 22), 6, GOLD, lift=True)
    for y, right in ((38, 72), (55, 72), (72, 56)):
        p.box((28, y, right, y + 8), 3, NAVY)


def badge_reading(p):
    p.id_card(4, 11)
    p.waves(50, 50, (22, 34, 46), 7, WHITE)


def reader(p):
    p.box((8, 6, 46, 94), 9, WHITE, lift=True)
    p.box((15, 14, 39, 60), 5, NAVY)
    p.dot(27, 76, 7, GREEN)
    p.waves(44, 50, (18, 32, 46), 7, WHITE)


def badge_sending(p):
    p.id_card(2, 11)
    p.line((46, 50, 78, 50), 14, GOLD, lift=True)
    p.polygon((70, 26, 98, 50, 70, 74), GOLD, lift=True)


def eye(p):
    lower = p.mask(lambda d: d.ellipse(scaled(-9, 14, 109, 132), fill=255))
    upper = p.mask(lambda d: d.ellipse(scaled(-9, -32, 109, 86), fill=255))
    p.fill(ImageChops.multiply(lower, upper), WHITE, lift=True)
    p.dot(50, 50, 22, BLUE)
    p.dot(50, 50, 11, NAVY)
    p.dot(58, 42, 5, WHITE)


def two_cards(p):
    p.box((8, 4, 54, 74), 8, GREY, lift=True)
    p.id_card(38, 20, 0.98)


def clock(p):
    p.dot(50, 50, 45, WHITE, lift=True)
    p.ring(50, 50, 45, 8, GREY)
    p.line((50, 24, 50, 51), 8, NAVY)
    p.line((50, 51, 69, 62), 8, GOLD)
    p.dot(50, 51, 6, NAVY)


TILES = {
    "net": (30, (check_mark, switch, magnifier, cable, one_to_three, factory, clipboard)),
    "card": (36, (badge_reading, reader, badge_sending, eye, two_cards, clock)),
}


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    cameras = cameras_icon(100, 4)
    cameras.save(folder / "cameras.png")
    for pixels in (192, 512):
        cameras_icon(pixels, 0).save(folder / f"icon-{pixels}.png")
    parts = (Image.open(ASSETS / "network.png"), cameras, Image.open(ASSETS / "cards.png"))
    app_icon(100, parts).save(folder / "fieldcheck.png")
    app_icon(256, parts).save(folder / "icon.png")
    for name, (pixels, drawings) in TILES.items():
        for number, draw in enumerate(drawings):
            picture = Picture()
            draw(picture)
            picture.resized(pixels).save(folder / f"{name}-{number}.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
