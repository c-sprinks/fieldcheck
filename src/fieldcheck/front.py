"""The front page: one tile each for Network, Cameras and Cards."""

import os
import signal
import time

from PIL import Image

from fieldcheck.keys import EXIT_HOLD_S, HOLD_SHOWS_S, K_ENTER, K_NUM, Z_LEFT, Z_RIGHT, esc_held, open_keys, read_keys
from fieldcheck.launch import become, drop_permissions, open_part
from fieldcheck.network.link import link_state
from fieldcheck.paths import ASSETS
from fieldcheck.screen import BAR, DIM, FG, OK, WHITE, Screen, W
from fieldcheck.ui import UI

PROXMARK = "/dev/ttyACM0"
REFRESH_S = 2  # how often the cable and the Proxmark are looked at again
NEVER = float("-inf")

# name, a few words for the footer, the part the starter opens ("" = opened without it, needs no permissions)
TILES = [
    ("Network", "ports, switches, IPs", "network"),
    ("Cameras", "live video on a phone", "cameras"),
    ("Cards", "read, test, copy cards", ""),
]
ICONS = [
    Image.open(f"{ASSETS}/{name}.png").convert("RGBA").resize((78, 78), Image.LANCZOS)
    for name in ("network", "cameras", "cards")
]


class Page(UI):
    def mid(self, d, x, y, text, font, col=FG):
        """Text centred on x."""
        d.text((x - d.textlength(text, font=font) / 2, y), text, font=font, fill=col)

    def home(self, sel):
        up, status = link_state()
        img, d = self.frame("Field Check", status if up else "no cable", OK if up else DIM)
        for i, (name, *_) in enumerate(TILES):
            x, x2 = 4 + i * 105, 106 + i * 105
            mid = (x + x2) // 2
            d.rounded_rectangle([x, 27, x2, 151], radius=10, fill=BAR, outline=WHITE if i == sel else None, width=3)
            img.paste(ICONS[i], (mid - 39, 32), ICONS[i])
            self.mid(d, mid, 112, name, self.s.fb[15], WHITE)
            if name == "Cards":
                plugged_in = os.path.exists(PROXMARK)
                note = "Proxmark3 on" if plugged_in else "needs Proxmark3"
                self.mid(d, mid, 133, note, self.s.f[10], (225, 232, 245))
            d.text((x + 7, 30), str(i + 1), font=self.s.f[10], fill=DIM)
        self.footer(d, {"Hold Esc": "Exit", "Enter": "Open"}, TILES[sel][1])
        self.s.show(img)

    def opening(self, i):
        img, d = self.frame("Field Check")
        img.paste(ICONS[i], (W // 2 - 39, 28), ICONS[i])
        self.mid(d, W // 2, 108, f"Opening {TILES[i][0]}...", self.s.fb[15])
        self.s.show(img)


def move(sel, k):
    if k == Z_RIGHT:
        return (sel + 1) % len(TILES)
    if k == Z_LEFT:
        return (sel - 1) % len(TILES)
    return sel


def open_tile(ui, keys, sel):
    """Become the selected part. Returns only when that didn't work, after showing why."""
    ui.opening(sel)
    title, _, part = TILES[sel]
    try:
        if part:
            open_part(part)
        os.environ["PATH"] = "/usr/local/bin:/usr/bin:/bin"  # the Proxmark's own program may be in /usr/local
        become("cards")
    except PermissionError:
        ui.notice(keys, "This user isn't allowed to use the network tools (group netdev).")
    except OSError as e:
        ui.notice(keys, f"Couldn't open {title}: {e.strerror}")


def main(sel=0, problem=""):
    drop_permissions()
    ui, keys = Page(Screen()), open_keys()
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))  # the Zero's launcher sends it during an Esc hold
    if problem:
        ui.notice(keys, problem)
    drawn_at = NEVER
    while True:
        if esc_held() >= EXIT_HOLD_S:
            return 0
        if esc_held() >= HOLD_SHOWS_S:
            ui.leaving(esc_held())
            drawn_at = NEVER
        elif time.monotonic() - drawn_at > REFRESH_S:
            ui.home(sel)
            drawn_at = time.monotonic()
        for k in read_keys(keys, 0.25 if esc_held() else 1.0):
            chosen = k == K_ENTER
            if k in K_NUM and K_NUM[k] <= len(TILES):
                sel, chosen = K_NUM[k] - 1, True
            sel = move(sel, k)
            drawn_at = NEVER
            if chosen:
                open_tile(ui, keys, sel)
