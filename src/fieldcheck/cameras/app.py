"""The Cameras part on the Zero itself: its screen, its keys, and keeping the phone's page open."""

import os
import signal
import threading
import time

import segno

from fieldcheck import __version__
from fieldcheck.cameras.log import log
from fieldcheck.cameras.status import page_status, short_text
from fieldcheck.cameras.web import AT, Door, Listener
from fieldcheck.cameras.worker import CameraWorker
from fieldcheck.errors import save_error
from fieldcheck.keys import EXIT_HOLD_S, HOLD_SHOWS_S, Tap, esc_held, open_keys, read_keys
from fieldcheck.launch import go_front
from fieldcheck.network.link import ip4, link_state, routable_ip4
from fieldcheck.network.profile import prepare_on_screen
from fieldcheck.screen import ACC, BAD, DIM, FG, OK, WARN, Screen, W, fit, load_font
from fieldcheck.shell import read, run
from fieldcheck.ui import UI

SIDES = ("wlan0", "tailscale0")  # the phone's side. Never eth0: that is the cameras' side, on a customer's network
WATCH_EVERY_S = 3
K_W = 17
BATTERY = "/sys/class/power_supply/bq27220-0/capacity"
OUR_TILE = 2  # on the front page
QR_SPACE = 146  # the height below the title bar
QR_MAX = 140
QR_EDGE = 2  # white modules around the code


class Net(threading.Thread):
    """Watches Wi-Fi, Tailscale and the cable, and keeps one listener on each of the phone's two sides."""

    def __init__(self, door, worker):
        super().__init__(daemon=True)
        self.door, self.worker = door, worker
        self.stop = threading.Event()
        self.kick = threading.Event()  # look again now
        self.wifi = ""
        self.addr = {}  # device -> its address
        self.cable, self.cable_short, self.cable_ok = "", "", False
        self.problems = {}  # device -> why its page can't open
        self.servers = {}  # device -> its listener
        self.names = {}  # saved connection -> the Wi-Fi's own name

    def ssid(self, con):
        if con and con not in self.names:
            self.names[con] = run("nmcli", "-g", "802-11-wireless.ssid", "con", "show", con).stdout.strip() or con
        return self.names.get(con, "")

    @property
    def problem(self):
        return next(iter(self.problems.values()), "")

    def look(self):
        con = run("nmcli", "-g", "GENERAL.CONNECTION", "dev", "show", "wlan0").stdout.strip()
        addresses = {device: ip4(device) for device in SIDES}
        self.addr = {device: address.split("/")[0] for device, address in addresses.items() if address}
        self.wifi = self.ssid(con) if "wlan0" in self.addr else ""
        self.cable_ok, link = link_state()
        given = routable_ip4().split("/")[0] if self.cable_ok else ""
        if given:
            self.cable, self.cable_short = f"network, gave {given}", given
        elif self.cable_ok:
            self.cable, self.cable_short = "plugged in, no address given", "no address given"
        else:
            self.cable = self.cable_short = "nothing plugged in" if link == "NO LINK" else link

    def listen(self):
        """Open and close listeners to match the addresses we have now."""
        for device in SIDES:
            have, address = self.servers.get(device), self.addr.get(device)
            if have and have.server_address[0] != address:
                self.servers.pop(device).leave()
                log("page closed on", device)
            if not address:
                self.problems.pop(device, None)
            if not address or device in self.servers:
                continue
            try:
                server = Listener(device, address, self)
            except OSError as error:
                problem = f"page can't open on {device}: {error.strerror}"
                if problem != self.problems.get(device):
                    log(problem)
                self.problems[device] = problem
                continue
            self.servers[device] = server
            self.problems.pop(device, None)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            log("page open on", device, address, self.wifi if device == "wlan0" else "")

    def run(self):
        while not self.stop.is_set():
            try:
                self.look()
                self.listen()
            except Exception as error:  # one bad reading must not end the watch
                save_error("cameras: watching the phone's side", error)
            self.kick.wait(WATCH_EVERY_S)
            self.kick.clear()
        for device in list(self.servers):
            self.servers.pop(device).leave()

    def status(self):
        """What the page asks for every few seconds."""
        return {
            "wifi": self.wifi,
            "address": self.addr.get("wlan0", ""),
            "tailscale": "tailscale0" in self.addr,
            "cable": self.cable,
            "cable_ok": self.cable_ok,
            "battery": read(BATTERY),
            "version": __version__,
            "now": time.time(),
            "camera": page_status(self.worker),
        }


class CamUI(UI):
    """The Zero's own screen: how to get a phone on the page, and what is connected."""

    title = "Cameras"

    def __init__(self, scr):
        super().__init__(scr)
        scr.pin = load_font(34, bold=True)
        self.qr_text, self.qr_rows = None, []  # the last code made, so it isn't made again for every frame

    def home(self, net):
        img, d = self.frame("Cameras", *self.phones(net))
        if net.wifi:
            self.sign_in(img, d, net)
        else:
            self.center(d, 40, "Turn on your phone's hotspot", self.s.fb[15], FG)
            self.center(d, 66, "On 2.4 GHz. The Zero joins by itself.", self.s.f[11], DIM)
            self.center(d, 84, "Not joining? Press W and pick it.", self.s.f[11], DIM)
        x = 146 if net.wifi else 9
        self.connections(d, x, net)
        if net.problem:
            d.text((x, 92), fit(d, net.problem, self.s.f[10], W - x - 4), font=self.s.f[10], fill=BAD)
        self.footer(d, {"Esc": "Back", "W": "Wi-Fi"}, x=x if net.wifi else 4)
        self.s.show(img)

    def phones(self, net):
        """For the title bar -> (text, colour)"""
        count = net.door.connected()
        if not net.wifi:
            return "no Wi-Fi", BAD
        if not count:
            return "waiting for a phone", WARN
        return "phone connected" if count == 1 else f"{count} phones on", OK

    def sign_in(self, img, d, net):
        """The QR code on the left, the address and the PIN beside it."""
        door, x = net.door, 146
        # The number, not the name: phones on mobile data didn't open cardzero or cardzero.local.
        address = f"http://{net.addr['wlan0']}{AT}"
        self.qr(img, d, f"{address}/q/{door.ticket}")
        d.text((x, 25), "Scan it, or open:", font=self.s.f[11], fill=DIM)
        fits_big = d.textlength(address, font=self.s.fb[13]) < W - x - 2
        d.text((x, 39), address, font=self.s.fb[13] if fits_big else self.s.f[11], fill=ACC)
        if door.wait_s():
            d.text((x, 64), "5 wrong PINs", font=self.s.fb[13], fill=WARN)
            d.text((x, 82), f"New PIN in {door.wait_s()} s", font=self.s.f[11], fill=FG)
        else:
            d.text((x, 72), "PIN", font=self.s.fb[13], fill=DIM)
            d.text((x + 34, 58), door.pin, font=self.s.pin, fill=FG)

    def connections(self, d, x, net):
        worker = net.worker
        rows = (
            ("Wi-Fi", net.wifi or "not connected", OK if net.wifi else BAD),
            ("Cable", net.cable_short or "...", OK if net.cable_ok else DIM),
            ("Cam", short_text(worker), OK if worker.cameras or worker.current else DIM),
        )
        y = 106
        for name, text, colour in rows:
            if not text:
                continue
            d.ellipse([x, y + 4, x + 7, y + 11], fill=colour)
            d.text((x + 12, y), name, font=self.s.fb[10], fill=DIM)
            d.text((x + 48, y), fit(d, text, self.s.f[11], W - x - 50), font=self.s.f[11], fill=FG)
            y += 16

    def qr(self, img, d, text):
        """Black on white with a white edge, as big as the screen allows: whole pixels only, or phones struggle."""
        if text != self.qr_text:
            self.qr_text = text
            self.qr_rows = [bytes(row) for row in segno.make(text, error="l", micro=False).matrix]
        modules = len(self.qr_rows) + 2 * QR_EDGE
        px = QR_MAX // modules
        size = px * modules
        left, top = (142 - size) // 2, 24 + (QR_SPACE - size) // 2
        d.rectangle([left, top, left + size - 1, top + size - 1], fill=(255, 255, 255))
        for j, row in enumerate(self.qr_rows):
            for i, dark in enumerate(row):
                if dark:
                    x, y = left + (i + QR_EDGE) * px, top + (j + QR_EDGE) * px
                    d.rectangle([x, y, x + px - 1, y + px - 1], fill=(0, 0, 0))


def saved_wifi():
    """The Wi-Fi connections saved on the Zero. nmcli's lines are NAME:TYPE, with \\: for a colon in the name."""
    lines = run("nmcli", "-t", "-f", "NAME,TYPE", "con", "show").stdout.splitlines()
    return [line.rsplit(":", 1)[0].replace("\\:", ":") for line in lines if line.endswith(":802-11-wireless")]


def pick_wifi(ui, keys, net):
    """Saved networks only. A new one is added in the Zero's own settings, not here."""
    cons = sorted(saved_wifi(), key=net.ssid)
    if not cons:
        return ui.notice(keys, "No Wi-Fi is saved on the Zero yet.")
    i = ui.choose(
        keys,
        "Pick Wi-Fi",
        [(net.ssid(con), "connected now" if net.ssid(con) == net.wifi else "switch to this one") for con in cons],
        "Switch",
    )
    if i is None or net.ssid(cons[i]) == net.wifi:
        return
    name = net.ssid(cons[i])
    joined = join_wifi(ui, keys, cons[i], name)
    log("Wi-Fi pick:", name, "joined" if joined else "NOT joined")
    net.kick.set()
    if not joined:
        ui.notice(keys, f"Could not join {name}. Is it on, and on 2.4 GHz?")


def join_wifi(ui, keys, con, name):
    """Switch to a saved connection, with the screen kept alive -> it worked"""
    joined = threading.Event()

    def join():
        run("nmcli", "dev", "wifi", "rescan")
        time.sleep(3)  # the Zero may not have heard the hotspot yet
        if run("nmcli", "-w", "40", "con", "up", con, timeout=50).returncode == 0:
            joined.set()

    joining = threading.Thread(target=join, daemon=True)
    joining.start()
    tick = 0
    while joining.is_alive():
        ui.working("Joining " + name, tick, "up to 45 seconds")
        tick += 1
        read_keys(keys, 0.3)
    return joined.is_set()


class Closing(BaseException):
    """Told to close. Raised by the signal handler, because the user may be in a dialog that waits for a key."""


def close_on_signals():
    told = False

    def close(*_):
        nonlocal told
        if not told:  # a second signal must not interrupt the cleaning up
            told = True
            raise Closing

    # The Zero's launcher sends TERM during an Esc hold, then kills 3 seconds later.
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(number, close)


def main():
    worker = CameraWorker(log)
    net = Net(Door(), worker)
    log("app opened,", __version__)
    front = False
    try:
        close_on_signals()
        net.start()
        worker.start()
        front = run_screen(net)
    except Closing:
        pass
    worker.close()
    net.stop.set()
    net.kick.set()
    net.join(1)
    log("app closed")
    if front:
        go_front(OUR_TILE)


def run_screen(net):
    """The screen and the keys, until the user leaves -> back to the front page?"""
    scr = Screen()
    ui = CamUI(scr)
    keys = open_keys()
    tap = Tap()
    try:
        prepare_on_screen(ui, keys)
        while esc_held() < EXIT_HOLD_S:
            if esc_held() >= HOLD_SHOWS_S:
                ui.leaving(esc_held())
            else:
                ui.home(net)
            pressed = read_keys(keys, 0.25 if esc_held() else 1.0)
            if tap(pressed) and may_leave(ui, keys, net):
                return True
            if K_W in pressed:
                pick_wifi(ui, keys, net)
        return False
    finally:
        for fd in keys:
            os.close(fd)
        scr.close()


def may_leave(ui, keys, net):
    """Ask first when a phone is watching."""
    return not net.door.connected() or ui.confirm(
        keys,
        "Leave Cameras?",
        ["A phone is on. Going back stops the video."],
        ["Stay here"],
        ["Stop and go back"],
    )
