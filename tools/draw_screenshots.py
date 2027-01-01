#!/usr/bin/env python3
"""Draw the screenshots in packaging/store/screenshots with the app's own code and made-up values.

    python3 tools/draw_screenshots.py

Runs on any Linux machine with the packages of the test job in .github/workflows/ci.yml; no CardputerZero
needed.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fieldcheck import front  # noqa: E402
from fieldcheck.cameras.app import CamUI, Net  # noqa: E402
from fieldcheck.cameras.camera import Camera  # noqa: E402
from fieldcheck.cameras.status import Stage  # noqa: E402
from fieldcheck.cameras.web import Door  # noqa: E402
from fieldcheck.cameras.worker import CameraWorker  # noqa: E402
from fieldcheck.cards import app as cards  # noqa: E402
from fieldcheck.cards.chips import Chip  # noqa: E402
from fieldcheck.cards.screens import CardUI  # noqa: E402
from fieldcheck.network import app as network  # noqa: E402
from fieldcheck.network.device_list import DeviceList  # noqa: E402
from fieldcheck.network.report import device_short, totals  # noqa: E402
from fieldcheck.screen import OK, load_fonts  # noqa: E402
from fieldcheck.ui import UI  # noqa: E402

FOLDER = ROOT / "packaging/store/screenshots"
NO_BRAND = {"name": "", "group": "", "try": ""}
DEVICES = (
    ("AXIS P3245-LV", "192.168.1.21", "ac:cc:8e:01:02:03", "Cameras"),
    ("Hanwha XND-6080R", "192.168.1.22", "00:09:18:01:02:04", "Cameras"),
    ("Mercury LP1502", "192.168.1.40", "00:0f:e5:01:02:05", "Access control"),
    ("HID VertX V1000", "192.168.1.41", "00:06:8e:01:02:06", "Access control"),
    ("Cisco IE-3300", "192.168.1.2", "00:1b:54:01:02:07", "Network gear"),
)


class Paper:
    """A screen that saves the picture."""

    name = ""

    def __init__(self):
        load_fonts(self)

    def show(self, picture):
        picture.save(FOLDER / f"{self.name}.png")


def plugged_in():
    return True, "100 Mb full"


def draw_cameras(paper):
    net = Net(Door(), CameraWorker(print))
    net.door.pin = "4071"
    net.wifi = "My phone"
    net.addr["wlan0"], net.cable_short, net.cable_ok = "192.168.137.109", "192.168.1.60", True
    net.worker.stage, net.worker.current = Stage.LOGIN, Camera(name="AXIS P3245-LV", ip="192.168.1.21")
    CamUI(paper).home(net)


def draw_devices(paper):
    lines = [line for name, ip, mac, kind in DEVICES for line in device_short(name, {ip}, mac, NO_BRAND, (), kind=kind)]
    DeviceList(UI(paper), [], "Find devices", totals(lines) + lines, "saved 3:52 PM", {}).draw()


def draw_card(paper):
    number = [("Facility", "123"), ("Card", "4567")]
    badge = Chip("HID Prox  (125 kHz)", number, [(OK, "HID H10301 26-bit")], "hid2006f623ae", "123-4567")
    scanner = SimpleNamespace(card=[badge], path="", state="on it", count=1, when="3:54 PM")
    CardUI(paper).card(scanner, 0)


def draw_cards_menu(paper):
    ui = SimpleNamespace(ui=CardUI(paper), scr=paper, sc=None, pm3=None)
    cards.App.menu(ui, 0)


def main():
    front.link_state = network.link_state = plugged_in
    front.PROXMARK = cards.PORT = "/dev/null"  # there, so the Proxmark counts as plugged in
    paper = Paper()
    pictures = {
        "1-home": lambda: front.Page(paper).home(0),
        "2-network": lambda: network.NetUI(paper).menu(0),
        "3-cameras": lambda: draw_cameras(paper),
        "4-cards": lambda: draw_cards_menu(paper),
        "5-devices": lambda: draw_devices(paper),
        "6-card": lambda: draw_card(paper),
    }
    for paper.name, draw in pictures.items():
        draw()


main()
