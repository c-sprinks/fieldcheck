"""Network: the menu, running a check while the screen shows its progress, and showing the result."""

import json
import os
import signal
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple

from fieldcheck.keys import (
    CLOSE_KEYS,
    DOWN_KEYS,
    EXIT_HOLD_S,
    GO_KEYS,
    HOLD_SHOWS_S,
    K_ENTER,
    K_N,
    K_NUM,
    K_R,
    K_V,
    UP_KEYS,
    Z_LEFT,
    Z_RIGHT,
    Tap,
    esc_held,
    open_keys,
    read_keys,
    scroll_keys,
)
from fieldcheck.kind_list import KindList
from fieldcheck.launch import become, go_front
from fieldcheck.logs import name_run
from fieldcheck.network.device_list import DeviceList, needs_list, show_lines
from fieldcheck.network.direct import check_direct
from fieldcheck.network.find import find_full, find_quick
from fieldcheck.network.handoff import CAMS, HANDOFF
from fieldcheck.network.link import ADDR_WAIT_S, LINK_UP, NET, link_state, routable_ip4
from fieldcheck.network.maker import try_direct
from fieldcheck.network.makers import BRANDS
from fieldcheck.network.port import check_quick, check_switch
from fieldcheck.network.profile import prepare_on_screen
from fieldcheck.network.progress import ASK, BROKEN, DIRECT_GO, DIRECT_STATE, left_text
from fieldcheck.network.records import LOGS, keep_log
from fieldcheck.network.run import clean_up, killed, run_alone
from fieldcheck.network.serve import check_dhcp_serve
from fieldcheck.network.wire import RAW
from fieldcheck.screen import BAD, DIM, FG, OK, SEP, WARN, WHITE, Screen, W, draw_row, tile_pic
from fieldcheck.ui import ROWS, SELECTED_DIM, UI, UP_DOWN, scrolled

TILE_COL = [
    (36, 112, 214),
    (24, 140, 112),
    (138, 82, 200),
    (204, 112, 34),
    (30, 128, 160),
    (98, 108, 132),
    (74, 84, 106),
]
TILES_PER_ROW = 4


class Check(NamedTuple):
    """A check, and what the screen does before, during and after it."""

    name: str
    about: str
    run: Callable[[], list]
    hint: str  # shown while it runs
    go_on: str = ""  # Enter ends the step it is at; this is on the button while it listens. "" = no steps to end
    needs_address: bool = True  # give the network time to hand out an address first
    finds_cameras: bool = False  # offer to open them in Cameras

    def open(self, ui, keys):
        while run_check(ui, keys, self):
            pass


class Page(NamedTuple):
    """A tile of the menu that isn't one check."""

    name: str
    about: str
    open: Callable


class BrandList(KindList):
    """The makers' factory settings, and looking for a maker's device on this wire."""

    title = "Maker defaults"
    kind_words = {
        "Camera": "Camera",
        "Access": "Access",
        "Intercom": "Intercom",
        "Power/fire": "Power",
        "Cloud": "Cloud",
    }
    search_help = "name or address"

    def __init__(self, ui, keys):
        super().__init__(ui, keys, BRANDS)

    def kind_of(self, brand):
        return brand["group"]

    def matches(self, brand, query):
        text = " ".join([brand["name"], brand["group"], *(line for _, line in brand["lines"])]).lower()
        return all(word in text for word in query.lower().split())

    def note(self):
        return f"{len(self.items)} makers"

    def open(self, brand):
        if brand_screen(self.ui, self.keys, brand):
            find_brand(self.ui, self.keys, brand)

    def draw_item(self, d, y, brand, selected):
        s, small_col = self.ui.s, SELECTED_DIM if selected else DIM
        d.text((8, y), brand["group"][:9], font=s.f[10], fill=small_col)
        d.text((74, y), brand["name"][:22], font=s.f[11], fill=WHITE if selected else FG)
        if brand.get("try"):
            d.text((224, y + 1), brand["try"], font=s.f[10], fill=small_col)


def brand_screen(ui, keys, brand):
    """What is known about one maker. True = look for its device on this wire, False = back."""
    lines, top = brand["lines"], 0
    buttons = {"Esc": "Back"}
    if len(lines) > ROWS:
        buttons[UP_DOWN] = "More"
    if brand.get("try"):
        buttons["Enter"] = "Find on this wire"
    while True:
        img, d = ui.frame(brand["name"] + " defaults")
        y = 26
        for status, text in lines[top : top + ROWS]:
            draw_row(d, y, status, text, ui.s.f[11])
            y += 14
        ui.footer(d, buttons)
        ui.s.show(img)
        for key in scroll_keys(keys, 1.0):
            if key in CLOSE_KEYS:
                return False
            if key in GO_KEYS and brand.get("try"):
                return True
            top = scrolled(top, key, len(lines))


def wait_for_cable(ui, keys, name, need_addr):
    """Wait for the link and, with need_addr, for the network to give an address. False = cancelled.

    The address wait is a safety step: a check started before the lease arrives would borrow an address
    and ask from the wrong one.
    """
    while True:
        up, why = link_state()
        if up and (not need_addr or routable_ip4() or time.monotonic() - LINK_UP["at"] >= ADDR_WAIT_S):
            return True
        if up:
            left = max(0, int(ADDR_WAIT_S - (time.monotonic() - LINK_UP["at"])))
            head, sub = "Getting an address", f"{left} s left for this network to hand one out"
            buttons = {"Esc": "Cancel", "Enter": "Skip"}
        else:
            head, sub = "Plug in the cable", "starts by itself when the link comes up"
            if why != "NO LINK":
                head, sub = "Ethernet is off", "move the USB switch to Host"
            buttons = {"Esc": "Cancel"}
        img, d = ui.frame(name, "waiting", WARN)
        d.text(((W - d.textlength(head, font=ui.s.fb[15])) // 2, 60), head, font=ui.s.fb[15], fill=FG)
        d.text(((W - d.textlength(sub, font=ui.s.f[10])) // 2, 90), sub, font=ui.s.f[10], fill=DIM)
        ui.footer(d, buttons)
        ui.s.show(img)
        for key in read_keys(keys, 0.5):
            if key in CLOSE_KEYS:
                return False
            if up and key in GO_KEYS:
                return True


def run_check(ui, keys, check):
    """Run a check, save it and show its result. Returns True to run it again."""
    if not wait_for_cable(ui, keys, check.name, check.needs_address):
        return False
    RAW.clear()
    CAMS.clear()
    DIRECT_STATE.update(end=0.0, note="", phase="")
    lines = run_with_progress(ui, keys, check)
    path = keep_log(check.name, lines)
    has_video = check.finds_cameras and any(cam["ips"] for cam in CAMS)
    return show_result(ui, keys, check.name, lines, path, has_video)


def find_devices(ui, keys):
    """Ask for Quick or Full and run it. Running it again asks again."""
    again = True
    while again:
        search = pick_search(ui, keys)
        again = search is not None and run_check(ui, keys, search)


def pick_search(ui, keys):
    """The search that was picked, or None for back."""
    options = [(search.name.split(" · ")[1], search.about) for search in SEARCHES]
    picked = ui.choose(keys, "Find devices", options, "Run")
    return None if picked is None else SEARCHES[picked]


def find_brand(ui, keys, brand):
    name = "Find " + brand["name"]
    if not wait_for_cable(ui, keys, name, need_addr=True):
        return
    RAW.clear()
    lines = run_with_progress(ui, keys, Check(name, "", lambda: try_direct(brand), "asking for it"))
    saved = "" if keep_log("try-" + brand["name"], lines) else "not saved"
    show_lines(ui, keys, name, lines, saved)


def run_with_progress(ui, keys, check):
    """Run a check in a thread while this one draws its progress and passes on its questions. Returns its lines."""
    result = {}
    worker = threading.Thread(target=lambda: result.setdefault("lines", run_alone(check.run)), daemon=True)
    ASK["question"] = None
    BROKEN.clear()
    worker.start()
    tick = 0
    while worker.is_alive():
        answer(ui, keys)
        ui.working(check.name, tick, *progress_hint(check))
        tick += 1
        for key in read_keys(keys, 0.25):
            if key in GO_KEYS and check.go_on:
                DIRECT_GO.set()
    return with_broken_lookups(result["lines"])


def with_broken_lookups(lines):
    """Add which lookups crashed, above the first device."""
    first_device = next((i for i, (_, text) in enumerate(lines) if text == SEP), len(lines))
    return lines[:first_device] + BROKEN + lines[first_device:]


def progress_hint(check):
    """What the check is doing now, and the button for what Enter does."""
    phase, note = DIRECT_STATE["phase"], DIRECT_STATE["note"]
    if not check.go_on:
        return check.hint, {}
    if phase == "listen":
        return f"listening   heard {DIRECT_STATE['heard']}", {"Enter": check.go_on}
    if phase == "address":
        return "waiting for an address", {"Enter": "Skip"}
    if note:
        return note, {"Enter": "Stop"}
    if phase == "check":
        return "checking what it says", {}
    return check.hint, {}


def show_result(ui, keys, name, lines, path, has_video):
    """Show a finished check. Returns True to run it again, False for back."""
    saved = "saved " + datetime.now().strftime("%I:%M %p").lstrip("0") if path else "not saved"
    if needs_list(lines):
        return list_result(ui, keys, name, lines, path, has_video, saved)
    buttons = {"V": "Video"} if has_video else {}
    if path:
        buttons["N"] = "Name"
    buttons["R"] = "Redo"
    title, top = name, 0
    ui.results(title, lines, top, saved, buttons)
    while True:
        for key in scroll_keys(keys, 0.5):
            if key in CLOSE_KEYS:
                return False
            if key == K_R:
                return True
            if key == K_N and path:
                title = named_title(ui, keys, name, path)
            elif key == K_V and has_video:
                open_camera_check(ui, keys)
            top = scrolled(top, key, len(lines))
            ui.results(title, lines, top, saved, buttons)


def list_result(ui, keys, name, lines, path, has_video, saved):
    """show_result() for many devices."""
    actions = {}
    if has_video:
        actions[K_V] = ("Video", lambda: open_camera_check(ui, keys))
    if path:
        actions[K_N] = ("Name", lambda: named_title(ui, keys, name, path))
    return DeviceList(ui, keys, name, lines, saved, actions, can_rerun=True).run()


def named_title(ui, keys, name, path):
    """Ask for the run's name. Returns the title that goes with it."""
    given = name_run(ui, keys, path)
    return f"{given} · {name}" if given else name


def open_camera_check(ui, keys):
    """Become Cameras, handing over the cameras found and what is known about this link.

    The link's own change counter goes along: after a re-plug, Cameras ignores all of it.
    """
    found = {
        "at": time.monotonic(),
        "link": LINK_UP["changes"],
        "net": NET,
        "cams": [cam for cam in CAMS if cam["ips"]],
    }
    try:
        with open(os.open(HANDOFF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(found, f)
    except OSError as e:
        ui.notice(keys, f"Couldn't hand the cameras over: {e.strerror}")
        return
    for fd in keys:
        os.close(fd)
    ui.s.close()
    become("cameras")


def answer(ui, keys):
    """Show a running check's question, if it has one, and hand back the answer."""
    question, ASK["question"] = ASK["question"], None
    if question:
        ASK["answer"] = ui.confirm(keys, *question)


SEARCHES = [
    Check(
        "Find devices · Quick",
        "20 s: only what names itself",
        find_quick,
        "asking the devices",
        finds_cameras=True,
    ),
    Check(
        "Find devices · Full",
        "2 to 8 min: listens, then searches gently",
        find_full,
        "looking at the network",
        go_on="Search now",
        finds_cameras=True,
    ),
]
MENU = [
    Check("Quick check", "port live? what's on it?", check_quick, "listening to the port"),
    Check("Switch port", "which switch and port", check_switch, "listening for the switch"),
    Page("Find devices", "Quick or Full", find_devices),
    Check(
        "Direct device",
        "plug one in, see its IP",
        check_direct,
        "replug / power up the device NOW",
        go_on="Go on",
        needs_address=False,  # it listens for a booting device, so it must start the moment the link is up
        finds_cameras=True,
    ),
    Check("Hand out IPs", "for devices that need DHCP", check_dhcp_serve, "checking for a DHCP server", go_on="Go on"),
    Page("Maker defaults", "factory IPs for 18 makers", lambda ui, keys: BrandList(ui, keys).run()),
    Page("Logs", "open or search past runs", LOGS.browse),
]


def menu_move(sel, key):
    """The tile an arrow key leads to. Right moves here; Enter or the number opens."""
    if key == Z_RIGHT:
        return (sel + 1) % len(MENU)
    if key == Z_LEFT:
        return (sel - 1) % len(MENU)
    if key in DOWN_KEYS and sel < TILES_PER_ROW:
        return min(sel + TILES_PER_ROW, len(MENU) - 1)
    if key in UP_KEYS and sel >= TILES_PER_ROW:
        return sel - TILES_PER_ROW
    return sel


class NetUI(UI):
    title = "Network"

    def working(self, name, tick, hint, buttons=None):
        super().working(name, tick, hint, left_text(), buttons)

    def menu(self, sel):
        """The checks as coloured tiles; the last one fills the rest of its row."""
        up, status = link_state()
        img, d = self.frame("Network", status if up else "no link", OK if up else BAD)
        for i in range(len(MENU)):
            self.draw_tile(img, d, i, selected=i == sel)
        self.footer(d, {"Esc": "Back", "Enter": "Open"}, MENU[sel].about)
        self.s.show(img)

    def draw_tile(self, img, d, i, selected):
        x, y = 4 + (i % TILES_PER_ROW) * 79, 26 + (i // TILES_PER_ROW) * 64
        x2 = W - 4 if i == len(MENU) - 1 else x + 75
        outline = WHITE if selected else None
        d.rounded_rectangle([x, y, x2, y + 60], radius=8, fill=TILE_COL[i], outline=outline, width=3)
        mid = (x + x2) // 2
        pic = tile_pic(f"net-{i}")
        img.paste(pic, (mid - 15, y + 3), pic)
        font = self.s.fb[10]
        words = MENU[i].name.split(" ", 1)
        text_y = y + (33 if len(words) > 1 else 37)
        for row, word in enumerate(words):
            d.text((mid - d.textlength(word, font=font) / 2, text_y + row * 11), word, font=font, fill=WHITE)
        d.text((x + 6, y + 4), str(i + 1), font=self.s.f[10], fill=(225, 232, 245))


def main():
    # A check runs in a thread, which would otherwise die with the process without cleaning up.
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, killed)
    run_alone(clean_up)  # whatever a killed run left; does nothing while another copy is busy
    return menu_loop()


def menu_loop():
    scr = Screen()
    ui = NetUI(scr)
    keys = open_keys()
    sel, drawn_at, tap, to_front = 0, 0.0, Tap(), False
    try:
        prepare_on_screen(ui, keys)
        ui.menu(sel)
        while True:
            held = esc_held()
            if held >= EXIT_HOLD_S:
                return 0
            pressed = read_keys(keys, 0.25 if held else 1.0)
            if tap(pressed):
                to_front = True
                return 0
            held = esc_held()
            if held >= HOLD_SHOWS_S:
                ui.leaving(held)
                drawn_at = 0.0
                continue
            if not pressed and time.monotonic() - drawn_at > 2:  # refresh the link status in the title bar
                ui.menu(sel)
                drawn_at = time.monotonic()
                continue
            for key in pressed:
                if key in K_NUM and K_NUM[key] <= len(MENU):
                    sel = K_NUM[key] - 1
                    MENU[sel].open(ui, keys)
                elif key == K_ENTER:
                    MENU[sel].open(ui, keys)
                else:
                    sel = menu_move(sel, key)
            ui.menu(sel)
            drawn_at = time.monotonic()
    finally:
        for fd in keys:
            os.close(fd)
        scr.close()
        if to_front:
            go_front(1)
